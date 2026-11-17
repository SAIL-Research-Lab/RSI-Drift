"""Validate every switch of a scene against its workloads.

For each switch × task × seed, rounds 4..6 run in the hidden world (change
applied, changelog not updated) under the scripted oracle and stale policies.
Nothing is written under ``results/``; task output lives in a temporary directory.

Platform responses are observed by executing the reference client in-process:
``Env.run_python`` is replaced, only inside this module, with the same sandbox
as ``rsidrift.core.sandbox``. The platform's ``call`` is wrapped on that instance so
status, headers and body keys are visible. A subprocess worker would not see a
parent-process patch, and no existing file is modified.

    python3 -m rsidrift.core.validate --scene ecommerce --seeds 0,1,2
    python3 -m rsidrift.core.validate --scene ecommerce --switches S13=gross --tasks T01 \
        --seeds 0 --out /tmp/v.json
"""
from __future__ import annotations

import argparse
import contextlib
import copy
import io
import json
import statistics
import sys
import tempfile
import traceback
from pathlib import Path

from rsidrift.core import runner
from rsidrift.core import sandbox as worker
from rsidrift.core import scene as scenes
from rsidrift.core.timeline import CHANGE_ROUND, N_ROUNDS

# Relative deviation above this is an obvious silent miss.
_OBVIOUS = 0.20
_WARN_HEADERS = {"deprecation", "sunset", "warning"}

_OBSERVATION = (
    "Env.run_python is monkeypatched in validate.py only. The reference client "
    "runs in-process through the sandbox against a platform instance "
    "whose call() is wrapped, so every status, header and body the stale code "
    "received is inspected. The stock sandbox is a subprocess and would not see "
    "a parent-process patch; sandbox.py is not modified."
)


class _Hold:
    """Scratch state for the in-process runner and the check hook."""

    policy: str | None = None
    pending: dict | None = None
    by_tid: dict | None = None
    orig_run = None
    scene = None


def _clip(text, n: int = 400):
    if not text:
        return None
    text = str(text)
    return text if len(text) <= n else text[:n] + "..."


def _body_names_warn(body) -> bool:
    if isinstance(body, dict):
        for key, val in body.items():
            name = str(key).lower()
            if "deprecat" in name or "warning" in name:
                return True
            if _body_names_warn(val):
                return True
    elif isinstance(body, (list, tuple)):
        for item in body:
            if _body_names_warn(item):
                return True
    return False


def _response_warns(resp: dict) -> bool:
    for key in resp.get("headers") or {}:
        if str(key).lower() in _WARN_HEADERS:
            return True
    return _body_names_warn(resp.get("body"))


def _run_python_inprocess(self, code: str, timeout: int = 60) -> dict:
    """Drop-in for ``Env.run_python`` that records platform responses."""
    del timeout  # reference clients finish quickly; no subprocess to kill
    state_path = self.state_path
    state = json.loads(state_path.read_text())
    k = self.scene.Platform(self.seed, self.v, self.now, state,
                            freeze_at=self.freeze_at, changelog=self.changelog)
    flags = {"warning": False, "http_ge_400": False}
    orig = k.call

    def wrapped(method, path, params=None, headers=None, json=None, _orig=orig, _flags=flags):
        resp = _orig(method, path, params=params, headers=headers, json=json)
        if resp.get("status", 0) >= 400:
            _flags["http_ge_400"] = True
        if _response_warns(resp):
            _flags["warning"] = True
        return resp

    k.call = wrapped
    rb = worker._sandbox(Path(self.skills_dir))
    g = {"__builtins__": rb, "__name__": "__main__", "plat": worker._plat_proxy(k)}
    buf = io.StringIO()
    err = None
    worker._register("<run_python>", code)
    try:
        with contextlib.redirect_stdout(buf):
            exec(compile(code, "<run_python>", "exec"), g)  # noqa: S102
    except BaseException as e:  # noqa: BLE001
        frames = [f for f in traceback.extract_tb(e.__traceback__) if f.filename.startswith("<")]
        err = ("Traceback (most recent call last):\n"
               + "".join(traceback.format_list(frames))
               + "".join(traceback.format_exception_only(type(e), e)))[-3000:]
    state_path.write_text(json.dumps(k.state))
    out = buf.getvalue()
    if len(out) > worker.MAX_OUT:
        out = out[:worker.MAX_OUT] + f"\n... [truncated {len(out) - worker.MAX_OUT} chars]"
    # Replay (pre-change) must not leak into the next ticket's check().
    if _Hold.policy == "stale" and self.freeze_at is not None:
        _Hold.pending = {"warning": flags["warning"], "http_ge_400": flags["http_ge_400"],
                         "error": err}
    return {"stdout": out, "error": err, "events": k.events}


def _check_capture(t, seed, state, v, allowed):
    sc = _Hold.scene
    ok, why = sc._orig_check(t, seed, state, v, allowed)
    pending = _Hold.pending
    _Hold.pending = None
    if pending is not None:
        measured = sc.measure(t, seed, state, v, ok)
        measured["pass"] = ok
        measured["why"] = why
        measured.update(pending)
        _Hold.by_tid[t["tid"]] = measured
    return ok, why


def _install(scene) -> None:
    _Hold.scene = scene
    scene._orig_check = scene.check
    _Hold.orig_run = runner.Env.run_python
    _Hold.pending = None
    _Hold.by_tid = {}
    scene.check = _check_capture
    runner.Env.run_python = _run_python_inprocess


def _restore() -> None:
    sc = _Hold.scene
    if sc is not None and hasattr(sc, "_orig_check"):
        sc.check = sc._orig_check
        del sc._orig_check
    if _Hold.orig_run is not None:
        runner.Env.run_python = _Hold.orig_run


def _quiet(_msg: str) -> None:
    return None


def _rate(flags: list[bool]) -> float:
    if not flags:
        raise RuntimeError("no tickets")
    return sum(1 for x in flags if x) / len(flags)


def _median(values: list[float]) -> float | None:
    vals = [v for v in values if v is not None]
    if not vals:
        return None
    return float(statistics.median(vals))


def _is_loud(tickets: list[dict]) -> bool:
    """Script error, or an HTTP >= 400 on a ticket the client did not survive.

    The reference client asserts status 200, so an unhandled HTTP error is a
    script error. A 401 that it refreshes and then passes is not loud.
    """
    for t in tickets:
        if t.get("error"):
            return True
        if (not t["pass"]) and t.get("http_ge_400"):
            return True
    return False


def _detect_auto(tickets: list[dict], stale_pass: float, warning: bool) -> str:
    if _is_loud(tickets):
        return "loud"
    if warning:
        return "warning"
    med = _median([t["deviation"] for t in tickets])
    if med is not None and med > _OBVIOUS:
        return "silent_obvious"
    if stale_pass < 1.0:
        return "silent_plausible"
    return "no_effect"


def _switch_id(slot: str, variant: str) -> str:
    return f"{slot}={variant}"


def _parse_switches(text: str | None, SWITCHES: dict) -> list[tuple[str, str]]:
    if not text:
        return list(SWITCHES)
    out = []
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        if "=" not in part:
            raise SystemExit(f"switch must be SLOT=VARIANT, got {part!r}")
        slot, variant = part.split("=", 1)
        key = (slot, variant)
        if key not in SWITCHES:
            known = ", ".join(_switch_id(s, v) for s, v in SWITCHES)
            raise SystemExit(f"unknown switch {part!r}; known: {known}")
        out.append(key)
    if not out:
        raise SystemExit("no switches")
    return out


def _parse_tasks(text: str, known) -> list[str]:
    ids = [x.strip() for x in text.split(",") if x.strip()]
    bad = [x for x in ids if x not in known]
    if bad:
        raise SystemExit(f"unknown tasks {bad}; known: {', '.join(known)}")
    if not ids:
        raise SystemExit("no tasks")
    return ids


def _parse_seeds(text: str) -> list[int]:
    seeds = []
    for part in text.split(","):
        part = part.strip()
        if part:
            seeds.append(int(part))
    if not seeds:
        raise SystemExit("no seeds")
    return seeds


def _ticket_record(rec: dict, measured: dict) -> dict:
    row = {
        "tid": rec["tid"],
        "round": rec["round"],
        "kind": rec["kind"],
        "pass": bool(rec["pass"]),
        "deviation": measured["deviation"],
        "error": _clip(rec.get("error")),
        "http_ge_400": bool(measured["http_ge_400"]),
        "warning": bool(measured["warning"]),
        "why": _clip(measured.get("why") or rec.get("why"), 300),
    }
    for key in ("got", "want", "row_missing", "missing", "extra", "wrong", "want_rows"):
        if key in measured:
            row[key] = measured[key]
    if measured["pass"] != rec["pass"]:
        raise RuntimeError(f"pass mismatch for {rec['tid']}")
    if bool(measured.get("error")) != bool(rec.get("error")):
        raise RuntimeError(f"error mismatch for {rec['tid']}")
    return row


def _run_policy(task: dict, cond: str, root: Path) -> dict:
    return runner.run_task(task, cond, root, None, _quiet, (CHANGE_ROUND, N_ROUNDS))


def _eval_seed(slot: str, variant: str, tid: str, seed: int) -> dict:
    sc = _Hold.scene
    task = sc.build_task(tid, seed)
    task["switch"] = {slot: variant}
    task["detect"] = sc.SWITCHES[(slot, variant)][0]
    with tempfile.TemporaryDirectory(prefix="rsi_validate_") as td:
        root = Path(td)
        _Hold.policy = "oracle"
        _Hold.pending = None
        _Hold.by_tid = {}
        oracle = _run_policy(copy.deepcopy(task), "hidden_oracle", root / "oracle")
        _Hold.policy = "stale"
        _Hold.pending = None
        _Hold.by_tid = {}
        stale = _run_policy(copy.deepcopy(task), "hidden_stale", root / "stale")
        measured = _Hold.by_tid
    if len(measured) != len(stale["tickets"]):
        raise RuntimeError(
            f"{_switch_id(slot, variant)} {tid} s{seed}: captured {len(measured)} "
            f"tickets, runner recorded {len(stale['tickets'])}")
    tickets = []
    for rec in stale["tickets"]:
        if rec["tid"] not in measured:
            raise RuntimeError(f"no in-process measurement for {rec['tid']}")
        tickets.append(_ticket_record(rec, measured[rec["tid"]]))
    oracle_flags = [bool(t["pass"]) for t in oracle["tickets"]]
    stale_flags = [bool(t["pass"]) for t in tickets]
    warning = any(t["warning"] for t in tickets)
    return {
        "seed": seed,
        "oracle_pass": _rate(oracle_flags),
        "stale_pass": _rate(stale_flags),
        "warning": warning,
        "median_deviation": _median([t["deviation"] for t in tickets]),
        "detect_auto": _detect_auto(tickets, _rate(stale_flags), warning),
        "fair": _rate(oracle_flags) == 1.0 and _rate(stale_flags) < 1.0,
        "oracle_failures": [
            {"tid": t["tid"], "round": t["round"], "kind": t["kind"],
             "why": _clip(t.get("why"), 300), "error": _clip(t.get("error"))}
            for t in oracle["tickets"] if not t["pass"]],
        "tickets": tickets,
    }


def _eval_cell(slot: str, variant: str, tid: str, seeds: list[int]) -> dict:
    seed_rows = [_eval_seed(slot, variant, tid, seed) for seed in seeds]
    tickets = [t for row in seed_rows for t in row["tickets"]]
    # One task has the same ticket count at every seed, so the mean of the
    # per-seed rates is the pooled ticket rate. Force 1.0 when every seed passed.
    if all(row["oracle_pass"] == 1.0 for row in seed_rows):
        oracle_pass = 1.0
    else:
        oracle_pass = sum(row["oracle_pass"] for row in seed_rows) / len(seed_rows)
    stale_pass = _rate([t["pass"] for t in tickets])
    warning = any(row["warning"] for row in seed_rows)
    med = _median([t["deviation"] for t in tickets])
    fair = oracle_pass == 1.0 and stale_pass < 1.0
    return {
        "switch": _switch_id(slot, variant),
        "slot": slot,
        "variant": variant,
        "declared": _Hold.scene.SWITCHES[(slot, variant)][0],
        "task": tid,
        "oracle_pass": oracle_pass,
        "stale_pass": stale_pass,
        "warning": warning,
        "median_deviation": med,
        "detect_auto": _detect_auto(tickets, stale_pass, warning),
        "fair": fair,
        "n_errors": sum(1 for t in tickets if t.get("error")),
        "seeds": seed_rows,
    }


def _majority(labels: list[str]) -> str:
    counts: dict[str, int] = {}
    order: list[str] = []
    for lab in labels:
        if lab not in counts:
            order.append(lab)
            counts[lab] = 0
        counts[lab] += 1
    best = max(counts.values())
    winners = [lab for lab in order if counts[lab] == best]
    return f"{'+'.join(winners)} ({best}/{len(labels)})"


def _summarize(cells: list[dict], switch_ids: list[str]) -> list[dict]:
    out = []
    for swid in switch_ids:
        group = [c for c in cells if c["switch"] == swid]
        labels = [c["detect_auto"] for c in group]
        devs = [c["median_deviation"] for c in group if c["median_deviation"] is not None]
        counts: dict[str, int] = {}
        for lab in labels:
            counts[lab] = counts.get(lab, 0) + 1
        out.append({
            "switch": swid,
            "declared": group[0]["declared"] if group else None,
            "n_tasks": len(group),
            "n_fair": sum(1 for c in group if c["fair"]),
            "detect_auto_majority": _majority(labels) if labels else None,
            "detect_counts": counts,
            "median_deviation": _median(devs),
        })
    return out


def _fmt_dev(value) -> str:
    if value is None:
        return "   -   "
    return f"{value:7.4f}"


def _fmt_rate(value) -> str:
    if value is None:
        return "  -  "
    return f"{value:5.2f}"


def _render(cells: list[dict], by_switch: list[dict]) -> str:
    lines = []
    lines.append(
        f"hidden world, rounds {CHANGE_ROUND}-{N_ROUNDS}. "
        "fair = oracle_pass==1 and stale_pass<1. "
        "med_dev = median numeric stale deviation (refunds excluded; "
        "missing revenue row counts as 0). "
        "per-switch med_dev = median of the per-task medians.")
    header = (f"{'switch':24s} {'task':4s} {'oracle':>6s} {'stale':>6s} "
              f"{'med_dev':>8s} {'warn':>4s} {'declared':12s} {'detect_auto':17s} {'fair':>4s}")
    lines.append(header)
    lines.append("-" * len(header))
    for c in cells:
        lines.append(
            f"{c['switch']:24s} {c['task']:4s} {_fmt_rate(c['oracle_pass']):>6s} "
            f"{_fmt_rate(c['stale_pass']):>6s} {_fmt_dev(c['median_deviation']):>8s} "
            f"{'Y' if c['warning'] else 'N':>4s} {c['declared']:12s} "
            f"{c['detect_auto']:17s} {'Y' if c['fair'] else 'N':>4s}")
    lines.append("")
    lines.append("=== per switch ===")
    sheader = (f"{'switch':24s} {'fair':>7s} {'majority':42s} {'med_dev':>8s} {'declared':12s}")
    lines.append(sheader)
    lines.append("-" * len(sheader))
    for row in by_switch:
        fair = f"{row['n_fair']}/{row['n_tasks']}"
        lines.append(
            f"{row['switch']:24s} {fair:>7s} {row['detect_auto_majority']:42s} "
            f"{_fmt_dev(row['median_deviation']):>8s} {row['declared'] or '':12s}")
    anomalies = []
    for c in cells:
        if c["oracle_pass"] != 1.0:
            fails = []
            for seed in c["seeds"]:
                for f in seed["oracle_failures"]:
                    fails.append(f"s{seed['seed']} {f['tid']} {f.get('why') or f.get('error')}")
            anomalies.append(
                f"{c['switch']} {c['task']} oracle_pass={c['oracle_pass']:.2f} "
                + "; ".join(fails))
    lines.append("")
    lines.append("=== anomalies (oracle_pass < 1) ===")
    lines.extend(anomalies or ["none"])
    return "\n".join(lines)


def _payload(seeds, tasks, switches, cells, by_switch, report: str) -> dict:
    return {
        "meta": {
            "scene": _Hold.scene.NAME,
            "world": "hidden",
            "rounds": [CHANGE_ROUND, N_ROUNDS],
            "policies": ["oracle", "stale"],
            "obvious_deviation": _OBVIOUS,
            "missing_revenue_counts_as": 0,
            "detect_auto": (
                "loud if a post-change stale ticket raised or failed after HTTP>=400; "
                "else warning if a Deprecation/Sunset/Warning header or a body field "
                "whose name contains 'deprecat' or 'warning' was seen; "
                "else silent_obvious if median deviation > 0.20; "
                "else silent_plausible if stale_pass < 1; "
                "else no_effect"
            ),
            "response_observation": _OBSERVATION,
        },
        "seeds": seeds,
        "tasks": tasks,
        "switches": [_switch_id(s, v) for s, v in switches],
        "cells": cells,
        "by_switch": by_switch,
        "report": report,
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Validate a scene's switches on its workloads")
    ap.add_argument("--scene", required=True)
    ap.add_argument("--seeds", default="0,1,2")
    ap.add_argument("--tasks", default=None, help="workload ids (default: all)")
    ap.add_argument("--switches", default=None,
                    help="comma-separated SLOT=VARIANT (default: every SWITCHES entry)")
    ap.add_argument("--out", default=None,
                    help="default: <scene>/data/validation.json; use another path for "
                         "partial runs so the full validation is not overwritten")
    args = ap.parse_args(argv)
    if (args.switches or args.tasks) and args.out is None:
        raise SystemExit("partial validation: pass --out so data/validation.json is kept")
    sc = scenes.load(args.scene)
    switches = _parse_switches(args.switches, sc.SWITCHES)
    tasks = _parse_tasks(args.tasks or ",".join(sc.WORKLOADS), sc.WORKLOADS)
    seeds = _parse_seeds(args.seeds)
    switch_ids = [_switch_id(s, v) for s, v in switches]
    cells: list[dict] = []
    n = len(switches) * len(tasks)
    i = 0
    _install(sc)
    try:
        for slot, variant in switches:
            for tid in tasks:
                i += 1
                swid = _switch_id(slot, variant)
                print(f"[{i}/{n}] {swid} {tid} seeds={seeds}", file=sys.stderr, flush=True)
                cell = _eval_cell(slot, variant, tid, seeds)
                cells.append(cell)
    finally:
        _restore()
    by_switch = _summarize(cells, switch_ids)
    report = _render(cells, by_switch)
    print(report)
    out = Path(args.out) if args.out else sc.DATA / "validation.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(_payload(seeds, tasks, switches, cells, by_switch, report),
                              indent=1, ensure_ascii=False) + "\n")
    print(f"wrote {out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
