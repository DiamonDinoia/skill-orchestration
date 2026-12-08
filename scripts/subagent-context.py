#!/usr/bin/env python3
"""SubagentStart hook: inject the child report schema and the recursion rule.

Reads agent_type from the stdin payload and prints nothing for a fi-* relay. Every error path exits 0.
"""
import json
import sys

CONTEXT = (
    "Report in at most 5 lines: status, artifact paths, counts, blockers. "
    "Give diffs and logs as path plus counts.\n"
    "You may split your unit and dispatch children only on a strictly cheaper tier "
    "or a flatiron relay. Depth follows the harness limit."
)

try:
    agent = json.loads(sys.stdin.read()).get("agent_type", "")
except Exception:
    agent = ""
if agent.startswith("fi-"):  # relays have Bash only and cannot dispatch
    sys.exit(0)
print(json.dumps({"hookSpecificOutput": {"hookEventName": "SubagentStart", "additionalContext": CONTEXT}}))
