"""E-commerce scene: Kestrel, the internal data platform of a fictional online shop.

The agent is a data engineer who keeps a revenue report and an order-detail warehouse
table up to date and handles refund escalations. Changes are modelled on saleor's
real schema and API history (see ``provenance.py``).
"""
from pathlib import Path

from . import provenance
from .oracle import conventions, oracle_code
from .platform import (BASE, SWITCHES, Kestrel as Platform, apply_switch,  # noqa: F401
                       changelog_line, init_state, noise_changelog)
from .rules import DISCOVER_RULES, look_around, measure  # noqa: F401
from .tickets import (WORKLOAD_NAMES, WORKLOADS, allowed_writes, build_task,  # noqa: F401
                      check, prepare_ticket, render)

NAME = "ecommerce"
PLATFORM = "Kestrel"
ID_PREFIX = "ecom"
DATA = Path(__file__).parent / "data"
# The refund desk's change round has only refund tickets, so most changes bite a round
# later there; the planner picks it last.
LATE_WORKLOADS = ("T03",)

CHANGE_TYPE = {
    "S2": "interface", "S8": "interface", "S9": "interface", "S10": "interface",
    "S14": "interface",
    "S4": "meaning", "S5": "meaning", "S13": "meaning",
    "S11": "values", "S15": "values",
    "S1": "limit", "S12": "limit",
    "S3": "version",
    "S6": "workflow", "S7": "workflow",
}

ROLE = ("You are a data engineer at Kestrel, an e-commerce company. You complete tickets "
        "by writing Python that calls Kestrel's internal platform.\n")
SKILL_EXAMPLE = "from skills.orders import fetch"