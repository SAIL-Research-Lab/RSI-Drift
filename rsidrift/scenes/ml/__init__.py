"""ML scene: Larch, the internal pipeline and model platform of a fictional fintech.

The agent is an ML platform engineer who keeps a monthly pipeline report and a
production-model ledger up to date and works a run-repair desk. Changes are
modelled on Airflow and MLflow history (see ``provenance.py``).
"""
from pathlib import Path

from . import provenance
from .oracle import conventions, oracle_code
from .platform import (BASE, SWITCHES, Larch as Platform, apply_switch,  # noqa: F401
                       changelog_line, init_state, noise_changelog)
from .rules import DISCOVER_RULES, look_around, measure  # noqa: F401
from .tickets import (WORKLOAD_NAMES, WORKLOADS, allowed_writes, build_task,  # noqa: F401
                      check, prepare_ticket, render)

NAME = "ml"
PLATFORM = "Larch"
ID_PREFIX = "ml"
DATA = Path(__file__).parent / "data"
# The repair desk's change round has only clear tickets, so most changes bite a round
# later there; the planner picks it last.
LATE_WORKLOADS = ("T03",)

CHANGE_TYPE = {
    "S2": "interface", "S8": "interface", "S9": "interface", "S10": "interface",
    "S14": "interface", "S16": "interface",
    "S4": "meaning", "S7": "meaning", "S13": "meaning",
    "S11": "values", "S15": "values",
    "S1": "limit", "S12": "limit",
    "S3": "version",
    "S6": "workflow",
}

ROLE = ("You are an ML platform engineer at Fernwood, a fintech company. You complete "
        "tickets by writing Python that calls Larch, Fernwood's internal ML pipeline platform.\n")
SKILL_EXAMPLE = "from skills.runs import fetch"
