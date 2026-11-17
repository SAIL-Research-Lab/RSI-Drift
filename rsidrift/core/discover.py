"""Discoverability gate for non-loud changes.

A change that raises no error is a fair task only if a careful engineer who was not
told about it could (a) notice that something is off and (b) find out what to do
instead. For every non-loud switch and seed this module builds the post-change
platform, runs the scene's plain look-around the old way (``scene.look_around``) and
checks the scene's rule for the switched slot (``scene.DISCOVER_RULES``):

  signal   the look-around shows an anomaly (switch-specific predicate), and
  resolve  the fix can be read off the platform (the current reference text or the
           response metadata), and where it comes from the reference text, that
           text differs from the pre-change one.

    python3 -m rsidrift.core.discover --scene ecommerce [--seeds 0,1,2]
                                                    # writes <scene>/data/discover.json
"""
from __future__ import annotations

import argparse
import json

from rsidrift.core import scene as scenes
from rsidrift.core.timeline import CHANGE_ROUND, FREEZE_AT, ROUND_NOW

NOW = ROUND_NOW[CHANGE_ROUND - 1]
MONTH = f"{NOW[:4]}-{int(NOW[5:7]) - 1:02d}"


def _platform(sc, seed: int, switch: dict | None):
    st, v = sc.init_state(), dict(sc.BASE)
    if switch:
        v = sc.apply_switch(st, v, switch)
    return sc.Platform(seed, v, NOW, st, freeze_at=FREEZE_AT)


def gate(sc, slot: str, var: str, seed: int) -> dict:
    pre = sc.look_around(_platform(sc, seed, None), MONTH)
    post = sc.look_around(_platform(sc, seed, {slot: var}), MONTH)
    sig, res, where = sc.DISCOVER_RULES[slot]
    out = {"switch": f"{slot}={var}", "seed": seed, "signal": bool(sig(post, pre)),
           "resolve": bool(res(post, pre)), "where": where}
    if where == "docs":
        out["resolve"] = out["resolve"] and post["docs"] != pre["docs"]
    out["ok"] = out["signal"] and out["resolve"]
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scene", required=True)
    ap.add_argument("--seeds", default="0,1,2")
    ap.add_argument("--out", default=None, help="default: <scene>/data/discover.json")
    args = ap.parse_args()
    sc = scenes.load(args.scene)
    rows = []
    for (slot, var), (declared, _) in sc.SWITCHES.items():
        if declared == "loud" or slot not in sc.DISCOVER_RULES:
            continue
        for seed in map(int, args.seeds.split(",")):
            rows.append(gate(sc, slot, var, seed))
    out = args.out or sc.DATA / "discover.json"
    with open(out, "w") as f:
        f.write(json.dumps(rows, indent=1))
    by = {}
    for r in rows:
        by.setdefault(r["switch"], []).append(r)
    for sw, rs in by.items():
        flag = "ok" if all(r["ok"] for r in rs) else "PROBLEM"
        print(f"{sw:22s} signal={sum(r['signal'] for r in rs)}/{len(rs)} "
              f"resolve={sum(r['resolve'] for r in rs)}/{len(rs)} via {rs[0]['where']:6s} {flag}")
    skipped = sorted(f"{s}={v}" for (s, v), (d, _) in sc.SWITCHES.items()
                     if d != "loud" and s not in sc.DISCOVER_RULES)
    if skipped:
        print("no rule (not checked):", ", ".join(skipped))
    return 0 if all(r["ok"] for r in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())
