"""Re-check the real-change evidence of every switch of a scene.

Evidence kinds:
  file      a needle in a file of an upstream clone at its pinned commit
            (``scene.UPSTREAMS[name] = {"repo": "owner/name", "path": local clone}``)
  pool      records of a mined pool (``scene.POOLS[name]``, a JSON list or {"facts": [...]})
            matching ``where`` (``key~`` = substring match)
  snapshot  a needle in a downloaded document under ``sources/`` (``url`` = where it
            was fetched from)

    python3 -m rsidrift.core.provenance --scene ecommerce   # writes <scene>/data/provenance.json
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from rsidrift.core.scene import load

ROOT = Path(__file__).resolve().parents[2]


def _load(path: Path) -> list:
    d = json.loads(path.read_text())
    return d["facts"] if isinstance(d, dict) else d


def _match(rec, where):
    for k, v in where.items():
        if k.endswith("~"):
            if v not in str(rec.get(k[:-1]) or ""):
                return False
        elif rec.get(k) != v:
            return False
    return True


def _commit(path: Path) -> str:
    return subprocess.run(["git", "-C", str(path), "rev-parse", "HEAD"],
                          capture_output=True, text=True).stdout.strip()


def _needle(f: Path, needle: str) -> tuple[bool, int | None]:
    if not f.exists():
        return False, None
    lines = f.read_text().splitlines()
    line = next((i + 1 for i, l in enumerate(lines) if needle in l), None)
    return needle in f.read_text(), line


def resolve(scene) -> dict:
    prov = scene.provenance
    upstreams = getattr(prov, "UPSTREAMS", {})
    pools = getattr(prov, "POOLS", {})
    commits = {name: _commit(u["path"]) for name, u in upstreams.items()}
    out, problems = {}, []
    for key in scene.SWITCHES:
        if key not in prov.PROVENANCE:
            problems.append(f"{key}: no provenance entry")
            continue
        p = prov.PROVENANCE[key]
        ev = []
        for e in p["evidence"]:
            if e["kind"] == "file":
                u = upstreams[e["upstream"]]
                ok, line = _needle(u["path"] / e["path"], e["needle"])
                url = (f"https://github.com/{u['repo']}/blob/{commits[e['upstream']]}/"
                       f"{e['path']}" + (f"#L{line}" if line else ""))
                ev.append({**e, "found": ok, "url": url})
            elif e["kind"] == "snapshot":
                ok, line = _needle(ROOT / "sources" / e["path"], e["needle"])
                ev.append({**e, "found": ok, "line": line})
            else:
                recs = [r for r in _load(pools[e["pool"]]) if _match(r, e["where"])]
                ev.append({**e, "found": bool(recs), "count": len(recs),
                           "examples": recs[:3]})
            if not ev[-1]["found"]:
                problems.append(f"{key}: evidence not found: {e.get('path') or e['where']}")
        out[f"{key[0]}={key[1]}"] = {"detectability": scene.SWITCHES[key][0], **p,
                                     "evidence": ev}
    return {"upstream_commits": commits, "switches": out, "problems": problems}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--scene", required=True)
    args = ap.parse_args()
    scene = load(args.scene)
    res = resolve(scene)
    (scene.DATA / "provenance.json").write_text(json.dumps(res, indent=1, ensure_ascii=False))
    for k, v in res["switches"].items():
        ev = "; ".join(f"{e['note']}" + (f" (x{e['count']})" if "count" in e else "")
                       + ("" if e["found"] else " [MISSING]") for e in v["evidence"])
        print(f"{k:22s} {v['grade']:9s} {v['detectability']:11s} {ev}")
    for p in res["problems"]:
        print("PROBLEM:", p)
    return 1 if res["problems"] else 0


if __name__ == "__main__":
    sys.exit(main())
