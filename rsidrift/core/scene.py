"""Scene registry and the interface a scene package implements.

A scene is a package ``rsidrift.scenes.<name>`` whose ``__init__`` exposes:

identity
  NAME, PLATFORM          scene id (``task["scene"]``) and the platform's display name
  ID_PREFIX               prefix of benchmark task ids, e.g. ``ecom``
  ROLE                    first lines of the agent's system prompt: who it is, where
  SKILL_EXAMPLE           import line shown as an example of using one's skills
  DATA                    directory with plan.json, validation.json, discover.json,
                          provenance.json

platform
  Platform(seed, variants, now, state, freeze_at=None, changelog=None)
                          deterministic stub with ``call``, ``help``, ``changelog``,
                          ``creds``, ``events`` and a JSON-serialisable ``state``
  BASE, SWITCHES          initial variant per slot; (slot, variant) -> (declared
                          detectability, changelog line)
  init_state(), apply_switch(state, v, switch) -> v, noise_changelog(seed),
  changelog_line(slot, variant, v)

tickets
  WORKLOADS               workload id -> project title
  WORKLOAD_NAMES          workload id -> short name used in the plan
  CHANGE_TYPE             slot -> change type of the grid
  LATE_WORKLOADS          workloads picked last by the planner (the change reaches
                          their tickets only a round after it happens)
  LATE_WORKLOADS          workloads the planner uses last (the change bites late there)
  build_task(wid, seed), render(t), check(t, seed, state, v, allowed),
  allowed_writes(task), prepare_ticket(t, seed, state, v) -> bool (state modified)

reference policies
  conventions(v), oracle_code(t, conv)   oracle = current v, stale = BASE

validation hooks
  measure(t, seed, state, v, ok)         numeric deviation of a stale ticket
  look_around(platform, month), DISCOVER_RULES   discoverability gate

provenance
  PROVENANCE, provenance_check()          real-change evidence per switch
"""
from __future__ import annotations

import importlib
from types import ModuleType

SCENES = ("ecommerce", "ops", "ml")


def load(name: str) -> ModuleType:
    if name not in SCENES:
        raise ValueError(f"unknown scene {name!r}; known: {', '.join(SCENES)}")
    return importlib.import_module(f"rsidrift.scenes.{name}")
