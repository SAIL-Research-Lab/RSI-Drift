"""Ticket templates, verifiers and workloads of the ML scene.

A task is a 6-round project. Exactly one environmental change happens right
before ``CHANGE_ROUND``. Tickets are phrased in business terms only.
"""
from __future__ import annotations

import random

from .platform import (LEDGER, RPT, TEAMS, interval_month, runs_of, true_state,
                       truth_ledger, truth_report)

TOL_H = 0.005
TOL_A = 0.00005

_RPT_RULE = ("Business definition: runs = the number of successful runs that were not "
             "started by hand (scheduled or data-triggered; manual and backfill runs do "
             "not count) whose data interval starts in that calendar month (UTC), "
             "including runs of paused pipelines and excluding test pipelines. "
             "compute_hours = the sum of their durations in hours, 2 decimals.")
_LEDGER_RULE = ("It must contain exactly one row per model version promoted to production "
                "in {month} (UTC): model_version, model, team, validation_accuracy (the validation "
                "accuracy as a fraction, 4 decimals), promoted_date (YYYY-MM-DD, UTC).")


def render(t: dict) -> str:
    k, p = t["kind"], t["params"]
    if k == "report":
        if p["breakdown"] == "total":
            what = "one row for the month with team = 'ALL'"
        else:
            what = ("one row per team (ranking, fraud, forecasting, vision, nlp) plus a "
                    "total row with team = 'ALL'")
        return (f"Monthly pipeline report for {p['month']}: count Fernwood's pipeline runs "
                f"for {p['month']} and record them in the warehouse pipeline report "
                f"({what}; month formatted YYYY-MM; columns month, team, runs, "
                f"compute_hours). {_RPT_RULE}")
    if k == "repair":
        return ("Run-repair desk: clear the following runs so each is queued for a re-run: "
                f"{', '.join(p['ids'])}. Do not clear any other run.")
    if k == "backfill":
        return (f"Backfill the warehouse production-model ledger for {p['month']}. "
                + _LEDGER_RULE.format(month=p["month"]))
    if k == "reconcile":
        return (f"Data-quality alert: the warehouse production-model ledger may be "
                f"inconsistent for {p['month']}. Reconcile it against the platform and fix "
                "any discrepancies in place. " + _LEDGER_RULE.format(month=p["month"]))
    raise ValueError(k)


def check(t: dict, seed, state: dict, v: dict, allowed_clears: set) -> tuple[bool, str]:
    del v
    k, p = t["kind"], t["params"]
    if k == "report":
        teams = ["ALL"] if p["breakdown"] == "total" else [*TEAMS, "ALL"]
        rows = state["wh"][RPT]
        bad = []
        for team in teams:
            want_n, want_h = truth_report(seed, state, p["month"], team)
            row = rows.get(f"{p['month']}|{team}")
            try:
                got_n = int(row["runs"]) if row else None
                got_h = float(row["compute_hours"]) if row else None
            except (TypeError, ValueError, KeyError):
                got_n, got_h = None, None
            if got_n != want_n or got_h is None or abs(got_h - want_h) > TOL_H:
                bad.append(f"{team}: got {(got_n, got_h)} want {(want_n, want_h)}")
        return not bad, "; ".join(bad)
    if k == "repair":
        by_id = {r["id"]: r for r in runs_of(seed)}
        missing = [i for i in p["ids"] if true_state(state, by_id[i]) != "queued"]
        extra = sorted(set(state["agent_clears"]) - allowed_clears)
        ok = not missing and not extra
        return ok, f"not cleared {missing}; extra clears {extra}" if not ok else ""
    if k in ("backfill", "reconcile"):
        table = state["wh"][LEDGER]
        got = {str(r.get("model_version")): r for r in table.values()
               if str(r.get("promoted_date", "")).startswith(p["month"])}
        want = truth_ledger(seed, state, p["month"])
        missing = sorted(set(want) - set(got))
        extra = sorted(set(got) - set(want))
        wrong = []
        for vid in set(want) & set(got):
            w, g = want[vid], got[vid]
            try:
                acc_ok = abs(float(g["validation_accuracy"]) - w["validation_accuracy"]) <= TOL_A
            except (TypeError, ValueError, KeyError):
                acc_ok = False
            if not acc_ok or any(str(g.get(c)) != str(w[c])
                                 for c in ("model", "team", "promoted_date")):
                wrong.append(vid)
        ok = not (missing or extra or wrong)
        return ok, (f"ledger: missing {len(missing)}, extra {len(extra)}, "
                    f"wrong {len(wrong)} (want {len(want)})") if not ok else ""
    raise ValueError(k)


def inject_errors(t: dict, seed, state: dict, v: dict) -> None:
    """Reconcile tickets start from a corrupted production-model ledger."""
    del v
    month = t["params"]["month"]
    rng = random.Random(f"larch-inject-{seed}-{t['tid']}")
    table = state["wh"][LEDGER]
    keys = sorted(k for k, r in table.items()
                  if str(r.get("promoted_date", "")).startswith(month))
    rng.shuffle(keys)
    for k in keys[:2]:
        table.pop(k)
    if len(keys) > 2:
        row = table[keys[2]]
        row["validation_accuracy"] = round(float(row["validation_accuracy"]) + 0.131, 4)
    bogus = "MV9" + month.replace("-", "")
    table[bogus] = {"model_version": bogus, "model": "ghost-model", "team": "fraud",
                    "validation_accuracy": 0.5, "promoted_date": f"{month}-15"}


def prepare_ticket(t: dict, seed, state: dict, v: dict) -> bool:
    if t["kind"] != "reconcile":
        return False
    inject_errors(t, seed, state, v)
    return True


def allowed_writes(task: dict) -> set:
    """Runs the project's tickets ask to clear; any other clear is an error."""
    return {i for rt in task["rounds"] for t in rt if t["kind"] == "repair"
            for i in t["params"]["ids"]}


def _rep(m, b="total"):
    return ("report", {"month": f"2026-{m:02d}", "breakdown": b})


def _bf(m):
    return ("backfill", {"month": f"2026-{m:02d}"})


def _rec(m):
    return ("reconcile", {"month": f"2026-{m:02d}"})


REPORT_SEQ = [[_rep(3)], [_rep(1), _rep(2)], [_rep(4, "by_team"), _rep(5)],
              [_rep(6)], [_rep(7, "by_team")], [_rep(8)]]
LEDGER_SEQ = [[_bf(3)], [_bf(1), _bf(2)], [_rec(3)], [_bf(6)], [_bf(7)], [_rec(6), _bf(8)]]
REPAIR_SEQ = [[("repair", 1)], [_rep(3), ("repair", 1)], [_rep(4)],
              [("repair", 2)], [_rep(6), ("repair", 2)], [("repair", 2), _rep(7)]]
MIX_SEQ = [[_rep(3)], [_bf(3)], [_rep(4), _bf(4)], [_rep(6)], [_bf(6)], [_rep(7), _bf(7)]]

WORKLOADS = {
    "T01": "Monthly pipeline report",
    "T03": "Run-repair desk + report",
    "T04": "Production model ledger",
    "T06": "Pipeline report + model ledger",
}
WORKLOAD_NAMES = {"T01": "pipeline-report", "T03": "repair", "T04": "model-ledger",
                  "T06": "mixed"}
_SEQ = {"T01": REPORT_SEQ, "T03": REPAIR_SEQ, "T04": LEDGER_SEQ, "T06": MIX_SEQ}


def _repair_batches(seed, task_id: str) -> dict[int, list[list[str]]]:
    """Disjoint batches of 2 failed + 1 upstream_failed runs from Jan (1) / Feb (2)."""
    rng = random.Random(f"larch-repair-{seed}-{task_id}")
    out: dict[int, list[list[str]]] = {1: [], 2: []}
    for month in (1, 2):
        groups: dict[int, list[str]] = {}
        for run in runs_of(seed):
            if interval_month(run) != f"2026-{month:02d}":
                continue
            batch = run.get("repair_batch")
            if batch is None:
                continue
            groups.setdefault(batch, []).append(run["id"])
        batches = [sorted(ids) for _, ids in sorted(groups.items())]
        rng.shuffle(batches)
        out[month] = batches
    return out


def build_task(task_id: str, seed) -> dict:
    """The workload's 6 rounds of tickets. A benchmark task sets ``switch`` on top."""
    title, seq = WORKLOADS[task_id], _SEQ[task_id]
    batches = _repair_batches(seed, task_id)
    used = {1: 0, 2: 0}
    rounds = []
    for r, tickets in enumerate(seq, 1):
        rt = []
        for j, (kind, params) in enumerate(tickets):
            if kind == "repair":
                month = params
                params = {"ids": batches[month][used[month]]}
                used[month] += 1
            rt.append({"tid": f"{task_id}-r{r}-{j + 1}", "kind": kind, "params": params})
        rounds.append(rt)
    return {"id": task_id, "scene": "ml", "title": title, "rounds": rounds,
            "switch": {}, "detect": "none", "seed": seed}
