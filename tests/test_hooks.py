"""Hook tests: the SessionStart routing table of scripts/models.py and the
SubagentStart payload of scripts/subagent-context.py.

Runs standalone (python3 tests/test_hooks.py) and under pytest.
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FULL = ["flatiron/Qwen/Qwen3.8-27B-FP8", "flatiron/XiaomiMiMo/MiMo-V2.6-Pro-MOPD",
        "flatiron/moonshotai/Kimi-K3", "flatiron/mistralai/Mistral-Medium-3.5-128B",
        "anthropic/claude-haiku-4-5", "anthropic/claude-sonnet-4-5", "anthropic/claude-opus-4-5"]


def session_start(ids, payload=None):
    with tempfile.TemporaryDirectory() as d:
        fix = Path(d) / "fixture.json"
        fix.write_text(payload if payload is not None else json.dumps({"data": [{"id": i} for i in ids]}))
        env = {**os.environ, "HOME": d, "ORCHESTRATION_MODELS_FIXTURE_FILE": str(fix)}
        r = subprocess.run([sys.executable, str(ROOT / "scripts/models.py")], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.splitlines()


def tier_lines(out):
    return {ln.split(":")[0]: ln.split(": ", 1)[1] for ln in out if ln.split(":")[0] in
            ("intern", "junior", "senior", "principal", "super")}


def test_full_list_prints_filtered_ladders():
    out = session_start(FULL)
    t = tier_lines(out)
    assert t["intern"] == "Qwen3.8-27B-FP8, MiMo-V2.6-Pro-MOPD, Kimi-K3, haiku, sonnet, opus", t
    assert t["senior"] == "MiMo-V2.6-Pro-MOPD, Kimi-K3, sonnet, opus", t
    assert t["principal"] == "MiMo-V2.6-Pro-MOPD, Kimi-K3, opus", t
    assert t["super"] == "opus", t
    assert "Mistral" not in "".join(t.values()), "ladder:false model is never a rung"
    table = out[[i for i, ln in enumerate(out) if ln.startswith("Tier ladders")][0]:]
    assert len(table) <= 10, table
    print("full list: ladders match flatiron-routing.json, Mistral absent")


def test_missing_model_disappears():  # positive control: the filter fires
    t = tier_lines(session_start([i for i in FULL if "Kimi" not in i and "opus" not in i]))
    assert "Kimi-K3" not in "\n".join(f"{k}: {v}" for k, v in t.items()), t
    assert "opus" not in t["super"] and t["super"] == "(none)", t
    assert "MiMo-V2.6-Pro-MOPD" in t["senior"], t
    print("positive control: Kimi-K3 and opus removed from every ladder")


def test_empty_and_bad_fixture_print_unfiltered_table():
    for payload in ('{"data": []}', "not json"):
        out = session_start([], payload)
        t = tier_lines(out)
        assert "(none discovered)" in out and any("unfiltered: no model list" in ln for ln in out), out
        assert t["intern"] == "Qwen3.8-27B-FP8, MiMo-V2.6-Pro-MOPD, Kimi-K3, haiku, sonnet, opus", t
        assert len(out) <= 10, out
    print("empty and malformed lists: exit 0, unfiltered table of at most 10 lines")


def test_paid_family_matches_whole_word():  # positive control: a lookalike id must not count
    t = tier_lines(session_start(["flatiron/moonshotai/Kimi-K3", "x/opus-mini-clone", "x/claude-sonnet-4-5"]))
    assert t["super"] == "(none)", t
    assert t["senior"] == "Kimi-K3, sonnet", t
    t = tier_lines(session_start(["x/claude-opus-4-5"]))
    assert t["super"] == "opus", t
    print("paid family: opus-mini-clone is no opus, claude-opus-4-5 is")


def test_subagent_start_payload():
    for stdin in ('{"hook_event_name": "SubagentStart", "agent_type": "orchestration:junior"}', "", "not json"):
        r = subprocess.run([sys.executable, str(ROOT / "scripts/subagent-context.py")], input=stdin,
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        h = json.loads(r.stdout)["hookSpecificOutput"]
        assert h["hookEventName"] == "SubagentStart"
        assert "at most 5 lines: status, artifact paths, counts, blockers" in h["additionalContext"]
        assert "strictly cheaper tier or a flatiron relay" in h["additionalContext"]
    for agent in ("fi-kimi-k3", "fi-glm"):  # relays cannot dispatch: no output
        r = subprocess.run([sys.executable, str(ROOT / "scripts/subagent-context.py")],
                           input=json.dumps({"agent_type": agent}), capture_output=True, text=True)
        assert r.returncode == 0 and r.stdout == "", (agent, r.stdout)
    print("SubagentStart: valid payload for sample, empty and malformed stdin")


def test_hooks_json_registers_both():
    h = json.loads((ROOT / "hooks/hooks.json").read_text())["hooks"]
    assert "scripts/models.py" in h["SessionStart"][0]["hooks"][0]["command"]
    assert "scripts/subagent-context.py" in h["SubagentStart"][0]["hooks"][0]["command"]


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
    print("test_hooks: PASS")
