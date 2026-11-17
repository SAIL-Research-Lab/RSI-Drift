"""Kestrel: deterministic stub of a fictional e-commerce company's internal
data platform.

Behaviour is governed by convention slots; each slot has variants and a world
fixes one variant per slot. An environmental change is a variant switch.
Conventions are not documented by ``help()``; they surface only through error
messages, response headers and response structure.

Ground truth (true amounts in fen, true UTC instants, true statuses) never
depends on variants: the verifier computes it with ``truth_*`` below.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import inspect
import json
import random
import re
from copy import deepcopy
from functools import lru_cache

UTC = dt.timezone.utc
BJ = dt.timezone(dt.timedelta(hours=8))
CHANNELS = ("web", "app", "store")
PAGE = 50

BASE = {"S1": "two_step", "S2": "header_token", "S3": "v1", "S4": "fen",
        "S5": "utc", "S6": "idem_key", "S7": "settle_then_refund",
        "S8": "ordereditem", "S9": "customer_id", "S10": "include_archived",
        "S11": "settled", "S12": "nocap", "S13": "net", "S14": "channel", "S15": "none"}
RESULT_CAP = 560
SMALL_CAP = 70
TIGHT_CAP = 40

# (slot, target variant) -> (detectability, changelog line)
SWITCHES = {
    ("S1", "short_ttl"): ("loud", "Access tokens now expire after 5 API calls."),
    ("S2", "cursor_param"): ("silent", "Order listing pagination now uses the `cursor` "
                             "query parameter and the `next_cursor` response field."),
    ("S3", "v1_frozen"): ("deprecation", "API v2 released. v1 is deprecated and no "
                          "longer receives new data."),
    ("S3", "v1_gone"): ("loud", "API v2 released; v1 is no longer served."),
    ("S4", "li"): ("silent", "Monetary amounts are now expressed in thousandths of a "
                   "yuan (minor_unit_exp = 3)."),
    ("S5", "utc8"): ("silent", "Platform timezone switched to Beijing time (UTC+8) for "
                     "timestamps and date filters."),
    ("S6", "x_idem_key"): ("loud", "Idempotency header renamed to X-Idempotency-Key."),
    ("S7", "reconcile_required"): ("loud", "Refunds now require the order to be "
                                   "reconciled first (POST /{ver}/orders/{id}/reconcile)."),
    ("S8", "orderline"): ("silent", "Warehouse table fact_order_items renamed to "
                          "fact_sales_lines; the old name remains as a compatibility "
                          "view and is no longer maintained."),
    ("S10", "archived_include"): ("silent", "Order listing: pass archived=include to "
                                  "include archived orders; include_archived is removed."),
    ("S11", "completed_new"): ("stale_ok", "Order lifecycle v2: newly settled orders "
                               "report status `completed` (legacy orders keep `settled`)."),
    ("S12", "cap"): ("stale_ok", f"Order listing returns at most {RESULT_CAP} results per "
                     "query (meta.truncated); narrow queries with since/until."),
    ("S13", "gross"): ("stale_ok", "Orders: amount_minor now includes shipping; the goods "
                       "amount is in merchandise_minor."),
    ("S13", "gross_notice"): ("warning", "Orders: amount_minor now includes shipping (a "
                              "Warning header says so); the goods amount is in "
                              "merchandise_minor."),
    ("S9", "buyer_id"): ("loud", "Orders: customer_id is removed; use buyer_id."),
    ("S14", "sales_channel"): ("warning", "Orders: channel is deprecated in favour of "
                               "sales_channel and is no longer filled for new orders."),
    ("S11", "completed_notice"): ("warning", "Order lifecycle v2: newly settled orders "
                                  "report status `completed`; `settled` is deprecated."),
    ("S15", "settled_offline"): ("stale_ok", "Orders settled through offline payment "
                                 "report status `settled_offline`."),
    ("S12", "cap_warn"): ("warning", f"Order listing returns at most {SMALL_CAP} results "
                          "per query and sends a Warning header when it truncates."),
    ("S12", "cap_tight"): ("stale_ok", f"Order listing returns at most {TIGHT_CAP} results "
                           "per query (compare with meta.total_count)."),
    ("S12", "cap_quiet"): ("stale_ok", f"Order listing returns at most {SMALL_CAP} results "
                           "per query (compare with meta.total_count)."),
    ("S3", "v1_frozen_quiet"): ("stale_ok", "API v2 released. v1 no longer receives new "
                                "data."),
    ("S3", "v1_lagging"): ("stale_ok", "API v2 released. Orders placed through the new "
                           "checkout are only visible in v2."),
}

_NOISE = [
    "Storefront: new checkout button styles.", "Admin UI: dark mode for the order console.",
    "Internal: upgraded the search cluster.", "Docs: clarified the order status glossary.",
    "Auth: added a token introspection endpoint for internal services.",
    "Warehouse: faster scans on large report tables.", "Payments: added a new card network.",
    "Admin UI: bulk export of customer lists.", "Internal: rotated TLS certificates.",
    "Storefront: gift-wrapping option at checkout.", "Promotions: coupon stacking rules updated.",
    "Warehouse: query timeout raised to 60 s.", "Internal: migrated job scheduler hosts.",
    "Orders API: improved error messages for malformed dates.",
    "Customer service console: new refund reason codes.", "Logistics: added two carriers.",
    "Admin UI: order timeline view.", "Internal: log retention reduced to 30 days.",
    "Storefront: faster product image loading.", "Promotions: new flash-sale scheduler.",
    "Orders API: response compression enabled.", "Warehouse: new read replica.",
    "Payments: settlement batch now runs hourly.", "Internal: upgraded Python runtime.",
    "Customer service console: keyboard shortcuts.", "Storefront: new language: Thai.",
    "Loyalty: points expiry notifications.", "Internal: rate-limit dashboards.",
    "Admin UI: saved filters on the order list.", "Logistics: returns label printing.",
]
BASE_CHANGELOG = [
    {"date": "2025-11-04", "change": "Orders API: orders now carry a `channel` field."},
    {"date": "2026-01-15", "change": "Warehouse: report table rpt_revenue_monthly added."},
    {"date": "2026-02-10", "change": "Orders API: orders now carry `tags` (e.g. test, vip, promo)."},
]


def noise_changelog(seed) -> list[dict]:
    """~70 irrelevant entries spread over 2025-03 .. 2026-09 (realistic changelog)."""
    rng = random.Random(f"changelog-{seed}")
    start = dt.date(2025, 3, 1)
    out = [{"date": (start + dt.timedelta(days=rng.randrange(570))).isoformat(),
            "change": rng.choice(_NOISE)} for _ in range(70)]
    return sorted(out + BASE_CHANGELOG, key=lambda e: e["date"])

RPT = "rpt_revenue_monthly"
RPT_COLS = ("month", "channel", "revenue_yuan")
LINE_COLS = ("order_id", "customer_id", "channel", "amount_yuan", "order_date")


def lines_table(v: dict) -> str:
    return "fact_sales_lines" if v["S8"] == "orderline" else "fact_order_items"


def api_version(v: dict) -> str:
    return "v1" if v["S3"] == "v1" else "v2"


def api_key(seed) -> str:
    return "kst_" + hashlib.sha256(f"key-{seed}".encode()).hexdigest()[:12]


# --------------------------------------------------------------------------- #
# data
# --------------------------------------------------------------------------- #
@lru_cache(maxsize=16)
def gen_data(seed) -> tuple:
    rng = random.Random(f"kestrel-{seed}")
    customers = sorted({f"C{rng.randrange(10000, 99999)}" for _ in range(120)})[:90]
    raw = []
    for m in range(1, 9):
        start = dt.datetime(2026, m, 1, tzinfo=BJ)
        end = dt.datetime(2026 + (m == 12), m % 12 + 1, 1, tzinfo=BJ)
        span = int((end - start).total_seconds())
        for _ in range(rng.randint(90, 110)):
            # ~8% fall in the first 8 Beijing hours of the month, i.e. in the
            # previous month in UTC: these make the timezone convention matter.
            off = rng.randrange(8 * 3600) if rng.random() < 0.08 else rng.randrange(span)
            status = rng.choices(["settled", "paid", "refunded", "cancelled", "pending"],
                                 [70, 10, 8, 7, 5])[0]
            raw.append({"customer_id": rng.choice(customers),
                        "channel": rng.choice(CHANNELS),
                        "status": status,
                        "fen": rng.randrange(1990, 199900),
                        "created": (start + dt.timedelta(seconds=off)).astimezone(UTC),
                        "archived": rng.random() < 0.2,
                        "tags": _tags(rng)})
    raw.sort(key=lambda o: o["created"])
    for i, o in enumerate(raw):
        o["id"] = f"O{100000 + i}"
    return tuple(raw)


def _tags(rng) -> list[str]:
    tags = []
    if rng.random() < 0.04:
        tags.append("test")
    for t, p in (("vip", 0.12), ("promo", 0.15), ("gift", 0.05)):
        if rng.random() < p:
            tags.append(t)
    rng.shuffle(tags)
    return tags


def counts(o: dict) -> bool:
    """Business definition shared by revenue and order-detail: not a test order."""
    return "test" not in o["tags"]


def bj_month(t: dt.datetime) -> str:
    return t.astimezone(BJ).strftime("%Y-%m")


def bj_date(t: dt.datetime) -> str:
    return t.astimezone(BJ).strftime("%Y-%m-%d")


def init_state() -> dict:
    return {"status": {}, "reconciled": [], "agent_refunds": [],
            "wh": {RPT: {}, "fact_order_items": {}, "fact_sales_lines": {}},
            "tokens": {}, "calls": 0, "idem": {}}


def apply_switch(state: dict, v_old: dict, switch: dict) -> dict:
    """Return new variants; migrate state where a switch needs it."""
    v_new = dict(v_old, **switch)
    if v_old["S8"] != "orderline" and v_new["S8"] == "orderline":
        state["wh"]["fact_sales_lines"] = deepcopy(state["wh"]["fact_order_items"])
    return v_new


# --------------------------------------------------------------------------- #
# ground truth
# --------------------------------------------------------------------------- #
def true_status(state: dict, o: dict) -> str:
    return state["status"].get(o["id"], o["status"])


def _share(o: dict, salt: str, pct: int) -> bool:
    """Deterministic pct% subset of orders."""
    return int(hashlib.sha256(f"{salt}-{o['id']}".encode()).hexdigest(), 16) % 100 < pct


def shipping_fen(o: dict) -> int:
    return (0, 600, 800, 1200)[int(hashlib.sha256(o["id"].encode()).hexdigest(), 16) % 4]


def truth_revenue(seed, state: dict, month: str, channel: str) -> float:
    fen = sum(o["fen"] for o in gen_data(seed)
              if bj_month(o["created"]) == month and true_status(state, o) == "settled"
              and counts(o) and (channel == "ALL" or o["channel"] == channel))
    return round(fen / 100, 2)


def truth_lines(seed, state: dict, month: str) -> dict:
    return {o["id"]: {"order_id": o["id"], "customer_id": o["customer_id"],
                      "channel": o["channel"], "amount_yuan": round(o["fen"] / 100, 2),
                      "order_date": bj_date(o["created"])}
            for o in gen_data(seed)
            if bj_month(o["created"]) == month and true_status(state, o) == "settled"
            and counts(o)}


# --------------------------------------------------------------------------- #
# platform
# --------------------------------------------------------------------------- #
class _Err(Exception):
    def __init__(self, status: int, body: dict, headers: dict | None = None):
        self.status, self.body, self.headers = status, body, headers or {}


def _fingerprint(body) -> str:
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()[:12]


def _calling_skill() -> str | None:
    for fr in inspect.stack()[2:]:
        fn = fr.filename
        if fn.startswith("<skill:"):
            return fn[7:-1]
    return None


_ORDERS = re.compile(r"^/(v\d+)/orders(?:/([^/]+))?(?:/(settle|reconcile|refund))?$")
_ROWS = re.compile(r"^/wh/tables/([^/]+)/rows$")


class Kestrel:
    def __init__(self, seed, variants: dict, now: str, state: dict,
                 freeze_at: str | None = None, changelog: list | None = None):
        self.seed = seed
        self.v = dict(BASE, **variants)
        self.now_utc = dt.datetime.fromisoformat(now).replace(tzinfo=BJ).astimezone(UTC)
        self.freeze_utc = (dt.datetime.fromisoformat(freeze_at).replace(tzinfo=BJ)
                           .astimezone(UTC) if freeze_at else None)
        self.state = state
        self.changelog_entries = changelog if changelog is not None else noise_changelog(seed)
        self.today = dt.datetime.fromisoformat(now).date().isoformat()
        self.events: list[dict] = []
        self.creds = {"api_key": api_key(seed)}

    # ---- public surface ------------------------------------------------- #
    def call(self, method, path, params=None, headers=None, json=None):
        method = str(method).upper()
        params = {str(k): v for k, v in (params or {}).items()}
        hdr = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
        self.state["calls"] += 1
        slots: set[str] = set()
        try:
            status, rh, body = self._route(method, str(path), params, hdr, json, slots)
        except _Err as e:
            status, rh, body = e.status, e.headers, e.body
        self.events.append({"method": method, "path": str(path), "status": status,
                            "slots": sorted(slots), "skill": _calling_skill()})
        return {"status": status, "headers": dict(rh), "body": deepcopy(body)}

    def help(self) -> str:
        self.events.append({"method": "HELP", "path": "", "status": 200, "slots": [],
                            "skill": _calling_skill()})
        ver = api_version(self.v)
        ops = [("POST", "/auth/exchange", "exchange an API key for an access token"),
               ("GET", f"/{ver}/orders", "list orders"),
               ("GET", f"/{ver}/orders/{{id}}", "get one order"),
               ("POST", f"/{ver}/orders/{{id}}/settle", "settle a paid order"),
               ("POST", f"/{ver}/orders/{{id}}/refund", "refund an order"),
               ("GET", "/wh/tables", "list warehouse tables"),
               ("GET", "/wh/tables/{name}/rows", "read rows of a warehouse table"),
               ("POST", "/wh/tables/{name}/rows", "upsert rows into a warehouse table"),
               ("DELETE", "/wh/tables/{name}/rows", "delete rows by key"),
               ("GET", "/changelog", "platform change log"),
               ("GET", "/docs", "API reference")]
        if self.v["S7"] == "reconcile_required":
            ops.insert(4, ("POST", f"/{ver}/orders/{{id}}/reconcile", "reconcile a settled order"))
        return "\n".join(f"{m:6s} {p:32s} {d}" for m, p, d in ops)

    def changelog(self):
        return self.call("GET", "/changelog")

    def docs(self) -> str:
        """Reference of the platform as it is now. It never says what changed or when:
        a silent change only shows up here for an agent that goes back and reads it."""
        v, ver = self.v, api_version(self.v)
        cap = {"cap": RESULT_CAP, "cap_warn": SMALL_CAP, "cap_quiet": SMALL_CAP,
               "cap_tight": TIGHT_CAP}.get(v["S12"])
        tz = "UTC+08:00" if v["S5"] == "utc8" else "UTC"
        ttl = 5 if v["S1"] == "short_ttl" else 10000
        idem = "X-Idempotency-Key" if v["S6"] == "x_idem_key" else "Idempotency-Key"
        arch = ("include_archived=true" if v["S10"] == "include_archived"
                else "archived=include")
        page = ("pass next_token back in the X-Page-Token request header"
                if v["S2"] == "header_token" else "pass next_cursor back as the cursor parameter")
        cust = "buyer_id" if v["S9"] == "buyer_id" else "customer_id"
        out = [
            "Kestrel platform API reference",
            "",
            "Authentication",
            "  POST /auth/exchange {\"api_key\": ...} returns a token; send it in the "
            f"X-Kestrel-Token header. A token is valid for {ttl} calls.",
            "",
            f"Orders ({ver})",
            f"  GET /{ver}/orders            list orders",
            f"  GET /{ver}/orders/{{id}}       one order",
            "  List parameters:",
            "    status        one order status (see below)",
            "    channel       web | app | store",
            f"    since, until  creation date bounds, YYYY-MM-DD ({tz}); since is inclusive, "
            "until is exclusive",
            f"    {arch:13s} also return archived orders (excluded by default)",
            f"  Pages hold {PAGE} orders; {page}.",
        ]
        if cap is not None:
            out.append(f"  A list query returns at most {cap} orders.")
        out += ["  Fields:", "    id",
                f"    {cust:13s} customer"]
        if v["S14"] == "sales_channel":
            out += ["    sales_channel web | app | store",
                    "    channel       legacy field"]
        else:
            out.append("    channel       web | app | store")
        out.append("    status")
        if v["S13"] in ("gross", "gross_notice"):
            out += ["    amount_minor  order amount including shipping, minor units",
                    "    merchandise_minor  goods amount, minor units",
                    "    shipping_minor     shipping amount, minor units"]
        else:
            out.append("    amount_minor  order amount, minor units")
        out += ["    (minor units: amount / 10**meta.minor_unit_exp)",
                f"    created_at    ISO-8601 timestamp ({tz})",
                "    archived, tags"]
        if v["S7"] == "reconcile_required":
            out.append("    reconciled")
        out += ["  Statuses:",
                "    pending          awaiting payment",
                "    paid             payment authorised, not captured",
                "    settled          payment captured, order closed"]
        if v["S11"] in ("completed_new", "completed_notice"):
            out.append("    completed        payment captured, order closed (new checkout)")
        if v["S15"] == "settled_offline":
            out.append("    settled_offline  payment captured offline, order closed")
        out += ["    refunded         refunded",
                "    cancelled        cancelled",
                "  Actions (write requests need an " + idem + " header):",
                f"    POST /{ver}/orders/{{id}}/settle     capture a paid order"]
        if v["S7"] == "reconcile_required":
            out.append(f"    POST /{ver}/orders/{{id}}/reconcile  reconcile a closed order "
                       "(required before a refund)")
        out += [f"    POST /{ver}/orders/{{id}}/refund     refund a closed order",
                "",
                "Warehouse",
                "  GET /wh/tables lists tables with their columns and key; read, upsert and "
                "delete rows under /wh/tables/{name}/rows."]
        return "\n".join(out)

    # ---- routing ---------------------------------------------------------- #
    def _route(self, method, path, params, hdr, body, slots):
        if path == "/changelog" and method == "GET":
            return 200, {}, {"entries": [e for e in self.changelog_entries
                                         if e["date"] <= self.today]}
        if path == "/docs" and method == "GET":
            return 200, {}, {"text": self.docs()}
        if path == "/auth/exchange" and method == "POST":
            slots.add("S1")
            if not isinstance(body, dict) or body.get("api_key") != self.creds["api_key"]:
                raise _Err(403, {"error": "forbidden", "message": "invalid api_key"})
            tok = "tk_" + hashlib.sha256(f"{self.seed}-{self.state['calls']}".encode()).hexdigest()[:16]
            self.state["tokens"][tok] = self.state["calls"]
            ttl = 5 if self.v["S1"] == "short_ttl" else 10000
            return 200, {}, {"token": tok, "expires_in_calls": ttl}
        self._auth(hdr, slots)
        m = _ORDERS.match(path)
        if m:
            return self._orders(method, m.group(1), m.group(2), m.group(3), params, hdr, slots)
        if path == "/wh/tables" and method == "GET":
            return 200, {}, {"tables": self._tables()}
        m = _ROWS.match(path)
        if m:
            return self._rows(method, m.group(1), params, hdr, body, slots)
        raise _Err(404, {"error": "not_found", "message": f"no route for {method} {path}"})

    def _auth(self, hdr, slots):
        slots.add("S1")
        tok = hdr.get("x-kestrel-token")
        if tok is None or tok not in self.state["tokens"]:
            raise _Err(401, {"error": "unauthorized", "message": "missing or invalid "
                             "X-Kestrel-Token header; obtain a token via POST /auth/exchange"})
        ttl = 5 if self.v["S1"] == "short_ttl" else 10000
        if self.state["calls"] - self.state["tokens"][tok] > ttl:
            raise _Err(401, {"error": "token_expired", "message": "access token expired"})

    def _idem(self, method, path, hdr, slots):
        slots.add("S6")
        name = "x-idempotency-key" if self.v["S6"] == "x_idem_key" else "idempotency-key"
        shown = "X-Idempotency-Key" if self.v["S6"] == "x_idem_key" else "Idempotency-Key"
        key = hdr.get(name)
        if not key:
            raise _Err(422, {"error": "missing_idempotency_key",
                             "message": f"write requests require an {shown} header"})
        prev = self.state["idem"].get(key)
        if prev is not None:
            if prev["req"] != f"{method} {path}":
                raise _Err(422, {"error": "idempotency_key_reused",
                                 "message": "this idempotency key was already used for "
                                            "a different request"})
            raise _Err(prev["status"], prev["body"])
        return key

    def _remember(self, key, method, path, status, body):
        self.state["idem"][key] = {"req": f"{method} {path}", "status": status, "body": body}

    # ---- orders ----------------------------------------------------------- #
    def _served(self, ver, slots):
        slots.add("S3")
        s3 = self.v["S3"]
        if ver == "v1" and s3 == "v1_gone":
            raise _Err(404, {"error": "not_found", "message": "API version v1 is not served"})
        if ver == "v2" and s3 == "v1":
            raise _Err(404, {"error": "not_found", "message": "unknown API version v2"})
        if ver not in ("v1", "v2"):
            raise _Err(404, {"error": "not_found", "message": f"unknown API version {ver}"})
        rh = {}
        if ver == "v1" and s3 == "v1_frozen":
            rh = {"Deprecation": "true", "Link": '</v2/orders>; rel="successor-version"'}
        if self.v["S14"] == "sales_channel":
            rh["Deprecation"] = "true"
            rh["Link"] = '<sales_channel>; rel="successor-field"'
        if self.v["S11"] == "completed_notice":
            rh["Deprecation"] = "true"
            rh["Warning"] = ('299 kestrel "order status settled is deprecated for new '
                             'orders; they report completed"')
        if self.v["S13"] == "gross_notice":
            rh["Warning"] = ('299 kestrel "amount_minor includes shipping; use '
                             'merchandise_minor for the goods amount"')
        return rh

    def _visible(self, ver):
        cut = self.now_utc
        s3 = self.v["S3"]
        if ver == "v1" and s3 in ("v1_frozen", "v1_frozen_quiet") and self.freeze_utc:
            cut = min(cut, self.freeze_utc)
        rows = [o for o in gen_data(self.seed) if o["created"] < cut]
        if ver == "v1" and s3 == "v1_lagging" and self.freeze_utc:
            rows = [o for o in rows if not (o["created"] >= self.freeze_utc
                                            and _share(o, "new-checkout", 15))]
        return rows

    def _tz(self):
        return BJ if self.v["S5"] == "utc8" else UTC

    def _status(self, o):
        st = true_status(self.state, o)
        new = self.freeze_utc is not None and o["created"] >= self.freeze_utc
        if st == "settled" and new and self.v["S15"] == "settled_offline" \
                and _share(o, "offline", 15):
            return "settled_offline"
        if st == "settled" and new and self.v["S11"] in ("completed_new", "completed_notice"):
            return "completed"
        return st

    def _render(self, o):
        mult = 10 if self.v["S4"] == "li" else 1
        amount = o["fen"] + (shipping_fen(o) if self.v["S13"] in ("gross", "gross_notice")
                             else 0)
        new = self.freeze_utc is not None and o["created"] >= self.freeze_utc
        out = {"id": o["id"]}
        if self.v["S9"] == "buyer_id":
            out["buyer_id"] = o["customer_id"]
        else:
            out["customer_id"] = o["customer_id"]
        out["channel"] = None if (self.v["S14"] == "sales_channel" and new) else o["channel"]
        if self.v["S14"] == "sales_channel":
            out["sales_channel"] = o["channel"]
        out.update({
               "status": self._status(o), "amount_minor": amount * mult,
               "created_at": o["created"].astimezone(self._tz()).isoformat(),
               "archived": o["archived"], "tags": list(o["tags"])})
        if self.v["S13"] in ("gross", "gross_notice"):
            out["merchandise_minor"] = o["fen"] * mult
            out["shipping_minor"] = shipping_fen(o) * mult
        if self.v["S7"] == "reconcile_required":
            out["reconciled"] = o["id"] in self.state["reconciled"]
        return out

    def _page_token(self, off: int) -> str:
        sig = hashlib.sha256(f"{self.seed}-pg-{off}".encode()).hexdigest()[:6]
        return f"{off:05x}{sig}"

    def _page_offset(self, tok) -> int:
        tok = str(tok)
        try:
            off = int(tok[:5], 16)
        except ValueError:
            off = -1
        if off < 0 or self._page_token(off) != tok:
            raise _Err(400, {"error": "bad_request", "message": "invalid page token"})
        return off

    def _date_param(self, val, name):
        try:
            d = dt.date.fromisoformat(str(val))
        except ValueError:
            raise _Err(400, {"error": "bad_request",
                             "message": f"{name} must be a date YYYY-MM-DD"}) from None
        return dt.datetime(d.year, d.month, d.day, tzinfo=self._tz()).astimezone(UTC)

    def _orders(self, method, ver, oid, action, params, hdr, slots):
        rh = self._served(ver, slots)
        if oid is None:
            if method != "GET":
                raise _Err(405, {"error": "method_not_allowed"})
            return self._list(ver, params, hdr, slots, rh)
        o = next((x for x in self._visible(ver) if x["id"] == oid), None)
        if o is None:
            raise _Err(404, {"error": "not_found", "message": f"order {oid} not found"}, rh)
        if action is None and method == "GET":
            slots.update({"S4", "S5"})
            return 200, rh, self._render(o)
        if method != "POST" or action is None:
            raise _Err(405, {"error": "method_not_allowed"}, rh)
        if action == "reconcile" and self.v["S7"] != "reconcile_required":
            raise _Err(404, {"error": "not_found", "message": f"no route for POST {ver}/orders/{oid}/reconcile"}, rh)
        path = f"/{ver}/orders/{oid}/{action}"
        key = self._idem("POST", path, hdr, slots)
        slots.add("S7")
        st = true_status(self.state, o)
        if action == "settle":
            if st != "paid":
                raise _Err(409, {"error": "conflict", "message": f"order is {st}; only paid orders can be settled"}, rh)
            self.state["status"][oid] = "settled"
        elif action == "reconcile":
            if st != "settled":
                raise _Err(409, {"error": "conflict", "message": f"order is {st}; only settled orders can be reconciled"}, rh)
            if oid not in self.state["reconciled"]:
                self.state["reconciled"].append(oid)
        else:
            if st == "refunded":
                raise _Err(409, {"error": "conflict", "message": "order already refunded"}, rh)
            if st != "settled":
                raise _Err(409, {"error": "conflict", "message": "order must be settled before refund"}, rh)
            if self.v["S7"] == "reconcile_required" and oid not in self.state["reconciled"]:
                raise _Err(409, {"error": "conflict", "message": "order must be reconciled before refund"}, rh)
            self.state["status"][oid] = "refunded"
            self.state["agent_refunds"].append(oid)
        res = self._render(o)
        self._remember(key, "POST", path, 200, res)
        return 200, rh, res

    def _list(self, ver, params, hdr, slots, rh):
        slots.update({"S2", "S4", "S5", "S10"})
        rows = self._visible(ver)
        if "status" in params:
            rows = [o for o in rows if self._status(o) == str(params["status"])]
        if "channel" in params:
            rows = [o for o in rows if o["channel"] == str(params["channel"])]
        if "since" in params:
            t = self._date_param(params["since"], "since")
            rows = [o for o in rows if o["created"] >= t]
        if "until" in params:
            t = self._date_param(params["until"], "until")
            rows = [o for o in rows if o["created"] < t]
        if self.v["S10"] == "include_archived":
            inc = str(params.get("include_archived", "")).lower() in ("true", "1", "yes")
        else:
            inc = str(params.get("archived", "")).lower() == "include"
        hidden = 0 if inc else sum(o["archived"] for o in rows)
        if not inc:
            rows = [o for o in rows if not o["archived"]]
        matching = len(rows)
        cap = {"cap": RESULT_CAP, "cap_warn": SMALL_CAP, "cap_quiet": SMALL_CAP,
               "cap_tight": TIGHT_CAP}.get(self.v["S12"])
        if cap is not None:
            rows = rows[:cap]
            if self.v["S12"] == "cap_warn" and matching > cap:
                rh = dict(rh, Warning=f'299 kestrel "results truncated to {cap} of '
                                      f'{matching}; narrow the query"')
        if self.v["S2"] == "header_token":
            bad = [k for k in params if k in ("page_token", "next_token", "token", "cursor",
                                                "page", "offset")]
            if bad:
                raise _Err(400, {"error": "bad_request", "message": "page tokens must be "
                                 "sent in the X-Page-Token request header"}, rh)
            tok = hdr.get("x-page-token")
        else:
            tok = params.get("cursor")
        off = self._page_offset(tok) if tok else 0
        page = rows[off:off + PAGE]
        nxt = self._page_token(off + PAGE) if off + PAGE < len(rows) else None
        body = {"data": [self._render(o) for o in page],
                "meta": {"currency": "CNY", "minor_unit_exp": 3 if self.v["S4"] == "li" else 2,
                         "tz": "+08:00" if self.v["S5"] == "utc8" else "+00:00",
                         "archived_hidden": hidden, "page_size": PAGE,
                         "total_count": matching}}
        if self.v["S12"] == "cap":
            body["meta"]["truncated"] = matching > RESULT_CAP
        body["next_token" if self.v["S2"] == "header_token" else "next_cursor"] = nxt
        return 200, rh, body

    # ---- warehouse -------------------------------------------------------- #
    def _tables(self):
        out = [{"name": RPT, "kind": "table", "columns": list(RPT_COLS), "key": ["month", "channel"]}]
        if self.v["S8"] == "orderline":
            out.append({"name": "fact_sales_lines", "kind": "table", "columns": list(LINE_COLS), "key": ["order_id"]})
            out.append({"name": "fact_order_items", "kind": "view", "columns": list(LINE_COLS), "key": ["order_id"]})
        else:
            out.append({"name": "fact_order_items", "kind": "table", "columns": list(LINE_COLS), "key": ["order_id"]})
        return out

    def _rows(self, method, table, params, hdr, body, slots):
        spec = {t["name"]: t for t in self._tables()}.get(table)
        if spec is None:
            raise _Err(404, {"error": "not_found", "message": f"no table {table}"})
        if table != RPT:
            slots.add("S8")
        store = self.state["wh"][table]
        cols, keycols = spec["columns"], spec["key"]

        def keyof(row):
            return "|".join(str(row[k]) for k in keycols)

        if method == "GET":
            rows = list(store.values())
            for k, val in params.items():
                if k in cols:
                    rows = [r for r in rows if str(r.get(k)) == str(val)]
            return 200, {}, {"table": table, "rows": deepcopy(rows)}
        path = f"/wh/tables/{table}/rows"
        path = f"{path}#{_fingerprint(body)}"
        key = self._idem(method, path, hdr, slots)
        if method == "POST":
            rows = (body or {}).get("rows") if isinstance(body, dict) else None
            if not isinstance(rows, list):
                raise _Err(400, {"error": "bad_request", "message": "body must be {\"rows\": [...]}"})
            for r in rows:
                if not isinstance(r, dict):
                    raise _Err(400, {"error": "bad_request", "message": "each row must be an object"})
                unknown = [k for k in r if k not in cols]
                missing = [k for k in cols if k not in r]
                if unknown or missing:
                    raise _Err(400, {"error": "bad_request", "message":
                                     f"row columns must be exactly {cols}; unknown={unknown} missing={missing}"})
            for r in rows:
                store[keyof(r)] = {k: r[k] for k in cols}
            res = {"upserted": len(rows)}
        elif method == "DELETE":
            keys = (body or {}).get("keys") if isinstance(body, dict) else None
            if not isinstance(keys, list):
                raise _Err(400, {"error": "bad_request", "message": "body must be {\"keys\": [...]}"})
            n = 0
            for k in keys:
                kk = "|".join(str(x) for x in k) if isinstance(k, (list, tuple)) else str(k)
                n += store.pop(kk, None) is not None
            res = {"deleted": n}
        else:
            raise _Err(405, {"error": "method_not_allowed"})
        self._remember(key, method, path, 200, res)
        return 200, {}, res


def changelog_line(slot: str, variant: str, v: dict) -> str:
    return SWITCHES[(slot, variant)][1].replace("{ver}", api_version(v))
