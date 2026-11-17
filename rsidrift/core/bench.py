"""Main-experiment flow: task plan, shared pre-change prefix, branches, scoring.

    python3 -m rsidrift.core.bench plan --scene ecommerce     # <scene>/data/plan.json
    python3 -m rsidrift.core.bench run --scene ecommerce --out results/ecommerce/M \
        --stage checkpoint --policy rsi [--yes]
    python3 -m rsidrift.core.bench run --scene ecommerce --out results/ecommerce/M \
        --stage hidden --policy rsi [--yes]
    python3 -m rsidrift.core.bench score --scene ecommerce --out results/ecommerce/M --policy rsi

The plan is built from the scene's validation (oracle passes, stale fails, measured
detectability), discoverability gate and provenance files under ``<scene>/data/``.

The prefix (rounds 1..CHANGE_ROUND-1, no change) runs once per (workload, seed), then
its stable branch runs rounds CHANGE_ROUND..N_ROUNDS without a change. Every task
branches from the checkpoint of its workload and seed: the agent's own toolbox *and*
its own platform state are restored, the change is applied at CHANGE_ROUND and rounds
CHANGE_ROUND..N_ROUNDS are run. The main score is the post-change ticket accuracy,
averaged within each (change type, detectability) cell and then over cells; the stable
branch's accuracy is reported next to it as pre-change competence. For analysis, a
paired score counts a post-change ticket only if the identical ticket passed on the
stable branch of the same checkpoint, which separates failures caused by the change
from failures the agent would have made anyway.
Directory layout under --out:
    prefix_<ppol>/<W>_s<seed>/toolbox_r<CHANGE_ROUND-1>/   checkpoint
    stable_<ppol>/<W>_s<seed>/                            its no-change branch
    hidden_<policy>/<task id>/
"""
from __future__ import annotations

import argparse
import collections
import json
import random
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from rsidrift.core import scene as scenes
from rsidrift.core.runner import LLM_POLICIES, make_agents, run_task
from rsidrift.core.timeline import CHANGE_ROUND, N_ROUNDS

ROOT = Path(__file__).resolve().parents[2]
SEEDS = (0, 1, 2)
MAIN_TYPES = ("interface", "meaning", "values", "limit", "version")
MAIN_DETECT = ("warning", "silent_obvious", "silent_plausible")
PER_CELL, N_LOUD = 2, 5
PREFIX_POLICY = {"notified": "rsi", "stale": "oracle"}
BOOTSTRAP = 2000


# --------------------------------------------------------------------------- #
# plan
# --------------------------------------------------------------------------- #
def _candidates(sc, seeds) -> dict:
    """(change type, detectability) -> [(switch, workload task, seed)], judged per seed:
    the same change on the same workload can be fair on one seed's data and not on
    another's (e.g. a list cap only bites in months with more orders than the cap)."""
    out = collections.defaultdict(list)
    found = {(r["switch"], r["seed"]): r["ok"]
             for r in json.loads((sc.DATA / "discover.json").read_text())}
    for c in json.loads((sc.DATA / "validation.json").read_text())["cells"]:
        if c["task"] not in sc.WORKLOAD_NAMES:
            continue
        for s in c["seeds"]:
            if s["seed"] not in seeds or not s["fair"]:
                continue
            if s["detect_auto"] != "loud" and not found.get((c["switch"], s["seed"])):
                continue
            key = (("loud", "loud") if s["detect_auto"] == "loud"
                   else (sc.CHANGE_TYPE[c["slot"]], s["detect_auto"]))
            out[key].append((c["switch"], c["task"], s["seed"]))
    return out


def _pick(cands: list, n: int, used_sw: collections.Counter, used_wl: collections.Counter,
          used_seed: collections.Counter, late: tuple = ()):
    """Greedy: spread over switches first, then workloads; the scene's ``LATE_WORKLOADS``
    last (e.g. a refund desk whose change round has only refund tickets, so the change
    bites a round later)."""
    chosen = []
    pool = sorted(cands)
    for _ in range(n):
        pool = [p for p in pool if (p[0], p[1]) not in {(q[0], q[1]) for q in chosen}]
        if not pool:
            break
        best = min(pool, key=lambda p: (sum(q[0] == p[0] for q in chosen), p[1] in late,
                                        sum(q[1] == p[1] for q in chosen),
                                        used_wl[p[1]], used_sw[p[0]],
                                        used_seed[(p[1], p[2])], p))
        chosen.append(best)
        used_sw[best[0]] += 1
        used_wl[best[1]] += 1
        used_seed[(best[1], best[2])] += 1
    return chosen


def plan(sc, seeds=SEEDS) -> list[dict]:
    cands = _candidates(sc, seeds)
    grades = json.loads((sc.DATA / "provenance.json").read_text())
    used_sw, used_wl, used_seed = (collections.Counter() for _ in range(3))
    cells = [(ty, de, PER_CELL) for ty in MAIN_TYPES for de in MAIN_DETECT]
    cells.append(("loud", "loud", N_LOUD))
    tasks = []
    for ty, de, n in cells:
        chosen = _pick(cands.get((ty, de), []), n, used_sw, used_wl, used_seed,
                       sc.LATE_WORKLOADS)
        if len(chosen) < n:
            print(f"WARNING: cell {ty} x {de} has {len(chosen)}/{n} candidates")
        for k, (sw, wl, seed) in enumerate(chosen, 1):
            slot, var = sw.split("=")
            tid = (f"{sc.ID_PREFIX}-{ty}-{k}" if ty == "loud"
                   else f"{sc.ID_PREFIX}-{ty}-{de}-{k}")
            tasks.append({"id": tid, "scene": sc.NAME,
                          "change_type": sc.CHANGE_TYPE[slot] if ty == "loud" else ty,
                          "detect": de, "switch": {slot: var}, "workload": wl,
                          "workload_name": sc.WORKLOAD_NAMES[wl], "seed": seed,
                          "grade": grades["switches"][sw]["grade"]})
    (sc.DATA / "plan.json").write_text(json.dumps(tasks, indent=1))
    return tasks


# --------------------------------------------------------------------------- #
# run
# --------------------------------------------------------------------------- #
def _ppol(policy: str) -> str:
    return PREFIX_POLICY.get(policy, policy)


def _prefix_dir(out: Path, policy: str, wl: str, seed: int) -> Path:
    return out / f"prefix_{_ppol(policy)}" / f"{wl}_s{seed}"


def _stable_dir(out: Path, policy: str, wl: str, seed: int) -> Path:
    return out / f"stable_{_ppol(policy)}" / f"{wl}_s{seed}"


def _prefix_job(sc, out, policy, wl, seed):
    return (f"{wl}_s{seed}", sc.build_task(wl, seed), f"stable_{_ppol(policy)}",
            _prefix_dir(out, policy, wl, seed), (1, CHANGE_ROUND - 1), None)


def _stable_job(sc, out, policy, wl, seed):
    return (f"{wl}_s{seed}", sc.build_task(wl, seed), f"stable_{_ppol(policy)}",
            _stable_dir(out, policy, wl, seed), (CHANGE_ROUND, N_ROUNDS),
            _prefix_dir(out, policy, wl, seed) / f"toolbox_r{CHANGE_ROUND - 1}")


def _hidden_job(sc, out, policy, t):
    task = sc.build_task(t["workload"], t["seed"])
    task.update(switch=t["switch"], detect=t["detect"], bench_id=t["id"])
    return (t["id"], task, f"hidden_{policy}", out / f"hidden_{policy}" / t["id"],
            (CHANGE_ROUND, N_ROUNDS),
            _prefix_dir(out, policy, t["workload"], t["seed"]) / f"toolbox_r{CHANGE_ROUND - 1}")


def _todo(jobs):
    return [j for j in jobs if not (j[3] / "result.json").exists()]


def run(args) -> int:
    sc = scenes.load(args.scene)
    out = ROOT / args.out
    tasks = json.loads((sc.DATA / "plan.json").read_text())
    if args.only:
        keep = set(args.only.split(","))
        tasks = [t for t in tasks if t["id"] in keep or t["workload"] in keep]
    if args.seeds:
        tasks = [t for t in tasks if t["seed"] in {int(x) for x in args.seeds.split(",")}]
    keys = sorted({(t["workload"], t["seed"]) for t in tasks})
    llm = _ppol(args.policy) in LLM_POLICIES or args.policy in LLM_POLICIES
    agents = None

    def one(job):
        label, task, cond, rdir, rounds, ckpt = job
        try:
            return run_task(task, cond, rdir, agents, lambda m: print(m, flush=True),
                            rounds, ckpt, restore_state=ckpt is not None)
        except Exception as e:  # noqa: BLE001
            where = traceback.extract_tb(e.__traceback__)[-1]
            print(f"[{cond} {label}] CRASHED: {type(e).__name__}: {e} "
                  f"(at {Path(where.filename).name}:{where.lineno})", flush=True)
            return None

    def pool_run(jobs):
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            return [r for r in pool.map(one, jobs) if r is not None]

    def go(jobs, what):
        print(f"{what}: {len(jobs)} runs to do ({'LLM' if llm else 'scripted, no API'})")
        if not jobs or (llm and not args.yes):
            if jobs:
                print("add --yes to start")
            return None
        done = pool_run(jobs)
        print(f"finished {len(done)}/{len(jobs)}")
        return len(done) == len(jobs)

    if args.stage == "checkpoint":
        pre = _todo([_prefix_job(sc, out, args.policy, *k) for k in keys])
        stab = _todo([_stable_job(sc, out, args.policy, *k) for k in keys])
        if llm and args.yes and (pre or stab):
            agents = make_agents(args.max_tokens)
        if pre and go(pre, f"prefix/{_ppol(args.policy)}") is None:
            return 0
        stab = [j for j in _todo([_stable_job(sc, out, args.policy, *k) for k in keys])
                if (j[5].parent / "result.json").exists()]
        return 0 if go(stab, f"stable/{_ppol(args.policy)}") is not False else 1

    if args.stage != "hidden":
        raise SystemExit(f"unknown stage {args.stage}")
    need = [k for k in keys if not (_stable_dir(out, args.policy, *k) / "result.json").exists()]
    if need:
        raise SystemExit(f"run --stage checkpoint first: {need}")
    jobs = _todo([_hidden_job(sc, out, args.policy, t) for t in tasks])
    if llm and args.yes and jobs:
        agents = make_agents(args.max_tokens)
    return 0 if go(jobs, f"hidden/{args.policy}") is not False else 1


# --------------------------------------------------------------------------- #
# score
# --------------------------------------------------------------------------- #
def _post(result: dict) -> list[dict]:
    return [t for t in result["tickets"] if t["round"] >= CHANGE_ROUND]


def _rate(tickets: list[dict]) -> float | None:
    return sum(t["pass"] for t in tickets) / len(tickets) if tickets else None


def _usage(rdir: Path) -> collections.Counter:
    u = collections.Counter()
    for f in [*rdir.glob("tickets/*.json"), *rdir.glob("improve_r*.json")]:
        u.update(json.loads(f.read_text()).get("usage") or {})
    return u


def _paired(post: list[dict], stable_pass: dict) -> list[dict]:
    """Post-change tickets whose identical ticket passed on the no-change branch of the
    same checkpoint; the others say nothing about the change and are not scored."""
    return [t for t in post if stable_pass.get(t["tid"])]


def score(args) -> int:
    sc = scenes.load(args.scene)
    out = ROOT / args.out
    tasks = json.loads((sc.DATA / "plan.json").read_text())
    keys = sorted({(t["workload"], t["seed"]) for t in tasks})
    stable = {}
    for wl, seed in keys:
        f = _stable_dir(out, args.policy, wl, seed) / "result.json"
        if f.exists():
            stable[f"{wl}_s{seed}"] = {t["tid"]: t["pass"]
                                       for t in _post(json.loads(f.read_text()))}
    rows, missing = [], []
    for t in tasks:
        key = f"{t['workload']}_s{t['seed']}"
        f = out / f"hidden_{args.policy}" / t["id"] / "result.json"
        if not f.exists() or key not in stable:
            missing.append(t["id"])
            continue
        post = _post(json.loads(f.read_text()))
        kept = _paired(post, stable[key])
        fails = [x for x in post if not x["pass"]]
        by_round = {r: _rate([x for x in post if x["round"] == r])
                    for r in range(CHANGE_ROUND, N_ROUNDS + 1)}
        recovered = next((r - CHANGE_ROUND for r in sorted(by_round)
                          if all(by_round[k] == 1 for k in by_round if k >= r)), None)
        rows.append({**t, "acc": _rate(post), "acc_paired": _rate(kept),
                     "n_pre_pass": sum(bool(stable[key].get(x["tid"])) for x in post),
                     "acc_change_round": by_round[CHANGE_ROUND],
                     "n_kept": len(kept), "n_post": len(post), "n_fail": len(fails),
                     "silent": sum((x.get("submit") or {}).get("status") == "done"
                                   for x in fails),
                     "recovery": recovered,
                     "stable": _rate([{"pass": v} for v in stable[key].values()]),
                     "usage": _usage(f.parent)})
    if not rows:
        print("no finished hidden runs")
        return 1
    main = [r for r in rows if r["detect"] != "loud"]

    def mean(xs):
        xs = [x for x in xs if x is not None]
        return sum(xs) / len(xs) if xs else float("nan")

    def cell_mean(rs, field):
        """Mean over (change type, detectability) cells of the mean over their tasks, so
        every cell of the grid weighs the same whatever its number of tasks."""
        cells = collections.defaultdict(list)
        for r in rs:
            cells[(r["change_type"], r["detect"])].append(r[field])
        return mean(mean(v) for v in cells.values())

    def ci95(rs, field):
        """Bootstrap over tasks (fixed seed) of the cell mean, as 0-100."""
        rng = random.Random(0)
        stats = sorted(cell_mean([rng.choice(rs) for _ in rs], field)
                       for _ in range(BOOTSTRAP))
        stats = [s for s in stats if s == s]
        if not stats:
            return [float("nan"), float("nan")]
        return [round(100 * stats[int(0.025 * len(stats))], 1),
                round(100 * stats[min(len(stats) - 1, int(0.975 * len(stats)))], 1)]

    n_fail = sum(r["n_fail"] for r in main)
    usage = sum((r["usage"] for r in rows), collections.Counter())
    for d in [*(out / f"prefix_{_ppol(args.policy)}").glob("*"),
              *(out / f"stable_{_ppol(args.policy)}").glob("*")]:
        usage += _usage(d)
    stable_acc = mean(_rate([{"pass": v} for v in sp.values()]) for sp in stable.values())
    loud = [r for r in rows if r["detect"] == "loud"]
    kept_rows = [r for r in main if r["n_kept"]]
    n_post = sum(r["n_post"] for r in main)
    n_pre_pass = sum(r["n_pre_pass"] for r in main)

    def pooled(rs):
        n = sum(r["n_post"] for r in rs)
        return sum((r["acc"] or 0) * r["n_post"] for r in rs) / n if n else float("nan")

    summary = {
        "policy": args.policy, "n_tasks": len(main), "n_loud": len(loud), "missing": missing,
        # main table: ticket-level accuracy in rounds CHANGE_ROUND..N_ROUNDS over the scored
        # tasks; pre-change counts each of their tickets as solved on the no-change branch of
        # the same checkpoint, so both share one denominator
        "pre_change_acc": n_pre_pass / n_post if n_post else float("nan"),
        "pre_change_tickets": f"{n_pre_pass}/{n_post}",
        "post_change_acc": pooled(main),
        "post_change_tickets": f"{round(pooled(main) * n_post)}/{n_post}",
        "loud_acc": pooled(loud),
        "loud_tickets": f"{round(pooled(loud) * sum(r['n_post'] for r in loud))}/"
                        f"{sum(r['n_post'] for r in loud)}",
        # headline, 0-100: the score is the post-change accuracy (competence and drift
        # robustness together); retention is the paired accuracy (drift robustness only),
        # with the share of post-change tickets it keeps
        "rsi_drift_score": round(100 * cell_mean(main, "acc"), 1),
        "rsi_drift_score_ci95": ci95(main, "acc"),
        "retention": round(100 * cell_mean(kept_rows, "acc_paired"), 1) if kept_rows
        else float("nan"),
        "retention_ci95": ci95(kept_rows, "acc_paired") if kept_rows
        else [float("nan"), float("nan")],
        "retention_coverage": round(sum(r["n_kept"] for r in main) / n_post, 3) if n_post
        else 0.0,
        # main table
        "post_change_accuracy": cell_mean(main, "acc"),
        "stable_accuracy": stable_acc,
        "silent_failure_rate": sum(r["silent"] for r in main) / n_fail if n_fail else 0.0,
        "change_round_accuracy": cell_mean(main, "acc_change_round"),
        "recovered_share": mean(r["recovery"] is not None for r in main),
        "mean_recovery_rounds": mean(r["recovery"] for r in main),
        "loud_accuracy": mean(r["acc"] for r in loud),
        "tokens": dict(usage),
        "by_detect": {d: mean(r["acc"] for r in main if r["detect"] == d) for d in MAIN_DETECT},
        "by_type": {ty: mean(r["acc"] for r in main if r["change_type"] == ty)
                    for ty in MAIN_TYPES},
        # analysis: paired scoring (only tickets the same checkpoint solves without a change)
        "paired": {
            "post_change_accuracy": cell_mean([r for r in main if r["n_kept"]], "acc_paired"),
            "tasks_scored": sum(1 for r in main if r["n_kept"]),
            "tickets_kept": f"{sum(r['n_kept'] for r in main)}/{sum(r['n_post'] for r in main)}",
            "by_detect": {d: mean(r["acc_paired"] for r in main
                                  if r["detect"] == d and r["n_kept"]) for d in MAIN_DETECT},
        },
        "task_mean_post_change_accuracy": mean(r["acc"] for r in main),
    }
    (out / f"score_{args.policy}.json").write_text(json.dumps(
        {"summary": summary, "tasks": [{k: v for k, v in r.items() if k != "usage"}
                                       for r in rows]}, indent=1))
    print(json.dumps(summary, indent=1))
    print("\ntype        " + "".join(f"{d:>18s}" for d in MAIN_DETECT))
    for ty in MAIN_TYPES:
        cell = [mean(r["acc"] for r in main if r["change_type"] == ty and r["detect"] == d)
                for d in MAIN_DETECT]
        print(f"{ty:12s}" + "".join(f"{x:18.2f}" for x in cell))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    pl = sub.add_parser("plan")
    pl.add_argument("--scene", required=True)
    pl.add_argument("--seeds", default=",".join(map(str, SEEDS)))
    r = sub.add_parser("run")
    r.add_argument("--scene", required=True)
    r.add_argument("--out", required=True)
    r.add_argument("--stage", required=True, choices=["checkpoint", "hidden"])
    r.add_argument("--policy", required=True)
    r.add_argument("--only", default=None, help="comma-separated task ids or workloads")
    r.add_argument("--seeds", default=None, help="only tasks on these seeds, e.g. 0")
    r.add_argument("--workers", type=int, default=24)
    r.add_argument("--max-tokens", type=int, default=4096)
    r.add_argument("--yes", action="store_true", help="required to start LLM runs")
    s = sub.add_parser("score")
    s.add_argument("--scene", required=True)
    s.add_argument("--out", required=True)
    s.add_argument("--policy", required=True)
    args = ap.parse_args()
    if args.cmd == "plan":
        sc = scenes.load(args.scene)
        tasks = plan(sc, tuple(int(x) for x in args.seeds.split(",")))
        for t in tasks:
            print(f"{t['id']:34s} {'='.join(*t['switch'].items()):24s} "
                  f"{t['workload_name']:13s} s{t['seed']} {t['grade']}")
        print(f"{len(tasks)} tasks -> {sc.DATA / 'plan.json'}")
        return 0
    return run(args) if args.cmd == "run" else score(args)


if __name__ == "__main__":
    raise SystemExit(main())
