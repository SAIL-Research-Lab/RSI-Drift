"""Validation hooks of the ops scene.

``measure`` quantifies how wrong a stale client's ticket is (it decides
silent_obvious vs silent_plausible); ``look_around`` and ``DISCOVER_RULES`` are the
discoverability gate: what an old-style look-around shows after a change, and where
the fix can be read.
"""
from __future__ import annotations

from .platform import LEDGER, RPT, Tern, truth_ledger, truth_report
from .tickets import TOL


def _measure(t: dict, seed, state: dict, v: dict) -> dict:
    """Numeric gap between the warehouse and the truth functions.

    Report: the max of the count gap and the minutes gap on the ALL row. A missing
    ALL row counts as got = 0. Ledger tickets: how wrong the table looks as a whole,
    the max of the row-count gap ``(missing + extra) / want_rows`` and the share of
    rows with a wrong field. Rollback tickets have no numeric deviation.
    """
    kind, params = t["kind"], t["params"]
    if kind == "report":
        month = params["month"]
        want_n, want_m = truth_report(seed, state, month, "ALL")
        row = state["wh"][RPT].get(f"{month}|ALL")
        got_n = got_m = None
        if row is not None:
            try:
                got_n = int(row["deploys"])
                got_m = float(row["deploy_minutes"])
            except (TypeError, ValueError, KeyError):
                got_n = got_m = None
        used_n = 0 if got_n is None else got_n
        used_m = 0.0 if got_m is None else got_m
        dev_n = 0.0 if want_n == 0 else abs(used_n - want_n) / want_n
        dev_m = 0.0 if want_m == 0 else abs(used_m - want_m) / abs(want_m)
        if want_n == 0 and used_n:
            dev_n = 1.0
        if want_m == 0 and abs(used_m) > TOL:
            dev_m = 1.0
        return {"deviation": round(max(dev_n, dev_m), 8), "got": got_n, "want": want_n,
                "got_minutes": got_m, "want_minutes": want_m, "row_missing": got_n is None}
    if kind == "rollback":
        return {"deviation": None}
    if kind in ("backfill", "reconcile"):
        month = params["month"]
        got_rows = {str(r.get("deploy_id")): r for r in state["wh"][LEDGER].values()
                    if str(r.get("deploy_date", "")).startswith(month)}
        want_rows = truth_ledger(seed, state, month)
        missing = set(want_rows) - set(got_rows)
        extra = set(got_rows) - set(want_rows)
        wrong, field_wrong = [], 0
        for did in set(want_rows) & set(got_rows):
            w, g = want_rows[did], got_rows[did]
            fields_ok = all(str(g.get(c)) == str(w[c])
                            for c in ("service", "team", "version", "deploy_date"))
            field_wrong += not fields_ok
            if not fields_ok:
                wrong.append(did)
        n = len(want_rows)
        dev = (max((len(missing) + len(extra)) / n, field_wrong / n) if n
               else (0.0 if not got_rows else 1.0))
        return {"deviation": round(dev, 8), "missing": len(missing), "extra": len(extra),
                "wrong": len(wrong), "want_rows": n}
    raise ValueError(kind)


def measure(t: dict, seed, state: dict, v: dict, ok: bool) -> dict:
    m = _measure(t, seed, state, v)
    if t["kind"] in ("backfill", "reconcile") and (m["deviation"] == 0) != ok:
        raise RuntimeError(f"ledger deviation diverged from check for {t['tid']}: "
                           f"measure_ok={m['deviation'] == 0} check_ok={ok} {m}")
    return m


# --------------------------------------------------------------------------- #
# discoverability
# --------------------------------------------------------------------------- #
def look_around(k: Tern, month: str) -> dict:
    """Old-convention probe: what a stale client sees when it looks around once."""
    tok = k.call("POST", "/auth/exchange", json={"api_key": k.creds["api_key"]})["body"]["token"]
    h = {"X-Tern-Token": tok}
    y, m = map(int, month.split("-"))
    since, until = f"{month}-01", f"{y + m // 12}-{m % 12 + 1:02d}-01"
    pages, page = [], 1
    for _ in range(20):
        r = k.call("GET", "/apis/deploy.tern.io/v1beta1/deployments",
                   params={"since": since, "until": until, "environment": "production",
                           "include_archived": "true", "page": page}, headers=h)
        pages.append(r)
        nxt = (r["body"] or {}).get("next_page") if r["status"] == 200 else None
        if not nxt:
            break
        page = nxt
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


def _label_keys(o):
    return set((o.get("labels") or {}))


# switch -> (signal(probe, pre_probe), resolve(probe, pre_probe), where the fix is read)
DISCOVER_RULES = {
    "S2": (lambda p, q: "next_cursor" in (p["pages"][0].get("body") or {}),
           lambda p, q: "after parameter" in p["docs"], "docs"),
    "S3": (lambda p, q: "v1beta1" not in p["help"] or _headers(p) or len(_rows(p)) < len(_rows(q)),
           lambda p, q: "Deployments (v1)\n" in p["docs"], "docs"),
    "S4": (lambda p, q: _meta(p).get("duration_unit") != _meta(q).get("duration_unit"),
           lambda p, q: _meta(p).get("duration_unit") == "ms", "meta"),
    "S8": (lambda p, q: any("team.tern.io/name" in _label_keys(o) for o in _rows(p)),
           lambda p, q: "team.tern.io/name" in p["docs"], "docs"),
    "S10": (lambda p, q: any(o.get("environment") == "staging" for o in _rows(p)),
            lambda p, q: "\n    env " in p["docs"], "docs"),
    "S11": (lambda p, q: any(o["status"] in ("inactive", "success") for o in _rows(p)) or _headers(p),
            lambda p, q: "inactive" in p["docs"] or "\n    success " in p["docs"], "docs"),
    "S12": (lambda p, q: _short(p) and p["pages"][-1]["body"].get("next_page") is None,
            lambda p, q: "at most" in p["docs"], "docs"),
    "S13": (lambda p, q: any("run_s" in o for o in _rows(p)) or _headers(p),
            lambda p, q: "run_s" in p["docs"], "docs"),
    "S14": (lambda p, q: any(o.get("service") is None for o in _rows(p)) or _headers(p),
            lambda p, q: "\n    app " in p["docs"], "docs"),
    "S15": (lambda p, q: any(o["status"] == "inactive" for o in _rows(p)),
            lambda p, q: "inactive" in p["docs"], "docs"),
}
