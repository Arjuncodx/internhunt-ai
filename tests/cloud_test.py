"""Offline test of the GitHub Actions mode (Gmail drafts, email commands, encrypted state + website).
Temp folder, fake AI, nothing is sent and Gmail is never contacted.   python tests/cloud_test.py"""
import gzip
import json
import os
import sys
import tempfile
from pathlib import Path

TMP = tempfile.mkdtemp(prefix="hunter_cloud_")
os.environ.update(HUNTER_HOME=TMP, HUNTER_FAKE="1", HUNTER_DELIVERY="drafts", WEB_PASSWORD="test-password-123",
                  HUNTER_NO_SCHEDULE="1")
for k in ("GEMINI_API_KEY", "GROQ_API_KEY", "GMAIL_APP_PASSWORD", "HUNTER_ALLOW_SEND", "RAPIDAPI_KEY"):
    os.environ.pop(k, None)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from hunter import cloud, mailer, pipeline, report  # noqa: E402
from hunter.common import OUT, now_ist  # noqa: E402
from hunter.db import connect  # noqa: E402

con = connect()
now = now_ist().isoformat()


def job(jid, status, email="", needs=None):
    con.execute("""INSERT INTO jobs(id,source,company,title,location,url,description,posted_at,found_at,score,status,
                   contact_email,needs_info,packed_at,track) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,'posting')""",
                (jid, "unstop", f"Co {jid[:3]}", f"ML Intern {jid[:3]}", "Remote", f"https://x/{jid}", "desc", now, now, 80,
                 status, email, json.dumps(needs or []), now))
    (OUT / "packs").mkdir(parents=True, exist_ok=True)
    (OUT / "packs" / f"{jid}.json").write_text(json.dumps({"subject": "Application: ML Intern", "email": "Hello,\n\nBody",
                                                          "cover_note": "note", "interview": [], "gaps": []}))


job("aaa111bbbccc0001", "approval", "hr@acme.example")
job("ddd222bbbccc0002", "approval", "jobs@beta.example")
job("eee333bbbccc0003", "needs_info", needs=["expected stipend", "earliest start date"])
job("fff444bbbccc0004", "manual")
con.commit()

# 1. drafts are made for approval jobs, nothing sent
assert pipeline.make_drafts(con) == 2
assert all(r["draft_id"] for r in con.execute("SELECT draft_id FROM jobs WHERE status='approval'"))
assert pipeline.make_drafts(con) == 0, "no duplicate drafts"
assert mailer.sending_mode() == "dry_run"

# 2. you sent one draft in Gmail and deleted the other
mailer.draft_states = lambda acc, items: {"aaa111bbbccc0001": "sent", "ddd222bbbccc0002": "gone"}
pipeline.sync_drafts(con)
st = dict(con.execute("SELECT id, status FROM jobs").fetchall())
assert st["aaa111bbbccc0001"] == "sent" and st["ddd222bbbccc0002"] == "closed", st
assert con.execute("SELECT COUNT(*) FROM emails WHERE job_id='aaa111bbbccc0001' AND kind='initial'").fetchone()[0] == 1

# 3. email commands: answers + applied
mailer.read_commands = lambda acc, days=10: [
    ("<m1@x>", "EEE333-1: 15000 per month\neee333-2 : 1 January\n"),
    ("<m2@x>", "applied FFF444\n"),
]
assert pipeline.apply_commands(con) == 2
r = con.execute("SELECT status, needs_info FROM jobs WHERE id='eee333bbbccc0003'").fetchone()
assert r["status"] == "queued" and r["needs_info"] == "[]", dict(r)
assert con.execute("SELECT user_status FROM jobs WHERE id='fff444bbbccc0004'").fetchone()[0] == "applied"
from hunter import pack  # noqa: E402
assert pack.answers().get("expected stipend") == "15000 per month", pack.answers()
assert pipeline.apply_commands(con) == 0, "each command email is used once"

# 4. report text in cloud mode shows codes
con.execute("UPDATE jobs SET status='needs_info', needs_info=? WHERE id='eee333bbbccc0003'", (json.dumps(["notice period"]),))
con.commit()
u = report.build_update(con, "2000-01-01")
assert "EEE333-1: notice period" in u["text"] and "APPLIED AB12CD" in u["html"], u["text"]

# 5. encrypted state round trip
f = Path(TMP) / "state.enc"
cloud.save_state(f)
assert b"ML Intern" not in f.read_bytes()
con.close()
os.remove(Path(TMP) / "data" / "hunter.db")
assert cloud.load_state(f)
con = connect()
assert con.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 4
try:
    cloud.decrypt(f.read_bytes(), "wrong-password-xx")
    raise AssertionError("wrong password opened the state")
except Exception as e:
    assert "wrong password" not in str(e)

# 5b. the 'state' branch: GitHub refuses any file over 100 MB, so the state is stored in parts and joined again
import subprocess  # noqa: E402
assert cloud.PART_BYTES < 50_000_000, "GitHub warns above 50 MB and refuses above 100 MB"
repo, parts = Path(TMP) / "repo", Path(TMP) / "parts"
git = lambda *a: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=repo, check=True,
                                capture_output=True)
repo.mkdir()
git("init", "-q", "-b", "state")
blob = f.read_bytes()
(repo / "state.enc").write_bytes(blob)  # the old layout: one file (what is online before the first new save)
git("add", "."), git("commit", "-q", "-m", "old")
assert cloud.join_parts("HEAD", repo) == blob, "the old single-file state still loads"
size, cloud.PART_BYTES = cloud.PART_BYTES, len(blob) // 11  # 12 parts: the order must hold past part 9
parts.mkdir()
(parts / "state.enc.999").write_bytes(b"left over from an earlier, larger save")
cloud.split_state(f, parts)
cloud.PART_BYTES = size
names = sorted(x.name for x in parts.iterdir())
assert len(names) == 12 and "state.enc.999" not in names, names
git("rm", "-q", "state.enc")
for x in parts.iterdir():
    (repo / x.name).write_bytes(x.read_bytes())
git("add", "."), git("commit", "-q", "-m", "new")
assert cloud.join_parts("HEAD", repo) == blob, "parts join back into the same file"

# 6. website data
site = Path(TMP) / "site"
cloud.build_site(site)
blob = (site / "data.enc").read_bytes()
assert b"Co aaa" not in blob
pages = json.loads(gzip.decompress(cloud.decrypt(blob)))
assert "/api/overview" in pages and "/api/queue/approval" in pages and "/api/jobs/eee333bbbccc0003" in pages
appr = pages["/api/queue/needs_info"]
assert appr and appr[0]["code"] == "EEE333", appr
print("cloud mode test passed |", TMP)
