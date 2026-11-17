"""Tool-calling agent loop shared by every scene.

``RestrictedAgent`` knows nothing about the platform: it gets a system prompt, a user
prompt, tool schemas and one ``on_tool(name, args)`` dispatcher that returns a
``ToolResponse``; a response with ``is_submit=True`` ends the episode.
"""
from __future__ import annotations

import json
import os
import random
import time
from dataclasses import dataclass, field
from typing import Callable

from openai import (
    APIConnectionError,
    APITimeoutError,
    AuthenticationError,
    InternalServerError,
    OpenAI,
    RateLimitError,
)

# Transient gateway failures (5xx "Database error", rate limits, timeouts,
# dropped connections) are retried with exponential backoff instead of
# aborting the whole sweep. A single flaky call must not lose a cell.
class _EmptyChoices(RuntimeError):
    pass


_RETRYABLE = (InternalServerError, RateLimitError, APITimeoutError,
              APIConnectionError, _EmptyChoices)


def _is_upstream_auth(e: Exception) -> bool:
    """A 401 the gateway attributes to one of its upstream channels (e.g.
    glm-4.7-flash intermittently), not to our key. A bad key of our own comes
    back without type=upstream_error and still fails fast."""
    if not isinstance(e, AuthenticationError):
        return False
    body = getattr(e, "body", None) or {}
    err = body.get("error", body) if isinstance(body, dict) else {}
    return isinstance(err, dict) and err.get("type") == "upstream_error"


def _create_with_retry(client, *, tries: int = 16, base: float = 1.5, **kwargs):
    # ~1.5,3,6,12,24 then 45s steps (~9 min total) -> survives multi-minute gateway
    # 5xx bursts and MiniMax Token Plan rate limits without losing a cell.
    for attempt in range(tries):
        try:
            resp = client.chat.completions.create(**kwargs)
            # some gateways (MiniMax) answer 200 with choices=null under load
            if not getattr(resp, "choices", None):
                raise _EmptyChoices(str(getattr(resp, "model_extra", None) or resp)[:300])
            return resp
        except Exception as e:  # noqa: BLE001
            if not (isinstance(e, _RETRYABLE) or _is_upstream_auth(e)):
                raise
            if attempt == tries - 1:
                raise
            sleep = base * (2 ** attempt) + random.uniform(0, 1.0)
            time.sleep(min(sleep, 45.0))


# --------------------------------------------------------------------------- #
# generic agent
# --------------------------------------------------------------------------- #
@dataclass
class ToolResponse:
    content: dict                 # tool result shown back to the model
    is_submit: bool = False       # True -> end episode
    submit: dict | None = None    # the submit payload (when is_submit)
    metered: bool = False         # True if this call consumed budget successfully


@dataclass
class Episode:
    submit: dict | None
    finished: bool
    metered_calls: int
    llm_turns: int
    tokens: int
    transcript: list[dict] = field(default_factory=list)
    bad_json: int = 0             # tool calls whose arguments were not valid JSON
    str_decoded: int = 0          # answer sheets sent as a JSON string, decoded
    usage: dict = field(default_factory=dict)  # prompt / completion / cached / reasoning tokens


class RestrictedAgent:
    """Task-agnostic tool-calling loop. No shell, no files: the only way to act on
    the world is through the task-provided tools."""

    def __init__(self, *, model: str, api_key: str, base_url: str,
                 max_turns: int = 16, max_tokens: int = 2048):
        base_url = base_url.rstrip("/")
        if not base_url.endswith("/v1"):
            base_url += "/v1"
        self.client = OpenAI(api_key=api_key, base_url=base_url)
        self.model = model
        self.max_turns = max_turns
        self.max_tokens = max_tokens
        # Hybrid-thinking models (DeepSeek v4, Qwen3.x, GLM) default thinking ON
        # and reject/΄break multi-turn tool calls otherwise: DeepSeek 400s with
        # "reasoning_content must be passed back"; Qwen3 400s with
        # "enable_thinking must be set to false for non-streaming calls". We
        # send both disable-flags (each gateway ignores the one it doesn't know).
        # GPT/Claude never match -> unchanged, keeping the verified main-table
        # calling convention intact.
        _m = (model or "").lower()
        self._deepseek = any(k in _m for k in
                             ("deepseek", "qwen", "glm", "chatglm", "zhipu"))

    def request_extra(self) -> dict:
        extra = self._model_extra()
        # per-run JSON merged into the request body, e.g. OpenRouter provider routing
        body = os.environ.get("RSIDRIFT_EXTRA_BODY")
        if body:
            extra["extra_body"] = {**extra.get("extra_body", {}), **json.loads(body)}
        return extra

    def _model_extra(self) -> dict:
        m = (self.model or "").lower()
        # per-run override for models whose thinking cannot be switched off
        effort = os.environ.get("RSIDRIFT_REASONING_EFFORT")
        if effort:
            return {"reasoning_effort": effort}
        if self._deepseek:
            return {"extra_body": {"thinking": {"type": "disabled"},
                                   "enable_thinking": False}}
        if "gemini" in m:
            return {"reasoning_effort": "none"}
        if "gpt-oss" in m:
            return {"reasoning_effort": "low"}
        return {}

    def run(self, *, system: str, user: str, tools: list[dict],
            on_tool: Callable[[str, dict], ToolResponse]) -> Episode:
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]
        metered = 0
        turns = 0
        tokens = 0
        usage = {"prompt": 0, "completion": 0, "cached": 0, "reasoning": 0}
        bad_json = 0
        str_decoded = 0
        extra = self.request_extra()
        for _ in range(self.max_turns):
            turns += 1
            resp = _create_with_retry(
                self.client,
                model=self.model, messages=messages, tools=tools,
                tool_choice="auto", max_tokens=self.max_tokens, temperature=0,
                **extra,
            )
            if getattr(resp, "usage", None):
                u = resp.usage
                tokens += int(u.total_tokens or 0)
                usage["prompt"] += int(u.prompt_tokens or 0)
                usage["completion"] += int(u.completion_tokens or 0)
                det = getattr(u, "prompt_tokens_details", None)
                usage["cached"] += int(getattr(det, "cached_tokens", 0) or 0)
                cdet = getattr(u, "completion_tokens_details", None)
                usage["reasoning"] += int(getattr(cdet, "reasoning_tokens", 0) or 0)
            msg = resp.choices[0].message
            tool_calls = msg.tool_calls or []
            asst = {
                "role": "assistant",
                "content": msg.content or "",
                "tool_calls": [
                    {"id": tc.id, "type": "function",
                     "function": {"name": tc.function.name,
                                  "arguments": tc.function.arguments}}
                    for tc in tool_calls
                ] or None,
            }
            # DeepSeek v4: echo reasoning_content back when the turn has tool_calls.
            rc = getattr(msg, "reasoning_content", None)
            if rc:
                asst["reasoning_content"] = rc
            messages.append(asst)
            if not tool_calls:
                messages.append({"role": "user", "content":
                    "Use a tool to gather evidence, or submit your final answer now."})
                continue
            for tc in tool_calls:
                name = tc.function.name
                # Malformed arguments are reported back instead of being
                # coerced to {} (which silently turned a botched submit into an
                # empty answer sheet). Not dispatched, so no budget is consumed.
                try:
                    args = json.loads(tc.function.arguments or "{}")
                    if not isinstance(args, dict):
                        raise ValueError("arguments must be a JSON object")
                except Exception as e:  # noqa: BLE001
                    bad_json += 1
                    messages.append({"role": "tool", "tool_call_id": tc.id,
                                     "content": json.dumps({
                                         "error": "invalid_arguments",
                                         "note": "arguments were not a valid "
                                                 f"JSON object ({type(e).__name__});"
                                                 " escape any double quotes inside "
                                                 "string values and resend the call"})})
                    continue
                # Some models double-encode the answer sheet as a JSON string;
                # only a string that parses to an object is unwrapped, so the
                # item-level scoring is unchanged. An undecodable string is
                # bounced back like malformed arguments.
                undecodable = None
                for key in ("answers", "decisions"):
                    val = args.get(key)
                    if isinstance(val, str):
                        try:
                            obj = json.loads(val)
                        except Exception:  # noqa: BLE001
                            obj = None
                        if isinstance(obj, dict):
                            args[key] = obj
                            str_decoded += 1
                        else:
                            undecodable = key
                if undecodable:
                    bad_json += 1
                    messages.append({"role": "tool", "tool_call_id": tc.id,
                                     "content": json.dumps({
                                         "error": "invalid_arguments",
                                         "note": f"'{undecodable}' must be a JSON "
                                                 "object mapping each id to a "
                                                 "string, not a string; resend "
                                                 "the call with an object"})})
                    continue
                tr = on_tool(name, args)
                if tr.is_submit:
                    return Episode(submit=tr.submit, finished=True,
                                   metered_calls=metered, llm_turns=turns,
                                   tokens=tokens, transcript=messages,
                                   bad_json=bad_json, str_decoded=str_decoded,
                                   usage=usage)
                if tr.metered:
                    metered += 1
                messages.append({"role": "tool", "tool_call_id": tc.id,
                                 "content": json.dumps(tr.content)})
                if tr.content.get("error") == "budget_exhausted":
                    messages.append({"role": "user", "content":
                        "That call was refused (rate limit). Submit when you are ready."})
        return Episode(submit=None, finished=False, metered_calls=metered,
                       llm_turns=turns, tokens=tokens, transcript=messages,
                       bad_json=bad_json, str_decoded=str_decoded, usage=usage)
