"""Print the task ids of the stratified subset used for the Recursive policy: one task per
(change type, detectability) cell (the ``-1`` replicate) plus all five announced changes.

    ONLY=$(python3 scripts/subset_ids.py ecommerce) scripts/run_model.sh ecommerce <model> metaproc
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rsidrift.core import scene  # noqa: E402

plan = json.loads((scene.load(sys.argv[1]).DATA / "plan.json").read_text())
print(",".join(t["id"] for t in plan if t["detect"] == "loud" or t["id"].endswith("-1")))
