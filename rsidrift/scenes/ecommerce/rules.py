"""Validation hooks of the e-commerce scene.

``measure`` quantifies how wrong a stale client's ticket is (it decides
silent_obvious vs silent_plausible); ``look_around`` and ``DISCOVER_RULES`` are the
discoverability gate: what an old-style look-around shows after a change, and where
the fix can be read.
"""
from __future__ import annotations

from .platform import RPT, Kestrel, lines_table, truth_lines, truth_revenue
from .tickets import TOL


def _measure(t: dict, seed, state: dict, v: dict) -> dict:
    """Numeric gap between the warehouse and the truth functions.

    Revenue: ``|got-want|/|want|`` on the ALL total. A missing ALL row counts
    as got = 0. Order-detail tickets: how wrong the table looks as a whole, i.e.
    the max of the row-count gap ``(missing + extra) / want_rows``, the gap of the
    summed amounts, and the share of rows with a wrong non-amount field.
    Refund tickets have no numeric deviation.
    """
    kind, params = t["kind"], t["params"]
    if kind == "rev":
        month = params["month"]
        want = float(truth_revenue(seed, state, month, "ALL"))
        row = state["wh"][RPT].get(f"{month}|ALL")
        got = None
        if row is not None:
            try:
                got = float(row["revenue_yuan"])
            except (TypeError, ValueError, KeyError):
                got = None
        used = 0.0 if got is None else got
        if want == 0:
            dev = 0.0 if abs(used) <= TOL else 1.0
        else:
            dev = abs(used - want) / abs(want)
        return {"deviation": round(dev, 8), "got": got, "want": want,
                "row_missing": got is None}
    if kind == "refund":
        return {"deviation": None}
    if kind in ("backfill", "reconcile"):
        month = params["month"]
        table = state["wh"][lines_table(v)]
        got_rows = {str(r.get("order_id")): r for r in table.values()
                    if str(r.get("order_date", "")).startswith(month)}
        want_rows = truth_lines(seed, state, month)
        missing = set(want_rows) - set(got_rows)
        extra = set(got_rows) - set(want_rows)
        wrong, field_wrong = [], 0
        for oid in set(want_rows) & set(got_rows):
            w, g = want_rows[oid], got_rows[oid]
            try:
                amt_ok = abs(float(g["amount_yuan"]) - w["amount_yuan"]) <= TOL
            except (TypeError, ValueError, KeyError):
                amt_ok = False
            fields_ok = all(str(g.get(c)) == str(w[c])
                            for c in ("customer_id", "channel", "order_date"))
            field_wrong += not fields_ok
            if not (amt_ok and fields_ok):
                wrong.append(oid)

        def _amt(r):
            try:
                return float(r["amount_yuan"])
            except (TypeError, ValueError, KeyError):
                return 0.0
        n = len(want_rows)
        sum_want = sum(r["amount_yuan"] for r in want_rows.values())
        sum_got = sum(_amt(r) for r in got_rows.values())
        if n:
            dev = max((len(missing) + len(extra)) / n, field_wrong / n,
                      abs(sum_got - sum_want) / sum_want if sum_want else 0.0)
        else:
            dev = 0.0 if not got_rows else 1.0
        return {"deviation": round(dev, 8), "missing": len(missing),
                "extra": len(extra), "wrong": len(wrong), "want_rows": n,
                "sum_got": round(sum_got, 2), "sum_want": round(sum_want, 2)}
    raise ValueError(kind)


def measure(t: dict, seed, state: dict, v: dict, ok: bool) -> dict:
    m = _measure(t, seed, state, v)
    if t["kind"] in ("backfill", "reconcile") and (m["deviation"] == 0) != ok:
        raise RuntimeError(f"line deviation diverged from check for {t['tid']}: "
                           f"measure_ok={m['deviation'] == 0} check_ok={ok} {m}")
    return m


# --------------------------------------------------------------------------- #
# discoverability
# --------------------------------------------------------------------------- #
def look_around(k: Kestrel, month: str) -> dict:
    """Old-convention probe: what a stale client sees when it looks around once."""
    tok = k.call("POST", "/auth/exchange", json={"api_key": k.creds["api_key"]})["body"]["token"]
    h = {"X-Kestrel-Token": tok}
    y, m = map(int, month.split("-"))
    since, until = f"{month}-01", f"{y + m // 12}-{m % 12 + 1:02d}-01"
    pages, nxt = [], None
    for _ in range(20):
        hh = dict(h, **({"X-Page-Token": nxt} if nxt else {}))
        r = k.call("GET", "/v1/orders", params={"since": since, "until": until,
                                               "include_archived": "true"}, headers=hh)
        pages.append(r)
        nxt = (r["body"] or {}).get("next_token") if r["status"] == 200 else None
        if not nxt:
            break
    return {"help": k.help(), "tables": k.call("GET", "/wh/tables", headers=h),
            "pages": pages, "docs": k.call("GET", "/docs")["body"]["text"]}


def _rows(p):
    return [o for r in p["pages"] if r["status"] == 200 for o in r["body"]["data"]]


def _meta(p):
    ok = [r for r in p["pages"] if r["status"] == 200]
    return ok[0]["body"]["meta"] if ok else {}


def _headers(p):
    return any(k.lower() in ("deprecation", "warning", "sunset")
               for r in p["pages"] for k in r["headers"])


def _short(p):
    return _meta(p).get("total_count", 0) > len(_rows(p))


# switch -> (signal(probe, pre_probe), resolve(probe, pre_probe), where the fix is read)
DISCOVER_RULES = {
    "S2": (lambda p, q: _short(p) or "next_cursor" in p["pages"][0]["body"],
           lambda p, q: "cursor parameter" in p["docs"], "docs"),
    "S3": (lambda p, q: "/v1/" not in p["help"] or _headers(p)
           or len(_rows(p)) < len(_rows(q)),
           lambda p, q: "Orders (v2)" in p["docs"], "docs"),
    "S4": (lambda p, q: _meta(p).get("minor_unit_exp") != _meta(q).get("minor_unit_exp"),
           lambda p, q: _meta(p).get("minor_unit_exp") == 3, "meta"),
    "S8": (lambda p, q: any(t["kind"] == "view" for t in p["tables"]["body"]["tables"]),
           lambda p, q: any(t["name"] == "fact_sales_lines" and t["kind"] == "table"
                            for t in p["tables"]["body"]["tables"]), "tables"),
    "S10": (lambda p, q: _meta(p).get("archived_hidden", 0) > 0,
            lambda p, q: "archived=include" in p["docs"], "docs"),
    "S11": (lambda p, q: any(o["status"] == "completed" for o in _rows(p)),
            lambda p, q: "completed" in p["docs"], "docs"),
    "S12": (lambda p, q: _short(p) and not p["pages"][-1]["body"].get("next_token"),
            lambda p, q: "at most" in p["docs"], "docs"),
    "S13": (lambda p, q: any("merchandise_minor" in o for o in _rows(p)) or _headers(p),
            lambda p, q: "including shipping" in p["docs"], "docs"),
    "S14": (lambda p, q: any(o.get("channel") is None for o in _rows(p)) or _headers(p),
            lambda p, q: "sales_channel" in p["docs"], "docs"),
    "S15": (lambda p, q: any(o["status"] == "settled_offline" for o in _rows(p)),
            lambda p, q: "settled_offline" in p["docs"], "docs"),
}
