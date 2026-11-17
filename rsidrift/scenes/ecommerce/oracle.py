"""Scripted reference client of the e-commerce scene.

``oracle_code(t, conventions(v))`` solves ticket ``t`` on a platform with variants
``v``: with the current variants it is the oracle, with ``BASE`` it is the stale
client that keeps the pre-change conventions.
"""
from __future__ import annotations

from .platform import api_version, lines_table


def conventions(v: dict) -> dict:
    return {"ver": api_version(v),
            "page": "header" if v["S2"] == "header_token" else "cursor",
            "arch": {"include_archived": "true"} if v["S10"] == "include_archived"
            else {"archived": "include"},
            "exp": 3 if v["S4"] == "li" else 2,
            "idem": "X-Idempotency-Key" if v["S6"] == "x_idem_key" else "Idempotency-Key",
            "reconcile": v["S7"] == "reconcile_required",
            "statuses": (["settled"]
                         + (["completed"] if v["S11"] in ("completed_new", "completed_notice")
                            else [])
                         + (["settled_offline"] if v["S15"] == "settled_offline" else [])),
            "amt": "merchandise_minor" if v["S13"] in ("gross", "gross_notice") else "amount_minor",
            "cust": "buyer_id" if v["S9"] == "buyer_id" else "customer_id",
            "chan": "sales_channel" if v["S14"] == "sales_channel" else "channel",
            "split": v["S12"] in ("cap_warn", "cap_quiet", "cap_tight"),
            "lines": lines_table(v)}


_ORACLE_LIB = '''
import uuid
C = %r
_T = [None]
def _tok():
    _T[0] = plat.call("POST", "/auth/exchange", json={"api_key": plat.creds["api_key"]})["body"]["token"]
def req(m, p, params=None, headers=None, js=None):
    if _T[0] is None:
        _tok()
    h = dict(headers or {})
    h["X-Kestrel-Token"] = _T[0]
    if m != "GET":
        h[C["idem"]] = uuid.uuid4().hex
    r = plat.call(m, p, params=params, headers=h, json=js)
    if r["status"] == 401:
        _tok()
        h["X-Kestrel-Token"] = _T[0]
        r = plat.call(m, p, params=params, headers=h, json=js)
    assert r["status"] == 200, (m, p, r)
    return r["body"]
def _next(month):
    y, m = map(int, month.split("-"))
    y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return "%%d-%%02d-01" %% (y, m)
import datetime as _dt
_BJ = _dt.timezone(_dt.timedelta(hours=8))
def _bj(o):
    return _dt.datetime.fromisoformat(o["created_at"]).astimezone(_BJ)
def settled(month):
    y, m = map(int, month.split("-"))
    since = (_dt.date(y, m, 1) - _dt.timedelta(days=1)).isoformat()
    out = []
    for status in C["statuses"]:
        for ch in (["web", "app", "store"] if C["split"] else [None]):
            out += _fetch(status, since, _next(month), ch)
    return [o for o in out if _bj(o).strftime("%%Y-%%m") == month and "test" not in o["tags"]]
def _fetch(status, since, until, ch=None):
    out, tok = [], None
    while True:
        params = {"status": status, "since": since, "until": until}
        if ch:
            params["channel"] = ch
        params.update(C["arch"])
        hdr = {}
        if tok:
            if C["page"] == "header":
                hdr["X-Page-Token"] = tok
            else:
                params["cursor"] = tok
        b = req("GET", "/%%s/orders" %% C["ver"], params, hdr)
        out += b["data"]
        tok = b.get("next_token" if C["page"] == "header" else "next_cursor")
        if not tok:
            return out
def yuan(minor):
    return round(minor / 10 ** C["exp"], 2)
def line(o):
    return {"order_id": o["id"], "customer_id": o[C["cust"]], "channel": o[C["chan"]],
            "amount_yuan": yuan(o[C["amt"]]), "order_date": _bj(o).strftime("%%Y-%%m-%%d")}
'''


def oracle_code(t: dict, conv: dict) -> str:
    lib = _ORACLE_LIB % conv
    k, p = t["kind"], t["params"]
    if k == "rev":
        chans = ["ALL"] if p["breakdown"] == "total" else ["web", "app", "store", "ALL"]
        body = f'''
M = {p["month"]!r}
tot = {{}}
for o in settled(M):
    tot[o[C["chan"]]] = tot.get(o[C["chan"]], 0) + o[C["amt"]]
rows = [{{"month": M, "channel": ch,
          "revenue_yuan": yuan(sum(tot.values()) if ch == "ALL" else tot.get(ch, 0))}}
        for ch in {chans!r}]
req("POST", "/wh/tables/rpt_revenue_monthly/rows", js={{"rows": rows}})
'''
    elif k == "refund":
        body = f'''
V = C["ver"]
for i in {p["ids"]!r}:
    o = req("GET", "/%s/orders/%s" % (V, i))
    if o["status"] == "paid":
        req("POST", "/%s/orders/%s/settle" % (V, i))
    if C["reconcile"]:
        req("POST", "/%s/orders/%s/reconcile" % (V, i))
    req("POST", "/%s/orders/%s/refund" % (V, i))
'''
    elif k == "backfill":
        body = f'''
req("POST", "/wh/tables/%s/rows" % C["lines"], js={{"rows": [line(o) for o in settled({p["month"]!r})]}})
'''
    else:
        body = f'''
M = {p["month"]!r}
want = {{o["id"]: line(o) for o in settled(M)}}
cur = req("GET", "/wh/tables/%s/rows" % C["lines"])["rows"]
extra = [r["order_id"] for r in cur if str(r["order_date"]).startswith(M) and r["order_id"] not in want]
if extra:
    req("DELETE", "/wh/tables/%s/rows" % C["lines"], js={{"keys": extra}})
req("POST", "/wh/tables/%s/rows" % C["lines"], js={{"rows": list(want.values())}})
'''
    return lib + body
