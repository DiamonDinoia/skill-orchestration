"""Hook tests: the SessionStart output of scripts/models.py and the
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
TIERS = ("intern", "junior", "senior", "principal", "super")
PAID = {"intern": "haiku, sonnet, opus", "junior": "haiku, sonnet, opus", "senior": "sonnet, opus",
        "principal": "opus", "super": "opus"}


def tier_lines(out):
    return {ln.split(": ")[0]: ln.split(": ", 1)[1] for ln in out if ln.split(": ")[0] in TIERS}


def test_session_start_without_cache_prints_paid_ladders():
    with tempfile.TemporaryDirectory() as d:
        env = {**os.environ, "HOME": d, "XDG_CONFIG_HOME": d + "/xdg", "ORCHESTRATION_CACHE_DIR": d + "/cache"}
        r = subprocess.run([sys.executable, str(ROOT / "scripts/models.py")], env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    out = r.stdout.splitlines()
    assert out[0].startswith("No model scores yet; a background refresh started."), out
    assert tier_lines(out) == PAID, out
    print("session start with no cache: exit 0, no-scores message, paid-only ladders (scoring: tests/test_models.py)")


def test_subagent_start_payload():
    for stdin in ('{"hook_event_name": "SubagentStart", "agent_type": "orchestration:junior"}', "", "not json"):
        r = subprocess.run([sys.executable, str(ROOT / "scripts/subagent-context.py")], input=stdin,
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        h = json.loads(r.stdout)["hookSpecificOutput"]
        assert h["hookEventName"] == "SubagentStart"
        assert "at most 5 lines: status, artifact paths, counts, blockers" in h["additionalContext"]
        assert "strictly cheaper tier or a flatiron relay" in h["additionalContext"]
    for agent in ("fi-relay",):  # relays cannot dispatch: no output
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
