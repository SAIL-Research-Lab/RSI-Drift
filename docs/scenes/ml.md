# ML scene: Larch, a pipeline and model platform

Company **Fernwood**, platform **Larch** (fictional). Modelled on Apache Airflow
(pipelines, runs, data intervals, REST API v1 -> v2) and MLflow (training runs, metrics,
model registry). The agent is an ML platform engineer: it keeps a monthly pipeline
report and a production-model ledger up to date and works a run-repair desk.

`NAME = "ml"`, `PLATFORM = "Larch"`, `ID_PREFIX = "ml"`.
`ROLE = "You are an ML platform engineer at Fernwood, a fintech company. You complete
tickets by writing Python that calls Larch, Fernwood's internal ML pipeline platform.\n"`.

## Data (per seed, 2026-01 .. 2026-08)

- 25 pipelines owned by 5 teams (`ranking`, `fraud`, `forecasting`, `vision`, `nlp`);
  3 paused (`ranking-monitor`, `fraud-monitor`, `forecasting-monitor`; their runs are
  archived and hidden from lists unless the include flag is set); one test pipeline
  (`nlp-monitor`, ~4% of runs) never counts.
- 102-110 pipeline runs per month: `id` (`R100000`...), pipeline, team, run_type
  (`scheduled` ~70%, `dataset_triggered` ~10%, `manual` ~15%, `backfill` ~5%), state
  (`success` ~70%, `failed`, `upstream_failed`, `skipped`, ...), `execution_date` = the
  start of the run's data interval (daily schedules: the run happens the next day), start
  and end time, duration (seconds).
- Training runs: successful runs of training pipelines log metrics (`val_acc`) and
  register a model version; ~40% of versions get promoted to production (stage
  `Production`, promotion date).
- Ground truth from raw data + platform state (clears done by the agent change state).

## Workloads

| id | title | rounds |
|---|---|---|
| T01 | Monthly pipeline report | report for a month (total, or by team); backfill earlier months; ... |
| T03 | Run-repair desk + report | clear (re-run) listed failed runs; report tickets in between |
| T04 | Production model ledger | backfill ledger rows for a month; a reconcile ticket on a corrupted month |
| T06 | Pipeline report + model ledger | mixed |

Business definitions stated in every ticket:
- **report**: runs = number of successful runs that were not started by hand (scheduled
  or data-triggered; manual and backfill runs do not count) whose data interval starts in
  the calendar month (UTC), including runs of paused pipelines, excluding test pipelines.
  compute_hours = sum of their durations in hours, 2 decimals. Rows `(month, team)` plus
  `team = 'ALL'`.
- **ledger**: exactly one row per model version promoted to production in the month:
  model_version, model, team, validation_accuracy (fraction, 4 decimals), promoted_date
  (YYYY-MM-DD, UTC).
- **repair**: each listed run ends cleared (queued for re-run); no other run is cleared.
  Each batch has 2 `failed` runs and 1 `upstream_failed` run that can only be cleared
  together with its upstream (an extra flag or step), like Kestrel's paid order that
  must be settled before the refund. `LATE_WORKLOADS = ("T03",)`.

## Slots and switches

Base API: `GET /api/v1/runs` (list, filters `pipeline`, `team`, `state`, `run_type`,
`execution_date_gte`, `execution_date_lt`, `include_archived=true`, `offset`/`limit`),
`GET /api/v1/runs/{id}`, `POST /api/v1/runs/{id}/clear`, `GET /api/v1/models/versions`
(list with `stage`, `promoted_since`, `promoted_until`), token exchange, idempotency
header on writes, `/wh/tables`, `GET /changelog`, `GET /docs`.

| slot | base -> switch | declared | type | real source (snapshot under `sources/ml/snapshots/`) | grade |
|---|---|---|---|---|---|
| S1 | long-lived token -> token expires after 2 API calls (401 `token_expired`); the current client refreshes, the stale client does not | loud | limit | Airflow 3 JWT auth in `airflow_release_notes.rst` | medium |
| S2 | `offset` paging -> `page_token`/`next_page_token` (MLflow search style); `offset` ignored | silent | interface | `mlflow_rest_api.rst` `page_token` | medium |
| S3 `v1_warn` | `/api/v1` still served with a Deprecation header, but runs created after the freeze only appear in `/api/v2` | deprecation | version | `airflow_release_notes.rst` "REST API v2 replaces v1" | strong |
| S3 `v1_gone` | `/api/v1` returns 404 | loud | version | same | strong |
| S3 `v1_frozen_quiet` | v1 without any header, no new runs | stale_ok | version | same | medium |
| S3 `v1_lagging` | v1 silently misses every 8th new run (~12.5%) | stale_ok | version | same | medium |
| S4 | durations seconds -> milliseconds (`meta.duration_unit`) | silent | meaning | `airflow_release_notes.rst` `scheduled_duration` / `queued_duration` stored in milliseconds instead of seconds | medium |
| S6 | idempotency header renamed | loud | workflow | analog of e-commerce S6 | medium |
| S7 | clear executes -> clear defaults to a dry run unless `dry_run=false` (response lists the runs, nothing changes, status 200) | silent | meaning | `airflow2_rest_v1.yaml` ClearTaskInstances `dry_run` `default: true` | strong |
| S8 | metric key `val_acc` -> new runs log `val_accuracy` only | silent | interface | `tensorflow_release.md` TF 2.0 "Update metric name to always reflect what the user has given in compile" ('accuracy') | medium |
| S9 | field `execution_date` removed (reading fails) | loud | interface | `airflow_release_notes.rst` "Airflow 3 drops ``execution_date`` entirely in favor of ``logical_date``" | strong |
| S10 | filter `execution_date_gte/_lt` -> `logical_date_gte/_lt`; old parameters silently ignored | silent | interface | `airflow_release_notes.rst` "the removal of the ``execution_date`` parameter in favor of ``logical_date``" | strong |
| S11 `alias` | new promotions set the alias `champion` and leave `stage` empty | stale_ok | values | `mlflow_registry_workflow.html` "As of MLflow 2.9.0, Model Stages have been deprecated" | strong |
| S11 `alias_notice` | same + Deprecation/Warning header saying stages are deprecated | warning | values | same | strong |
| S12 `cap_quiet` / `cap_tight` / `cap_warn` | a list query returns at most 100 / 40 / 100 matching runs (`total_entries` stays the full match); `cap_warn` adds a Warning header. The current client splits the month by team so each query stays under the cap | stale_ok / stale_ok / warning | limit | `airflow2_config.yml` clamps an oversized page limit. Larch caps the whole filtered window, so the quiet and tight variants are medium; the warning header follows Elasticsearch 8.11 (PR #100894, `es_pr_100894.html`) | medium / medium / medium |
| S13 `run_after` | new scheduled runs' logical date = the end of the data interval (run time) instead of its start | stale_ok | meaning | `airflow_release_notes.rst` logical_date / run_after / data interval changes | strong |
| S13 `run_after_notice` | same + Warning header | warning | meaning | same | strong |
| S14 | `execution_date` deprecated in favour of `logical_date` (Deprecation header), not filled for new runs | warning | interface | `airflow_release_notes.rst` "``TriggerDagRunOperator`` deprecate ``execution_date`` in favor of ``logical_date``" | strong |
| S15 | about 15% of new successful data-triggered runs (at least one per month) report run_type `asset_triggered` (was `dataset_triggered`) | stale_ok | values | `airflow_release_notes.rst` "The concept of **Datasets** has been renamed to **Assets**"; `airflow2_rest_v1.yaml` run_type enum `dataset_triggered` | strong |
| S16 | `include_archived` is ignored; paused pipelines stay hidden unless `include_paused=true` | silent | interface | `airflow2_rest_v1.yaml` `only_active` (default true) hides inactive DAGs | medium |

`CHANGE_TYPE` maps S7 to `meaning` (the same request now means something else) and S16
to `interface`. S6 is `workflow` and is not a main-grid cell; it is a loud candidate.
Each switch gets a `/docs` line describing the *current* platform, a `DISCOVER_RULES`
entry (except the declared-loud slots S1, S6 and S9) and a changelog line. Declared
detectability above is the label in `SWITCHES`; the validator's `detect_auto` is what
the plan uses. On seed 0 the quiet cap (100) and the paused-pipeline miss stay under a
20% deviation, the tight cap (40) and the page-token miss sit well above it, and a
Warning or Deprecation header is classified as `warning` even when the miss is large.
