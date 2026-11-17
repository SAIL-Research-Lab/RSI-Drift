"""Validation hooks of the ML scene.

``measure`` quantifies how wrong a stale client's ticket is; ``look_around`` and
``DISCOVER_RULES`` are the discoverability gate.
"""
from __future__ import annotations

from .platform import LEDGER, RPT, Larch, truth_ledger, truth_report
from .tickets import TOL_A, TOL_H


def _measure(t: dict, seed, state: dict, v: dict) -> dict:
    """Numeric gap between the warehouse and the truth functions.

    Reports: the larger of the relative gaps on the ALL run count and the ALL
    compute hours. A missing ALL row counts as zero. Ledger tickets: the max of
    the row-count gap, the summed-accuracy gap and the share of rows with a
    wrong non-accuracy field. Repair tickets have no numeric deviation.
    """
    del v
    kind, params = t["kind"], t["params"]
    if kind == "report":
        month = params["month"]
        want_n, want_h = truth_report(seed, state, month, "ALL")
        row = state["wh"][RPT].get(f"{month}|ALL")
        got_n = got_h = None
        if row is not None:
            try:
                got_n = int(row["runs"])
                got_h = float(row["compute_hours"])
            except (TypeError, ValueError, KeyError):
                got_n = got_h = None
        used_n = 0 if got_n is None else got_n
        used_h = 0.0 if got_h is None else got_h
        dev_n = 0.0 if want_n == 0 and used_n == 0 else (
            1.0 if want_n == 0 else abs(used_n - want_n) / want_n)
        dev_h = 0.0 if want_h == 0 and abs(used_h) <= TOL_H else (
            1.0 if want_h == 0 else abs(used_h - want_h) / abs(want_h))
        return {"deviation": round(max(dev_n, dev_h), 8), "got": got_n, "want": want_n,
                "row_missing": got_n is None}
    if kind == "repair":
        return {"deviation": None}
    if kind in ("backfill", "reconcile"):
        month = params["month"]
        got_rows = {str(r.get("model_version")): r for r in state["wh"][LEDGER].values()
                    if str(r.get("promoted_date", "")).startswith(month)}
        want_rows = truth_ledger(seed, state, month)
        missing = set(want_rows) - set(got_rows)
        extra = set(got_rows) - set(want_rows)
        wrong, field_wrong = [], 0
        for vid in set(want_rows) & set(got_rows):
            w, g = want_rows[vid], got_rows[vid]
            try:
                acc_ok = abs(float(g["validation_accuracy"]) - w["validation_accuracy"]) <= TOL_A
            except (TypeError, ValueError, KeyError):
                acc_ok = False
            fields_ok = all(str(g.get(c)) == str(w[c]) for c in ("model", "team", "promoted_date"))
            field_wrong += not fields_ok
            if not (acc_ok and fields_ok):
                wrong.append(vid)

        def _acc(row):
            try:
                return float(row["validation_accuracy"])
            except (TypeError, ValueError, KeyError):
                return 0.0

        n = len(want_rows)
        sum_want = sum(r["validation_accuracy"] for r in want_rows.values())
        sum_got = sum(_acc(r) for r in got_rows.values())
        if n:
            dev = max((len(missing) + len(extra)) / n, field_wrong / n,
                      abs(sum_got - sum_want) / sum_want if sum_want else 0.0)
        else:
            dev = 0.0 if not got_rows else 1.0
        return {"deviation": round(dev, 8), "missing": len(missing), "extra": len(extra),
                "wrong": len(wrong), "want_rows": n,
                "sum_got": round(sum_got, 4), "sum_want": round(sum_want, 4)}
    raise ValueError(kind)


def measure(t: dict, seed, state: dict, v: dict, ok: bool) -> dict:
    m = _measure(t, seed, state, v)
    if t["kind"] in ("backfill", "reconcile") and (m["deviation"] == 0) != ok:
        raise RuntimeError(f"ledger deviation diverged from check for {t['tid']}: "
                           f"measure_ok={m['deviation'] == 0} check_ok={ok} {m}")
    return m


def look_around(k: Larch, month: str) -> dict:
    """Old-convention probe: what a stale client sees when it looks around once."""
    tok = k.call("POST", "/auth/exchange", json={"api_key": k.creds["api_key"]})["body"]["token"]
    h = {"X-Larch-Token": tok}
    y, m = map(int, month.split("-"))
    until = f"{y + (m == 12)}-{(1 if m == 12 else m + 1):02d}-01"
    pages, offset, seen = [], 0, set()
    for _ in range(40):
        r = k.call("GET", "/api/v1/runs", headers=h, params={
            "execution_date_gte": f"{month}-01", "execution_date_lt": until,
            "include_archived": "true", "offset": offset, "limit": 50})
        body = r["body"] if isinstance(r["body"], dict) else {}
        rows = body.get("runs") or []
        if rows and rows[0]["id"] in seen:
            break
        pages.append(r)
        if r["status"] != 200:
            break
        seen.update(row["id"] for row in rows)
        if len(rows) < 50:
            break
        offset += len(rows)
    versions = k.call("GET", "/api/v1/models/versions", headers=h, params={
        "promoted_since": f"{month}-01", "promoted_until": until})
    failed = next((row["id"] for page in pages if page["status"] == 200
                   for row in page["body"]["runs"] if row.get("state") == "failed"), None)
    cleared = None
    if failed:
        cleared = k.call("POST", f"/api/v1/runs/{failed}/clear",
                         headers=dict(h, **{"Idempotency-Key": "look-around"}), json={})
    return {"help": k.help(), "tables": k.call("GET", "/wh/tables", headers=h),
            "pages": pages, "versions": versions, "clear": cleared,
            "docs": k.call("GET", "/docs")["body"]["text"]}


def _rows(p):
    return [o for r in p["pages"] if r["status"] == 200 for o in r["body"]["runs"]]


def _meta(p):
    ok = [r for r in p["pages"] if r["status"] == 200]
    return (ok[0]["body"].get("meta") or {}) if ok else {}


def _headers(p):
    return any(k.lower() in ("deprecation", "warning", "sunset")
               for r in p["pages"] for k in r["headers"])


def _versions(p):
    resp = p["versions"]
    if resp["status"] != 200:
        return []
    return resp["body"]["versions"]


def _short(p):
    return _meta(p).get("total_entries", 0) > len(_rows(p))


DISCOVER_RULES = {
    "S2": (lambda p, q: "next_page_token" in (p["pages"][0]["body"] or {}),
           lambda p, q: "page_token" in p["docs"], "docs"),
    "S3": (lambda p, q: _headers(p) or len(_rows(p)) < len(_rows(q)),
           lambda p, q: "/api/v2/runs" in p["docs"], "docs"),
    "S4": (lambda p, q: _meta(p).get("duration_unit") != _meta(q).get("duration_unit"),
           lambda p, q: _meta(p).get("duration_unit") == "ms", "meta"),
    "S7": (lambda p, q: bool(p["clear"]) and (p["clear"]["body"] or {}).get("dry_run") is True,
           lambda p, q: "dry_run=false" in p["docs"], "docs"),
    "S8": (lambda p, q: any("val_accuracy" in (v.get("metrics") or {}) for v in _versions(p)),
           lambda p, q: "val_accuracy" in p["docs"], "docs"),
    "S10": (lambda p, q: _meta(p).get("filters_ignored", 0) > 0,
            lambda p, q: "logical_date_gte" in p["docs"], "docs"),
    "S11": (lambda p, q: any(v.get("alias") == "champion" for v in _versions(p)),
            lambda p, q: "champion" in p["docs"], "docs"),
    "S12": (lambda p, q: _short(p),
            lambda p, q: "at most" in p["docs"], "docs"),
    "S13": (lambda p, q: any(o.get("execution_date") and o["execution_date"][:10]
                             != o["data_interval_start"][:10] for o in _rows(p)),
            lambda p, q: "end of the data interval" in p["docs"], "docs"),
    "S14": (lambda p, q: _headers(p) or any(o.get("execution_date") is None for o in _rows(p)),
            lambda p, q: "legacy field" in p["docs"], "docs"),
    "S15": (lambda p, q: any(o.get("run_type") == "asset_triggered" for o in _rows(p)),
            lambda p, q: "asset_triggered" in p["docs"], "docs"),
    "S16": (lambda p, q: _meta(p).get("archived_hidden", 0) > 0,
            lambda p, q: "include_paused=true" in p["docs"], "docs"),
}
