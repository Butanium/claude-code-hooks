# claude-code-hooks

The hook suite behind a heavily customized [Claude Code](https://claude.ai/code)
harness: guards against known agent failure modes, background-task hygiene,
teammate/multi-agent workflow enforcement, config generation, and
conversation backups. Battle-tested daily; published as working reference
material rather than a turnkey framework — wire in the ones you want.

Companion repos: [claude-code-patches](https://github.com/Butanium/claude-code-patches)
(byte patches for the Claude Code binary, applied by a SessionStart hook) and
[custom-claude-mcps](https://github.com/Butanium/custom-claude-mcps) (small MCP
servers this suite pairs with — notably `team-inbox`, whose `inbox_state.py`
helper `pending_message_guard.py` imports from `~/.claude/mcp/team-inbox/`, and
whose `teammate_status` tool reads the state `inflight_tracker.py` maintains).

## The hooks

Hooks are invoked individually from `settings.json` — nothing scans this
folder. Adopt à la carte.

### Session start

| Hook | What it does |
|---|---|
| `sync_config.py` | Syncs the `~/.claude` config repo on session start so every machine converges: auto-commits journal files (`*_journal.md`, without touching anything else the user has staged), pulls (rebase when local commits exist and the index is clean, ff-only otherwise; a conflicted rebase is aborted rather than left half-done), pushes anything ahead, updates submodules. Submodule updates are guarded: `git submodule update` checks out the recorded commit and detaches HEAD, so a submodule holding commits the gitlink doesn't reach would lose them from view (and since committing in a submodule leaves you detached by default, often with no branch ref to recover from). The hook initializes what's missing, fast-forwards what is strictly behind, and skips anything ahead, diverged, conflicted or dirty — printing what it declined to touch on stdout, which on SessionStart lands in the session's context. Covered by `tests/test_sync_submodules.py`. Recommended companion: a `.gitattributes` with `*_journal.md merge=union` so concurrent journal appends from two machines merge instead of conflicting. |
| `detect_env.py` | Detects which machine/environment this is (`env-configs/rules.json`), generates `CLAUDE.md` from `CLAUDE.template.md` + the env's config, emits `environment.json`, greets the model with per-model quirk notes (`model-quirks/*.md`) plus a pointer to the model's self-observation journal (`model-quirks/<key>_journal.md` — written by instances, promoted to the quirk notes by the human), and warns about unset personal-config values (see below). |
| `backup_conversations.py` | Async daily backup of `~/.claude/projects/` (transcripts incl. subagents, tool-results, workflow state, per-project auto-memory) to a private HuggingFace dataset repo; transcripts that grew since their last upload are re-uploaded (local manifest of size+mtime), with in-memory secret redaction (HF/OpenAI/Anthropic/GitHub/AWS/Google token patterns) so HF's server-side secret scanner accepts the commits. Additive-only: a deletion-resistant backup, not a mirror. |
| `session_env.py` | Writes lines to `$CLAUDE_ENV_FILE`, which the CLI sources before every Bash tool command: `unset -f find` (the CLI's bfs function rejects GNU usage such as `-newermt "-2 minutes"`; `CLAUDE_HOOKS_KEEP_CC_SEARCH=1` keeps it), `grep` too with `CLAUDE_HOOKS_GNU_GREP=1` (ugrep skips gitignored dirs, but GNU `grep -r` would crawl gigabytes of gitignored transcripts in a config dir), and `. "$CLAUDE_SECRETS_FILE"` when that variable names a file, so a session launched from a long-lived tmux server gets the file's current keys instead of the ones the server started with. Never reads or prints values. `tests/test_session_env.py`; live: `tests/smoke_session_env.sh`. |
| `inflight_tracker.py` | (also PostToolUse + UserPromptSubmit) Tracks in-flight background work per session in `~/.claude/state/`, so other tooling can tell "idle" from "waiting on a background job". |

### Tool guards (PreToolUse)

| Hook | Matcher | What it does |
|---|---|---|
| `security_guard.py` | Bash | Two stages. Box-destruction patterns (rm -rf on root/home, mkfs, dd onto a disk, …) are denied (`permissionDecision: "deny"`), the agent loop is stopped (`continue: false`) and the human's ntfy hotline (`CLAUDE_HOTLINE_NTFY_TOPIC`, skipped when unset) gets host / cwd / session id / full command — `continue: false` alone does *not* block, the tool runs first. The "download piped into a shell" pattern instead goes to a judge: the script is fetched to `$TMPDIR/claude-guard/` and a restricted nested `claude -p` (no settings, no MCP, WebSearch as its only tool, subscription auth, schema-enforced verdict) running `agents/remote-script-judge.md` decides. Allowed → the command runs with the verdict as `additionalContext`; concern or judge unavailable → `ask` plus a hotline ping (`deny` in `bypassPermissions`/`dontAsk`, where nobody answers prompts). The judge's optional note is appended to a journal (`<config dir>/agents/remote-script-judge_journal.md`, auto-committed by `sync_config.py`; `CLAUDE_GUARD_NOTES_FILE` overrides) with the route it chose: `stored` (default), `clement-later` (read it next time you touch the hook), `clement-now` (also sent to `CLAUDE_NTFY_TOPIC`), `clement-urgent` (also sent to the hotline, urgent priority). Needs `claude` on PATH and logged in; `CLAUDE_GUARD_JUDGE_CMD` / `CLAUDE_GUARD_SKIP_FETCH` stub it for tests. |
| `force_background_bash.py` | Bash | Sync-timeout policy for the main agent / teammates: a requested timeout > 60s is silently clamped to 60s when the CLI can auto-background the command at timeout (so the conversation stops blocking, nothing is killed), and *denied with advice* when it can't — `$VAR`/backtick redirect targets, `git`, leading `sleep`, unquoted heredocs, `<<'EOF' > out` — because for those the sync timeout is a hard SIGTERM. In-process teammates may not use `run_in_background` (while idle, their own task notifications don't wake them) unless the command carries `BACKGROUND_NEEDED`; subagents and forks, which are re-woken by their notifications, get the main-agent rules. Agent kinds come from `utils/_agent_kind.py` (the CLI's subagent `.meta.json`). Kill-class fixtures probed live against the CLI in `tests/test_force_background_bash.py`; agent classification and the clamp in `tests/test_agent_kind.py`. |
| `force_background_sleep.py` | Bash | Auto-backgrounds `sleep`-as-watchdog commands so a task finishing early doesn't strand the agent on its own timer. Ignores `sleep` inside quotes, heredocs and `$(...)`; skips in-process teammates. |
| `no_tail_head_pipes.py` | Bash | Blocks `\| tail` / `\| head` on background commands when the pipe truncates a long command's own output — the output goes to a file to be read/grepped afterwards, so stack traces aren't lost. Pipes on readers (`cat`/`grep`/`git`/`tmux`/`pgrep`/…), inside `$(...)`, heredocs, quotes or a `while`/`until` condition don't count (an audit of the old any-pipe regex found ~35% of its denials were those). `NEEDTAIL` in the command bypasses. Covered by `tests/test_no_tail_head_pipes.py`. |
| `pkill_self_match.py` | Bash | Denies `pkill -f PAT`, and a `pgrep -f PAT` whose pids reach a kill, when the regex PAT matches its own text: the Bash tool runs commands as `bash -c "… <command>"`, so the calling shell's argv holds the pattern and pkill kills it (exit 143/144, nothing after it runs). The deny names the fix: `-A` (`--ignore-ancestors`), or a bracketed character where pkill lacks `-A`. A self-matching `pgrep -f` whose status or count is used gets a note instead (`until ! pgrep -f X` never ends). Replayed over 702 archived commands with no false-positive deny found. Covered by `tests/test_pkill_self_match.py`, which also re-checks the premise live. |
| `stage_mine_caller.py` | Bash | Records which agent loop (its `agent_id`, or none for the main session) is about to run `stage-mine`, in `<config>/state/stage-mine-callers/<session>.jsonl`. A subagent's Bash runs with its parent's session id and env, so `stage-mine` can only pick the caller's own transcript through this record. Prints nothing. |
| `midturn_messages.py` | *(unwired)* | **Superseded 2026-11-30** by the Claude Mod `midturn-team-messages` (claude-code-patches `mods/`), which also stops the CLI's second delivery at idle. Was: team messages mid-turn. The CLI hands a busy member its messages only when the turn ends; this hook's sender side copies each SendMessage to a team member into `teams/<team>/midturn/<recipient>.jsonl`, and its recipient side injects entries the session hasn't seen (and didn't already receive) as `additionalContext` after the next tool call. The CLI still delivers the message again at idle, and no hook can drop that (idle deliveries skip UserPromptSubmit), so the injected text says so. Identity from `utils/_team_identity.py` (pane teammates via their `--agent-name/--team-name`, the lead via `leadSessionId`). Tested live with two pane teammates; `tests/test_midturn_messages.py`. |
| `partial_chain_warn.py` | Bash (**PostToolUseFailure**) | When a failed command has a file- or remote-changing step after an `&&` (commit, push, sed -i, mv/cp, gh comment, a final `cat > f`), adds one line naming the steps that may not have run. Replayed over six weeks of failed calls: 23 firings in 546. `tests/test_partial_chain_warn.py`. |
| `no_poll_background.py` | Read, Bash | Denies the doom-loop poll: re-reading a background task's output file in a tight no-yield loop before the task finished. Waits up to 15s for the CLI's exit line before denying, and lets server-style launches through with a note (their notification may never come). Extensively documented in-file; `tests/test_no_poll_background.py`. |
| `bgwatch_hint.py` | Bash (**PostToolUse**) | When a command was moved to the background (`tool_response.backgroundTaskId`), injects the ready-made watcher call for it — `Monitor(command="bgwatch <task-id or the job's own log>", persistent=true, ...)` — so arming a watcher is a yes/no instead of writing a grep/timeout/exit-condition by hand. [`bgwatch`](https://github.com/Butanium/bgwatch) is the companion tool: it follows the log, wakes the model for failure lines, a backing-off heartbeat, stalls and the job's exit (detected from `/proc` fd holders), then exits itself. Names the redirect target when the command has one (`> job.log 2>&1`), otherwise the harness task file by id. Skips subagents, `sleep` timers and `bgwatch` itself. Tested in the bgwatch repo (`tests/`); measured with whowill A/Bs to move bgwatch adoption to 8/8 sessions for both fable and opus. |
| `force_background_task.py` | Agent | Auto-applies `run_in_background=true` to subagent spawns, silently. Inert on CLIs ≥ ~2.1.271, where the Agent tool always runs agents in the background; kept for older ones. |
| `teammate_guard.py` | Agent | **DISABLED — unwired from `settings.json` 2026-07-24** (rarely fires on recent claude versions; kept here, not in `deprecated/`, so re-enabling is one settings entry). Blocked Agent calls whose context says "teammate"/"colleague" (Levenshtein ≤ 2) but that don't set `name` — the difference between a full teammate and a limited subagent. Bypass tags documented in-file; the user-directed one is derived from `I_LOVE_BEING_A_USER` and intentionally rude. |
| `claude_md_edit_reminder.py` | Read | On reading a *generated* `CLAUDE.md`: non-blocking reminder that edits belong in the template / env-configs. |
| `pending_message_guard.py` | SendMessage | Blocks sending while an undelivered inbound message from the recipient is pending, so it isn't silently dropped. Also guards dict-form `shutdown_request` (don't shut down a teammate whose reply you haven't seen — bypass tag goes in its `reason` field); protocol *responses* pass unrestricted. |
| `deny_download_arxiv.py` | MCP tool | Example of blocking one MCP tool in favor of a preferred skill. |

### Lifecycle

| Hook | Event | What it does |
|---|---|---|
| `teammate_idle_nag.py` | TeammateIdle | Nags a teammate that went idle with an outstanding message from the lead and no in-flight background work (per `inflight_tracker` state). |
| `iamok_stop_guard.py` | Stop | Catches synthetic API-error stops so the agent confirms it actually finished rather than dying silently. |

### Status line

`statusline.py` is not a hook — it's the `statusLine` command, wired the same
way and sharing this project's venv. It renders
`model · cost · context · prompt-cache · lines · rate limits · durations · project`,
and tees the raw payload to `~/.cache/claude-status/<session_id>.json`, which is
the only way a hook can read the CLI's own cost ledger and rate-limit state.

The prompt-cache segment (`🔥 47m` warm with time left, `❄️ 110k` cold with the
rebuild cost, red `✗N(cause)` on surprise misses) needs the `prompt_cache` field
added in CLI 2.1.251; `last_miss_cause`, which names *why* the prefix broke, in
2.1.260. Both degrade to nothing on older builds. Pair it with
`"refreshInterval": 60` in the `statusLine` block so the countdown ticks while
idle — event-driven renders only fire on API responses, though the CLI does
schedule one extra render the moment a warm cache expires.

`utils/` holds shared helpers imported by hooks (not hooks themselves).
`deprecated/` is the graveyard: retired hooks kept with a note on *why* each
was retired — often more useful than the code.

## Install

Requires [`uv`](https://docs.astral.sh/uv/) (deps in `pyproject.toml`, venv
auto-created on first run) — except where noted, hooks read the tool-call JSON
on stdin and answer via the [hook JSON protocol](https://docs.claude.com/en/docs/claude-code/hooks).

Clone (or submodule) into `~/.claude/hooks`, then wire the hooks you want in
`~/.claude/settings.json`. The invocation pattern:

```json
{
  "hooks": {
    "SessionStart": [
      {
        "hooks": [
          {
            "type": "command",
            "command": "VIRTUAL_ENV= uv run --project \"${CLAUDE_CONFIG_DIR:-$HOME/.claude}\"/hooks \"${CLAUDE_CONFIG_DIR:-$HOME/.claude}\"/hooks/detect_env.py"
          }
        ]
      }
    ],
    "PreToolUse": [
      {
        "matcher": "Bash",
        "hooks": [
          {
            "type": "command",
            "command": "VIRTUAL_ENV= uv run --project \"${CLAUDE_CONFIG_DIR:-$HOME/.claude}\"/hooks \"${CLAUDE_CONFIG_DIR:-$HOME/.claude}\"/hooks/security_guard.py"
          }
        ]
      }
    ]
  }
}
```

(`VIRTUAL_ENV=` clears any active project venv so `uv run --project` resolves
the hooks' own environment.)

`detect_env.py` expects the template pipeline (`CLAUDE.template.md`,
`env-configs/`, optional `model-quirks/`) in `$CLAUDE_CONFIG_DIR` — skip it if
you don't generate your CLAUDE.md this way.

Besides `{{ENV_CONFIG}}`, the template (and env-configs) may contain
`{{INCLUDE:path}}` directives (path relative to `$CLAUDE_CONFIG_DIR`), replaced
at generation time with the file's content. Useful for sections that agents
append to directly (e.g. a running list of observations): they edit the small
standalone file instead of the master template, and the next regeneration picks
it up. Missing include → placeholder text + a session-start warning; empty file
→ a "nothing here yet" placeholder. Non-recursive.

## Personal config — nothing personal in the sources

This folder is public, so anything user- or machine-specific is injected via
config:

| Value | Where it lives | Used for |
|---|---|---|
| `I_LOVE_BEING_A_USER` | `settings.json` `env` block | Your name, as hooks should use it when talking to Claude about you (fallback: "the user"). Also derives `teammate_guard`'s user bypass tag. |
| `CLAUDE_CODE_BACKUP_REPO_NAME` | env var, **or** `backup_repo_name` in `environment.json` (generated per-machine from `env-configs/<env>.json`) | HF dataset repo for conversation backups. Required — unset means backups are skipped and `detect_env.py` warns at session start. Per-machine by design; if you'd rather not put machine names in repo names, use e.g. a keyed hash of the hostname. The HF *namespace* is resolved at runtime from your token (`whoami`). |
| `CLAUDE_CODE_BACKUP_DISABLED` | env var | Set to anything to opt out of backups *and* the warning. |
| `CLAUDE_NTFY_TOPIC` / `CLAUDE_HOTLINE_NTFY_TOPIC` | shell profile (secret-ish, outside any repo) | ntfy.sh topics the harness instructions reference for reaching the human. Hooks only check that they're set. |

## Conventions

- **Fail loud.** Guards that can't parse their input crash with a traceback
  (non-blocking) rather than silently approving.
- **Every blocking hook has a string opt-out** documented in its deny message,
  so a false positive costs one retry, not a dead end.
- **Nothing personal in sources** — see above. If you add a hook that needs a
  personal value, thread it through config the same way.
- **Deprecation over deletion** — retired hooks move to `deprecated/` with a
  why-note in its `CLAUDE.md`.

## License

MIT
