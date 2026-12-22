# Engineering logs

Append-only. What changed, why, and the gotcha — the reasoning that would
otherwise end up as a comment in the hook.

## 2026-12-21 — the hooks ask the session, not only the binary, what is patched

From 2.1.339 on the `claude` binary holds no JavaScript, so no byte patch can be in it. The
plugins cli-patch-mods and monitor-persistent (claude-code-patches repo, `mods/`) do the same
things as function hooks, and tell the session's shell hooks what they do in
`CLAUDE_CLI_PATCH_MODS` and `CLAUDE_CLI_PATCH_MODS_MONITOR`: `<pid of its claude>:<name>,<name>`.

- `utils/_clipatch.py`: `mod_in_effect(name)` reads those. It compares the pid with
  `CLAUDE_PID`, because a claude started from the session without the plugins inherits both
  variables. `carries_js(data)` tells a build without source from one whose anchors moved.
- `claude_binary()` prefers the binary the hook's own claude runs (`/proc/$CLAUDE_PID/exe`) to the
  installed one: a session started before an update keeps the old binary for hours or days.
- `bgwatch_hint.py` and `agent_worktree_teammate.py` ask `mod_in_effect` first, then look at
  the binary as before, so they are right on both kinds of build.
- `tests/test_clipatch.py` expects UNKNOWN from the binary detectors on a build without
  source, and tests the variables. `CLAUDE_HOOKS_CLAUDE_BIN=<path>` points it at another binary.
- `tests/clipatch/test_worktree_teammate.py` is new: an `isolation: "worktree"` spawn ends in a
  teammate pane inside its worktree, for the byte patch and for the plugin.

## 2026-09-30 — sync_config.py: opt-in `autopush` for private submodules

A session bumped a private submodule's gitlink without pushing the submodule. The
superproject push (`--recurse-submodules=check`) then aborted, and every session start
after that reported the sync hook as failed until someone pushed by hand.

`--recurse-submodules=on-demand` for everything was rejected: it would publish unreviewed
commits to the public submodules, which is the reason `check` is there. Instead, a submodule
marked `autopush = true` in `.gitmodules` gets a plain `git push` before the superproject
push, but only when its pinned commit is on no remote. Unmarked submodules behave as before.
A failed autopush becomes a warning, and the `check` push that follows still blocks the
superproject. Regression case 10 in `tests/test_sync_submodules.py`.

Not covered: a submodule committed but not bumped. `sync_submodules` still warns about it
rather than pushing and bumping, whether or not it is marked `autopush`.

## 2026-09-25 (later) — bgwatch_hint.py: full hint once per session, auto-backgrounded commands only past 2 min

The hint added about 1,000 characters to every background launch: 572 launches in 60 sessions
since 09-14, most of them short jobs. It now works as follows:

- The first launch of a session gets the full explanation; later launches get one line with
  the exact Monitor call and target.
- A command moved to the background by the sync timeout gets no hint at launch. 68 of 76
  such commands ended within 2 min.
- Such a command gets its hint on the next Bash call once it has run 2 min, provided its task
  file is still held open and no bgwatch process already names it.
- Per-session state lives in `<tmp>/claude-<uid>/bgwatch_hint/<session>.json`. Losing it only
  repeats the full hint.

Replayed over those sessions: characters injected fell from 577k to 166k (29%). Of the 8
auto-backgrounded commands that ran past 2 min, 5 get the deferred hint. The other 3 saw no
Bash call before they ended; none of the 8 was watched under the old hint either.

Gap: hooks only fire on tool calls, so a deferred hint can't reach an idle model. The
completion notification still does.

Details and the replay script are in the bgwatch repo's ENGINEERING_LOGS.

## 2026-09-25 — bgwatch_hint.py: a target the watcher can open

An archive evaluation of bgwatch (574 real launch hints since 09-14) found 161 hints (28%)
naming a file no watcher could use. 99 had an unexpanded `$VAR`: `L=…; cmd > $L/x.log` prints
`bgwatch $L/x.log`, and a Monitor's fresh shell has no `$L`. 62 were parse errors from a `>`
inside a heredoc body or a quoted string: `bgwatch :`, `bgwatch {`, `bgwatch str:`, a
`cat > run.py <<EOF` script. Fable instances fixed the path by hand. Opus instances fell back
to the task id, which stays empty when the command redirects, so the watch was blind. One
session made about 40 manual checks and 15 timers because of it.

The parser now:
- drops heredoc bodies and quoted strings (keeping a quoted redirect target);
- skips redirects of `cat`/`echo`/`printf`/`tee`, which write a file for the job rather than
  its output;
- expands `NAME=value` set earlier in the command and the environment;
- returns the raw text when a `$` survives, so the hint tells the model to give the absolute
  path instead of printing a broken call.

Replayed on the full commands: unusable targets 161 → 4, 3 of which now carry that instruction.

Two smaller changes:
- The old "(or the harness task file: bgwatch <id>)" alternative is now the reason not to use
  it. That alternative is what the opus instances took.
- Subagent detection uses `utils/_agent_kind.is_subagent`, so in-process teammates get the hint.

The standalone copy in the bgwatch repo (`adoption/hooks/`) carries the same parser. Its tests
(`tests/test_bgwatch_v3.py`) exercise it.

## 2026-09-24 — sync_config.py won't push a gitlink to an unpushed submodule commit

On truthful, a session committed "bump hooks and cli-patches" in `~/.claude`
without pushing the submodules. The next session-start sync pushed the
superproject, so every other machine got gitlinks it couldn't fetch ("not our
ref"). And because `settings.json` in the same commit wired
`agent_worktree_teammate.py`, which only existed in the missing commit, `uv run`
exited 2 on every Agent call there, which blocks the call.

The push now uses `--recurse-submodules=check`: git refuses if a pushed
commit's gitlink points at a submodule commit no remote-tracking branch has,
and the session sees "git push failed" naming the submodule. `on-demand` would
have fixed it silently, but it publishes submodule work nobody reviewed to public
repos, which this hook already declines to do when bumping pointers.
Tests 8–9 in `tests/test_sync_submodules.py`. Test 8 fails on the old hook.

## 2026-09-23 — agent_worktree_teammate.py: teammates in their own worktree

A lead that spawned `name` + `isolation:"worktree"` got in-process subagents,
not tmux teammates: the CLI's teammate gate excludes any call with `isolation`
or `cwd`. Teammates already follow the lead's *current* shell directory at spawn
time (`cd` before spawning works), but a hook can't move the lead's shell, so
the fix is the `teammate-cwd` CLI patch (named calls may carry `cwd`, forwarded
to the pane spawner) plus this hook (`git worktree add` under the main
checkout's `.claude/worktrees/`, then rewrite to `cwd`).

Gotchas:
- Two PreToolUse hooks returning `updatedInput` for one call race: the CLI
  keeps the last one it reads (`if(Ee)g=Ee`). force_background_task.py now
  skips this class of call, and this hook sets `run_in_background` itself.
- Whether the patch is in effect is checked on the *running* image
  (`/proc/<pid>/exe` of the claude ancestor), not `which claude`: a lead
  started before the patch landed runs stock code, and a rewrite there would
  put the teammate in the lead's directory.
- The in-process spawner ignores `cwd`; the patch makes it throw, and the hook
  passes the call through when teammates would run in-process (`-p`,
  `--teammate-mode in-process`, or auto outside tmux), so it doesn't leave a
  worktree behind for a call that will fail.
- A `-p` session has no team, so a named call there never takes the teammate
  route at all; with `cwd` it runs as a plain subagent in that directory.
- Worktrees are not removed automatically (stock isolation removes unchanged
  ones when the subagent ends; a teammate has no such end).

`tests/smoke_agent_worktree_teammate.sh` is the only check that matters after a
claude update: haiku lead in a scratch tmux session, asserts the tool result,
team config backend/cwd and the pane's real directory.

## 2026-09-22 — force_background_sleep.py ignores heredoc bodies

The `do sleep` pattern fired on text inside heredocs: a Python heredoc whose
test fixtures contained `until ! pgrep …; do sleep 3; done` got
auto-backgrounded twice in one session. Heredoc bodies are now stripped before
matching, with the `HEREDOC` regex from no_tail_head_pipes.py. Replayed over
959 archived commands the old rule backgrounded: none changed verdict, so no
real watchdog is lost. Quoted strings stay in scope on purpose:
`bash -c 'while …; do sleep 5; done'` is a real wait. The logic moved into
`is_watchdog()` so tests/test_force_background_sleep.py can cover it.

## 2026-09-22 — pkill_self_match.py: a `pkill -f` that kills its own shell

Two sessions (2026-08-28, 2026-09-22) restarted a server with `pkill -f
'<pattern>'; …` and lost the rest of the command: exit 143/144, empty output.
The Bash tool runs each command as `/bin/bash -c "source <snapshot> && … &&
eval '<command>'"` (checked via `/proc/$$/cmdline`), so the calling shell's
argv always contains the pattern text. pkill spares itself, not its parent.
The pattern doesn't need to appear anywhere else in the command.

Rule: `pkill -f PAT` self-matches iff `re.search(PAT, command)`. That's exact,
so the hook denies. procps-ng 4.0.4 has `-A` / `--ignore-ancestors`, verified
live to spare the calling shell (the test re-checks this). Where pkill lacks
it, bracketing one character works (`serv[e]` doesn't match the text
`serv[e]`), except for a single-character pattern: `[x]` still contains an x.

`pgrep -f PAT` with the same self-match has three levels:
- deny when its pids reach a kill: `| xargs kill`, `kill $(pgrep …)`,
  `PID=$(pgrep …); kill $PID`, `for p in $(pgrep …); do kill $p`,
  `| while read p; do kill $p`. `PID=$(pgrep … | head -1)` counts: with the
  target gone, the lowest pid is the calling shell.
- note when its status, count or captured output is used: `until ! pgrep`
  and `while kill -0 $(pgrep …)` loops never end, `if pgrep` is always true,
  counts are off by one (two inside `$(…)`, where the subshell matches too).
- silent for a plain listing, and for `|| true` / `|| :` (except with `-c`).

**Replay.** Ran `check()` over every archived Bash command that mentions pkill
or pgrep (702 distinct commands, full text from the transcript JSONL; the
whowas index truncates tool inputs at ~705 chars). 212 would be denied, 177 of
which are recorded dying with exit 143/144. Most of the remaining 35 died too,
but a `-9`/`-INT` death is recorded as "Exit code 1" or not at all. No
recorded death went unflagged. A subagent reviewed all flagged rows
independently and found no false-positive denies. It found one missed deny (a
warn-level pgrep earlier in the command returned first; deny now always wins).
Of the 106 notes it read, 86 flagged a real bug in the command, mostly never-ending wait
loops. The replay also removed two false positives of earlier drafts: any
unrelated `kill 1234` in the command turned a pgrep listing into a deny, and
heredocs writing docs that mention `pkill -f` were tokenized.

Known misses: a pkill inside a heredoc fed to `bash <<EOF`, and pkill run from
an interpreter inside the command (`subprocess.run(["pkill", …])`).

Not wired into settings.json yet; ~/.claude/todo.md tracks that.

## 2026-09-21 — the status line learns the per-model weekly window

`/usage` shows "Current week (Fable)" separately from "Current week (all
models)", and on a Max plan those numbers diverge a lot (measured today: 9% vs
15%). The status line only had the account-wide ones, because the payload
builder in the CLI keeps just `five_hour`, `seven_day` and (gateway only)
`overage` — the model-scoped rows are dropped on the way out.

`usage_limits.py` fetches them from `GET /api/oauth/usage` (bearer =
`claudeAiOauth.accessToken` from `.credentials.json`) and keeps the
`kind: "weekly_scoped"` entries of its `limits[]` array, each carrying
`scope.model.display_name`. The status line renders from a cache file and never
blocks on the network: a render older than 60 s spawns a detached refresher and
prints the previous value (63 ms total), a lock file keeps concurrent sessions
to one fetch, and past 15 min the number renders with a `?`. Expired token →
empty result, never a refresh attempt; the CLI owns that file.

Two things found while looking, worth not re-deriving:

- The live number is already in the CLI's memory, header-derived: responses
  carry `anthropic-ratelimit-unified-7d_oi-utilization`, the window the binary
  itself labels "Fable limit", and `wj()` parses it alongside 5h/7d. Only the
  hook payload drops it. A same-length binary patch could add it for free, but
  the header appears *only on requests to that model* — a Fable session would
  see it, an Opus session asking "how much Fable have I used" would not. The
  endpoint answers in both, so the patch stays unwritten.
- Which models count as "that model" is a gate, not a constant:
  `tengu_usage_overage_included_models` (today `["Fable", "Fable 5",
  "Fable 5.1"]`). Reading `display_name` off the response instead of hardcoding
  a label means the segment follows the gate.

## 2026-09-17 — statusline.py moves in, and learns the prompt cache

`statusline.py` lived at `~/.claude/statusline.py` while being run with
`uv run --project ~/.claude/hooks` — it already depended on this project's venv,
so the split gained nothing and left the script out of the public repo. Moved in
as-is. It is not a hook; it lives here because it shares the runtime and the
install instructions.

The move also commits a per-session tee that had been sitting uncommitted since
2026-09-16 (a wake-session convention keeps those sessions from committing in
`~/.claude`): the payload goes to `~/.cache/claude-status/<session_id>.json`.
That file is the only route by which a hook can read the CLI's cost ledger,
model id and rate-limit state — none of it is in the hook stdin payload.

New segment: `prompt_cache`, added to the status-line payload in CLI 2.1.251 and
not documented anywhere we'd looked. `warm` means the *next* request hits the
cache (last request had cache tokens, and now − last activity < ttl), so the
useful render is state plus `recache_tokens_if_cold` — what a cold resume costs
— not a token count. `misses` counts only *surprise* prefix breaks: >5% and
≥2000 tokens reprocessed with no compaction or tool-result clearing to explain
it, which is why it's worth showing in red. 2.1.260 adds `last_miss_cause`
naming the culprit (`tools_changed`, `system_prompt_changed`, `ttl_expired_5m`,
`likely_server_side`); the renderer handles it already and no-ops until the CLI
catches up.

Gotcha worth keeping: a countdown in a status line goes stale by default.
Renders are event-driven — `tokenUsage`, model, mode, `lastAssistantMessageId`
— so between API responses the text stays at whatever it said last. The CLI does
schedule one render 1 s after a warm cache's `expires_at` (and after each
rate-limit `resets_at`), so a warm→cold *flip* is correct without any extra
config; anything finer needs `statusLine.refreshInterval`, which has no default — unset
arms no timer at all. Measured at 60: renders settle to a clean 60 s cadence
while idle, and it re-arms on a settings edit without restarting the session.

## 2026-09-14 (latest+1) — sync_config bumps a pushed submodule instead of nagging

The ahead-submodule warning asked for two commands — `git -C <path> push && git add
<path>` — whose safety `sync_submodules` had just finished establishing. When the
submodule's commits are already on its remote, moving the gitlink forward onto them
strands nothing and publishes nothing new: it is the exact opposite move to `git
submodule update`, which is what the guard is actually protecting against. So that case
now commits the bump itself (`bump_submodule_pointers`, explicit pathspec like
`commit_journals` so nothing else staged rides along) and the existing push-if-ahead
publishes it.

Unpushed commits keep the warning. Bumping there would leave the superproject pointing
at a commit no other clone can fetch, and pushing them from an unwatched session-start
hook would publish unreviewed work — several of these submodules are public repos. That
is the line: the hook will do the bookkeeping it can prove is safe, never the publishing.

Found while testing the nested case: nested submodules never reached the new code at
all. `recorded_sha` does `ls-tree HEAD -- <path>` in the superproject, and a nested
path isn't in the superproject's tree (its parent's gitlink is), so `mcp/paper-search-mcp`
and friends have always fallen out one branch earlier under "cannot read commits —
skipped". That message reads like a broken repo; it now says the parent pins it and to
bump it from there. The `path in direct_submodules()` guard on the bump stays anyway —
it is what keeps the bump correct if `recorded_sha` ever learns to resolve nested paths.

tests/test_sync_submodules.py gains three groups: pushed+ahead bumps (and leaves an
unrelated staged file alone, and is idempotent on the next run), and nested is warned
about but never bumped while its direct parent still bumps normally.

---

## 2026-09-14 (latest) — one CLI-patch detector, and it can say "I don't know"

`bgwatch_hint.py` ended every hint with "Monitor is a deferred tool — `ToolSearch
select:Monitor` first if it isn't loaded." That reads like a conditional but there
was no branch: it is a constant f-string suffix, and the hook (PostToolUse on Bash)
gets the tool call payload, not the session's tool roster, so it could not know. The
conditional was delegated to whoever read it. Fine on a stock binary; on one carrying
the patches repo's `monitor-undefer.py` it is dead text plus a nudge toward a call the
model does not need.

So the hook now detects the patch, reusing what `force_background_bash.py` already
had for `auto-background.py` — shim-dereferencing binary locator, Bun module-graph
parser, (realpath, size, mtime) cache — extracted to `utils/_clipatch.py`. Both hooks
read one copy now instead of the second being a copy-paste waiting to drift.

The part worth keeping: `text_patch_state` is TRI-state, PATCHED / STOCK / UNKNOWN.
A yes/no detector cannot distinguish "the binary is unpatched" from "my anchor moved
and I can no longer look", and reports the second as the first — which is exactly what
happened when 2.1.270 deleted the `&&!/git/i.test(` literal the auto-background
detector anchored on, and every patched binary read as unpatched for a month with
nothing anywhere saying so. UNKNOWN is now a distinct answer, and
`tests/test_clipatch.py` is what makes it loud: against the live binary every detector
must land on PATCHED or STOCK, so a moved anchor fails a test instead of quietly
degrading. Run it after a claude update.

Second guard, cheaper and stronger: the monitor detector's two byte strings ARE the
patch script's own `PATTERN` / `PATCHED` constants. A patch that still applies cannot
disagree with a detector that no longer finds it — the drift the auto-background pair
suffered is only possible while the two sides anchor on different strings.

Gotchas. The detector is lazy in `force_background_bash.py` (only consulted once a
command is already kill-class), so the common path never opens the binary: 38 ms, no
cache file. A cold scan of the 215 MB bundle is ~245 ms, then 37 ms warm; the mtime in
the cache key means a claude update invalidates it on its own. Renaming the cache file
to `clipatch_<detector>_<uid>.json` orphans the old
`force_background_bash_patch_<uid>.json`, costing exactly one extra cold scan.
Patched text whose module still runs from bytecode is reported STOCK, not PATCHED,
because that is what the process actually executes.

Also added a `dev = ["pytest>=8"]` dependency group: `tests/test_dirty_tree_guard.py`
is pytest-based and was failing at import, which reads as a broken test rather than a
missing dep. It passes (13 tests).

---

## 2026-09-14 (later) — judge notes get a route and a journal

Two of the eight replayed firings came back with a note, and both were the judge
describing the parts of the command outside the matched pattern — accurate, and
nothing the human needs on his phone. The prompt's "or anything else at all" had
invited it. Clément's redesign: the note is for problems and surprises (the reason
already describes the command), it is explicitly optional with no pressure to fill
it, and it carries a `note_route` enum saying what to do with it: `stored` (the
default, also when omitted), `clement-later` (read it next time the hook is looked
at), `clement-now` (also ntfy, regular topic), `clement-urgent` (also the hotline at
urgent priority). Every note is appended to
`<config dir>/agents/remote-script-judge_journal.md` with its route, whichever it is —
the file is a `*_journal.md`, so `sync_config.py` auto-commits it and it follows the
human across machines next to the journals he already reads. On a concern (ask/deny)
the note still rides the hotline ping regardless of route, since he is being paged
anyway. `CLAUDE_GUARD_NOTES_FILE` overrides the path.

---

## 2026-09-14 — `security_guard.py`: the remote-script pattern gets a judge

The `(curl|wget).*\|\s*(ba|z|k|da)?sh\b` pattern was 6 of the guard's first 12
firings ever (census via `whowas grep … --denied`, plus two more the same
afternoon), and none of the 12 was a harmful command: two were the guard probing
itself, one was the greedy `.*` reaching a `| sha256sum`, one was the deno
installer being run the way its docs say, and the rest were the string appearing
as *data* — an nvm one-liner inside a heredoc, a grep argument, a judge-prompt
string. Every one denied the call, stopped the turn and paged the human's phone.

The destruction patterns (rm -rf on root/home, mkfs, dd onto a disk) are made of
rare tokens and their false positives are confined to writing *about* them, so
they keep the hard deny. The remote-script pattern is made of everyday tokens
(curl, a pipe, sh) and cannot be made precise by regex without parsing shell, so
it now gets judgment instead: on a match the hook fetches the URL to
`$TMPDIR/claude-guard/<hash>-<ts>.sh` and runs a nested `claude -p` as the agent
in `agents/remote-script-judge.md`, which answers two questions in order — is a
remote script actually *executed* here (data → ok), and if so does it only do
what it claims (WebSearch when unfamiliar). Verdict mapping, per Clément: ok →
allow-through with the reason as `additionalContext`; concern or judge
unavailable → `permissionDecision: "ask"` plus a hotline ping so he can look
himself, `deny` in `bypassPermissions`/`dontAsk` where nobody answers prompts;
no `continue: false` on this path any more. The schema has an optional `note`
the judge can use for anything about the task or the harness; it is forwarded
to `CLAUDE_NTFY_TOPIC` (folded into the hotline message on a concern).

Launch shape, each flag verified against the CLI's own `system/init` record on
2.1.257, not the judge's self-report:

- `--restricted --strict-mcp-config --tools WebSearch --allowedTools WebSearch
  --disable-slash-commands`: zero tools, zero MCP servers, zero slash commands
  besides WebSearch and StructuredOutput. An empty `--tools` alone is not that —
  it drops the built-ins and still loads every MCP server from settings (the
  first probe had sixty-odd paper-search / transcript-reader tools available)
  plus CLAUDE.md and hooks, at 33s and $0.16 a call.
- Scrubbed env (`PATH`, `HOME`, config-dir vars only): no API key reaches the
  judge, so it authenticates with the subscription login (`apiKeySource: none`).
  `--bare` would be tighter and cheaper still, but reads *only* the API key.
- `--agents <json> --agent remote-script-judge`: the md file's frontmatter and
  body become the agent definition. The agent's tool list **must include
  `StructuredOutput`** — it replaces the tool set, and without it `--json-schema`
  is silently not enforced (free text back, `structured_output: null`).
- `--allowedTools WebSearch` is not redundant with `--tools WebSearch`: without
  the grant the judge's search call is refused by the permission layer. The
  judge's own `note` field reported that on its first run, which is exactly the
  failure class the field is for.

Cost and latency per firing: ~5s / $0.02 with no search, ~10s / $0.03 with one,
~16s when the fetched script is long. `env -u CLAUDECODE` is not needed when the
env is rebuilt from scratch.

Known gap: the reviewed bytes are the hook's fetch, not the command's. Closing
it means rewriting the pipeline to run the saved file via `updatedInput`, which
is fragile; left as is. Test stubs: `CLAUDE_GUARD_JUDGE_CMD` (an executable that
stands in for `claude` and prints a `claude -p --output-format json` shaped
document) and `CLAUDE_GUARD_SKIP_FETCH`. `tests/smoke_security_guard_judge.py`
runs the real thing on three commands.

---

## 2026-09-14 — `sync_config.py`: don't rebase when there is nothing to pull

Session start failed on every launch with a conflict the human had already
resolved. The repo shape: a local commit and an upstream commit both appended a
line to `ideas/CLAUDE.md`, and someone reconciled them with a merge commit. That
merge sat unpushed, so the repo was 3 ahead / 0 behind.

`commits_ahead()` was nonzero, so the hook chose `git pull --rebase --autostash`.
Two things then compound:

- `pull --rebase` replays `@{u}..HEAD` even when the upstream has not moved —
  "nothing to pull" is not a case it short-circuits.
- plain rebase *drops* merge commits. The merge that resolved the conflict was
  discarded and its two parents replayed linearly, so the conflict came back.

The rebase aborted cleanly (that part worked), the hook exited 1, and nothing
was pushed — which left the repo in exactly the same state for the next session.
A self-perpetuating failure: the unpushed merge is what triggers it, and the
failure is what prevents the push that would clear it.

Now the hook fetches first and branches on real ahead/behind counts:

| ahead | behind | action |
|---|---|---|
| any | 0 | nothing — upstream is already contained in HEAD |
| 0 | >0 | `merge --ff-only @{u}` |
| >0 | >0 | `rebase --rebase-merges --autostash @{u}` (index clean) |
| >0 | >0 | `merge --ff-only @{u}` (index dirty — rebase would unstage) |

`--rebase-merges` is the secondary guard: when a rebase genuinely is needed, it
keeps merge topology instead of flattening resolutions back into conflicts.

Gotcha for whoever touches this next: `git pull` looks like it decides sensibly
on its own and it does not. Decide from the counts, then run the local operation.

## 2026-09-12 — `force_background_bash.py`'s patch detector broke silently on 2.1.270

`binary_backgrounds_everything()` decides whether the CLI still has a kill class
at all. It looked for the patched shape beside the literal `&&!/git/i.test(`,
because on 2.1.250 the Bash tool computed its two flags side by side:

    Pt=!cn&&obr(Ce),gn=!cn&&!/git/i.test(Ce)

2.1.270 deleted that git test (`Xt=!Wn` now), so the anchor vanished from the
binary entirely. Nothing failed: the scan simply found no occurrence and
returned `False`, i.e. *every* patched binary read as unpatched, and the hook
went back to denying commands the patched CLI backgrounds perfectly well. A
detector whose negative result is indistinguishable from "genuinely unpatched"
is the failure mode to watch for here — there is no error to notice.

Now anchored on the property name `canAutoBackground:`, which is what the flag
is actually *for* and survives identifier renames: capture the flag's minified
name from it, then require that name's `=!<x>&&!0/*…*/,` assignment within 400B
before. Same anchor as `patches/auto-background.py` in the patches repo, and the
two must be re-anchored in lockstep — the hook is the only consumer that can
disagree with the patch about whether the patch is applied. Verified both ways
against the live binary (patched → True) and its pristine `.orig` (→ False);
`tests/test_force_background_bash.py` covers the pair.

Also `[\w$]` rather than `\w` for minified identifiers throughout. Minifiers
hand out `$`-containing names once the short pool runs out, and `\w` excludes
`$` — the same build renamed a local to `$e` in another module and killed a
patch in the patches repo the same way.

Second-order, not yet acted on: 2.1.270 also replaced the CLI's static shell
analyzer with a one-entry first-word blocklist (`["sleep"]`), so `KILL_CLASS_RE`
now over-approximates badly — it denies-with-advice for heredoc and redirect
shapes the CLI would background fine. That direction is safe (an advisory deny
costs a round trip, not work), so it is noted in the docstring rather than
rewritten blind; re-probe before trusting the deny branch.

## 2026-09-07 — `sync_config.py` was the fourth cp1252 casualty; plus a global `PYTHONUTF8`

The 2026-09-02 sweep below fixed the three hooks that *crashed*. `sync_config.py`
never crashed, so it was missed — cp1252 happens to have an em-dash at 0x97, so
its `— skipped` warnings encoded fine and only *rendered* as `�`, because Claude
Code decodes hook stdout as UTF-8. Silent corruption instead of a traceback is
why it survived the sweep. Now calls `utf8_stdio()` in `main()`.

Its two `subprocess.run(text=True)` git helpers had the mirror bug — git emits
UTF-8, the default decode was cp1252 — so any accented path or commit message
would have come back mojibake in `Synced: ...`. Both now pass
`encoding="utf-8", errors="replace"`.

Also set `PYTHONUTF8=1` in `settings.json` `env` as a backstop: it makes UTF-8
mode the default for every hook and every `subprocess` text pipe at once, so a
new hook that forgets `utf8_stdio()` is not a new bug. It does not replace the
per-hook calls — a hook run outside the Claude env (manually, from cron) still
needs its own. Upgrading Python would not have helped: `uv run --project hooks`
uses a uv-managed 3.13, unrelated to system Python, and UTF-8-by-default (PEP
686) is not in any release we can pin yet. `PYTHONUTF8=1` is what that default
will do anyway, so there is nothing to unwind later.

## 2026-09-02 — Windows cp1252 killed three hooks; explicit UTF-8 everywhere

Three separate hook failures on this box, one root cause and two hitchhikers.
All three surfaced only as `<Event> hook error` + a first stderr line reading
`Traceback (most recent call last):` — the terminal shows one line, so the
actual exception was invisible. The full stderr *is* kept: it lands in the
session JSONL as an attachment with `type: "hook_non_blocking_error"`, carrying
`hookName`, `command`, `exitCode` and the whole `stderr`. That is where to look
when a hook error has no readable cause.

**cp1252, both directions.** Windows Python defaults stdout/stderr *and* text
file IO to the ANSI code page (`locale.getencoding() == "cp1252"` here, while
`sys.getfilesystemencoding()` is utf-8 — easy to misread as "we're fine").

- `detect_env.py` printed the `⚠️` env warning and died `UnicodeEncodeError`,
  two statements before `print(identity)` — so **every session that tripped the
  warning silently lost its whole session-start identity block**: the greeting,
  the model-quirks injection, the journal pointer. The hook error looked
  cosmetic and was eating a feature.
- `no_poll_background.py` read the transcript with the default decode and died
  `UnicodeDecodeError: byte 0x90`. Any transcript containing an emoji or an
  undefined-in-cp1252 byte broke the guard.

Fixed by `utils/_encoding.py::utf8_stdio()` (reconfigures stdout/stderr; call it
before printing non-ASCII) plus an explicit `encoding="utf-8"` on every text
`open()` / `read_text()` / `write_text()` in the package. `open()`'s default
cannot be changed from inside the process, so the explicit encoding is the fix,
not a belt-and-braces. Note cp1252 round-trips most UTF-8 byte sequences
unharmed (read→mojibake→write gives the original bytes back), which is why
CLAUDE.md generation *appeared* to work: the bug only bites on the bytes cp1252
leaves undefined (0x81, 0x8D, 0x8F, 0x90, 0x9D).

**`os.getuid()` in `force_background_bash.py`** — no such attribute on Windows,
so `binary_backgrounds_everything()` raised `AttributeError` and the whole hook
died on every Bash call in the kill class. Now guarded with `hasattr`; Windows
gets each user their own temp dir anyway.

**And with that path finally executing, two more bugs behind it**, both making a
patched binary read as unpatched (so kill-class commands got denied instead of
clamped):

1. This file's copy of the Bun-graph parser hard-coded the POSIX virtual-FS
   prefix `/$bunfs/`. Same bug the patches repo fixed in `_bungraph.py` on
   2026-09-02 — the copy here never got it. Now `_NAME_PREFIXES`, mirroring
   `NAME_PREFIXES` upstream. **This parser is duplicated across two repos and
   drifted; changes to either must be mirrored.**
2. `shutil.which("claude")` resolves to `…/commands/claude.CMD`, a one-line
   Windows launcher shim with no module graph in it. Added `_claude_binary()`,
   which dereferences the shim and falls back to `~/.local/bin/claude[.exe]`,
   mirroring `candidate_binaries()` in the patches repo.

**`check_env_vars()` false positive.** It required the post-rename names only,
so a box exporting the pre-rename `CLAUDE_NOTIFS_TOPIC` / `CLAUDE_HOTLINE_TOPIC`
— which `security_guard.py` still honours, and which CLAUDE.template.md still
tells agents to use — was warned at as unconfigured. That bogus warning is what
carried the `⚠️` that killed the hook. `LEGACY_ALIASES` now accepts both.
Open question for the template: it documents the old names, so either it or the
shell profile should move to the `*_NTFY_TOPIC` pair.

## 2026-09-01 — ntfy topic env vars renamed to a `*_NTFY_TOPIC` suffix

`CLAUDE_HOTLINE_TOPIC` / `CLAUDE_NOTIFS_TOPIC` are now
`CLAUDE_HOTLINE_NTFY_TOPIC` / `CLAUDE_NTFY_TOPIC`, matching the
`CLAB_NTFY_TOPIC` / `NOMIC_NTFY_TOPIC` pair already in the shell profile. The
old names contained no "ntfy" anywhere in `NAME=value`, so the obvious probe —
`env | grep -i ntfy` — returned the other two and looked like proof these were
unset. A session concluded exactly that and reported the harness instructions
as referencing undefined variables; a second grep of `~/.bashrc` for
`NTFY\|ntfy` confirmed the same false negative. Every topic var now shares the
one substring anyone greps for.

`security_guard.py` keeps a `LEGACY_HOTLINE_ENV` fallback: hooks inherit the
env of the claude process that spawned them, so sessions started before the
rename carry only the old name and would silently lose their out-of-band
alert. Removable once no pre-rename session is running.

## 2026-09-01 — `force_background_bash.py`: kill-class deny steps aside on a patched claude binary

The `auto-background.py` patch in Butanium/claude-code-patches makes every
Bash command backgroundable at sync timeout (it forces the CLI's eligibility
flag true), so on a patched binary the kill class does not exist and the deny
branch would only cost the agent a round-trip. `binary_backgrounds_everything()`
looks at the claude binary in use (`which claude`, or
`FORCE_BACKGROUND_BASH_CLAUDE_BIN`) and returns True only when the patched
code shape is present at the Bash-tool site AND that module runs from source:
Bun 1.4.1+ ships JSC bytecode per module and executes it without re-checking
the text, so a patched text whose bytecode is still enabled is inert (found
today — all text patches had been silently dead since 2.1.250). The bytecode
check is a ~40-line copy of the patch repo's `_bungraph.py` module-table
parser; the verdict is cached per (path, size, mtime) in the temp dir so the
215 MB read happens once per binary. Tests pin the env var to a missing path
for the stock-rules fixtures and add a branch assertion against the local
binary, whichever state it is in.

assumes: the module-table layout parsed here (52-byte records, table pointer
at trailer-24, section start aligned to 512 with a leading u64 byte count) —
verified on claude 2.1.214/233/250/257 linux. If Bun changes it, the parser
returns None, the detector says "stock", and the hook falls back to denying —
safe, just noisier.

## 2026-08-28 — `detect_env.py`: whole-line comments no longer leave a blank line

`strip_html_comments` was a single `re.sub(r"<!--.*?-->", "")`, so a template
line that was *only* a comment collapsed to an empty line. In
`CLAUDE.template.md` that's the common case — retired guidance is kept by
commenting out individual bullets — and each one punched a blank line into the
middle of the generated markdown list, splitting it. Regenerating dropped 30
such lines from `CLAUDE.md`.

Now two passes: a line-anchored one (`^[ \t]*<!--.*?-->[ \t]*(?:\n|\Z)`,
DOTALL+MULTILINE) that eats the trailing newline of a comment owning its whole
line — multi-line `<!--\n…\n-->` blocks included — then the original in-place
sub for comments sharing a line with real text. Blank lines *around* a comment
are left alone, so paragraph spacing is unchanged. Pinned by
`tests/test_strip_html_comments.py`.

## 2026-08-28 — `no_tail_head_pipes.py`: producer-aware rule replaces the any-pipe regex

The hook used to deny any background Bash call matching `\|\s*(tail|head)\b`.
An audit of its last 100 firings (transcript search → blocked command +
the agent's next ~6 tool calls → 10 Sonnet classifiers + 10 Sonnet skeptics)
answered two questions:

- **Do agents bypass it?** No. 87/100 follow-ups dropped the pipe and stayed
  in background; 1 was judged a real "same truncation via another route".
  Repeat denials in a row: 1/100 (11/347 over the hook's whole history).
- **Was the pipe truncating anything?** Only in 65/100. The other 35 were a
  `grep`/`cat` of a log the command had *already* redirected (17), a short
  sub-step in front of the real work — `git log | head`, `pgrep | head`,
  `npm run build | tail -1 && real_cmd` (16), or a `tmux capture-pane | tail`
  / `$(curl … | head -1)` poll loop (2). Cost: ~1 extra tool call per denial,
  and one case where the forced rewrite of an `until … | tail -5 | grep -q ERROR`
  poll made the grep scan the whole scrollback, match a stale line and report a
  server up that wasn't. Of the 65 real targets, 17 demonstrably used output
  beyond the tail window afterwards (stack traces, Playwright call logs).

New rule: blank heredoc bodies, quoted strings, `$(...)` and `while`/`until`
conditions; split into statements (without tripping on the `&` of `2>&1`);
fire only when a statement's pipeline ends in tail/head **and** its producer is
not a reader / short-output tool. Scored on the labelled 100: keeps 64/65 real
targets (loses `git rebase --continue | tail -5`), removes 28/35 false
positives; the 7 left are "structurally a target, output happened to be short"
(`uv pip install | tail -20`), invisible to any static rule. Over the 347
historical firings it fires on 63%.

Rejected variant: also exempting `cmd | grep X | tail` (on the grounds that the
hook never fired on `cmd | grep X` alone). It loses 5 genuine saves —
`grep -v noise | tail` is a real truncation — so `grep` counts only as a
*producer*, not as a filter stage.

Known gap (out of scope): `pytest > f.log; echo $(tail -1 f.log); rm f.log`
passes and loses everything.

Audit artifacts (private, the raw commands carry personal paths):
`~/.claude/scratch/tail-head-hook-audit/`, incl. `check_against_labels.py`
which re-scores the installed hook against the labels.

## 2026-08-28 — `force_background_bash.py`: heredoc kill-class narrowed to the shapes that actually kill

The hook's deny-with-advice for >60s sync timeouts treated any `<<` as
"the CLI will SIGTERM this at timeout instead of backgrounding it". A
session asked whether that warning was still true on CLI 2.1.250, so it was
re-probed (5s timeout, 12s `python3 -c 'time.sleep(12)'`, eleven draws across
the strata a static analyzer could care about). Still kills: a `$VAR` /
backtick redirect target (with or without a heredoc), `git` anywhere in the
chain, an **unquoted** `<<EOF` (even with no redirect), and a quoted
`<<'EOF' > out` with the redirect *after* the operator. Backgrounds fine:
literal redirect paths, and a quoted heredoc whose redirects all precede the
operator — `cmd > out.log 2>&1 <<'EOF'` — regardless of body content
(`$HOME`, backticks, pipes and `>` inside the body don't matter), alone, in a
`;`/`&&` chain, or followed by a later redirecting statement.

`is_kill_class` now delegates heredocs to `heredoc_kills`: unquoted delimiter
→ kill; quoted delimiter with any `<`/`>` later on the operator's line → kill;
otherwise not kill-class. `<<<` herestrings stay kill-class untested. The deny
text now tells the agent the safe form instead of "no heredoc combined with a
redirect", which was both too broad (the `> out <<'EOF'` form is fine) and
too narrow (unquoted heredocs kill without any redirect).

assumes: the analyzer's verdict is a pure function of the command string
(memory note `bash-timeout-kill-vs-background` traced it to a static
decomposition in the 2.1.216 bundle) and that these eleven probes on one
Linux box generalize. Re-probe after CLI updates — the fixtures in
`tests/test_force_background_bash.py` are the probe list; each is a 5s-timeout
Bash call whose expected outcome is its list.

## 2026-09-22 — backups re-upload transcripts that grew

`backup_conversations.py` diffed local against remote by *path*: a transcript
was uploaded the first day it existed and never again. Transcripts are appended
to for the life of a session, so everything after day one of a long session was
unbacked. Measured on one machine: 352 transcripts had grown since upload, 1.33
GB of them; one long-lived session was 0.6 MB on HF against 3.2 MB locally.
The naive size compare said 464 — the other 112 differ only because the remote
copy is redacted (tokens replaced by shorter strings), which is why a raw size
comparison can't be the change detector.

Now: a local manifest (`debug/backup_manifest.json`, path → [size, mtime_ns] at
upload) decides "changed". With no entry (first run, manifest lost), a file on
the remote is current iff its *redacted* size equals the remote size; that
bootstrap read happens once per file. A file smaller than its last upload is
never pushed — the backup exists to outlive local truncation (a March 2026
Claude Code cleanup bug deleted transcripts outright). HF keeps old
revisions in git history anyway, but HEAD shouldn't regress.

Also: `*.json`, `*.txt`, `*.md` beside the transcripts are now uploaded —
subagent `.meta.json`, `tool-results/` (large tool outputs the JSONL only
references; 270 MB here), workflow state, and `projects/*/memory/*.md`
(per-project auto-memory, which `~/.claude`'s own git ignores, so nothing
backed it up). The scanner-offender regex takes those suffixes too.

New flags: `--force` (ignore today's stamp), `--dry-run` (report what would go,
upload nothing, don't write the manifest). The catch-up run: 5183 files (4831
new, 352 changed), 52 commits, ~4 min; xet dedup means a grown transcript only
ships its new chunks. Still daily and SessionStart-triggered: the last hours of
a session can be up to a day behind.

## 2026-09-22 — overleaf_autopull: pull on every prompt, opt-in per project

New UserPromptSubmit hook for repos that a collaborator edits at the same time
(an Overleaf git mirror). Opt-in via `CLAUDE_IS_OVERLEAF_PROJECT=true` in the
project's `.claude/settings.local.json` `env`; the settings.json command
short-circuits in shell when the var is unset, so other projects don't pay the
`uv run` startup per prompt.

It only does what can't lose work: fast-forward (dirty files outside the
incoming change are fine, git refuses on overlap), or rebase local commits when
the tree is clean, with `rebase --abort` on conflict. Everything else is
reported (additionalContext for Claude, systemMessage for the user) and the
repo is left as it was. No autostash on purpose: a stash that conflicts on
re-apply leaves conflict markers in the working tree with no rebase to abort.
It never pushes.

Replaced a `while true; git pull; sleep 30` background loop, which raced with
Claude's own git commands ("incorrect old value provided" on concurrent
fetches) and pulled mid-edit.

## 2026-09-25 — background-policy hooks: less noise, correct subagent test (archive sweep)

From a transcript-archive sweep of what obstructed instances on the box.

- `force_background_task.py`: no more `additionalContext`. Since ~2.1.271 the
  Agent tool has no `run_in_background` parameter, so the "already background"
  early exit never triggered and every Agent call got "launch a sleep job to
  check in", which contradicts `no_poll_background.py`. The silent
  `updatedInput` stays for older CLIs.
- `force_background_bash.py`: clamp >60s to 60s instead of 30s, with no notice.
  The old clamp meant asking for 90s bought less sync time than asking for 60s,
  and the notice fired 661 times in 141 sessions since 08-14 while 610 of those
  commands finished inside 30s. A command that outlives the clamp still gets
  the CLI's own "moved to the background" result.
- Subagent detection moved to `utils/_agent_kind.py`. In-process teammates have
  bare agent_ids like subagents (`awhowas-reviewer-33301bc6…`), so the old
  `"@" not in agent_id` test denied them `run_in_background` (08-17, 08-28) and
  skipped the sleep auto-background. The CLI's
  `<session>/subagents/agent-<id>.meta.json` has `taskKind:
  "in_process_teammate"` for them; missing/corrupt meta falls back to the old
  rule. `bgwatch_hint.py` still has the "@" test.
- The subagent deny no longer says subagents "do not receive" notifications:
  they do, as mid-turn attachments; the real limit is that ending the turn
  returns them to the parent.
- All three now fail open on an exception (traceback to stderr, exit 1 =
  non-blocking hook error).

## 2026-09-25 — no_poll_background: wait for the exit line, let servers through

The archive had 155 no-poll denials in 75 sessions (08-24 → 09-24). Checked
against when each task's completion was queued: 65 of those tasks finished
within 10s of the denied read, 101 within 30s, 50 were genuinely still running,
4 never notified (server launches whose child held the output pipe; one
notification came 2.4h late, after the user asked whether the script was
stuck). Median denied read: 8s after launch. The CLI's own launch message
says "To check interim output, use Read on that file path".

- Before denying (and before the force-stop escalation), poll the output file
  up to `NO_POLL_TRAILER_WAIT_S` (15s) for the `[exited with code N]` /
  `[killed]` trailer the CLI appends; allow as soon as it appears. Symlinked
  outputs (agent transcripts) aren't waited on; a missing file isn't either.
- Server-style launches (nohup/setsid/uvicorn/http.server/`restart`/a bare
  `&`, …; found by resolving the launch tool_result's tool_use id back to its
  Bash command) are allowed with a one-line note instead of the false promise
  "you'll be woken when it completes".
- The deny states the task's age and says the bypass tag goes in the message
  text: it had been typed as a shell argument three times.
- The escalation marker is now `completion <task-notification>`, present in
  both the old and new deny text.

## 2026-09-25 — partial_chain_warn: a failed `&&` chain may have skipped a write

New PostToolUseFailure(Bash) hook. When a failed command has a file- or
remote-changing step after an `&&` (git commit/push/merge/checkout/…, sed -i,
tee, mv/cp, gh create/comment, or a `cat > f` that is the chain's last step),
it adds one line naming those steps and saying they may not have run.
The archive sweep found ~14 sessions in six weeks where an instance carried on
as if such a step had happened (stale builds, one PR comment announcing fixes
that were never pushed).

Replayed over the 546 failed Bash calls since 2026-08-14 before wiring:
- first cut (any redirect, python heredocs): 80 firings, about a third of them
  wrong — mostly `cat > s.py <<EOF && python3 s.py` where the script, not the
  write, failed;
- narrowed (no output-capture redirects, no python heredocs, no rm, content
  writes only when last): 23 firings in 18 sessions, nearly all a commit, push,
  merge/checkout, sed -i, mv or cp in a chain that failed.
It can't tell which step failed, so it names candidates rather than claiming
they were skipped. Cannot see failures a pipe hides (`git push | tail -1`
exits 0). Replay script and firings CSV live with the sweep's notes.

## 2026-09-25 — subagents may background after all; session_env.py

- **Reversal of this morning's subagent change.** A delegation audit probed
  2.1.280 today: a subagent (and a fork) that ends its turn with a background
  task running is re-invoked by that task's notification (twice, the second
  after 4 min idle); an idle *in-process teammate* is not — its task
  notifications and Monitor events wait in the lead's queue until someone
  messages it. So `force_background_bash.py` now blocks `run_in_background`
  for in-process teammates only (`utils/_agent_kind.is_in_process_teammate`),
  and subagents/forks get the main-agent rules; `force_background_sleep.py`
  likewise auto-backgrounds for subagents and skips in-process teammates.
- `force_background_sleep.py` ignores quoted strings and `$(...)` too
  (`strip_inert`): an `echo "… do sleep 20 …" >> log` was auto-backgrounded.
- New SessionStart hook `session_env.py`, writing to `$CLAUDE_ENV_FILE`:
  `unset -f grep find`, and `. "$CLAUDE_SECRETS_FILE"` when set. Probed with
  fresh `claude -p` sessions: the unset holds on every Bash call (GNU grep
  3.12, `{0,30}` regexes and `find -newermt "-2 minutes"` work);
  `--allowedTools Grep,Glob` also removes the functions but changes the tool
  set, so the env-file route was chosen. `tests/smoke_session_env.sh` starts a
  tmux server carrying a stale fake key and checks that the session's Bash sees
  the file's value. Hooks themselves still get the CLI process's inherited env.

## 2026-09-25 (later) — session_env keeps ugrep by default; partial_chain_warn looks at the last list only

- `session_env.py` now unsets only `find` by default; `grep` needs
  `CLAUDE_HOOKS_GNU_GREP=1`. GNU `grep -r` ignores .gitignore, and from
  `~/.claude` that means crawling `projects/` (5.8 GB of transcripts on a
  slow volume) and every `.venv`. ugrep's own failures (gitignored results/
  dirs unsearched, `{0,N}` regexes over N=19) are real but cheaper here.
- `partial_chain_warn.py` fired on its first live day for
  `cd x && sed -i … f; python3 t.py; env | grep -c X`: the failure was the last
  `;` step. The exit status belongs to the last `;`/newline list, so only
  write steps in that list are named now (newlines inside heredocs don't split
  lists). Archive replay: 14 firings in 557 failed calls, 10 sessions.

## 2026-09-25 (evening) — watchdog sleeps vs the clamp; stage_mine_caller; midturn_messages (unwired)

- `force_background_bash.py` now leaves `sleep` watchdogs to
  `force_background_sleep.py`. Both PreToolUse hooks see the original input and
  the CLI keeps one `updatedInput`: for `sleep 90; cat …` with `timeout:120000`
  the clamp's `{timeout:60000}` replaced the sleep hook's
  `{run_in_background:true}`, so the command blocked 60 s in the foreground
  under an "Auto-backgrounded" note (8 of 19 teammate sleeps in one trace,
  e.g. 31075c87:380→390). The sleep hook's note is now one line.
- `stage_mine_caller.py` (PreToolUse Bash): see README. stage-mine refuses
  when there's no record and a subagent of the session is active.
- `midturn_messages.py` + `utils/_team_identity.py`: side channel for team
  messages (sender PostToolUse(SendMessage) appends to
  `teams/<team>/midturn/<recipient>.jsonl`; recipient PostToolUse injects
  unseen entries). Not wired yet: the live two-teammate check is pending.
  Probed: idle deliveries of team messages never pass UserPromptSubmit
  (project PostToolUse hooks ran in the pane teammate, UserPromptSubmit
  didn't), so the repeat at idle can't be blocked; the injected text says the
  message will be shown again.
- (later) `midturn_messages.py` passed the live check and is wired (PostToolUse,
  all tools): a probe lead's teammate tx3 sent rx "STOP-5" while rx was in a
  15 s foreground python wait; rx got it as additionalContext after that call
  (03:19:35) and wrote it down before its turn ended; the CLI's own delivery
  came at 03:20:06, at idle; one injection only. Two earlier runs were
  spoiled by the test design (the sleep hook backgrounded rx's `sleep 15`,
  and haiku ended its turn on the task message). Lead lookup on the hot path
  only reads teams that have a `midturn/team-lead.jsonl`; ~54 ms per call.

## 2026-11-09 — Monitor commands reach Bash hooks (CLI 2.1.314+)

- Since 2.1.314 a PreToolUse hook whose matcher names Bash also runs on the
  Monitor tool's shell commands. Read from the 2.1.321 bundle: the CLI rewrites
  the input to `tool_name: "Bash"`, `tool_input: {command, description}`, and
  keeps only the hook's deny/ask (allow and updatedInput are dropped). Matchers
  and `if` conditions can't exclude Monitor: lookahead matchers and `Bash(...)`
  conditions still match through the Bash family name.
- `utils/_tool_call.py` tells them apart by the transcript's tool_use block for
  `tool_use_id`. That row is written 25-110 ms after the hook starts (measured
  with a polling probe hook, -p session on 2.1.321), so the lookup waits up to
  2 s; it only runs after a hook's cheap checks already fired.
- `no_poll_background.py` allows Monitor commands: it denied the recommended
  `tail -f <task output> | grep --line-buffered X` stream as a poll.
  `force_background_sleep.py` skips them: it told the model a Monitor's sleep
  loop had been backgrounded, which the CLI never did.
- Checked and unchanged: security_guard and pkill_self_match (a deny on a
  Monitor command is wanted), no_tail_head_pipes (fires only with
  run_in_background), force_background_bash (no timeout field in Monitor input),
  stage_mine_caller (logging only). PostToolUse hooks don't see Monitor as Bash:
  the family mapping needs the PreToolUse/PermissionRequest tool_input.

## 2026-11-10 — patch detectors are tested with the patches (tests/clipatch/)

Four hook detectors mirror the regexes of a patch in claude-code-patches:
`bgwatch_hint.py` (monitor-persistent, monitor-undefer), `force_background_bash.py`
(auto-background) and `agent_worktree_teammate.py` (teammate-cwd). Two had gone stale
because the patch was re-anchored for a new claude version and the hook was not:

- monitor-persistent, from 2.1.289: the detector read every patched binary as unknown,
  so the launch hint said "this build caps every watch at 30 min" and suggested
  `timeout_ms=1800000`. Sessions followed it and re-armed their watches every 30 min.
- auto-background, seen on 2.1.321 (fine on 2.1.293): the detector read the patched
  binary as stock, so kill-class commands got the advisory deny instead of the clamp.

`tests/test_clipatch.py` already asserted "never UNKNOWN on the live binary", but it did
not cover the persistent detector and nothing ran it. What changed:

- `tests/clipatch/test_hook_detectors.py` runs inside the patches repo's behavior suite
  (`run(binary) -> Verdict`, wired with `CLAUDE_CLI_PATCH_EXTRA_TESTS_DIRS=hooks/tests/clipatch`
  in settings env). On the patched binary every detector must read patched, on the
  `.orig` copy every detector must read stock. It sets `COVERS`, so
  `run_tests.py --only <patch>` runs it too: a session re-anchoring one of the four
  patches sees the hook detector fail in the same run.
- Each detector has a function of the binary's bytes (`_persistent_state`,
  `_undefer_state`, `_auto_background_state`, `_teammate_cwd_state`), which is what the
  test calls. It does not go through the cache or `CLAUDE_HOOKS_CLAUDE_BIN`, because the
  suite runs tests in threads.
- `inspect_cached` keys its cache on the detector's source files too. Before, a fixed
  detector kept answering from what its stale version had concluded about the same binary.

When re-anchoring a patch: copy its PATTERN / PATCHED regexes into the hook's detector.

## 2026-11-11 — bgwatch_hint.py: the watch path is absolute

The hint printed the job's log relative to the shell's working directory at launch
("fewer tokens to retype"). A Monitor runs in whatever directory the shell is in when it is
armed, so after a `cd` bgwatch looked for the file in the wrong place and gave up after its
15 s wait for the file to appear. The hint now prints the absolute path. Same change in the
bgwatch repo's `adoption/hooks/bgwatch_hint.py`, whose tests asserted the relative form.

## 2026-11-30 — midturn_messages.py superseded by a mod, unwired

Sessions answered the CLI's end-of-turn repeat of every message this hook had
injected ("Already landed: this is a repeat", e.g. a lead on 2026-11-30). No
settings hook can stop that repeat; a Claude Mod can: `midturn-team-messages`
(claude-code-patches `mods/`) takes the message at `session.receive` and appends
it after the running step's tool results, so it is delivered once. The PostToolUse
wiring is removed from settings.json; the file and its tests stay for reference.
While both ran, the mod replaced this hook's injected copy with a one-line stub.

## 2026-12-21 — force_background_bash.py: kill-class deny removed

The hook denied >60s sync requests for commands the CLI used to SIGTERM at timeout
(`$VAR` redirect target, git, some heredocs). The CLI dropped that rule in 2.1.270. Probed on
2.1.354 with no working auto-background patch: an unquoted heredoc, a git command and a
`$VAR` redirect, each with a 3s timeout and a 12s job, were all moved to the background and
finished with exit 0. The deny only cost retries (twice in one session that day).

They are now clamped to 60s like everything else. The auto-background patch detector went
with the deny, its only consumer, so `patches/auto-background.py` no longer has a hook to
keep in sync. Leading `sleep` was not probed (`force_background_sleep.py` backgrounds it
first) and is still left unclamped. The in-process teammate rule is unchanged.

## 2026-12-22 — backups let non-transcript files shrink

The never-push-a-smaller-file guard (2026-09-22) was written for transcripts,
which are append-only, and also applied to the `memory/*.md`, `*.json` and
`*.txt` files added to the backup in the same change. Those are rewritten in
place and often get shorter: on this box 18 memory files and 3 small json files
were stuck on old versions, one memory file since 25 November (31 KB remote,
10 KB local). Found by restoring the porch from the backup onto an empty
machine. `may_shrink()` now lets any non-`.jsonl` file replace a larger remote
copy unless it is empty; `.jsonl` keeps the guard. Old versions stay in the
dataset's git history. Some transcripts do shrink on purpose (four porch glance
forks were slimmed on disk on 2026-11-08, 35 MB to under 1 MB); the guard keeps
their full copies on the remote, which costs storage only.
