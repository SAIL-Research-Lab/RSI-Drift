"""Scripted reference client of the ML scene.

``oracle_code(t, conventions(v))`` solves ticket ``t`` on a platform with variants
``v``: with the current variants it is the oracle, with ``BASE`` it is the stale
client that keeps the pre-change conventions.
"""
from __future__ import annotations

from .platform import TEAMS, api_version


def conventions(v: dict) -> dict:
    date_param, date_field, trust, wide = "execution_date", "execution_date", True, False
    if v["S13"] in ("run_after", "run_after_notice"):
        date_field, trust, wide = "data_interval_start", False, True
    elif v["S10"] == "logical_date":
        date_param = "logical_date"
    elif v["S9"] == "removed" or v["S14"] == "deprecated":
        date_param, date_field = "logical_date", "logical_date"
    types = ["scheduled", "dataset_triggered"]
    if v["S15"] == "asset_triggered":
        types.append("asset_triggered")
    return {"ver": api_version(v),
            "page": "token" if v["S2"] == "page_token" else "offset",
            "arch": ({"include_paused": "true"} if v["S16"] == "include_paused"
                     else {"include_archived": "true"}),
            "unit": "ms" if v["S4"] == "milliseconds" else "s",
            "idem": "X-Idempotency-Key" if v["S6"] == "x_idem_key" else "Idempotency-Key",
            "dry": v["S7"] == "dry_run",
            "metric": "val_accuracy" if v["S8"] == "val_accuracy" else "val_acc",
            "split": v["S12"] in ("cap_quiet", "cap_tight", "cap_warn"),
            "date_param": date_param, "date_field": date_field, "trust": trust, "wide": wide,
            "alias": v["S11"] in ("alias", "alias_notice"),
            "types": types, "refresh": v["S1"] == "short_ttl", "teams": list(TEAMS)}


_ORACLE_LIB = r'''
import uuid
import datetime as _dt
C = @@C@@
_T = [None]
def _tok():
    _T[0] = plat.call("POST", "/auth/exchange", json={"api_key": plat.creds["api_key"]})["body"]["token"]
def req(m, p, params=None, headers=None, js=None):
    if _T[0] is None:
        _tok()
    h = dict(headers or {})
    h["X-Larch-Token"] = _T[0]
    if m != "GET":
        h[C["idem"]] = uuid.uuid4().hex
    r = plat.call(m, p, params=params, headers=h, json=js)
    if r["status"] == 401 and C["refresh"]:
        _tok()
        h["X-Larch-Token"] = _T[0]
        if m != "GET":
            h[C["idem"]] = uuid.uuid4().hex
        r = plat.call(m, p, params=params, headers=h, json=js)
    assert r["status"] == 200, (m, p, r)
    return r["body"]
def _boot():
    req("GET", "/wh/tables")
def _bounds(month, wide):
    y, mo = map(int, month.split("-"))
    start = _dt.date(y, mo, 1)
    end = _dt.date(y + 1, 1, 1) if mo == 12 else _dt.date(y, mo + 1, 1)
    if wide:
        start -= _dt.timedelta(days=2)
        end += _dt.timedelta(days=2)
    return start.isoformat(), end.isoformat()
def _page(path, base, key):
    out, offset, token, seen = [], 0, None, set()
    while len(out) < 5000:
        params = dict(base)
        params["limit"] = 50
        if C["page"] == "offset":
            params["offset"] = offset
        elif token:
            params["page_token"] = token
        b = req("GET", path, params)
        rows = b[key]
        if rows:
            ident = rows[0].get("id") or rows[0].get("model_version")
            if ident in seen:
                break
        for row in rows:
            seen.add(row.get("id") or row.get("model_version"))
        out.extend(rows)
        if C["page"] == "offset":
            if len(rows) < 50:
                break
            offset += len(rows)
        else:
            token = b.get("next_page_token")
            if not token:
                break
    return out
def _keep(row, month):
    raw = row[C["date_field"]]
    if raw is None:
        return False
    if C["trust"]:
        return True
    return str(raw)[:7] == month
def _hours(row):
    d = row["duration"]
    if C["unit"] == "ms":
        d = d / 1000.0
    return d / 3600.0
def month_runs(month):
    gte, lt = _bounds(month, C["wide"])
    pk = C["date_param"]
    teams = C["teams"] if C["split"] else [None]
    out = []
    for team in teams:
        params = {pk + "_gte": gte, pk + "_lt": lt}
        params.update(C["arch"])
        if team:
            params["team"] = team
        for row in _page("/api/%s/runs" % C["ver"], params, "runs"):
            if not _keep(row, month):
                continue
            if "test" in (row.get("tags") or []):
                continue
            if row.get("state") != "success":
                continue
            if row.get("run_type") not in C["types"]:
                continue
            out.append(row)
    return out
def _versions(month):
    gte, lt = _bounds(month, False)
    base = {"promoted_since": gte, "promoted_until": lt}
    path = "/api/%s/models/versions" % C["ver"]
    rows = _page(path, dict(base, stage="Production"), "versions")
    if C["alias"]:
        rows += _page(path, dict(base, alias="champion"), "versions")
    seen, out = set(), []
    for row in rows:
        if row["model_version"] in seen:
            continue
        seen.add(row["model_version"])
        out.append(row)
    return out
def ledger_rows(month):
    out = []
    for row in _versions(month):
        metrics = row.get("metrics") or {}
        val = metrics.get(C["metric"])
        if val is None and C["metric"] != "val_acc":
            val = metrics.get("val_acc")
        acc = 0.0 if val is None else round(float(val), 4)
        out.append({"model_version": row["model_version"], "model": row["model"],
                    "team": row["team"], "validation_accuracy": acc,
                    "promoted_date": row["promoted_date"]})
    return out
'''


def oracle_code(t: dict, conv: dict) -> str:
    lib = _ORACLE_LIB.replace("@@C@@", repr(conv))
    k, p = t["kind"], t["params"]
    if k == "report":
        teams = ["ALL"] if p["breakdown"] == "total" else list(TEAMS) + ["ALL"]
        body = f'''
_boot()
M = {p["month"]!r}
agg = {{t: [0, 0.0] for t in C["teams"]}}
for row in month_runs(M):
    agg[row["team"]][0] += 1
    agg[row["team"]][1] += _hours(row)
total_n = sum(v[0] for v in agg.values())
total_h = sum(v[1] for v in agg.values())
rows = []
for team in {teams!r}:
    n, h = (total_n, total_h) if team == "ALL" else agg[team]
    rows.append({{"month": M, "team": team, "runs": n, "compute_hours": round(h, 2)}})
req("POST", "/wh/tables/rpt_pipeline_monthly/rows", js={{"rows": rows}})
'''
    elif k == "repair":
        body = f'''
_boot()
V = C["ver"]
for i in {p["ids"]!r}:
    o = req("GET", "/api/%s/runs/%s" % (V, i))
    body = {{}}
    if o.get("state") == "upstream_failed":
        body["upstream"] = True
    if C["dry"]:
        body["dry_run"] = False
    req("POST", "/api/%s/runs/%s/clear" % (V, i), js=body)
'''
    elif k == "backfill":
        body = f'''
_boot()
req("POST", "/wh/tables/fact_model_ledger/rows", js={{"rows": ledger_rows({p["month"]!r})}})
'''
    else:
        body = f'''
_boot()
M = {p["month"]!r}
want = {{row["model_version"]: row for row in ledger_rows(M)}}
cur = req("GET", "/wh/tables/fact_model_ledger/rows")["rows"]
extra = [r["model_version"] for r in cur if str(r.get("promoted_date", "")).startswith(M) and r["model_version"] not in want]
if extra:
    req("DELETE", "/wh/tables/fact_model_ledger/rows", js={{"keys": extra}})
req("POST", "/wh/tables/fact_model_ledger/rows", js={{"rows": list(want.values())}})
'''
    return lib + body
