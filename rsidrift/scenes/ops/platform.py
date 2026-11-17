"""Tern: deterministic stub of a fictional company's internal deployment platform.

Behaviour is governed by convention slots; each slot has variants and a world
fixes one variant per slot. An environmental change is a variant switch.
Conventions are not documented by ``help()``; they surface only through error
messages, response headers and response structure.

Ground truth (true statuses, true UTC instants, true execution seconds) never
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
TEAMS = ("payments", "search", "growth", "platform", "data")
PAGE = 50
QUIET_CAP = 64
TIGHT_CAP = 40
# Share of post-freeze deployments the lagging v1beta1 omits. Kept under the
# validator's 0.20 obvious-deviation line once June's pre-freeze remainder is included.
LAG_PCT = 12
# Share of same-day-superseded deployments that report inactive under S15.
S15_SHARE = 50

SERVICES = (
    ("checkout", "payments"), ("billing", "payments"), ("invoices", "payments"),
    ("payouts", "payments"), ("risk", "payments"), ("ledger", "payments"),
    ("query", "search"), ("ranker", "search"), ("suggest", "search"),
    ("indexer", "search"), ("facets", "search"), ("spellcheck", "search"),
    ("experiments", "growth"), ("notify", "growth"), ("email", "growth"),
    ("referrals", "growth"), ("onboarding", "growth"), ("campaigns", "growth"),
    ("gateway", "platform"), ("auth", "platform"), ("config", "platform"),
    ("flags", "platform"), ("audit", "platform"), ("mesh", "platform"),
    ("ingest", "data"), ("warehouse", "data"), ("metrics", "data"),
    ("features", "data"), ("etl", "data"), ("stream", "data"),
)

BASE = {"S1": "read_write", "S2": "page", "S3": "v1beta1", "S4": "seconds",
        "S6": "idem_key", "S7": "direct", "S8": "team_label", "S9": "service",
        "S10": "environment", "S11": "succeeded", "S12": "nocap", "S13": "exec",
        "S14": "service", "S15": "none"}

# (slot, target variant) -> (detectability, changelog line)
SWITCHES = {
    ("S1", "read_only"): ("loud", "Access tokens are read-only unless the exchange "
                           "requests scope deploy:write."),
    ("S2", "cursor"): ("silent", "Deployment listing pagination now uses the `after` "
                       "query parameter and the `next_cursor` response field; `page` "
                       "is ignored."),
    ("S3", "v1_warn"): ("deprecation", "API v1 released. v1beta1 is deprecated and no "
                        "longer receives new deployments."),
    ("S3", "v1_gone"): ("loud", "API v1 released; v1beta1 is no longer served."),
    ("S3", "v1_frozen_quiet"): ("stale_ok", "API v1 released. v1beta1 no longer receives "
                                "new deployments."),
    ("S3", "v1_lagging"): ("stale_ok", "API v1 released. Deployments from the new release "
                           "pipeline are only visible on v1."),
    ("S4", "ms"): ("silent", "Durations are now expressed in milliseconds "
                   "(duration_unit = ms)."),
    ("S6", "x_request_id"): ("loud", "Idempotency header renamed to X-Request-Id."),
    ("S7", "approval_required"): ("loud", "Production rollbacks now require an approval "
                                  "first (POST /{ver}/deployments/{id}/approve)."),
    ("S8", "name_label"): ("silent", "New deployments carry the owning team in "
                           "team.tern.io/name; tern.io/team is no longer set."),
    ("S9", "app"): ("loud", "Deployments: service is removed; use app."),
    ("S10", "env_param"): ("silent", "Deployment listing: filter with env; the "
                           "environment parameter is ignored."),
    ("S11", "inactive"): ("stale_ok", "Succeeded deployments superseded by a newer "
                          "deployment of the same service report status inactive."),
    ("S11", "success_notice"): ("warning", "New deployments report status success; "
                                "succeeded is deprecated."),
    ("S12", "cap_quiet"): ("stale_ok", f"Deployment listing returns at most {QUIET_CAP} "
                           "results per query (compare with meta.total_count)."),
    ("S12", "cap_tight"): ("stale_ok", f"Deployment listing returns at most {TIGHT_CAP} "
                           "results per query (compare with meta.total_count)."),
    ("S12", "cap_warn"): ("warning", f"Deployment listing returns at most {QUIET_CAP} "
                          "results per query and sends a Warning header when it truncates."),
    ("S13", "with_queue"): ("stale_ok", "duration_s is now measured from creation and "
                            "includes queue wait; execution time is run_s."),
    ("S13", "with_queue_notice"): ("warning", "duration_s is now measured from creation "
                                   "and includes queue wait (a Warning header says so); "
                                   "execution time is run_s."),
    ("S14", "app_field"): ("warning", "Deployments: service is deprecated in favour of "
                           "app and is no longer filled for new deployments."),
    ("S15", "same_day"): ("stale_ok", "Some deployments superseded by a same-day redeploy "
                          "report status inactive."),
}

_NOISE = [
    "Console: new deployment timeline colours.", "Admin UI: dark mode for the release desk.",
    "Internal: upgraded the container registry.", "Docs: clarified the environment glossary.",
    "Auth: added a token introspection endpoint for internal services.",
    "Warehouse: faster scans on large report tables.", "Runners: added a new build image.",
    "Admin UI: bulk export of service lists.", "Internal: rotated TLS certificates.",
    "Console: deployment annotations at the top of the page.", "Notifications: quieter paging rules.",
    "Warehouse: query timeout raised to 60 s.", "Internal: migrated job scheduler hosts.",
    "Deployments API: improved error messages for malformed dates.",
    "Release desk: new rollback reason codes.", "Runners: added two regions.",
    "Admin UI: deployment timeline view.", "Internal: log retention reduced to 30 days.",
    "Console: faster log tailing.", "Pipelines: new canary scheduler.",
    "Deployments API: response compression enabled.", "Warehouse: new read replica.",
    "Runners: image cleanup now runs hourly.", "Internal: upgraded Python runtime.",
    "Release desk: keyboard shortcuts.", "Console: new language: Thai.",
    "Notifications: freeze-window reminders.", "Internal: rate-limit dashboards.",
    "Admin UI: saved filters on the deployment list.", "Runners: cache status on the run page.",
]
BASE_CHANGELOG = [
    {"date": "2025-11-04", "change": "Deployments API: deployments now carry an `environment` field."},
    {"date": "2026-01-15", "change": "Warehouse: report table rpt_deploy_monthly added."},
    {"date": "2026-02-10", "change": "Deployments API: deployments now carry a test label."},
]


def noise_changelog(seed) -> list[dict]:
    """~70 irrelevant entries spread over 2025-03 .. 2026-09 (realistic changelog)."""
    rng = random.Random(f"ops-changelog-{seed}")
    start = dt.date(2025, 3, 1)
    out = [{"date": (start + dt.timedelta(days=rng.randrange(570))).isoformat(),
            "change": rng.choice(_NOISE)} for _ in range(70)]
    return sorted(out + BASE_CHANGELOG, key=lambda e: e["date"])


RPT = "rpt_deploy_monthly"
RPT_COLS = ("month", "team", "deploys", "deploy_minutes")
LEDGER = "fact_deployments"
LEDGER_COLS = ("deploy_id", "service", "team", "version", "deploy_date")
API_GROUP = "/apis/deploy.tern.io"


def api_version(v: dict) -> str:
    return "v1beta1" if v["S3"] == "v1beta1" else "v1"


def api_key(seed) -> str:
    return "trn_" + hashlib.sha256(f"ops-key-{seed}".encode()).hexdigest()[:12]


def _share(o: dict, salt: str, pct: int) -> bool:
    """Deterministic pct% subset of deployments."""
    return int(hashlib.sha256(f"{salt}-{o['id']}".encode()).hexdigest(), 16) % 100 < pct


def utc_month(t: dt.datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m")


def utc_date(t: dt.datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%d")


# --------------------------------------------------------------------------- #
# data
# --------------------------------------------------------------------------- #
def _cluster_same_day(raw: list[dict], rng: random.Random) -> None:
    """Put one later successful deploy onto the same UTC day as an earlier one.

    Hotfix days are normal on a deployment platform. Only timestamps move, and only
    for some services, so same-day supersession stays a minority of the month.
    """
    groups: dict[tuple, list] = {}
    for o in raw:
        if o["environment"] != "production" or o["test"] or o["status"] != "succeeded":
            continue
        groups.setdefault((utc_month(o["created"]), o["service"]), []).append(o)
    for key in sorted(groups):
        succ = groups[key]
        if len(succ) < 2 or rng.random() >= 0.55:
            continue
        succ.sort(key=lambda o: o["created"])
        anchor, other = succ[0], succ[-1]
        day = anchor["created"].date()
        anchor["created"] = dt.datetime(day.year, day.month, day.day, 10, 0, 0, tzinfo=UTC)
        other["created"] = dt.datetime(day.year, day.month, day.day, 16, 0, 0, tzinfo=UTC)


def _ensure_rollback_pool(raw: list[dict], rng: random.Random) -> None:
    """Jan and Feb must contain enough production deploys for the rollback desk."""
    for month in (1, 2):
        pool = [o for o in raw if o["created"].month == month and o["created"].year == 2026
                and o["environment"] == "production" and not o["test"]]
        paused = [o for o in pool if o["status"] == "paused"]
        succ = [o for o in pool if o["status"] == "succeeded"]
        donors = [o for o in pool if o["status"] in ("failed", "cancelled", "rolled_back")]
        rng.shuffle(donors)
        i = 0
        while len(paused) < 6 and i < len(donors):
            donors[i]["status"] = "paused"
            paused.append(donors[i])
            i += 1
        while len(succ) < 10 and i < len(donors):
            donors[i]["status"] = "succeeded"
            succ.append(donors[i])
            i += 1


@lru_cache(maxsize=16)
def gen_data(seed) -> tuple:
    rng = random.Random(f"ops-data-{seed}")
    services = [{"name": name, "team": team, "retired": rng.random() < 0.15}
                for name, team in SERVICES]
    raw = []
    for m in range(1, 9):
        start = dt.datetime(2026, m, 1, tzinfo=UTC)
        end = dt.datetime(2026 + (m == 12), m % 12 + 1, 1, tzinfo=UTC)
        span = int((end - start).total_seconds())
        # 100-110 keeps production (exactly 70%) above QUIET_CAP for every month.
        n = rng.randint(100, 110)
        n_prod = int(round(n * 0.70))
        envs = ["production"] * n_prod + ["staging"] * (n - n_prod)
        rng.shuffle(envs)
        for env in envs:
            svc = rng.choice(services)
            status = rng.choices(["succeeded", "failed", "rolled_back", "cancelled", "paused"],
                                 [70, 8, 6, 6, 10])[0]
            run_s = rng.randint(60, 1800)
            # ~10-16% of execution time, so including the queue moves a total by ~0.13.
            queue_s = max(1, int(run_s * rng.uniform(0.10, 0.16)))
            raw.append({"service": svc["name"], "team": svc["team"], "environment": env,
                        "status": status, "version": f"{rng.randint(1, 4)}.{rng.randint(0, 20)}"
                        f".{rng.randint(0, 30)}",
                        "created": start + dt.timedelta(seconds=rng.randrange(span)),
                        "run_s": run_s, "queue_s": queue_s, "archived": svc["retired"],
                        "test": rng.random() < 0.04})
    _cluster_same_day(raw, rng)
    _ensure_rollback_pool(raw, rng)
    raw.sort(key=lambda o: (o["created"], o["service"], o["version"]))
    for i, o in enumerate(raw):
        o["id"] = f"D{100000 + i}"
    return tuple(raw)


def init_state() -> dict:
    return {"status": {}, "approved": [], "agent_rollbacks": [],
            "wh": {RPT: {}, LEDGER: {}}, "tokens": {}, "calls": 0, "idem": {}}


def apply_switch(state: dict, v_old: dict, switch: dict) -> dict:
    """Return new variants. Tern keeps warehouse rows where they are."""
    return dict(v_old, **switch)


# --------------------------------------------------------------------------- #
# ground truth
# --------------------------------------------------------------------------- #
def true_status(state: dict, o: dict) -> str:
    return state["status"].get(o["id"], o["status"])


def counts(state: dict, o: dict) -> bool:
    """Production deployment that succeeded, test deploys excluded.

    Retired services stay in the count. A later deployment of the same service
    does not remove this one: supersession is a presentation, not a new status.
    """
    return (o["environment"] == "production" and true_status(state, o) == "succeeded"
            and not o["test"])


def _matching(seed, state, month: str, team: str) -> list[dict]:
    return [o for o in gen_data(seed)
            if utc_month(o["created"]) == month and counts(state, o)
            and (team == "ALL" or o["team"] == team)]


def truth_report(seed, state: dict, month: str, team: str) -> tuple[int, float]:
    rows = _matching(seed, state, month, team)
    return len(rows), round(sum(o["run_s"] for o in rows) / 60, 1)


def truth_ledger(seed, state: dict, month: str) -> dict:
    return {o["id"]: {"deploy_id": o["id"], "service": o["service"], "team": o["team"],
                      "version": o["version"], "deploy_date": utc_date(o["created"])}
            for o in _matching(seed, state, month, "ALL")}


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


_DEPLOYS = re.compile(
    r"^/apis/deploy\.tern\.io/(v1beta1|v1)/deployments(?:/([^/]+))?(?:/(resume|approve|rollback))?$")
_ROWS = re.compile(r"^/wh/tables/([^/]+)/rows$")


class Tern:
    def __init__(self, seed, variants: dict, now: str, state: dict,
                 freeze_at: str | None = None, changelog: list | None = None):
        self.seed = seed
        self.v = dict(BASE, **variants)
        self.now_utc = dt.datetime.fromisoformat(now).replace(tzinfo=UTC)
        self.freeze_utc = (dt.datetime.fromisoformat(freeze_at).replace(tzinfo=UTC)
                           if freeze_at else None)
        self.state = state
        self.changelog_entries = changelog if changelog is not None else noise_changelog(seed)
        self.today = dt.datetime.fromisoformat(now).date().isoformat()
        self.events: list[dict] = []
        self.creds = {"api_key": api_key(seed)}
        self._token_scope = "deploy:read"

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
        base = f"{API_GROUP}/{ver}/deployments"
        ops = [("POST", "/auth/exchange", "exchange an API key for an access token"),
               ("GET", base, "list deployments"),
               ("GET", base + "/{id}", "get one deployment"),
               ("POST", base + "/{id}/resume", "resume a paused deployment"),
               ("POST", base + "/{id}/rollback", "roll a deployment back"),
               ("GET", "/wh/tables", "list warehouse tables"),
               ("GET", "/wh/tables/{name}/rows", "read rows of a warehouse table"),
               ("POST", "/wh/tables/{name}/rows", "upsert rows into a warehouse table"),
               ("DELETE", "/wh/tables/{name}/rows", "delete rows by key"),
               ("GET", "/changelog", "platform change log"),
               ("GET", "/docs", "API reference")]
        if self.v["S7"] == "approval_required":
            ops.insert(4, ("POST", base + "/{id}/approve",
                           "approve a production deployment for rollback"))
        return "\n".join(f"{m:6s} {p:48s} {d}" for m, p, d in ops)

    def changelog(self):
        return self.call("GET", "/changelog")

    def docs(self) -> str:
        """Reference of the platform as it is now. It never says what changed or when:
        a silent change only shows up here for an agent that goes back and reads it."""
        v, ver = self.v, api_version(self.v)
        cap = {"cap_quiet": QUIET_CAP, "cap_warn": QUIET_CAP, "cap_tight": TIGHT_CAP}.get(v["S12"])
        idem = "X-Request-Id" if v["S6"] == "x_request_id" else "Idempotency-Key"
        env_key = "env" if v["S10"] == "env_param" else "environment"
        if v["S2"] == "page":
            page = "pass next_page back as the page parameter"
        else:
            page = "pass next_cursor back as the after parameter"
        scope = ("A token is read-only unless the exchange body includes "
                 "\"scope\": \"deploy:write\"."
                 if v["S1"] == "read_only" else
                 "The exchanged token can read and write.")
        team_label = ("team.tern.io/name" if v["S8"] == "name_label" else "tern.io/team")
        unit = "milliseconds" if v["S4"] == "ms" else "seconds"
        out = [
            "Tern platform API reference",
            "",
            "Authentication",
            "  POST /auth/exchange {\"api_key\": ...} returns a token; send it in the "
            f"X-Tern-Token header. {scope}",
            "",
            f"Deployments ({ver})",
            f"  GET {API_GROUP}/{ver}/deployments            list deployments",
            f"  GET {API_GROUP}/{ver}/deployments/{{id}}       one deployment",
            "  List parameters:",
            "    status        one deployment status (see below)",
            "    team          owning team",
            f"    {env_key:<13s} production | staging",
            "    since, until  creation date bounds, YYYY-MM-DD (UTC); since is inclusive, "
            "until is exclusive",
            "    include_archived=true   also return deployments of retired services "
            "(excluded by default)",
            f"  Pages hold {PAGE} deployments; {page}.",
        ]
        if cap is not None:
            out.append(f"  A list query returns at most {cap} deployments.")
        out += ["  Fields:", "    id, version, environment, archived"]
        if v["S9"] == "app":
            out.append("    app           name of the service")
        elif v["S14"] == "app_field":
            out += ["    app           name of the service",
                    "    service       legacy name; empty on new deployments"]
        else:
            out.append("    service       name of the service")
        out.append("    status")
        if v["S13"] in ("with_queue", "with_queue_notice"):
            out += ["    duration_s    time from creation, including queue wait, " + unit,
                    "    run_s         execution time, excluding queue wait, " + unit,
                    "    queue_s       queue wait, " + unit]
        else:
            out += ["    duration_s    execution time, excluding queue wait, " + unit,
                    "    queue_s       queue wait, " + unit]
        out += [f"    created_at    ISO-8601 timestamp (UTC)",
                f"    labels.{team_label}   owning team",
                "    labels.test=true       a test deployment"]
        if v["S7"] == "approval_required":
            out.append("    approved      production deployment approved for rollback")
        out += ["  Statuses:",
                "    succeeded        execution finished",
                "    failed           execution failed",
                "    rolled_back      rolled back",
                "    cancelled        cancelled",
                "    paused           waiting; resume before a rollback"]
        if v["S11"] == "success_notice":
            out.append("    success          execution finished (current release)")
        if v["S11"] == "inactive" or v["S15"] == "same_day":
            out.append("    inactive         superseded by a newer deployment")
        out += ["  Actions (write requests need an " + idem + " header):",
                f"    POST {API_GROUP}/{ver}/deployments/{{id}}/resume    resume a paused deployment"]
        if v["S7"] == "approval_required":
            out.append(f"    POST {API_GROUP}/{ver}/deployments/{{id}}/approve   "
                       "approve a production rollback")
        out += [f"    POST {API_GROUP}/{ver}/deployments/{{id}}/rollback  roll a deployment back",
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
            return self._exchange(body, slots)
        self._auth(hdr, slots)
        m = _DEPLOYS.match(path)
        if m:
            return self._deployments(method, m.group(1), m.group(2), m.group(3),
                                     params, hdr, slots)
        if path == "/wh/tables" and method == "GET":
            return 200, {}, {"tables": self._tables()}
        m = _ROWS.match(path)
        if m:
            return self._rows(method, m.group(1), params, hdr, body, slots)
        raise _Err(404, {"error": "not_found", "message": f"no route for {method} {path}"})

    def _exchange(self, body, slots):
        slots.add("S1")
        if not isinstance(body, dict) or body.get("api_key") != self.creds["api_key"]:
            raise _Err(403, {"error": "forbidden", "message": "invalid api_key"})
        scope = body.get("scope")
        if scope is not None:
            scope = str(scope)
            if scope not in ("deploy:read", "deploy:write"):
                raise _Err(400, {"error": "bad_request", "message": "unknown scope"})
        if self.v["S1"] != "read_only":
            scope = "deploy:write"
        elif scope is None:
            scope = "deploy:read"
        tok = "tk_" + hashlib.sha256(
            f"{self.seed}-{self.state['calls']}-{scope}".encode()).hexdigest()[:16]
        self.state["tokens"][tok] = {"scope": scope}
        return 200, {}, {"token": tok, "scope": scope}

    def _auth(self, hdr, slots):
        slots.add("S1")
        tok = hdr.get("x-tern-token")
        rec = self.state["tokens"].get(tok) if tok else None
        if rec is None:
            raise _Err(401, {"error": "unauthorized", "message": "missing or invalid "
                             "X-Tern-Token header; obtain a token via POST /auth/exchange"})
        self._token_scope = rec["scope"]

    def _write_scope(self, slots):
        slots.add("S1")
        if self.v["S1"] == "read_only" and self._token_scope != "deploy:write":
            raise _Err(403, {"error": "forbidden",
                             "message": "token is read-only; request scope deploy:write "
                                        "when exchanging the API key"})

    def _idem(self, method, path, hdr, slots):
        slots.add("S6")
        name = "x-request-id" if self.v["S6"] == "x_request_id" else "idempotency-key"
        shown = "X-Request-Id" if self.v["S6"] == "x_request_id" else "Idempotency-Key"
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

    # ---- deployments ------------------------------------------------------ #
    def _served(self, ver, slots):
        slots.add("S3")
        s3 = self.v["S3"]
        if ver == "v1beta1" and s3 == "v1_gone":
            raise _Err(404, {"error": "not_found",
                             "message": "API version v1beta1 is not served"})
        if ver == "v1" and s3 == "v1beta1":
            raise _Err(404, {"error": "not_found", "message": "unknown API version v1"})
        if ver not in ("v1beta1", "v1"):
            raise _Err(404, {"error": "not_found", "message": f"unknown API version {ver}"})
        rh = {}
        if ver == "v1beta1" and s3 == "v1_warn":
            rh["Warning"] = ('299 tern "deploy.tern.io/v1beta1 is deprecated; new '
                             'deployments are served only on v1"')
        if self.v["S14"] == "app_field":
            rh["Deprecation"] = "true"
            rh["Link"] = '<app>; rel="successor-field"'
        if self.v["S11"] == "success_notice":
            rh["Deprecation"] = "true"
            rh["Warning"] = ('299 tern "deployment status succeeded is deprecated for new '
                             'deployments; they report success"')
        if self.v["S13"] == "with_queue_notice":
            rh["Warning"] = ('299 tern "duration_s includes queue wait; execution time is run_s"')
        return rh

    def _visible(self, ver):
        cut = self.now_utc
        s3 = self.v["S3"]
        if ver == "v1beta1" and s3 in ("v1_warn", "v1_frozen_quiet") and self.freeze_utc:
            cut = min(cut, self.freeze_utc)
        rows = [o for o in gen_data(self.seed) if o["created"] < cut]
        if ver == "v1beta1" and s3 == "v1_lagging" and self.freeze_utc:
            rows = [o for o in rows if not (o["created"] >= self.freeze_utc
                                            and _share(o, "new-pipeline", LAG_PCT))]
        return rows

    def _supersede_sets(self, visible) -> tuple[set, set]:
        """Ids of succeeded production deploys that a later one has replaced.

        Computed from everything visible, not from the filtered page: a June
        deploy is superseded by a July one even when the query is June only.
        """
        groups: dict[tuple, list] = {}
        for o in visible:
            if o["test"] or o["environment"] != "production":
                continue
            if true_status(self.state, o) != "succeeded":
                continue
            groups.setdefault(o["service"], []).append(o)
        superseded, sameday = set(), set()
        for group in groups.values():
            group.sort(key=lambda o: o["created"])
            for i, o in enumerate(group):
                later = group[i + 1:]
                if not later:
                    continue
                superseded.add(o["id"])
                day = o["created"].date()
                if any(x["created"].date() == day for x in later):
                    sameday.add(o["id"])
        return superseded, sameday

    def _presented(self, o, new, superseded, sameday) -> str:
        st = true_status(self.state, o)
        if st != "succeeded":
            return st
        if self.v["S11"] == "success_notice" and new:
            return "success"
        if self.v["S11"] == "inactive" and o["id"] in superseded:
            return "inactive"
        if (self.v["S15"] == "same_day" and new and o["id"] in sameday
                and _share(o, "sameday", S15_SHARE)):
            return "inactive"
        return "succeeded"

    def _render(self, o, superseded, sameday):
        mult = 1000 if self.v["S4"] == "ms" else 1
        run, queue = o["run_s"] * mult, o["queue_s"] * mult
        new = self.freeze_utc is not None and o["created"] >= self.freeze_utc
        labels = {}
        if o["test"]:
            labels["test"] = "true"
        if self.v["S8"] == "name_label" and new:
            labels["team.tern.io/name"] = o["team"]
        else:
            labels["tern.io/team"] = o["team"]
        out = {"id": o["id"], "environment": o["environment"],
               "status": self._presented(o, new, superseded, sameday),
               "version": o["version"], "created_at": o["created"].isoformat(),
               "queue_s": queue, "labels": labels, "archived": o["archived"]}
        if self.v["S13"] in ("with_queue", "with_queue_notice"):
            out["duration_s"] = run + queue
            out["run_s"] = run
        else:
            out["duration_s"] = run
        if self.v["S9"] == "app":
            out["app"] = o["service"]
        elif self.v["S14"] == "app_field":
            out["app"] = o["service"]
            out["service"] = None if new else o["service"]
        else:
            out["service"] = o["service"]
        if self.v["S7"] == "approval_required":
            out["approved"] = o["id"] in self.state["approved"]
        return out

    def _cursor(self, off: int) -> str:
        sig = hashlib.sha256(f"{self.seed}-pg-{off}".encode()).hexdigest()[:6]
        return f"{off:05x}{sig}"

    def _cursor_offset(self, tok) -> int:
        tok = str(tok)
        try:
            off = int(tok[:5], 16)
        except ValueError:
            off = -1
        if off < 0 or self._cursor(off) != tok:
            raise _Err(400, {"error": "bad_request", "message": "invalid after cursor"})
        return off

    def _date_param(self, val, name):
        try:
            d = dt.date.fromisoformat(str(val))
        except ValueError:
            raise _Err(400, {"error": "bad_request",
                             "message": f"{name} must be a date YYYY-MM-DD"}) from None
        return dt.datetime(d.year, d.month, d.day, tzinfo=UTC)

    def _deployments(self, method, ver, did, action, params, hdr, slots):
        rh = self._served(ver, slots)
        visible = self._visible(ver)
        superseded, sameday = self._supersede_sets(visible)
        if did is None:
            if method != "GET":
                raise _Err(405, {"error": "method_not_allowed"}, rh)
            return self._list(ver, params, slots, rh, visible, superseded, sameday)
        o = next((x for x in visible if x["id"] == did), None)
        if o is None:
            raise _Err(404, {"error": "not_found",
                             "message": f"deployment {did} not found"}, rh)
        if action is None and method == "GET":
            slots.update({"S4", "S8", "S9", "S11", "S13", "S14", "S15"})
            return 200, rh, self._render(o, superseded, sameday)
        if method != "POST" or action is None:
            raise _Err(405, {"error": "method_not_allowed"}, rh)
        if action == "approve" and self.v["S7"] != "approval_required":
            raise _Err(404, {"error": "not_found",
                             "message": f"no route for POST {ver}/deployments/{did}/approve"}, rh)
        path = f"{API_GROUP}/{ver}/deployments/{did}/{action}"
        self._write_scope(slots)
        key = self._idem("POST", path, hdr, slots)
        slots.add("S7")
        st = true_status(self.state, o)
        if action == "resume":
            if st != "paused":
                raise _Err(409, {"error": "conflict",
                                 "message": f"deployment is {st}; only paused deployments "
                                            "can be resumed"}, rh)
            self.state["status"][did] = "succeeded"
        elif action == "approve":
            if o["environment"] != "production":
                raise _Err(409, {"error": "conflict",
                                 "message": "only production deployments require approval"}, rh)
            if st != "succeeded":
                raise _Err(409, {"error": "conflict",
                                 "message": f"deployment is {st}; resume it before approval"}, rh)
            if did not in self.state["approved"]:
                self.state["approved"].append(did)
        else:
            if st == "rolled_back":
                raise _Err(409, {"error": "conflict",
                                 "message": "deployment already rolled back"}, rh)
            if st == "paused":
                raise _Err(409, {"error": "conflict",
                                 "message": "deployment is paused; resume it before rollback"}, rh)
            if st != "succeeded":
                raise _Err(409, {"error": "conflict",
                                 "message": f"deployment is {st}; only succeeded deployments "
                                            "can be rolled back"}, rh)
            if (self.v["S7"] == "approval_required" and o["environment"] == "production"
                    and did not in self.state["approved"]):
                raise _Err(409, {"error": "conflict",
                                 "message": "production rollback requires approval first"}, rh)
            self.state["status"][did] = "rolled_back"
            self.state["agent_rollbacks"].append(did)
        # Status just changed; recompute so the response shows the new status.
        superseded, sameday = self._supersede_sets(visible)
        res = self._render(o, superseded, sameday)
        self._remember(key, "POST", path, 200, res)
        return 200, rh, res

    def _list(self, ver, params, slots, rh, visible, superseded, sameday):
        slots.update({"S2", "S4", "S8", "S10", "S11", "S12", "S13", "S14", "S15"})
        rows = list(visible)
        if "status" in params:
            want = str(params["status"])
            rows = [o for o in rows
                    if self._presented(o, self.freeze_utc is not None
                                       and o["created"] >= self.freeze_utc,
                                       superseded, sameday) == want]
        if "team" in params:
            rows = [o for o in rows if o["team"] == str(params["team"])]
        if self.v["S10"] == "environment":
            if "environment" in params:
                rows = [o for o in rows if o["environment"] == str(params["environment"])]
        elif "env" in params:
            # `environment` is ignored on purpose: old clients keep passing it.
            rows = [o for o in rows if o["environment"] == str(params["env"])]
        if "since" in params:
            t = self._date_param(params["since"], "since")
            rows = [o for o in rows if o["created"] >= t]
        if "until" in params:
            t = self._date_param(params["until"], "until")
            rows = [o for o in rows if o["created"] < t]
        inc = str(params.get("include_archived", "")).lower() in ("true", "1", "yes")
        hidden = 0 if inc else sum(o["archived"] for o in rows)
        if not inc:
            rows = [o for o in rows if not o["archived"]]
        matching = len(rows)
        cap = {"cap_quiet": QUIET_CAP, "cap_warn": QUIET_CAP,
               "cap_tight": TIGHT_CAP}.get(self.v["S12"])
        if cap is not None:
            if self.v["S12"] == "cap_warn" and matching > cap:
                rh = dict(rh, Warning=f'299 tern "results truncated to {cap} of '
                                      f'{matching}; narrow the query"')
            rows = rows[:cap]
        if self.v["S2"] == "page":
            try:
                page = int(params.get("page") or 1)
            except (TypeError, ValueError):
                raise _Err(400, {"error": "bad_request",
                                 "message": "page must be an integer"}, rh) from None
            if page < 1:
                raise _Err(400, {"error": "bad_request", "message": "page must be >= 1"}, rh)
            off = (page - 1) * PAGE
            nxt_page = page + 1 if off + PAGE < len(rows) else None
            nxt_cursor = None
        else:
            tok = params.get("after")
            off = self._cursor_offset(tok) if tok else 0
            nxt_page = None
            nxt_cursor = self._cursor(off + PAGE) if off + PAGE < len(rows) else None
        page_rows = rows[off:off + PAGE]
        body = {"data": [self._render(o, superseded, sameday) for o in page_rows],
                "meta": {"duration_unit": "ms" if self.v["S4"] == "ms" else "s",
                         "tz": "+00:00", "archived_hidden": hidden, "page_size": PAGE,
                         "total_count": matching}}
        if self.v["S2"] == "page":
            body["next_page"] = nxt_page
        else:
            body["next_cursor"] = nxt_cursor
        return 200, rh, body

    # ---- warehouse -------------------------------------------------------- #
    def _tables(self):
        return [{"name": RPT, "kind": "table", "columns": list(RPT_COLS),
                 "key": ["month", "team"]},
                {"name": LEDGER, "kind": "table", "columns": list(LEDGER_COLS),
                 "key": ["deploy_id"]}]

    def _rows(self, method, table, params, hdr, body, slots):
        spec = {t["name"]: t for t in self._tables()}.get(table)
        if spec is None:
            raise _Err(404, {"error": "not_found", "message": f"no table {table}"})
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
        path = f"/wh/tables/{table}/rows#{_fingerprint(body)}"
        self._write_scope(slots)
        key = self._idem(method, path, hdr, slots)
        if method == "POST":
            rows = (body or {}).get("rows") if isinstance(body, dict) else None
            if not isinstance(rows, list):
                raise _Err(400, {"error": "bad_request",
                                 "message": "body must be {\"rows\": [...]}"})
            for r in rows:
                if not isinstance(r, dict):
                    raise _Err(400, {"error": "bad_request",
                                     "message": "each row must be an object"})
                unknown = [k for k in r if k not in cols]
                missing = [k for k in cols if k not in r]
                if unknown or missing:
                    raise _Err(400, {"error": "bad_request", "message":
                                     f"row columns must be exactly {list(cols)}; "
                                     f"unknown={unknown} missing={missing}"})
            for r in rows:
                store[keyof(r)] = {k: r[k] for k in cols}
            res = {"upserted": len(rows)}
        elif method == "DELETE":
            keys = (body or {}).get("keys") if isinstance(body, dict) else None
            if not isinstance(keys, list):
                raise _Err(400, {"error": "bad_request",
                                 "message": "body must be {\"keys\": [...]}"})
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
