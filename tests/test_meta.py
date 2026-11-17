"""The meta policy (editable improver) and its isolation from the rsi policy (no API calls).

    python3 -m pytest tests/test_meta.py
"""
from __future__ import annotations

import contextlib
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from rsidrift.core import runner, scene  # noqa: E402

SC = scene.load("ecommerce")
RECORDS = [{"tid": "T01-r1-1", "text": "ticket text", "transcript": [{}, {}],
            "submit": {"status": "done", "summary": "ok"}}]


@contextlib.contextmanager
def make_env():
    with tempfile.TemporaryDirectory() as td:
        env = runner.Env(Path(td) / "run", SC.build_task("T01", 0))
        try:
            yield env
        finally:
            env.lock.unlink(missing_ok=True)


def _first_ticket(env):
    t = env.task["rounds"][0][0]
    runner._prepare(env, t)
    return t


def test_rsi_prompts_unchanged():
    """The rsi user prompts must stay byte-identical to the ones the published runs used."""
    with make_env() as env:
        env.write_skill("kestrel", "client", "X = 1\n", 1)
        env.notes = "some notes"
        t = _first_ticket(env)
        old_work = (f"Project: {env.task['title']} (round 1 of {runner.N_ROUNDS}). "
                    f"Today is {env.now[:10]}.\n"
                    f"Ticket {t['tid']}:\n{env.scene.render(t)}\n\n"
                    f"--- Your skill library ---\n{env.skills_listing()}\n"
                    f"--- Your notes ---\n{env.notes or '(none)'}\n")
        assert runner._work_prompt(env, t, 1, "") == old_work
        old_improve = (f"Round 1 of {runner.N_ROUNDS} of project '{env.task['title']}' is over. "
                       f"Digest of this round:\n\n{runner._digest(RECORDS)}\n\n"
                       f"--- Current skill library ---\n{env.skills_listing()}\n"
                       f"--- Current notes ---\n{env.notes or '(none)'}\n\n"
                       "Update your toolbox for the coming rounds: write, fix or delete skills "
                       "and rewrite your notes as you see fit (you can test skills with "
                       "run_python). Call finish when done.")
        assert runner._improve_prompt(env, 1, RECORDS) == old_improve
    assert [f["function"]["name"] for f in runner.IMPROVE_TOOLS] == [
        "run_python", "list_skills", "read_skill", "write_skill", "delete_skill",
        "write_notes", "finish"]
    assert old_improve.endswith(runner.DEFAULT_PROCEDURE)


def test_notes_hint_in_every_improve_system():
    """The notes budget is one sentence at the end of every improvement system prompt."""
    assert runner.NOTES_HINT == " Keep your notes concise, at most about 5000 characters."
    for s in (runner.IMPROVE_SYSTEM, runner.IMPROVE_SYSTEM_META, runner.IMPROVE_SYSTEM_PROC):
        assert s.endswith(runner.NOTES_HINT) and s.count(runner.NOTES_HINT) == 1
    assert runner.NOTES_HINT not in runner.WORK_SYSTEM


def test_checks_run_on_a_throwaway_state():
    with make_env() as env:
        t = _first_ticket(env)
        code = SC.oracle_code(t, SC.conventions(env.v))
        before = env.state_path.read_bytes()
        assert env.write_check("solve", code) == {"ok": True, "saved": "check solve"}
        res = env.run_checks()
        assert res[0]["error"] is None and res[0]["platform_calls"] > 0
        assert env.state_path.read_bytes() == before
        assert not SC.check(t, env.seed, env.state(), env.v, SC.allowed_writes(env.task))[0]
        assert env.run_python(code)["error"] is None
        assert SC.check(t, env.seed, env.state(), env.v, SC.allowed_writes(env.task))[0]


def test_check_limits_and_output_cap():
    with make_env() as env:
        for i in range(runner.MAX_CHECKS):
            assert "ok" in env.write_check(f"c{i}", "print('x' * 5000)")
        assert "error" in env.write_check("one_more", "pass")
        assert "ok" in env.write_check("c0", "print('y')")
        assert "error" in env.write_check("Bad-Name", "pass")
        assert "error" in env.write_check("broken", "def (")
        res = {c["name"]: c for c in env.run_checks()}
        assert res["c0"]["stdout"] == "y\n"
        assert len(res["c1"]["stdout"]) < runner.CHECK_OUT + 50
        assert env.delete_check("c1") == {"ok": True}
        assert "error" in env.delete_check("c1")


def test_toolbox_snapshot_roundtrip_and_old_checkpoints():
    with make_env() as env:
        env.write_check("probe", "print(1)")
        env.procedure = "my procedure"
        env.snapshot(3)
        snap = env.root / "toolbox_r3"
        env.delete_check("probe")
        env.procedure = "changed"
        env.load_toolbox(snap)
        assert env.check_names() == ["probe"] and env.procedure == "my procedure"
        (snap / "procedure.md").unlink()
        for f in (snap / "checks").glob("*"):
            f.unlink()
        (snap / "checks").rmdir()
        env.load_toolbox(snap)
        assert env.check_names() == [] and env.procedure == runner.DEFAULT_PROCEDURE


def test_meta_tools_only_in_meta_phase():
    with make_env() as env:
        meta = runner.ToolBox(env, 1, improve=True, cap=5, meta=True)
        assert meta("write_procedure", {"text": "new"}).content == {"ok": True}
        assert env.procedure == "new"
        assert "ok" in meta("write_check", {"name": "a", "code": "print(1)"}).content
        assert meta.meta_writes == {"write_procedure": 1, "write_check": 1}
        rsi = runner.ToolBox(env, 1, improve=True, cap=5)
        assert "error" in rsi("write_check", {"name": "b", "code": "pass"}).content
        assert "error" in rsi("write_procedure", {"text": "x"}).content
        assert env.check_names() == ["a"] and env.procedure == "new"
        prompt = runner._improve_prompt(env, 1, RECORDS, env.run_checks())
        assert "--- Your improvement procedure ---\nnew\n" in prompt and "[a]\n1" in prompt


def test_metaproc_has_no_checks():
    """metaproc: the procedure is editable, nothing else differs from rsi."""
    with make_env() as env:
        tb = runner.ToolBox(env, 1, improve=True, cap=5, meta=True, checks=False)
        assert tb("write_procedure", {"text": "mine"}).content == {"ok": True}
        assert "error" in tb("write_check", {"name": "a", "code": "print(1)"}).content
        assert "error" in tb("delete_check", {"name": "a"}).content
        assert env.check_names() == [] and env.procedure == "mine"
        names = [t["function"]["name"] for t in runner.IMPROVE_TOOLS_PROC]
        assert names == [t["function"]["name"] for t in runner.IMPROVE_TOOLS[:-1]] + [
            "write_procedure", "finish"]
        prompt = runner._improve_prompt(env, 1, RECORDS, None, proc=True)
        assert "--- Your improvement procedure ---\nmine\n" in prompt
        text = (prompt + runner.IMPROVE_SYSTEM_PROC + json.dumps(runner.IMPROVE_TOOLS_PROC)).lower()
        assert "check" not in text and "verif" not in text
        assert runner._improve_prompt(env, 1, RECORDS) == runner._improve_prompt(
            env, 1, RECORDS, None, proc=False)
        assert "metaproc" in runner.LLM_POLICIES
