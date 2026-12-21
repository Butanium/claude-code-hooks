#!/usr/bin/env python3
"""PreToolUse hook for Bash sync timeout policy.

- Main agent / teammates, requested sync timeout > 60s:
  clamp the timeout to 60s, silently. The CLI moves a command to background when
  its sync timeout expires (no kill), so the clamp only caps how long the
  conversation blocks. If you expect >60s, use run_in_background=true upfront.
  Exception: on a stock CLI a leading `sleep` may still be killed at timeout;
  force_background_sleep.py backgrounds those, so they are left alone here.
- In-process teammates: block `run_in_background=true` unless the command
  contains the BACKGROUND_NEEDED escape hatch (e.g. starting a server). An idle
  in-process teammate is not woken by its own task notifications or Monitor
  events; they wait until someone messages it. High sync timeouts stay allowed.
- Subagents and forks get the main-agent rules. Until 2026-09-25 they were the
  ones blocked, on the premise that they can't wait for a notification; on
  2.1.280 a subagent that ends its turn with a task running is re-invoked by
  that task's notification (delegation audit, 2026-09-25).

Agent kinds: `utils/_agent_kind` (tmux teammates and the main agent carry no
agent_id; subagents and in-process teammates carry a bare one, told apart by the
CLI's subagent .meta.json).
"""
import json
import sys

from force_background_sleep import is_watchdog
from utils._agent_kind import is_in_process_teammate

CLAMP_MS = 60000


def main():
    data = json.load(sys.stdin)

    if data.get("tool_name") != "Bash":
        sys.exit(0)

    tool_input = data.get("tool_input", {})
    cmd = tool_input.get("command", "")
    in_process = is_in_process_teammate(data)

    # --- In-process teammate: block run_in_background unless escape hatch ---
    if in_process and tool_input.get("run_in_background"):
        if "BACKGROUND_NEEDED" in cmd:
            sys.exit(0)
        print(
            json.dumps(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "deny",
                        "permissionDecisionReason": (
                            "BLOCKED: run_in_background=true in an in-process teammate. "
                            "While you're idle, your own background-task notifications "
                            "and Monitor events don't wake you — they wait until someone "
                            "messages you — so a background job would sit finished and "
                            "unread. Run the command synchronously with a high timeout "
                            "instead (up to timeout=600000, 10 min). If you genuinely "
                            "need a process that outlives the call (e.g. a server), "
                            "include BACKGROUND_NEEDED in the command: "
                            "echo BACKGROUND_NEEDED && your_actual_command"
                        ),
                    }
                }
            )
        )
        sys.exit(0)

    # --- In-process teammate without background: high sync timeouts allowed ---
    if in_process:
        sys.exit(0)

    # --- Main agent / teammate: already background, leave alone ---
    if tool_input.get("run_in_background"):
        sys.exit(0)

    # --- A sleep watchdog: force_background_sleep.py backgrounds it. Both hooks see
    # the original input and the CLI keeps one updatedInput, so a clamp emitted here
    # replaced the sleep hook's run_in_background: `sleep 90; cat …` then blocked 60s
    # in the foreground under an "Auto-backgrounded" note (2026-09-25, 8 of 19 cases).
    if is_watchdog(cmd):
        sys.exit(0)

    # --- Main agent / teammate: sync timeout policy for > 60s requests ---
    timeout = tool_input.get("timeout", 10000)
    if timeout <= CLAMP_MS:
        sys.exit(0)

    # Silent clamp: when the command outlives 60s the CLI's own "moved to the
    # background" result says so; a notice here fired on every >60s request, and
    # 610 of 661 of those commands finished inside 30s (archive sweep, 2026-09-25).
    tool_input["timeout"] = CLAMP_MS
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "updatedInput": tool_input}}))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        # Non-blocking error: surfaced to the user, the command still runs.
        import traceback

        traceback.print_exc()
        sys.exit(1)
