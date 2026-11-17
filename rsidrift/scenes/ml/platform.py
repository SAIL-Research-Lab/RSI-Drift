"""Larch: deterministic stub of Fernwood's internal ML pipeline platform.

Modelled on Apache Airflow (runs, data intervals, REST) and MLflow (metrics,
model registry). Behaviour is governed by convention slots; each slot has
variants and a world fixes one variant per slot. An environmental change is a
variant switch. Conventions are not documented by ``help()``; they surface
only through error messages, response headers and response structure.

Ground truth (true interval starts, durations in seconds, run types, statuses,
metric values) never depends on variants: the verifier computes it with
``truth_*`` below.
"""
from __future__ import annotations

import calendar
import datetime as dt
import hashlib
import inspect
import json
import random
import re
from functools import lru_cache

UTC = dt.timezone.utc
TEAMS = ("ranking", "fraud", "forecasting", "vision", "nlp")
KINDS = ("daily", "features", "train", "finetune", "monitor")
TRAIN_KINDS = ("train", "finetune")
PAGE = 50
QUIET_CAP = 100
TIGHT_CAP = 40
# Last-day scheduled successes, one count per month. They differ so a logical-date
# shift cannot swap two equal days and leave the month unchanged.
BOUNDARY = {1: 6, 2: 7, 3: 8, 4: 9, 5: 6, 6: 8, 7: 5, 8: 9}
LAG_EVERY = 8  # about one new run in eight is hidden by the lagging v1

BASE = {"S1": "long_lived", "S2": "offset", "S3": "v1", "S4": "seconds",
        "S6": "idem_key", "S7": "execute", "S8": "val_acc", "S9": "execution_date",
        "S10": "execution_date_filter", "S11": "stage", "S12": "nocap",
        "S13": "interval_start", "S14": "filled", "S15": "dataset_triggered",
        "S16": "include_archived"}

# (slot, target variant) -> (detectability, changelog line)
SWITCHES = {
    ("S1", "short_ttl"): ("loud", "Access tokens now expire after 2 API calls."),
    ("S2", "page_token"): ("silent", "Run and model listing now pages with page_token "
                            "and next_page_token; offset is ignored."),
    ("S3", "v1_warn"): ("deprecation", "API v2 released. v1 is deprecated and no longer "
                        "receives new runs."),
    ("S3", "v1_gone"): ("loud", "API v2 released; v1 is no longer served."),
    ("S3", "v1_frozen_quiet"): ("stale_ok", "API v2 released. v1 no longer receives new "
                                "runs."),
    ("S3", "v1_lagging"): ("stale_ok", "API v2 released. Runs from the new executor are "
                           "only visible in v2."),
    ("S4", "milliseconds"): ("silent", "Run durations are now in milliseconds "
                             "(meta.duration_unit = ms)."),
    ("S6", "x_idem_key"): ("loud", "Idempotency header renamed to X-Idempotency-Key."),
    ("S7", "dry_run"): ("silent", "Clearing a run now defaults to a dry run unless "
                        "dry_run is false."),
    ("S8", "val_accuracy"): ("silent", "Training runs now log the metric val_accuracy "
                             "(val_acc is no longer written)."),
    ("S9", "removed"): ("loud", "Runs: execution_date is removed; use logical_date."),
    ("S10", "logical_date"): ("silent", "Run listing filters are logical_date_gte and "
                              "logical_date_lt; execution_date_gte and execution_date_lt "
                              "are ignored."),
    ("S11", "alias"): ("stale_ok", "New production promotions set the alias champion and "
                       "leave stage empty."),
    ("S11", "alias_notice"): ("warning", "New production promotions set the alias champion "
                              "and leave stage empty; stage is deprecated."),
    ("S12", "cap_quiet"): ("stale_ok", f"A run list returns at most {QUIET_CAP} runs "
                           "(total_entries is the full match)."),
    ("S12", "cap_tight"): ("stale_ok", f"A run list returns at most {TIGHT_CAP} runs "
                           "(total_entries is the full match)."),
    ("S12", "cap_warn"): ("warning", f"A run list returns at most {QUIET_CAP} runs and "
                          "sends a Warning header when it truncates."),
    ("S13", "run_after"): ("stale_ok", "Scheduled runs now report logical_date and "
                           "execution_date as the end of the data interval."),
    ("S13", "run_after_notice"): ("warning", "Scheduled runs now report logical_date and "
                                  "execution_date as the end of the data interval "
                                  "(a Warning header says so)."),
    ("S14", "deprecated"): ("warning", "Runs: execution_date is deprecated in favour of "
                            "logical_date and is no longer filled for new runs."),
    ("S15", "asset_triggered"): ("stale_ok", "Data-triggered runs may report run_type "
                                 "asset_triggered."),
    ("S16", "include_paused"): ("silent", "Run listing: pass include_paused=true to include "
                                "paused pipelines; include_archived is ignored."),
}

_NOISE = [
    "UI: darker grid for the pipeline console.", "Scheduler: quieter logs on the beat.",
    "Internal: rotated the metadata-db certificate.", "Docs: glossary of run states expanded.",
    "Auth: added a token introspection endpoint for internal services.",
    "Warehouse: faster scans on large ledger tables.", "Registry: model cards accept markdown.",
    "UI: bulk compare of training curves.", "Internal: moved the feature-store proxy.",
    "Pipelines: retry backoff now jitters.", "Alerts: paging policy for upstream failures.",
    "Warehouse: query timeout raised to 60 s.", "Internal: migrated the scheduler hosts.",
    "Runs API: clearer errors for malformed dates.", "Registry: new tag for shadow models.",
    "UI: duration bars on the run list.", "Internal: log retention reduced to 30 days.",
    "Pipelines: faster image pulls for trainers.", "Features: new daily snapshot dataset.",
    "Runs API: response compression enabled.", "Warehouse: new read replica.",
    "Registry: promotion audit now kept for a year.", "Internal: upgraded the Python runtime.",
    "UI: keyboard shortcuts on the repair desk.", "Pipelines: new base image for NLP.",
    "Alerts: quieter success digests.", "Internal: rate-limit dashboards.",
    "UI: saved filters on the run list.", "Features: backfill helper for late data.",
]
BASE_CHANGELOG = [
    {"date": "2025-11-04", "change": "Runs API: runs now carry a team and a pipeline id."},
    {"date": "2026-01-15", "change": "Warehouse: report table rpt_pipeline_monthly added."},
    {"date": "2026-02-10", "change": "Runs API: runs now carry tags (for example test, nightly)."},
]


def noise_changelog(seed) -> list[dict]:
    """~70 irrelevant entries spread over 2025-03 .. 2026-09."""
    rng = random.Random(f"larch-changelog-{seed}")
    start = dt.date(2025, 3, 1)
    out = [{"date": (start + dt.timedelta(days=rng.randrange(570))).isoformat(),
            "change": rng.choice(_NOISE)} for _ in range(70)]
    return sorted(out + BASE_CHANGELOG, key=lambda e: e["date"])


RPT = "rpt_pipeline_monthly"
RPT_COLS = ("month", "team", "runs", "compute_hours")
LEDGER = "fact_model_ledger"
LEDGER_COLS = ("model_version", "model", "team", "validation_accuracy", "promoted_date")


def api_version(v: dict) -> str:
    return "v1" if v["S3"] == "v1" else "v2"


def api_key(seed) -> str:
    return "larch_" + hashlib.sha256(f"larch-key-{seed}".encode()).hexdigest()[:12]


def _pipelines() -> list[dict]:
    paused = {("ranking", "monitor"), ("fraud", "monitor"), ("forecasting", "monitor")}
    out = []
    for team in TEAMS:
        for kind in KINDS:
            out.append({"id": f"{team}-{kind}", "team": team, "kind": kind,
                        "test": team == "nlp" and kind == "monitor",
                        "paused": (team, kind) in paused,
                        "training": kind in TRAIN_KINDS})
    return out


def _stripe(counts: dict, order: list[str]) -> list[str]:
    left = dict(counts)
    out = []
    while len(out) < sum(counts.values()):
        for name in order:
            if left.get(name, 0) > 0:
                out.append(name)
                left[name] -= 1
    return out


def _quota(n: int, parts: list[tuple[str, float | None]]) -> list[str]:
    counts, used = {}, 0
    for name, frac in parts[:-1]:
        k = int(round(n * frac))
        counts[name] = k
        used += k
    if used > n:
        counts[parts[0][0]] -= used - n
        used = n
    counts[parts[-1][0]] = n - used
    return _stripe(counts, [p[0] for p in parts])


def _pin_boundary(runs: list[dict], month: int) -> None:
    """Park a fixed, month-specific number of countable runs on the last day."""
    dim = calendar.monthrange(2026, month)[1]
    last = dt.datetime(2026, month, dim, tzinfo=UTC)
    pool = [r for r in runs if not r["test"] and not r["training"]]
    for r in pool[:BOUNDARY[month]]:
        r["run_type"] = "scheduled"
        r["state"] = "success"
        r["interval_start"] = last
        r["interval_end"] = last + dt.timedelta(days=1)
        r["start"] = r["interval_end"] + dt.timedelta(hours=r["hour"], minutes=r["minute"])
        r["end"] = r["start"] + dt.timedelta(seconds=r["duration_s"])


def _month(rng: random.Random, pipes: list[dict], month: int) -> list[dict]:
    # 102-110 keeps every month inside the scene's 90-110 band and strictly above
    # the quiet list cap, so that cap always drops a tail.
    n = rng.randint(102, 110)
    dim = calendar.monthrange(2026, month)[1]
    types = _quota(n, [("scheduled", 0.70), ("dataset_triggered", 0.10),
                       ("manual", 0.15), ("backfill", None)])
    states = _quota(n, [("success", 0.70), ("failed", 0.12),
                        ("upstream_failed", 0.08), ("skipped", None)])
    offset = (month * 3) % len(pipes)
    out = []
    for i in range(n):
        pipe = pipes[(i + offset) % len(pipes)]
        day = 1 + (i * dim) // n
        interval = dt.datetime(2026, month, min(day, dim), tzinfo=UTC)
        hour, minute = rng.randrange(24), rng.randrange(60)
        duration = rng.randrange(600, 7200)
        start = interval + dt.timedelta(days=1, hours=hour, minutes=minute)
        tags = ["test"] if pipe["test"] else []
        if not tags and rng.random() < 0.08:
            tags.append(rng.choice(["nightly", "canary", "hotfix"]))
        out.append({"pipeline": pipe["id"], "team": pipe["team"], "kind": pipe["kind"],
                    "test": pipe["test"], "training": pipe["training"],
                    "paused": pipe["paused"], "run_type": types[i], "state": states[i],
                    "interval_start": interval, "interval_end": interval + dt.timedelta(days=1),
                    "start": start, "end": start + dt.timedelta(seconds=duration),
                    "duration_s": duration, "hour": hour, "minute": minute,
                    "tags": tags, "upstream_run_id": None})
    _pin_boundary(out, month)
    return out


def _link_repair(runs: list[dict]) -> None:
    """Jan and Feb each get 4 clearable batches: 2 failed + 1 upstream_failed."""
    by = {}
    for r in runs:
        by.setdefault(r["interval_start"].strftime("%Y-%m"), []).append(r)
    for month in (1, 2):
        cand = [r for r in by[f"2026-{month:02d}"] if not r["test"]]
        failed, ups = cand[:8], cand[8:12]
        for r in failed:
            r["state"] = "failed"
            r["upstream_run_id"] = None
        for i, r in enumerate(ups):
            r["state"] = "upstream_failed"
            r["upstream_run_id"] = failed[i]["id"]
            r["repair_batch"] = i
            failed[i]["repair_batch"] = i
            failed[i + 4]["repair_batch"] = i


def _versions(rng: random.Random, runs: list[dict]) -> list[dict]:
    out = []
    for r in runs:
        if r["state"] != "success" or not r["training"] or r["test"]:
            continue
        acc = round(rng.uniform(0.72, 0.98), 4)
        promoted = rng.random() < 0.40
        out.append({"id": f"MV{100000 + len(out)}", "model": r["pipeline"], "team": r["team"],
                    "val_acc": acc, "promoted": promoted,
                    "promoted_at": r["end"] if promoted else None,
                    "run_id": r["id"], "start": r["start"]})
    return out


@lru_cache(maxsize=16)
def gen_data(seed) -> tuple:
    rng = random.Random(f"larch-{seed}")
    pipes = _pipelines()
    runs = []
    for month in range(1, 9):
        runs.extend(_month(rng, pipes, month))
    runs.sort(key=lambda r: (r["start"], r["pipeline"]))
    for i, r in enumerate(runs):
        r["id"] = f"R{100000 + i}"
    _link_repair(runs)
    return tuple(runs), tuple(_versions(rng, runs))


def runs_of(seed) -> tuple:
    return gen_data(seed)[0]


def versions_of(seed) -> tuple:
    return gen_data(seed)[1]


def true_state(state: dict, run: dict) -> str:
    return state["status"].get(run["id"], run["state"])


def interval_month(run: dict) -> str:
    return run["interval_start"].strftime("%Y-%m")


def reportable(run: dict) -> bool:
    """Not a test run, and not started by hand (scheduled or data-triggered)."""
    return (not run["test"]) and run["run_type"] in ("scheduled", "dataset_triggered")


def truth_report(seed, state: dict, month: str, team: str) -> tuple[int, float]:
    chosen = [r for r in runs_of(seed)
              if interval_month(r) == month and true_state(state, r) == "success"
              and reportable(r) and (team == "ALL" or r["team"] == team)]
    hours = round(sum(r["duration_s"] for r in chosen) / 3600, 2)
    return len(chosen), hours


def truth_ledger(seed, state: dict, month: str) -> dict:
    del state  # promotions are not mutable
    out = {}
    for v in versions_of(seed):
        if not v["promoted"] or v["promoted_at"].strftime("%Y-%m") != month:
            continue
        out[v["id"]] = {"model_version": v["id"], "model": v["model"], "team": v["team"],
                        "validation_accuracy": v["val_acc"],
                        "promoted_date": v["promoted_at"].strftime("%Y-%m-%d")}
    return out


def init_state() -> dict:
    return {"status": {}, "agent_clears": [], "wh": {RPT: {}, LEDGER: {}},
            "tokens": {}, "calls": 0, "idem": {}}


def apply_switch(state: dict, v_old: dict, switch: dict) -> dict:
    del state
    return dict(v_old, **switch)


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


_RUNS = re.compile(r"^/api/(v\d+)/runs(?:/([^/]+))?(?:/(clear))?$")
_VERS = re.compile(r"^/api/(v\d+)/models/versions$")
_ROWS = re.compile(r"^/wh/tables/([^/]+)/rows$")
_TRUE = {"true", "1", "yes"}


class Larch:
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
        self._lag_ids = None
        self._asset_ids = None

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
        return {"status": status, "headers": dict(rh), "body": _copy(body)}

    def help(self) -> str:
        self.events.append({"method": "HELP", "path": "", "status": 200, "slots": [],
                            "skill": _calling_skill()})
        ver = api_version(self.v)
        ops = [("POST", "/auth/exchange", "exchange an API key for an access token"),
               ("GET", f"/api/{ver}/runs", "list pipeline runs"),
               ("GET", f"/api/{ver}/runs/{{id}}", "get one pipeline run"),
               ("POST", f"/api/{ver}/runs/{{id}}/clear", "clear a run so it can be re-run"),
               ("GET", f"/api/{ver}/models/versions", "list model versions"),
               ("GET", "/wh/tables", "list warehouse tables"),
               ("GET", "/wh/tables/{name}/rows", "read rows of a warehouse table"),
               ("POST", "/wh/tables/{name}/rows", "upsert rows into a warehouse table"),
               ("DELETE", "/wh/tables/{name}/rows", "delete rows by key"),
               ("GET", "/changelog", "platform change log"),
               ("GET", "/docs", "API reference")]
        return "\n".join(f"{m:6s} {p:40s} {d}" for m, p, d in ops)

    def changelog(self):
        return self.call("GET", "/changelog")

    def docs(self) -> str:
        """Reference of the platform as it is now. It never says what changed or when."""
        v, ver = self.v, api_version(self.v)
        ttl = 2 if v["S1"] == "short_ttl" else 10000
        idem = "X-Idempotency-Key" if v["S6"] == "x_idem_key" else "Idempotency-Key"
        unit = "milliseconds" if v["S4"] == "milliseconds" else "seconds"
        cap = {"cap_quiet": QUIET_CAP, "cap_tight": TIGHT_CAP, "cap_warn": QUIET_CAP}.get(v["S12"])
        if v["S2"] == "page_token":
            page = "pass next_page_token back as the page_token parameter; offset is ignored"
        else:
            page = "pass offset and limit; the next page starts at offset + page size"
        if v["S16"] == "include_paused":
            arch = "include_paused=true"
        else:
            arch = "include_archived=true"
        date_name = "logical_date" if v["S10"] == "logical_date" else "execution_date"
        out = [
            "Larch platform API reference",
            "",
            "Authentication",
            "  POST /auth/exchange {\"api_key\": ...} returns a token; send it in the "
            f"X-Larch-Token header. A token is valid for {ttl} calls.",
            "",
            f"Runs ({ver})",
            f"  GET /api/{ver}/runs             list runs",
            f"  GET /api/{ver}/runs/{{id}}        one run",
            "  List parameters:",
            "    pipeline, team, state, run_type",
            f"    {date_name}_gte, {date_name}_lt   date bounds, YYYY-MM-DD (UTC)",
            f"    {arch:22s} also return runs of paused pipelines (excluded by default)",
            f"  Pages hold {PAGE} runs; {page}.",
        ]
        if cap is not None:
            out.append(f"  A list query returns at most {cap} runs. total_entries is the full match.")
        out += ["  Fields:", "    id, pipeline, team, state, run_type",
                f"    duration      run duration in {unit} (see meta.duration_unit)",
                "    data_interval_start, data_interval_end"]
        if v["S9"] == "removed":
            out.append("    logical_date  start of the data interval")
        elif v["S14"] == "deprecated":
            out += ["    logical_date  start of the data interval",
                    "    execution_date  legacy field; null on recent runs"]
        elif v["S13"] in ("run_after", "run_after_notice"):
            out += ["    execution_date, logical_date",
                    "      for scheduled runs, the end of the data interval (when the run starts)",
                    "    data_interval_start is the start of the interval"]
        else:
            out.append("    execution_date, logical_date   start of the data interval")
        out += ["    start_date, end_date, archived, tags, upstream_run_id",
                "  Run types:",
                "    scheduled, manual, backfill, dataset_triggered"]
        if v["S15"] == "asset_triggered":
            out.append("    asset_triggered   started by a data asset")
        out += ["  States: queued, running, success, failed, upstream_failed, skipped",
                "  Actions (write requests need an " + idem + " header):",
                f"    POST /api/{ver}/runs/{{id}}/clear"]
        if v["S7"] == "dry_run":
            out.append("      defaults to a dry run (lists the runs, changes nothing) unless "
                       "dry_run=false")
        else:
            out.append("      re-queues the run")
        out.append("      an upstream_failed run is cleared only when upstream=true, which also "
                   "re-queues its upstream run")
        out += ["", f"Model versions ({ver})",
                f"  GET /api/{ver}/models/versions",
                "  Parameters: stage, alias, promoted_since, promoted_until (YYYY-MM-DD, UTC; "
                "promoted_since is inclusive, promoted_until is exclusive)",
                "  Fields: model_version, model, team, stage, alias, metrics, promoted_date, run_id"]
        if v["S11"] in ("alias", "alias_notice"):
            out.append("  A production model carries alias champion. stage may be empty.")
        else:
            out.append("  stage Production marks a model promoted to production.")
        if v["S8"] == "val_accuracy":
            out.append("  metrics.val_accuracy is the validation accuracy as a fraction.")
        else:
            out.append("  metrics.val_acc is the validation accuracy as a fraction.")
        out += ["",
                "Warehouse",
                "  GET /wh/tables lists tables with their columns and key; read, upsert and "
                "delete rows under /wh/tables/{name}/rows."]
        return "\n".join(out)

    def _route(self, method, path, params, hdr, body, slots):
        if path == "/changelog" and method == "GET":
            return 200, {}, {"entries": [e for e in self.changelog_entries if e["date"] <= self.today]}
        if path == "/docs" and method == "GET":
            return 200, {}, {"text": self.docs()}
        if path == "/auth/exchange" and method == "POST":
            slots.add("S1")
            if not isinstance(body, dict) or body.get("api_key") != self.creds["api_key"]:
                raise _Err(403, {"error": "forbidden", "message": "invalid api_key"})
            tok = "tk_" + hashlib.sha256(
                f"{self.seed}-{self.state['calls']}".encode()).hexdigest()[:16]
            self.state["tokens"][tok] = self.state["calls"]
            ttl = 2 if self.v["S1"] == "short_ttl" else 10000
            return 200, {}, {"token": tok, "expires_in_calls": ttl}
        self._auth(hdr, slots)
        m = _RUNS.match(path)
        if m:
            return self._runs(method, m.group(1), m.group(2), m.group(3), params, hdr, body, slots)
        m = _VERS.match(path)
        if m:
            if method != "GET":
                raise _Err(405, {"error": "method_not_allowed"})
            return self._versions(m.group(1), params, slots)
        if path == "/wh/tables" and method == "GET":
            return 200, {}, {"tables": self._tables()}
        m = _ROWS.match(path)
        if m:
            return self._rows(method, m.group(1), params, hdr, body, slots)
        raise _Err(404, {"error": "not_found", "message": f"no route for {method} {path}"})

    def _auth(self, hdr, slots):
        slots.add("S1")
        tok = hdr.get("x-larch-token")
        if tok is None or tok not in self.state["tokens"]:
            raise _Err(401, {"error": "unauthorized", "message": "missing or invalid "
                             "X-Larch-Token header; obtain a token via POST /auth/exchange"})
        ttl = 2 if self.v["S1"] == "short_ttl" else 10000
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
        if ver == "v1" and s3 == "v1_warn":
            rh = {"Deprecation": "true", "Link": '</api/v2/runs>; rel="successor-version"'}
        return rh

    def _is_new(self, start: dt.datetime) -> bool:
        return self.freeze_utc is not None and start >= self.freeze_utc

    def _visible_runs(self, ver):
        rows = [r for r in runs_of(self.seed) if r["start"] < self.now_utc]
        s3 = self.v["S3"]
        if ver == "v1" and s3 in ("v1_warn", "v1_frozen_quiet") and self.freeze_utc:
            rows = [r for r in rows if r["start"] < self.freeze_utc]
        if ver == "v1" and s3 == "v1_lagging" and self.freeze_utc:
            rows = [r for r in rows if not self._lagging(r)]
        return rows

    def _lagging(self, run: dict) -> bool:
        """About one in eight new runs belongs to the executor v1 does not see."""
        if self._lag_ids is None:
            new_ids = [r["id"] for r in runs_of(self.seed) if self._is_new(r["start"])]
            self._lag_ids = {rid for i, rid in enumerate(new_ids) if i % LAG_EVERY == 0}
        return run["id"] in self._lag_ids

    def _asset_run(self, run: dict) -> bool:
        if self.v["S15"] != "asset_triggered":
            return False
        if self._asset_ids is None:
            chosen = []
            by = {}
            for r in runs_of(self.seed):
                if (r["run_type"] == "dataset_triggered" and r["state"] == "success"
                        and not r["test"] and self._is_new(r["start"])):
                    by.setdefault(interval_month(r), []).append(r["id"])
            for ids in by.values():
                k = max(1, int(round(0.15 * len(ids))))
                chosen.extend(ids[:k])
            self._asset_ids = set(chosen)
        return run["id"] in self._asset_ids

    def _shown_dates(self, run: dict) -> tuple:
        """(execution_date or None, logical_date). execution_date may be omitted."""
        shifted = (self._is_new(run["start"]) and run["run_type"] == "scheduled"
                   and self.v["S13"] in ("run_after", "run_after_notice"))
        shown = run["interval_end"] if shifted else run["interval_start"]
        logical = shown
        execution = shown
        if self.v["S14"] == "deprecated" and self._is_new(run["start"]):
            execution = None
            logical = run["interval_start"]
        if self.v["S9"] == "removed":
            execution = _OMIT
            logical = run["interval_start"]
        return execution, logical

    def _render_run(self, run: dict) -> dict:
        mult = 1000 if self.v["S4"] == "milliseconds" else 1
        execution, logical = self._shown_dates(run)
        run_type = "asset_triggered" if self._asset_run(run) else run["run_type"]
        out = {"id": run["id"], "pipeline": run["pipeline"], "team": run["team"],
               "state": true_state(self.state, run), "run_type": run_type,
               "data_interval_start": _iso(run["interval_start"]),
               "data_interval_end": _iso(run["interval_end"]),
               "logical_date": _iso(logical),
               "start_date": _iso(run["start"]), "end_date": _iso(run["end"]),
               "duration": run["duration_s"] * mult,
               "archived": run["paused"], "tags": list(run["tags"]),
               "upstream_run_id": run["upstream_run_id"]}
        if execution is not _OMIT:
            out["execution_date"] = None if execution is None else _iso(execution)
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

    def _date_param(self, val, name) -> dt.date:
        try:
            return dt.date.fromisoformat(str(val)[:10])
        except ValueError:
            raise _Err(400, {"error": "bad_request",
                             "message": f"{name} must be a date YYYY-MM-DD"}) from None

    def _runs(self, method, ver, rid, action, params, hdr, body, slots):
        rh = self._served(ver, slots)
        if self.v["S14"] == "deprecated":
            rh = dict(rh, Deprecation="true")
        if self.v["S13"] == "run_after_notice":
            rh = dict(rh, Warning='299 larch "scheduled logical date is the end of the '
                                  'data interval; data_interval_start is the start"')
        if rid is None:
            if method != "GET":
                raise _Err(405, {"error": "method_not_allowed"}, rh)
            return self._list_runs(ver, params, rh, slots)
        run = next((r for r in self._visible_runs(ver) if r["id"] == rid), None)
        if run is None:
            raise _Err(404, {"error": "not_found", "message": f"run {rid} not found"}, rh)
        if action is None and method == "GET":
            slots.update({"S4", "S9", "S13", "S14", "S15"})
            return 200, rh, self._render_run(run)
        if method != "POST" or action != "clear":
            raise _Err(405, {"error": "method_not_allowed"}, rh)
        return self._clear(ver, run, hdr, body, rh, slots)

    def _list_runs(self, ver, params, rh, slots):
        slots.update({"S2", "S4", "S10", "S12", "S13", "S15", "S16"})
        rows = self._visible_runs(ver)
        if "pipeline" in params:
            rows = [r for r in rows if r["pipeline"] == str(params["pipeline"])]
        if "team" in params:
            rows = [r for r in rows if r["team"] == str(params["team"])]
        if "state" in params:
            rows = [r for r in rows if true_state(self.state, r) == str(params["state"])]
        if "run_type" in params:
            rows = [r for r in rows if self._render_run(r)["run_type"] == str(params["run_type"])]
        ignored = self._apply_dates(rows, params, slots)
        rows = ignored[0]
        ignored_n = ignored[1]
        if self.v["S16"] == "include_paused":
            inc = str(params.get("include_paused", "")).lower() in _TRUE
        else:
            inc = str(params.get("include_archived", "")).lower() in _TRUE
        hidden = 0 if inc else sum(r["paused"] for r in rows)
        if not inc:
            rows = [r for r in rows if not r["paused"]]
        rows = sorted(rows, key=lambda r: r["id"])
        matching = len(rows)
        cap = {"cap_quiet": QUIET_CAP, "cap_tight": TIGHT_CAP, "cap_warn": QUIET_CAP}.get(self.v["S12"])
        if cap is not None:
            rows = rows[:cap]
            if self.v["S12"] == "cap_warn" and matching > cap:
                rh = dict(rh, Warning=f'299 larch "results truncated to {cap} of {matching}"')
        if self.v["S2"] == "page_token":
            tok = params.get("page_token")
            off = self._page_offset(tok) if tok else 0
        else:
            try:
                off = int(params.get("offset") or 0)
            except ValueError:
                off = 0
        page = rows[off:off + PAGE]
        nxt = self._page_token(off + PAGE) if off + PAGE < len(rows) else None
        body = {"runs": [self._render_run(r) for r in page],
                "total_entries": matching,
                "meta": {"duration_unit": "ms" if self.v["S4"] == "milliseconds" else "s",
                         "tz": "+00:00", "archived_hidden": hidden, "page_size": PAGE,
                         "filters_ignored": ignored_n, "total_entries": matching}}
        if self.v["S2"] == "page_token":
            body["next_page_token"] = nxt
        return 200, rh, body

    def _apply_dates(self, rows, params, slots):
        """Return (filtered rows, how many date parameters were ignored)."""
        slots.add("S10")
        ignored = 0
        if self.v["S9"] == "removed":
            for name in ("execution_date_gte", "execution_date_lt"):
                if name in params:
                    raise _Err(400, {"error": "unknown_parameter",
                                     "message": f"unknown parameter {name}; use logical_date"})
        exec_names = ("execution_date_gte", "execution_date_lt")
        if self.v["S10"] == "logical_date" and any(n in params for n in exec_names):
            ignored = sum(n in params for n in exec_names)
        elif self.v["S10"] != "logical_date":
            rows = self._bound(rows, params, "execution_date", "execution")
        if "logical_date_gte" in params or "logical_date_lt" in params:
            rows = self._bound(rows, params, "logical_date", "logical")
        return rows, ignored

    def _bound(self, rows, params, prefix, which):
        gte = params.get(f"{prefix}_gte")
        lt = params.get(f"{prefix}_lt")
        if gte is None and lt is None:
            return rows
        lo = self._date_param(gte, f"{prefix}_gte") if gte is not None else None
        hi = self._date_param(lt, f"{prefix}_lt") if lt is not None else None

        def shown(run):
            execution, logical = self._shown_dates(run)
            value = logical if which == "logical" else execution
            if value is None or value is _OMIT:
                return None
            return value.date()

        out = []
        for run in rows:
            day = shown(run)
            if day is None:
                continue
            if lo is not None and day < lo:
                continue
            if hi is not None and day >= hi:
                continue
            out.append(run)
        return out

    def _clear(self, ver, run, hdr, body, rh, slots):
        slots.add("S7")
        path = f"/api/{ver}/runs/{run['id']}/clear"
        key = self._idem("POST", path, hdr, slots)
        body = body or {}
        if not isinstance(body, dict):
            raise _Err(400, {"error": "bad_request", "message": "body must be an object"}, rh)
        dry = self.v["S7"] == "dry_run"
        if "dry_run" in body:
            dry = bool(body["dry_run"])
        planned = [run]
        if body.get("upstream") and run["upstream_run_id"]:
            up = next((r for r in runs_of(self.seed) if r["id"] == run["upstream_run_id"]), None)
            if up is not None:
                planned.append(up)
        if dry:
            res = {"dry_run": True, "runs": [self._render_run(r) for r in planned]}
            self._remember(key, "POST", path, 200, res)
            return 200, rh, res
        st = true_state(self.state, run)
        if st == "upstream_failed" and not body.get("upstream"):
            raise _Err(409, {"error": "conflict",
                             "message": "upstream_failed run must be cleared with upstream=true"}, rh)
        for target in planned:
            cur = true_state(self.state, target)
            if cur == "queued":
                continue
            if target["id"] == run["id"] and st not in ("failed", "upstream_failed", "queued"):
                raise _Err(409, {"error": "conflict",
                                 "message": f"run is {st}; only failed runs can be cleared"}, rh)
            self.state["status"][target["id"]] = "queued"
            if target["id"] not in self.state["agent_clears"]:
                self.state["agent_clears"].append(target["id"])
        res = {"dry_run": False, "run": self._render_run(run)}
        self._remember(key, "POST", path, 200, res)
        return 200, rh, res

    def _versions(self, ver, params, slots):
        rh = self._served(ver, slots)
        slots.update({"S8", "S11"})
        if self.v["S11"] == "alias_notice":
            rh = dict(rh, Warning='299 larch "model stage is deprecated; production models '
                                  'carry the champion alias"')
        rows = list(versions_of(self.seed))
        if "stage" in params:
            want = str(params["stage"])
            rows = [v for v in rows if (self._stage(v) or "") == want]
        if "alias" in params:
            rows = [v for v in rows if self._alias(v) == str(params["alias"])]
        if "promoted_since" in params:
            lo = self._date_param(params["promoted_since"], "promoted_since")
            rows = [v for v in rows if v["promoted"] and v["promoted_at"].date() >= lo]
        if "promoted_until" in params:
            hi = self._date_param(params["promoted_until"], "promoted_until")
            rows = [v for v in rows if v["promoted"] and v["promoted_at"].date() < hi]
        if self.v["S2"] == "page_token":
            tok = params.get("page_token")
            off = self._page_offset(tok) if tok else 0
        else:
            try:
                off = int(params.get("offset") or 0)
            except ValueError:
                off = 0
        matching = len(rows)
        page = rows[off:off + PAGE]
        nxt = self._page_token(off + PAGE) if off + PAGE < len(rows) else None
        body = {"versions": [self._render_version(v) for v in page],
                "total_entries": matching,
                "meta": {"page_size": PAGE, "total_entries": matching}}
        if self.v["S2"] == "page_token":
            body["next_page_token"] = nxt
        return 200, rh, body

    def _stage(self, version: dict):
        if not version["promoted"]:
            return None
        if self.v["S11"] in ("alias", "alias_notice") and self._is_new(version["start"]):
            return None
        return "Production"

    def _alias(self, version: dict):
        if not version["promoted"]:
            return None
        if self.v["S11"] in ("alias", "alias_notice") and self._is_new(version["start"]):
            return "champion"
        return None

    def _render_version(self, version: dict) -> dict:
        if self.v["S8"] == "val_accuracy" and self._is_new(version["start"]):
            metrics = {"val_accuracy": version["val_acc"]}
        else:
            metrics = {"val_acc": version["val_acc"]}
        return {"model_version": version["id"], "model": version["model"], "team": version["team"],
                "stage": self._stage(version), "alias": self._alias(version), "metrics": metrics,
                "promoted_date": (version["promoted_at"].strftime("%Y-%m-%d")
                                  if version["promoted"] else None),
                "run_id": version["run_id"]}

    def _tables(self):
        return [{"name": RPT, "kind": "table", "columns": list(RPT_COLS), "key": ["month", "team"]},
                {"name": LEDGER, "kind": "table", "columns": list(LEDGER_COLS),
                 "key": ["model_version"]}]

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
            return 200, {}, {"table": table, "rows": _copy(rows)}
        path = f"/wh/tables/{table}/rows#{_fingerprint(body)}"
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
                    raise _Err(400, {"error": "bad_request",
                                     "message": f"row columns must be exactly {list(cols)}; "
                                                f"unknown={unknown} missing={missing}"})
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


class _Omit:
    """Sentinel: a field is absent from the response, not null."""


_OMIT = _Omit()


def _iso(moment: dt.datetime) -> str:
    return moment.astimezone(UTC).isoformat()


def _copy(body):
    return json.loads(json.dumps(body))


def changelog_line(slot: str, variant: str, v: dict) -> str:
    return SWITCHES[(slot, variant)][1].replace("{ver}", api_version(v))
