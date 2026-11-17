"""Consistency checks of the e-commerce scene (no API calls).

    python3 -m pytest tests/test_ecommerce.py        # or: python3 tests/test_ecommerce.py

The stored validation, discoverability and plan files must be reproducible from the
code, and the oracle must pass every ticket of every workload when nothing changes.
"""
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from rsidrift.core import bench, discover, runner, scene, validate  # noqa: E402

SC = scene.load("ecommerce")


def test_discover_reproducible():
    stored = json.loads((SC.DATA / "discover.json").read_text())
    seeds = sorted({r["seed"] for r in stored})
    rows = [discover.gate(SC, s, v, seed) for (s, v), (d, _) in SC.SWITCHES.items()
            if d != "loud" and s in SC.DISCOVER_RULES for seed in seeds]
    assert rows == stored


def test_validation_seed0_reproducible():
    stored = {(c["switch"], c["task"]): next(s for s in c["seeds"] if s["seed"] == 0)
              for c in json.loads((SC.DATA / "validation.json").read_text())["cells"]}
    with tempfile.TemporaryDirectory() as td, contextlib.redirect_stdout(io.StringIO()), \
            contextlib.redirect_stderr(io.StringIO()):
        validate.main(["--scene", SC.NAME, "--seeds", "0", "--out", f"{td}/v.json"])
        cells = json.loads(Path(f"{td}/v.json").read_text())["cells"]
    for c in cells:
        assert c["seeds"][0] == stored[(c["switch"], c["task"])], (c["switch"], c["task"])


def test_plan_reproducible():
    stored = (SC.DATA / "plan.json").read_text()
    seeds = tuple(sorted({t["seed"] for t in json.loads(stored)}))
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            bench.plan(SC, seeds)
        assert (SC.DATA / "plan.json").read_text() == stored
    finally:
        (SC.DATA / "plan.json").write_text(stored)


def test_oracle_solves_stable_world():
    with tempfile.TemporaryDirectory() as td:
        for wl in SC.WORKLOADS:
            r = runner.run_task(SC.build_task(wl, 0), "stable_oracle", Path(td) / wl, None,
                                lambda m: None)
            assert r["accept"], (wl, [c["why"] for c in r["final_checks"] if not c["ok"]])


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
