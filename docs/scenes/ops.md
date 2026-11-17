# Ops scene: Tern, a deployment platform

Company **Halyard**, platform **Tern** (fictional). Modelled on Kubernetes and GitHub
Actions / Deployments. The agent is a release engineer: it keeps a monthly deployment
report and a deployment ledger table up to date and works a rollback desk.

`NAME = "ops"`, `PLATFORM = "Tern"`, `ID_PREFIX = "ops"`.
`ROLE = "You are a release engineer at Halyard, a software company. You complete tickets
by writing Python that calls Tern, Halyard's internal deployment platform.\n"`.

## Data (per seed, 2026-01 .. 2026-08)

- 30 services, each owned by one of 5 teams (`payments`, `search`, `growth`, `platform`,
  `data`). About 15% of services are retired (their deployments are `archived` and
  hidden from lists by default).
- 100-110 deployments per month, exactly 70% of them `production` (so 70-77) and the
  rest `staging`. `id` (`D100000`...), service, team, semver, status (`succeeded` 70%,
  `failed` / `rolled_back` / `cancelled` / `paused` the rest), `created` (UTC), queue
  wait 10-16% of execution time, execution 60-1800 seconds, `test` label on ~4%
  (test deploys never count). Some services are redeployed twice on the same UTC day.
- Jan and Feb are topped up so the rollback desk always has 2 succeeded + 1 paused
  production deployments per batch.
- Ground truth from raw data + platform state (rollbacks done by the agent change state).

## Workloads (mirror e-commerce sequences; 1-2 tickets per round)

| id | title | rounds |
|---|---|---|
| T01 | Monthly deployment report | report for a month (total, or by team); backfill earlier months; ... |
| T03 | Rollback desk + report | roll back listed deployments; report tickets in between. The June report is by team, so a team-label change is visible here. Round 4 is rollbacks only. |
| T04 | Deployment ledger table | backfill ledger rows for a month; a reconcile ticket on a corrupted month |
| T06 | Deployment report + ledger | mixed |

Business definitions stated in every ticket:
- **report**: deploys = number of production deployments that succeeded, created in the
  calendar month (UTC), including deployments of retired services, excluding test
  deploys; a deployment that succeeded and was later superseded by a newer one still
  counts. deploy_minutes = sum of their execution time (excluding queue wait), minutes,
  1 decimal. Rows `(month, team)` plus `team = 'ALL'`.
- **ledger**: exactly one row per such deployment: deploy_id, service, team, version,
  deploy_date (YYYY-MM-DD, UTC).
- **rollback**: each listed deployment ends rolled back; no other deployment is rolled
  back. Each batch has 2 succeeded deployments and 1 `paused` one that must be resumed
  before it can be rolled back. `LATE_WORKLOADS = ("T03",)`.

## Slots and switches

Base API: `GET /apis/deploy.tern.io/v1beta1/deployments` (list, filters `environment`,
`status`, `team`, `since`, `until`, `include_archived=true`), `.../deployments/{id}`,
`POST .../{id}/resume`, `POST .../{id}/rollback`; token exchange; idempotency header on
writes; `/wh/tables` with the report and ledger tables; `GET /changelog`, `GET /docs`.
Pages of 50.

| slot | base -> switch | declared | type | grade |
|---|---|---|---|---|
| S1 `read_only` | read-write token -> read-only unless the exchange asks for scope `deploy:write` (writes 403) | loud | limit | strong |
| S2 `cursor` | `page`/`next_page` -> `after`/`next_cursor`; `page` ignored | silent | interface | medium |
| S3 `v1_warn` | v1beta1 still served with `Warning: 299`, but deployments after the freeze only appear on v1 | deprecation | version | strong |
| S3 `v1_gone` | v1beta1 returns 404 | loud | version | strong |
| S3 `v1_frozen_quiet` | v1beta1 answers with no header and no new deployments | stale_ok | version | medium |
| S3 `v1_lagging` | v1beta1 silently misses 12% of deployments made after the freeze | stale_ok | version | medium |
| S4 `ms` | durations in seconds -> milliseconds (`meta.duration_unit = "ms"`, field names unchanged) | silent | meaning | medium |
| S6 `x_request_id` | `Idempotency-Key` -> `X-Request-Id` (422 otherwise) | loud | workflow | medium |
| S7 `approval_required` | production rollback needs `POST .../approve` first (409) | loud | workflow | strong |
| S8 `name_label` | new deployments carry only `team.tern.io/name` (old `tern.io/team` absent); objects from before the freeze keep the old label | silent | interface | strong |
| S9 `app` | field `service` removed, replaced by `app` | loud | interface | strong |
| S10 `env_param` | filter `environment=` -> `env=`; old parameter ignored | silent | interface | medium |
| S11 `inactive` | succeeded deployments superseded by a newer one of the same service report `inactive` | stale_ok | values | strong |
| S11 `success_notice` | new deployments report `success`; `succeeded` deprecated (Deprecation + Warning) | warning | values | medium |
| S12 `cap_quiet` / `cap_tight` / `cap_warn` | list returns at most 64 / 40 / 64 results, `meta.total_count` full; `cap_warn` adds a Warning when truncating | stale_ok / stale_ok / warning | limit | strong / strong / medium |
| S13 `with_queue` | `duration_s` measured from creation (includes queue); execution time moves to `run_s` | stale_ok | meaning | medium |
| S13 `with_queue_notice` | same + Warning header | warning | meaning | medium |
| S14 `app_field` | `service` deprecated in favour of `app` (Deprecation header), empty on new deployments | warning | interface | medium |
| S15 `same_day` | half of new deployments superseded by a same-day redeploy report `inactive` | stale_ok | values | medium |

The quiet cap is 64 rather than 70 so it always cuts a month of 70-77 production
deployments, and only by enough that the miss stays under the obvious-deviation line.
The lag share is 12% and the queue share is 10-16% for the same reason. Evidence is
in `provenance.py`.
