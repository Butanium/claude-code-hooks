#!/usr/bin/env python3
"""worktree-teammate: `isolation: "worktree"` on a named Agent call gives a pane teammate in its worktree.

agent_worktree_teammate.py (a PreToolUse hook) makes the worktree and turns the call into one with
`cwd`; the teammate-cwd patch, or the mod that replaces it, starts the teammate there. Neither
proves anything alone, so this runs both: an interactive lead in a scratch git repo, on the mock
Messages API (no tokens), makes the call.
  patched: a teammate pane opens and sits in <repo>/.claude/worktrees/probe
  stock:   no such pane (stock runs the call as an in-process subagent)
tmux only.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

from _harness import (INCONCLUSIVE, PATCHED, STOCK, MockMessagesAPI, Sandbox, Verdict, is_mod_arm,  # noqa: E402
                      mod_dir_of, wait_for, walk_strings)

PATCH = "worktree-teammate"
COVERS = ("teammate-cwd",)
NEEDS_TMUX = True
HOOK = Path(__file__).resolve().parent.parent.parent / "agent_worktree_teammate.py"
KEY = "sk-ant-mock-worktree-teammate"
LEAD, TASK = "WT-LEAD-GO", "WT-PROBE-TASK"


def _reply(body: dict) -> list[dict]:
    msgs = body.get("messages") or []
    first = "\n".join(walk_strings(msgs[0].get("content"))) if msgs else ""
    if LEAD in first and not any(m.get("role") == "assistant" for m in msgs):
        return [{"type": "tool_use", "id": "toolu_wt", "name": "Agent", "input": {
            "name": "probe", "description": "worktree probe", "prompt": TASK, "isolation": "worktree"}}]
    return [{"type": "text", "text": "ok"}]


def run(binary: Path) -> Verdict:
    settings = {"hooks": {"PreToolUse": [{"matcher": "Agent", "hooks": [
        {"type": "command", "command": f'"{sys.executable}" "{HOOK}"'}]}]}}
    if is_mod_arm(binary):
        settings["env"] = {"CLAUDE_CODE_TEAMMATE_COMMAND": str(mod_dir_of(binary) / "teammate-launch")}
    with MockMessagesAPI(_reply) as mock, Sandbox(binary, "worktree-teammate", settings=settings,
                                                  credentials=False) as sb:
        git = ["git", "-C", str(sb.cwd), "-c", "user.name=t", "-c", "user.email=t@t"]
        (sb.cwd / "README.md").write_text("probe\n")
        for args in (["init", "-q"], ["add", "."], ["commit", "-qm", "init"]):
            subprocess.run([*git, *args], check=True, capture_output=True)
        doc = json.loads((sb.config / ".claude.json").read_text())
        doc["customApiKeyResponses"] = {"approved": [KEY[-20:]], "rejected": []}
        (sb.config / ".claude.json").write_text(json.dumps(doc))
        tree = sb.cwd / ".claude/worktrees/probe"
        sb.trust(tree)
        try:
            sb.start_interactive(["--model", "claude-sonnet-4-5", "--dangerously-skip-permissions"],
                                 env={"ANTHROPIC_BASE_URL": mock.url, "ANTHROPIC_API_KEY": KEY})
        except RuntimeError as e:
            return Verdict(INCONCLUSIVE, f"lead: {str(e)[:200]}")
        lead = sb.panes()[0]["id"]
        sb.tmux("send-keys", "-t", lead, "-l", f"{LEAD}: run the probe.")
        time.sleep(1)
        sb.keys("Enter", target=lead)

        def others() -> list[str]:
            return [p["path"] for p in sb.panes() if p["id"] != lead]

        placed = wait_for(lambda: any(Path(p).resolve() == tree.resolve() for p in others()), timeout=45, step=1)
        paths, made = others(), tree.exists()
    if placed:
        return Verdict(PATCHED, "teammate pane sits in its worktree")
    if not any(TASK in "\n".join(walk_strings(b["body"].get("messages"))) for b in mock.bodies):
        return Verdict(INCONCLUSIVE, f"the agent never ran (worktree made: {made}, panes: {paths})")
    return Verdict(STOCK, f"no teammate pane in the worktree (worktree made: {made}, panes: {paths})")
