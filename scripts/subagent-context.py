#!/usr/bin/env python3
"""SubagentStart hook: inject the child report schema and the recursion rule.

Reads the hook payload on stdin and ignores it. Every error path exits 0.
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
    sys.stdin.read()
except Exception:
    pass
print(json.dumps({"hookSpecificOutput": {"hookEventName": "SubagentStart", "additionalContext": CONTEXT}}))
