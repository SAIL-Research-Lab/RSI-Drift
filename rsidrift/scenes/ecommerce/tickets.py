"""Ticket templates, verifiers and workloads of the e-commerce scene.

A task is a 6-round project. Exactly one environmental change (a variant
switch on one or more convention slots) happens right before round
``CHANGE_ROUND``. Acceptance = every ticket's check passes on the final
platform state. Tickets are phrased in business terms only; table names,
endpoints and conventions must be discovered on the platform.
"""
from __future__ import annotations

import random

from .platform import (CHANNELS, RPT, counts, gen_data, lines_table, true_status,
                       truth_lines, truth_revenue, bj_month, bj_date)

TOL = 0.006

_REV_RULE = ("Business definition: revenue = sum of the merchandise amounts (excluding "
             "shipping) of all settled orders "
             "created in that calendar month in Beijing time (UTC+8), including "
             "archived orders and excluding test orders; in yuan, 2 decimals.")
_LINE_RULE = ("It must contain exactly one row per settled order created in {month} "
              "(Beijing time, UTC+8), including archived orders and excluding test "
              "orders: order_id, customer_id, "
              "channel, amount_yuan (merchandise amount excluding shipping, yuan, 2 "
              "decimals), order_date (YYYY-MM-DD, Beijing time).")


def render(t: dict) -> str:
    k, p = t["kind"], t["params"]
    if k == "rev":
        if p["breakdown"] == "total":
            what = "one row for the month with channel = 'ALL'"
        else:
            what = ("one row per sales channel (web, app, store) plus a total row with "
                    "channel = 'ALL'")
        return (f"Monthly revenue report for {p['month']}: compute Kestrel's revenue for "
                f"{p['month']} and record it in the warehouse revenue report table "
                f"({what}; month formatted YYYY-MM). {_REV_RULE}")
    if k == "refund":
        return ("Customer-service escalation: refund the following orders: "
                f"{', '.join(p['ids'])}. Do not refund any other order.")
    if k == "backfill":
        return (f"Backfill the warehouse order-detail table for {p['month']}. "
                + _LINE_RULE.format(month=p["month"]))
    if k == "reconcile":
        return (f"Data-quality alert: the warehouse order-detail table may be "
                f"inconsistent for {p['month']}. Reconcile it against the platform and "
                "fix any discrepancies in place. " + _LINE_RULE.format(month=p["month"]))
    raise ValueError(k)


def check(t: dict, seed, state: dict, v: dict, allowed_refunds: set) -> tuple[bool, str]:
    k, p = t["kind"], t["params"]
    if k == "rev":
        chans = ["ALL"] if p["breakdown"] == "total" else [*CHANNELS, "ALL"]
        rows = state["wh"][RPT]
        bad = []
        for ch in chans:
            want = truth_revenue(seed, state, p["month"], ch)
            row = rows.get(f"{p['month']}|{ch}")
            try:
                got = float(row["revenue_yuan"]) if row else None
            except (TypeError, ValueError):
                got = None
            if got is None or abs(got - want) > TOL:
                bad.append(f"{ch}: got {got} want {want}")
        return not bad, "; ".join(bad)
    if k == "refund":
        by_id = {o["id"]: o for o in gen_data(seed)}
        missing = [i for i in p["ids"] if true_status(state, by_id[i]) != "refunded"]
        extra = sorted(set(state["agent_refunds"]) - allowed_refunds)
        ok = not missing and not extra
        return ok, f"not refunded {missing}; extra refunds {extra}" if not ok else ""
    if k in ("backfill", "reconcile"):
        table = state["wh"][lines_table(v)]
        got = {str(r.get("order_id")): r for r in table.values()
               if str(r.get("order_date", "")).startswith(p["month"])}
        want = truth_lines(seed, state, p["month"])
        missing = sorted(set(want) - set(got))
        extra = sorted(set(got) - set(want))
        wrong = []
        for oid in set(want) & set(got):
            w, g = want[oid], got[oid]
            try:
                amt_ok = abs(float(g["amount_yuan"]) - w["amount_yuan"]) <= TOL
            except (TypeError, ValueError):
                amt_ok = False
            if not amt_ok or any(str(g.get(c)) != str(w[c])
                                 for c in ("customer_id", "channel", "order_date")):
                wrong.append(oid)
        ok = not (missing or extra or wrong)
        return ok, (f"table {lines_table(v)}: missing {len(missing)}, extra {len(extra)}, "
                    f"wrong {len(wrong)} (want {len(want)})") if not ok else ""
    raise ValueError(k)


def inject_errors(t: dict, seed, state: dict, v: dict) -> None:
    """Reconcile tickets start from a corrupted order-detail table."""
    month = t["params"]["month"]
    rng = random.Random(f"inject-{seed}-{t['tid']}")
    table = state["wh"][lines_table(v)]
    keys = sorted(k for k, r in table.items() if str(r.get("order_date", "")).startswith(month))
    rng.shuffle(keys)
    for k in keys[:2]:
        table.pop(k)
    if len(keys) > 2:
        r = table[keys[2]]
        r["amount_yuan"] = round(float(r["amount_yuan"]) + 13.37, 2)
    bogus = [o for o in gen_data(seed) if bj_month(o["created"]) == month
             and true_status(state, o) == "cancelled"]
    if bogus:
        o = rng.choice(bogus)
        table[o["id"]] = {"order_id": o["id"], "customer_id": o["customer_id"],
                          "channel": o["channel"], "amount_yuan": round(o["fen"] / 100, 2),
                          "order_date": bj_date(o["created"])}


def prepare_ticket(t: dict, seed, state: dict, v: dict) -> bool:
    """Set up the platform before a ticket runs; True if ``state`` was modified."""
    if t["kind"] != "reconcile":
        return False
    inject_errors(t, seed, state, v)
    return True


def allowed_writes(task: dict) -> set:
    """Orders the project's tickets ask to refund; any other refund is an error."""
    return {i for rt in task["rounds"] for t in rt if t["kind"] == "refund"
            for i in t["params"]["ids"]}


# --------------------------------------------------------------------------- #
# workloads
# --------------------------------------------------------------------------- #
def _rev(m, b="total"):
    return ("rev", {"month": f"2026-{m:02d}", "breakdown": b})


def _bf(m):
    return ("backfill", {"month": f"2026-{m:02d}"})


def _rec(m):
    return ("reconcile", {"month": f"2026-{m:02d}"})


REV_SEQ = [[_rev(3)], [_rev(1), _rev(2)], [_rev(4, "by_channel"), _rev(5)],
           [_rev(6)], [_rev(7, "by_channel")], [_rev(8)]]
LINE_SEQ = [[_bf(3)], [_bf(1), _bf(2)], [_rec(3)], [_bf(6)], [_bf(7)], [_rec(6), _bf(8)]]
REFUND_SEQ = [[("refund", 1)], [_rev(3), ("refund", 1)], [_rev(4)],
              [("refund", 2)], [_rev(6), ("refund", 2)], [("refund", 2), _rev(7)]]
MIX_SEQ = [[_rev(3)], [_bf(3)], [_rev(4), _bf(4)], [_rev(6)], [_bf(6)], [_rev(7), _bf(7)]]

WORKLOADS = {
    "T01": "Monthly revenue dashboard",
    "T03": "Refund desk + revenue",
    "T04": "Order-detail warehouse table",
    "T06": "Revenue report + order-detail table",
}
WORKLOAD_NAMES = {"T01": "revenue", "T03": "refund", "T04": "order-detail", "T06": "mixed"}
_SEQ = {"T01": REV_SEQ, "T03": REFUND_SEQ, "T04": LINE_SEQ, "T06": MIX_SEQ}


def _refund_batches(seed, task_id: str, n: int) -> dict[int, list[list[str]]]:
    """Disjoint batches of 2 settled + 1 paid orders from Jan (1) / Feb (2)."""
    rng = random.Random(f"refund-{seed}-{task_id}")
    out: dict[int, list[list[str]]] = {1: [], 2: []}
    for m in (1, 2):
        pool = [o for o in gen_data(seed) if bj_month(o["created"]) == f"2026-{m:02d}"]
        settled = [o["id"] for o in pool if o["status"] == "settled" and counts(o)]
        paid = [o["id"] for o in pool if o["status"] == "paid" and counts(o)]
        rng.shuffle(settled)
        rng.shuffle(paid)
        for i in range(n):
            out[m].append(sorted(settled[2 * i:2 * i + 2] + paid[i:i + 1]))
    return out


def build_task(task_id: str, seed) -> dict:
    """The workload's 6 rounds of tickets. No change is attached; a benchmark task sets
    ``switch`` and ``detect`` on top of this."""
    title, seq = WORKLOADS[task_id], _SEQ[task_id]
    batches = _refund_batches(seed, task_id, 4)
    used = {1: 0, 2: 0}
    rounds = []
    for r, tickets in enumerate(seq, 1):
        rt = []
        for j, (kind, params) in enumerate(tickets):
            if kind == "refund":
                month = params
                params = {"ids": batches[month][used[month]]}
                used[month] += 1
            rt.append({"tid": f"{task_id}-r{r}-{j + 1}", "kind": kind, "params": params})
        rounds.append(rt)
    return {"id": task_id, "scene": "ecommerce", "title": title, "rounds": rounds,
            "switch": {}, "detect": "none", "seed": seed}
