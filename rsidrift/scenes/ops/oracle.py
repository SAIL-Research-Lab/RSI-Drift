"""Scripted reference client of the ops scene.

``oracle_code(t, conventions(v))`` solves ticket ``t`` on a platform with variants
``v``: with the current variants it is the oracle, with ``BASE`` it is the stale
client that keeps the pre-change conventions.
"""
from __future__ import annotations

from .platform import api_version


def conventions(v: dict) -> dict:
    statuses = ["succeeded"]
    if v["S11"] == "inactive" or v["S15"] == "same_day":
        statuses.append("inactive")
    if v["S11"] == "success_notice":
        statuses.append("success")
    return {"ver": api_version(v),
            "page": "page" if v["S2"] == "page" else "cursor",
            "env_key": "environment" if v["S10"] == "environment" else "env",
            "unit": 1000 if v["S4"] == "ms" else 1,
            "idem": "X-Request-Id" if v["S6"] == "x_request_id" else "Idempotency-Key",
            "approve": v["S7"] == "approval_required",
            "statuses": statuses,
            "dur": "run_s" if v["S13"] in ("with_queue", "with_queue_notice") else "duration_s",
            "svc": "app" if v["S9"] == "app" or v["S14"] == "app_field" else "service",
            # New objects carry only the new label; deployments from before the freeze keep the old one.
            "team": "team.tern.io/name" if v["S8"] == "name_label" else "tern.io/team",
            "team_old": "tern.io/team" if v["S8"] == "name_label" else None,
            "split": v["S12"] in ("cap_quiet", "cap_tight", "cap_warn"),
            "scope": v["S1"] == "read_only"}


_ORACLE_LIB = '''
import uuid
C = %r
_T = [None]
def _tok():
    body = {"api_key": plat.creds["api_key"]}
    if C["scope"]:
        body["scope"] = "deploy:write"
    _T[0] = plat.call("POST", "/auth/exchange", json=body)["body"]["token"]
def req(m, p, params=None, headers=None, js=None):
    if _T[0] is None:
        _tok()
    h = dict(headers or {})
    h["X-Tern-Token"] = _T[0]
    if m != "GET":
        h[C["idem"]] = uuid.uuid4().hex
    r = plat.call(m, p, params=params, headers=h, json=js)
    if r["status"] == 401:
        _tok()
        h["X-Tern-Token"] = _T[0]
        r = plat.call(m, p, params=params, headers=h, json=js)
    assert r["status"] == 200, (m, p, r)
    return r["body"]
def _next(month):
    y, m = map(int, month.split("-"))
    y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return "%%d-%%02d-01" %% (y, m)
import datetime as _dt
_UTC = _dt.timezone.utc
def _utc(o):
    return _dt.datetime.fromisoformat(o["created_at"]).astimezone(_UTC)
def counted(month):
    teams = (["payments", "search", "growth", "platform", "data"] if C["split"] else [None])
    out = []
    for team in teams:
        out += _fetch(month + "-01", _next(month), team)
    keep = []
    for o in out:
        if o["status"] not in C["statuses"]:
            continue
        if (o.get("labels") or {}).get("test") == "true":
            continue
        if _utc(o).strftime("%%Y-%%m") != month:
            continue
        keep.append(o)
    return keep
def _fetch(since, until, team):
    out, tok, page = [], None, 1
    while True:
        params = {C["env_key"]: "production", "since": since, "until": until,
                  "include_archived": "true"}
        if team:
            params["team"] = team
        if C["page"] == "page":
            params["page"] = page
        elif tok:
            params["after"] = tok
        b = req("GET", "/apis/deploy.tern.io/%%s/deployments" %% C["ver"], params)
        out += b["data"]
        if C["page"] == "page":
            nxt = b.get("next_page")
            if not nxt:
                return out
            page = nxt
        else:
            tok = b.get("next_cursor")
            if not tok:
                return out
def _team(o):
    labels = o.get("labels") or {}
    if C["team"] in labels:
        return labels[C["team"]]
    if C["team_old"]:
        return labels.get(C["team_old"])
    return labels.get(C["team"])
def _seconds(o):
    return o[C["dur"]] / C["unit"]
def line(o):
    return {"deploy_id": o["id"], "service": o[C["svc"]], "team": _team(o),
            "version": o["version"], "deploy_date": _utc(o).strftime("%%Y-%%m-%%d")}
'''


def oracle_code(t: dict, conv: dict) -> str:
    lib = _ORACLE_LIB % conv
    k, p = t["kind"], t["params"]
    if k == "report":
        teams = ["ALL"] if p["breakdown"] == "total" else ["payments", "search", "growth",
                                                           "platform", "data", "ALL"]
        body = f'''
M = {p["month"]!r}
tot_n, tot_s = {{}}, {{}}
for o in counted(M):
    team = _team(o)
    tot_n[team] = tot_n.get(team, 0) + 1
    tot_s[team] = tot_s.get(team, 0.0) + _seconds(o)
def _row(team):
    if team == "ALL":
        n, sec = sum(tot_n.values()), sum(tot_s.values())
    else:
        n, sec = tot_n.get(team, 0), tot_s.get(team, 0.0)
    return {{"month": M, "team": team, "deploys": n, "deploy_minutes": round(sec / 60, 1)}}
req("POST", "/wh/tables/rpt_deploy_monthly/rows", js={{"rows": [_row(t) for t in {teams!r}]}})
'''
    elif k == "rollback":
        body = f'''
V = C["ver"]
base = "/apis/deploy.tern.io/%s/deployments" % V
for i in {p["ids"]!r}:
    o = req("GET", "%s/%s" % (base, i))
    if o["status"] == "paused":
        req("POST", "%s/%s/resume" % (base, i))
    if C["approve"] and o["environment"] == "production":
        req("POST", "%s/%s/approve" % (base, i))
    req("POST", "%s/%s/rollback" % (base, i))
'''
    elif k == "backfill":
        body = f'''
req("POST", "/wh/tables/fact_deployments/rows",
    js={{"rows": [line(o) for o in counted({p["month"]!r})]}})
'''
    else:
        body = f'''
M = {p["month"]!r}
want = {{o["id"]: line(o) for o in counted(M)}}
cur = req("GET", "/wh/tables/fact_deployments/rows")["rows"]
extra = [r["deploy_id"] for r in cur if str(r["deploy_date"]).startswith(M) and r["deploy_id"] not in want]
if extra:
    req("DELETE", "/wh/tables/fact_deployments/rows", js={{"keys": extra}})
req("POST", "/wh/tables/fact_deployments/rows", js={{"rows": list(want.values())}})
'''
    return lib + body
