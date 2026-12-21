#!/usr/bin/env python3
"""force_background_bash.py clamps long sync timeouts and never denies on command shape.

The shapes below were denied until 2026-12-21, when the CLI was found to move them
to the background at timeout like any other command (ENGINEERING_LOGS.md).

Run: python3 tests/test_force_background_bash.py
"""

import json
import subprocess
import sys
from pathlib import Path

HOOK = Path(__file__).resolve().parent.parent / "force_background_bash.py"


def run(command, timeout):
    payload = {"tool_name": "Bash", "tool_input": {"command": command, "timeout": timeout}}
    res = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(payload), capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout)["hookSpecificOutput"] if res.stdout.strip() else None


for command in (
    "uv run job.py > $S/out 2>&1",
    "git clone https://example.com/x.git",
    "python3 - <<EOF\nprint(1)\nEOF",
    "python3 - <<'EOF' > out\nprint(1)\nEOF",
    "diff <(sort a) <(sort b)",
):
    out = run(command, 120000)
    assert out and "permissionDecision" not in out, (command, out)
    assert out["updatedInput"] == {"command": command, "timeout": 60000}, (command, out)
    assert run(command, 5000) is None, command

assert run("sleep 90; cat log", 120000) is None, "sleep watchdogs belong to force_background_sleep.py"
print("ALL OK")
