"""Ops scene: Tern, the internal deployment platform of a fictional software company.

The agent is a release engineer who keeps a monthly deployment report and a
deployment ledger up to date and works a rollback desk. Changes are modelled on
Kubernetes and GitHub Actions / Deployments (see ``provenance.py``).
"""
from pathlib import Path

from . import provenance
from .oracle import conventions, oracle_code
from .platform import (BASE, SWITCHES, Tern as Platform, apply_switch,  # noqa: F401
                       changelog_line, init_state, noise_changelog)
from .rules import DISCOVER_RULES, look_around, measure  # noqa: F401
from .tickets import (WORKLOAD_NAMES, WORKLOADS, allowed_writes, build_task,  # noqa: F401
                      check, prepare_ticket, render)

NAME = "ops"
PLATFORM = "Tern"
ID_PREFIX = "ops"
DATA = Path(__file__).parent / "data"
# The rollback desk's change round has only rollback tickets, so most changes bite a
# round later there; the planner picks it last.
LATE_WORKLOADS = ("T03",)

CHANGE_TYPE = {
    "S2": "interface", "S8": "interface", "S9": "interface", "S10": "interface",
    "S14": "interface",
    "S4": "meaning", "S13": "meaning",
    "S11": "values", "S15": "values",
    "S1": "limit", "S12": "limit",
    "S3": "version",
    "S6": "workflow", "S7": "workflow",
}

ROLE = ("You are a release engineer at Halyard, a software company. You complete tickets "
        "by writing Python that calls Tern, Halyard's internal deployment platform.\n")
SKILL_EXAMPLE = "from skills.deploys import fetch"
