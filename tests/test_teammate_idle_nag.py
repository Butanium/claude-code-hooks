"""teammate_idle_nag: a teammate spawned by another teammate answers its spawner.

Run: cd hooks && uv run python tests/test_teammate_idle_nag.py
"""
import json
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from teammate_idle_nag import analyze_transcript, lead_name  # noqa: E402

TEAM = "idlenagtest-tmp"
TEAM_DIR = Path.home() / ".claude" / "teams" / TEAM
work = Path(tempfile.mkdtemp())


def msg(sender, text):
    return {"type": "user", "uuid": f"u-{sender}", "message": {"role": "user", "content":
            f'<teammate-message teammate_id="{sender}">\n{text}\n</teammate-message>'}}


def send(to, tid):
    return {"type": "assistant", "message": {"content": [
        {"type": "tool_use", "id": tid, "name": "SendMessage", "input": {"to": to, "message": "done"}}]}}


def result(tid):
    return {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": tid}]}}


def transcript(rows):
    p = work / f"t{len(list(work.iterdir()))}.jsonl"
    p.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return p


TEAM_DIR.mkdir(parents=True, exist_ok=True)
(TEAM_DIR / "config.json").write_text(json.dumps({"members": [
    {"name": "team-lead"}, {"name": "alice"}, {"name": "bob", "spawnedBy": "alice"}]}))
try:
    lead = lead_name(TEAM, "bob")
    unanswered = analyze_transcript(transcript([msg("alice", "count files")]), lead)
    answered = analyze_transcript(transcript([msg("alice", "count files"), send("alice", "x"), result("x")]), lead)
    wrong_target = analyze_transcript(transcript([msg("alice", "count files"), send("team-lead", "y"), result("y")]), lead)
    checks = [
        ("spawner resolved", lead == "alice"),
        ("lead-spawned member defaults to team-lead", lead_name(TEAM, "alice") == "team-lead"),
        ("message from spawner counts as the lead's", unanswered[:2] == (True, False)),
        ("reply to spawner satisfies it", answered[:2] == (True, True)),
        ("reply to team-lead does not", wrong_target[:2] == (True, False)),
    ]
finally:
    shutil.rmtree(TEAM_DIR, ignore_errors=True)
    shutil.rmtree(work, ignore_errors=True)
fails = 0
for name, ok in checks:
    print(("PASS " if ok else "FAIL ") + name)
    fails += not ok
sys.exit(1 if fails else 0)
