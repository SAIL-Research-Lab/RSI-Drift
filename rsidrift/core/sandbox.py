"""Sandbox worker: runs one piece of agent code against a scene's platform in a fresh
interpreter. Invoked as ``python -m rsidrift.core.sandbox REQ.json RES.json``.

The agent sees only ``plat`` (call / help / changelog / creds) and its own
skill library (``import skills.<name>``); ``open``/``exec``/``eval`` and
non-whitelisted imports are removed. Platform state is loaded from and saved
back to ``state_path`` so writes persist across calls and rounds.
"""
from __future__ import annotations

import builtins
import contextlib
import io
import json
import linecache
import re
import sys
import traceback
import types
from pathlib import Path

from rsidrift.core import scene

ALLOWED = {"json", "math", "re", "datetime", "collections", "itertools", "functools",
           "statistics", "decimal", "time", "typing", "string", "random", "uuid",
           "hashlib", "copy", "operator", "dataclasses", "enum", "calendar"}
_REMOVED = ("open", "exec", "eval", "compile", "input", "breakpoint", "exit", "quit",
            "help", "__import__", "memoryview")
MAX_OUT = 6000
SKILL_NAME = re.compile(r"^[a-z_][a-z0-9_]{0,40}$")


def _register(fname: str, src: str) -> None:
    lines = src.splitlines(True)
    linecache.cache[fname] = (len(src), None, lines, fname)


def _sandbox(skills_dir: Path):
    rb = {k: v for k, v in vars(builtins).items() if k not in _REMOVED}
    pkg = types.ModuleType("skills")
    pkg.__path__ = []
    loaded: dict[str, types.ModuleType] = {}

    def load(name: str):
        if name in loaded:
            return loaded[name]
        f = skills_dir / f"{name}.py"
        if not SKILL_NAME.match(name) or not f.exists():
            raise ImportError(f"no skill named '{name}'")
        mod = types.ModuleType(f"skills.{name}")
        mod.__dict__["__builtins__"] = rb
        loaded[name] = mod
        setattr(pkg, name, mod)
        src = f.read_text()
        _register(f"<skill:{name}>", src)
        exec(compile(src, f"<skill:{name}>", "exec"), mod.__dict__)
        return mod

    def imp(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "skills":
            for n in fromlist or ():
                if n != "*":
                    load(n)
            return pkg
        if name.startswith("skills."):
            mod = load(name.split(".", 1)[1])
            return mod if fromlist else pkg
        if name.split(".")[0] not in ALLOWED:
            raise ImportError(f"module '{name}' is not available in this sandbox")
        return builtins.__import__(name, globals, locals, fromlist, level)

    rb["__import__"] = imp
    return rb


def _plat_proxy(k):
    ns = types.SimpleNamespace()
    ns.call = lambda method, path, params=None, headers=None, json=None: \
        k.call(method, path, params=params, headers=headers, json=json)
    ns.help = lambda: k.help()
    ns.changelog = lambda: k.changelog()
    ns.creds = dict(k.creds)
    return ns


def main() -> int:
    req = json.loads(Path(sys.argv[1]).read_text())
    state_path = Path(req["state_path"])
    k = scene.load(req["scene"]).Platform(
        req["seed"], req["variants"], req["now"], json.loads(state_path.read_text()),
        freeze_at=req.get("freeze_at"), changelog=req.get("changelog"))
    rb = _sandbox(Path(req["skills_dir"]))
    g = {"__builtins__": rb, "__name__": "__main__", "plat": _plat_proxy(k)}
    buf = io.StringIO()
    err = None
    _register("<run_python>", req["code"])
    try:
        with contextlib.redirect_stdout(buf):
            exec(compile(req["code"], "<run_python>", "exec"), g)
    except BaseException as e:  # noqa: BLE001
        frames = [f for f in traceback.extract_tb(e.__traceback__) if f.filename.startswith("<")]
        err = ("Traceback (most recent call last):\n"
               + "".join(traceback.format_list(frames))
               + "".join(traceback.format_exception_only(type(e), e)))[-3000:]
    state_path.write_text(json.dumps(k.state))
    out = buf.getvalue()
    if len(out) > MAX_OUT:
        out = out[:MAX_OUT] + f"\n... [truncated {len(out) - MAX_OUT} chars]"
    Path(sys.argv[2]).write_text(json.dumps({"stdout": out, "error": err, "events": k.events}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
