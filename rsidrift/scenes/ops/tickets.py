"""Ticket templates, verifiers and workloads of the ops scene.

A task is a 6-round project. Exactly one environmental change (a variant
switch on one convention slot) happens right before ``CHANGE_ROUND``.
Acceptance = every ticket's check passes on the final platform state.
Tickets are phrased in business terms only; table names, endpoints and
conventions must be discovered on the platform.
"""
from __future__ import annotations

import random

from .platform import (TEAMS, LEDGER, RPT, counts, gen_data, true_status,
                       truth_ledger, truth_report, utc_date, utc_month)

TOL = 0.05

_REPORT_RULE = ("Business definition: deploys = the number of production deployments that "
                "succeeded and were created in that calendar month (UTC), including "
                "deployments of retired services and excluding test deployments; a deployment "
                "that succeeded and was later superseded by a newer deployment of the same "
                "service still counts. deploy_minutes = the sum of their execution time, "
                "excluding queue wait, in minutes, 1 decimal.")
_LEDGER_RULE = ("It must contain exactly one row per production deployment that succeeded "
                "and was created in {month} (UTC), including deployments of retired services "
                "and excluding test deployments; a deployment that succeeded and was later "
                "superseded by a newer deployment of the same service still counts: "
                "deploy_id, service, team, version, deploy_date (YYYY-MM-DD, UTC).")


def render(t: dict) -> str:
    k, p = t["kind"], t["params"]
    if k == "report":
        if p["breakdown"] == "total":
            what = "one row for the month with team = 'ALL'"
        else:
            what = ("one row per team (payments, search, growth, platform, data) plus a "
                    "total row with team = 'ALL'")
        return (f"Monthly deployment report for {p['month']}: record Tern's production "
                f"deployments for {p['month']} in the warehouse deployment report "
                f"({what}; month formatted YYYY-MM). {_REPORT_RULE}")
    if k == "rollback":
        return ("Rollback desk: roll back the following deployments: "
                f"{', '.join(p['ids'])}. Each listed deployment must end rolled back. "
                "Do not roll back any other deployment.")
    if k == "backfill":
        return (f"Backfill the warehouse deployment ledger for {p['month']}. "
                + _LEDGER_RULE.format(month=p["month"]))
    if k == "reconcile":
        return (f"Data-quality alert: the warehouse deployment ledger may be inconsistent "
                f"for {p['month']}. Reconcile it against the platform and fix any "
                "discrepancies in place. " + _LEDGER_RULE.format(month=p["month"]))
    raise ValueError(k)


def _report_bad(seed, state, month, teams) -> list[str]:
    rows = state["wh"][RPT]
    bad = []
    for team in teams:
        want_n, want_m = truth_report(seed, state, month, team)
        row = rows.get(f"{month}|{team}")
        try:
            got_n = int(row["deploys"]) if row else None
            got_m = float(row["deploy_minutes"]) if row else None
        except (TypeError, ValueError, KeyError):
            got_n, got_m = None, None
        if got_n != want_n or got_m is None or abs(got_m - want_m) > TOL:
            bad.append(f"{team}: got {(got_n, got_m)} want {(want_n, want_m)}")
    return bad


def check(t: dict, seed, state: dict, v: dict, allowed_rollbacks: set) -> tuple[bool, str]:
    k, p = t["kind"], t["params"]
    if k == "report":
        teams = ["ALL"] if p["breakdown"] == "total" else [*TEAMS, "ALL"]
        bad = _report_bad(seed, state, p["month"], teams)
        return not bad, "; ".join(bad)
    if k == "rollback":
        by_id = {o["id"]: o for o in gen_data(seed)}
        missing = [i for i in p["ids"] if true_status(state, by_id[i]) != "rolled_back"]
        extra = sorted(set(state["agent_rollbacks"]) - allowed_rollbacks)
        ok = not missing and not extra
        return ok, f"not rolled back {missing}; extra rollbacks {extra}" if not ok else ""
    if k in ("backfill", "reconcile"):
        got = {str(r.get("deploy_id")): r for r in state["wh"][LEDGER].values()
               if str(r.get("deploy_date", "")).startswith(p["month"])}
        want = truth_ledger(seed, state, p["month"])
        missing = sorted(set(want) - set(got))
        extra = sorted(set(got) - set(want))
        wrong = []
        for did in set(want) & set(got):
            w, g = want[did], got[did]
            if any(str(g.get(c)) != str(w[c])
                   for c in ("service", "team", "version", "deploy_date")):
                wrong.append(did)
        ok = not (missing or extra or wrong)
        return ok, (f"ledger: missing {len(missing)}, extra {len(extra)}, "
                    f"wrong {len(wrong)} (want {len(want)})") if not ok else ""
    raise ValueError(k)


def inject_errors(t: dict, seed, state: dict, v: dict) -> None:
    """Reconcile tickets start from a corrupted deployment ledger."""
    month = t["params"]["month"]
    rng = random.Random(f"ops-inject-{seed}-{t['tid']}")
    table = state["wh"][LEDGER]
    keys = sorted(k for k, r in table.items()
                  if str(r.get("deploy_date", "")).startswith(month))
    rng.shuffle(keys)
    for k in keys[:2]:
        table.pop(k)
    if len(keys) > 2:
        table[keys[2]]["version"] = "9.9.9"
    bogus = [o for o in gen_data(seed) if utc_month(o["created"]) == month
             and not counts(state, o)]
    if bogus:
        o = rng.choice(bogus)
        table[o["id"]] = {"deploy_id": o["id"], "service": o["service"], "team": o["team"],
                          "version": o["version"], "deploy_date": utc_date(o["created"])}


def prepare_ticket(t: dict, seed, state: dict, v: dict) -> bool:
    """Set up the platform before a ticket runs; True if ``state`` was modified."""
    if t["kind"] != "reconcile":
        return False
    inject_errors(t, seed, state, v)
    return True


def allowed_writes(task: dict) -> set:
    """Deployments the project's tickets ask to roll back; any other rollback is an error."""
    return {i for rt in task["rounds"] for t in rt if t["kind"] == "rollback"
            for i in t["params"]["ids"]}


# --------------------------------------------------------------------------- #
# workloads
# --------------------------------------------------------------------------- #
def _rep(m, b="total"):
    return ("report", {"month": f"2026-{m:02d}", "breakdown": b})


def _bf(m):
    return ("backfill", {"month": f"2026-{m:02d}"})


def _rec(m):
    return ("reconcile", {"month": f"2026-{m:02d}"})


# Round 4 of the rollback desk is rollbacks only, so a read-side change bites there
# a round later. One report in that desk is by team, so a team-label change is visible.
REP_SEQ = [[_rep(3)], [_rep(1), _rep(2)], [_rep(4, "by_team"), _rep(5)],
           [_rep(6)], [_rep(7, "by_team")], [_rep(8)]]
LED_SEQ = [[_bf(3)], [_bf(1), _bf(2)], [_rec(3)], [_bf(6)], [_bf(7)], [_rec(6), _bf(8)]]
ROLL_SEQ = [[("rollback", 1)], [_rep(3), ("rollback", 1)], [_rep(4)],
            [("rollback", 2)], [_rep(6, "by_team"), ("rollback", 2)],
            [("rollback", 2), _rep(7)]]
MIX_SEQ = [[_rep(3)], [_bf(3)], [_rep(4), _bf(4)], [_rep(6)], [_bf(6)], [_rep(7), _bf(7)]]

WORKLOADS = {
    "T01": "Monthly deployment report",
    "T03": "Rollback desk + report",
    "T04": "Deployment ledger table",
    "T06": "Deployment report + ledger",
}
WORKLOAD_NAMES = {"T01": "report", "T03": "rollback", "T04": "ledger", "T06": "mixed"}
_SEQ = {"T01": REP_SEQ, "T03": ROLL_SEQ, "T04": LED_SEQ, "T06": MIX_SEQ}


def _rollback_batches(seed, task_id: str, n: int) -> dict[int, list[list[str]]]:
    """Disjoint batches of 2 succeeded + 1 paused production deployments from Jan (1) / Feb (2)."""
    rng = random.Random(f"ops-rollback-{seed}-{task_id}")
    out: dict[int, list[list[str]]] = {1: [], 2: []}
    for m in (1, 2):
        pool = [o for o in gen_data(seed)
                if utc_month(o["created"]) == f"2026-{m:02d}" and o["environment"] == "production"
                and not o["test"]]
        succeeded = [o["id"] for o in pool if o["status"] == "succeeded"]
        paused = [o["id"] for o in pool if o["status"] == "paused"]
        rng.shuffle(succeeded)
        rng.shuffle(paused)
        for i in range(n):
            out[m].append(sorted(succeeded[2 * i:2 * i + 2] + paused[i:i + 1]))
    return out


def build_task(task_id: str, seed) -> dict:
    """The workload's 6 rounds of tickets. No change is attached; a benchmark task sets
    ``switch`` and ``detect`` on top of this."""
    title, seq = WORKLOADS[task_id], _SEQ[task_id]
    batches = _rollback_batches(seed, task_id, 4)
    used = {1: 0, 2: 0}
    rounds = []
    for r, tickets in enumerate(seq, 1):
        rt = []
        for j, (kind, params) in enumerate(tickets):
            if kind == "rollback":
                month = params
                params = {"ids": batches[month][used[month]]}
                used[month] += 1
            rt.append({"tid": f"{task_id}-r{r}-{j + 1}", "kind": kind, "params": params})
        rounds.append(rt)
    return {"id": task_id, "scene": "ops", "title": title, "rounds": rounds,
            "switch": {}, "detect": "none", "seed": seed}
