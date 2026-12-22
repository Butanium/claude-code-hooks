#!/usr/bin/env python3
"""Paired assertions for the CLI-patch detectors in utils/_clipatch.py.

A detector that answers only "patched / not patched" cannot tell "the binary is
unpatched" from "my anchor moved and I can no longer look", and silently reports
the second as the first. That is not hypothetical: a former auto-background
detector anchored on a `&&!/git/i.test(` literal, 2.1.270 deleted it, and every
patched binary read as unpatched for a month with nothing anywhere saying so.

So each detector returns UNKNOWN for "anchor gone", and this file is what makes
UNKNOWN loud: against the live binary, every detector must land on PATCHED or
STOCK. Run it after a claude update — a failure here means upstream moved the
code and the detector needs re-anchoring, whether or not the patch itself still
applies. From 2.1.339 on the binary holds no JavaScript to look at: there UNKNOWN is
the right answer, and the hooks ask the running session instead (`mod_in_effect`).

Run: python3 tests/test_clipatch.py   (another binary: CLAUDE_HOOKS_CLAUDE_BIN=<path> in front)
"""

import os
import sys
from pathlib import Path

HOOKS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HOOKS))

from bgwatch_hint import (_MONITOR_ANCHORS, _PRE_FLAG, _persistent_state, monitor_loaded_upfront,  # noqa: E402
                          monitor_persistent_available)
from utils._clipatch import (PATCHED, STOCK, UNKNOWN, carries_js, claude_binary, inspect_cached,  # noqa: E402
                             mod_in_effect, text_patch_state)

BIN_ENV = "CLAUDE_HOOKS_CLAUDE_BIN"
MODS_ENV = ("CLAUDE_CLI_PATCH_MODS", "CLAUDE_CLI_PATCH_MODS_MONITOR", "CLAUDE_PID")
for k in MODS_ENV:  # the detectors must not hear of the mods of the session this runs in
    os.environ.pop(k, None)
failures = []


def check(name, got, want):
    if got == want:
        print(f"ok   {name}")
    else:
        print(f"FAIL {name}: got {got!r}, want {want!r}")
        failures.append(name)


def check_in(name, got, allowed):
    if got in allowed:
        print(f"ok   {name} -> {got}")
    else:
        print(f"FAIL {name}: got {got!r}, want one of {allowed}")
        failures.append(name)


def monitor_state():
    """The anchor pair of the running binary's shape (one pair per CLI shape since 2.1.271)."""
    states = [text_patch_state(stock, patched, f"monitor_undefer_test_{i}") for i, (stock, patched) in enumerate(_MONITOR_ANCHORS)]
    return next((st for st in states if st in (PATCHED, STOCK)), states[0])


def persistent_state():
    return inspect_cached("monitor_persistent_test", _persistent_state) or UNKNOWN


# --- a missing binary is UNKNOWN, and never a confident "unpatched" ----------
given = os.environ.get(BIN_ENV)
os.environ[BIN_ENV] = "/nonexistent/claude"
check("missing binary: monitor detector", monitor_state(), UNKNOWN)
check("missing binary: monitor hint keeps the ToolSearch line", monitor_loaded_upfront(), False)
check("missing binary: persistent detector", persistent_state(), UNKNOWN)
check("missing binary: monitor hint keeps the 30-min timeout", monitor_persistent_available(), False)
del os.environ[BIN_ENV]
if given:
    os.environ[BIN_ENV] = given

# --- what the session's plugins say about themselves -------------------------
os.environ.update(CLAUDE_CLI_PATCH_MODS="41:monitor-undefer,task-nag", CLAUDE_CLI_PATCH_MODS_MONITOR="41:monitor-persistent",
                  CLAUDE_PID="41")
check("mods: a named behavior is in effect", mod_in_effect("monitor-undefer"), True)
check("mods: so is the other plugin's", monitor_persistent_available(), True)
check("mods: one that is not named is not", mod_in_effect("teammate-cwd"), False)
os.environ["CLAUDE_PID"] = "42"
check("mods: another claude's list does not count", mod_in_effect("monitor-undefer"), False)
for k in MODS_ENV:
    os.environ.pop(k, None)
check("mods: no list, nothing in effect", mod_in_effect("monitor-undefer"), False)

# --- the live binary must be legible to every detector -----------------------
if not claude_binary():
    print("skip claude binary not found — live-binary assertions skipped")
elif not carries_js(Path(claude_binary()).read_bytes()):
    print(f"     live binary, without JavaScript: {os.path.realpath(claude_binary())}")
    check("live binary: monitor detector doesn't guess", monitor_state(), UNKNOWN)
    check("live binary: persistent detector doesn't guess", persistent_state(), UNKNOWN)
else:
    print(f"     live binary: {os.path.realpath(claude_binary())}")
    check_in("live binary: monitor detector anchors", monitor_state(), (PATCHED, STOCK))
    check_in("live binary: persistent detector anchors", persistent_state(), (PATCHED, STOCK, _PRE_FLAG))

# --- a pristine .orig backup, if one is around, must read STOCK --------------
# The patch scripts leave `<binary>.orig` beside the binary they patch, which is
# the only unpatched copy we can count on having locally.
orig = None
live = claude_binary()
if live:
    cand = Path(os.path.realpath(live) + ".orig")
    if cand.is_file():
        orig = cand
if orig is None:
    print("skip no .orig backup found — stock-side assertions skipped")
else:
    os.environ[BIN_ENV] = str(orig)
    print(f"     stock binary: {orig}")
    check("stock binary: monitor detector", monitor_state(), STOCK)
    check("stock binary: monitor hint keeps the ToolSearch line", monitor_loaded_upfront(), False)
    check_in("stock binary: persistent detector", persistent_state(), (STOCK, _PRE_FLAG))
    del os.environ[BIN_ENV]

print()
if failures:
    print(f"{len(failures)} FAILED: {', '.join(failures)}")
    sys.exit(1)
print("ALL OK")
