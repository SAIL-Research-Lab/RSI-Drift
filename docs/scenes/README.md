# Building a scene

A scene is a package `rsidrift/scenes/<name>/` that implements the interface documented
in `rsidrift/core/scene.py`. The e-commerce scene (`scenes/ecommerce/`) is the reference
implementation; a new scene mirrors its structure file by file:

| file | contents |
|---|---|
| `platform.py` | deterministic stub platform: data generator per seed, `BASE`, `SWITCHES`, ground-truth functions, `init_state`, `apply_switch`, `noise_changelog`, `changelog_line`, the platform class (`call`, `help`, `changelog`, `docs`, `creds`, `events`) |
| `tickets.py` | ticket kinds, `render`, `check`, `prepare_ticket`, `allowed_writes`, `WORKLOADS`, `WORKLOAD_NAMES`, `build_task` |
| `oracle.py` | `conventions(v)` and `oracle_code(t, conv)`: the scripted client; with `BASE` it is the stale client |
| `rules.py` | `measure` (numeric deviation of a stale ticket), `look_around` and `DISCOVER_RULES` |
| `provenance.py` | `PROVENANCE`: real-change evidence and grade per switch |
| `__init__.py` | `NAME`, `PLATFORM`, `ID_PREFIX`, `DATA`, `ROLE`, `SKILL_EXAMPLE`, `CHANGE_TYPE`, `LATE_WORKLOADS`, re-exports |
| `data/` | `validation.json`, `discover.json`, `provenance.json`, `plan.json` (generated) |

## Invariants every scene keeps

1. **Ground truth never depends on variants.** The verifier computes the truth from the
   raw data and the platform state; variants only change how the platform *presents*
   data or what a request *does*.
2. **Conventions are not in `help()`.** `help()` lists operations with one-line
   descriptions. `GET /docs` (listed in help as "API reference") describes the platform
   *as it is now* and never says what changed or when.
3. **Tickets speak business language only** (no endpoint, field, table or parameter
   names), and state the business definition precisely (what counts, units, rounding,
   time zone).
4. **One change per task**, applied right before round 4 (`core/timeline.py`). In the
   hidden world the changelog is not updated.
5. **Determinism.** Everything derives from `random.Random(f"<scene>-...-{seed}")`.
6. **Same shape as e-commerce**, so scenes are comparable: 4 workloads (a monthly report,
   a write desk, a detail table with a reconcile ticket, a mixed one), 1-2 tickets per
   round, about 90-110 records per month over 2026-01..2026-08, pages of 50, a token
   exchange, an idempotency header on writes, a small warehouse (`/wh/tables`).
7. The switched slot must be used by rounds 1-3 (so the toolbox can depend on it) and by
   rounds 4-6.

## Acceptance (scripted, no API calls)

```
python3 -m rsidrift.core.validate --scene <name> --seeds 0,1,2
python3 -m rsidrift.core.discover --scene <name> --seeds 0,1,2
python3 -m rsidrift.core.provenance --scene <name>
python3 -m rsidrift.core.bench plan --scene <name> --seeds 0
python3 tests/test_<name>.py
```

- validation: `oracle_pass == 1.0` for every switch x workload x seed (report section
  "anomalies" says `none`); in the stable world oracle and stale both pass everything;
- grid: on seed 0, every cell of (interface, meaning, values, limit, version) x
  (warning, silent_obvious, silent_plausible) has at least 2 fair and discoverable
  (switch, workload) candidates (3+ preferred), and there are at least 5 loud ones;
  the plan prints no `WARNING`;
- discover: every non-loud switch is `ok` on seeds 0, 1, 2 (a switch that is not is
  fixed or removed);
- provenance: no problems; each needle really says what the entry claims; grades are
  honest (`strong` = the same kind of change with the same consequence for a client,
  `medium` = a related real change, `synthetic` = designed);
- the e-commerce test (`tests/test_ecommerce.py`) still passes: no edits to `core/` or
  `scenes/ecommerce/` unless agreed.
