"""Demo of the web app with made-up data (fake AI, nothing sent, your real data untouched):
    python tests/demo_server.py      ->  http://127.0.0.1:8765"""
import contextlib
import io
import os
import runpy
import sys
import tempfile

os.environ["HUNTER_FAKE"] = "1"  # before any hunter import: no .env, no sending
os.environ["HUNTER_HOME"] = tempfile.mkdtemp(prefix="internsearch_demo_")
os.environ["HUNTER_NO_SCHEDULE"] = "1"
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
with contextlib.redirect_stdout(io.StringIO()):
    runpy.run_path(os.path.join(HERE, "fake_run.py"))

from hunter.db import connect, event  # noqa: E402
from hunter.common import now_ist  # noqa: E402

con = connect()  # a few extra rows so every page has something to show
j = con.execute("SELECT * FROM jobs WHERE status='ready'").fetchone()
if j:
    con.execute("INSERT INTO emails(job_id,account,to_addr,subject,body,kind,preview,sent_at,day,message_id) "
                "VALUES(?,?,?,?,?,'initial',0,?,?,'demo')",
                (j["id"], "main", j["contact_email"], "Application for Data Science Intern - Arjun A",
                 "Hi Hiring Team,\n\n(demo email)\n", now_ist().isoformat(), now_ist().strftime("%Y-%m-%d")))
    con.execute("UPDATE jobs SET status='sent', user_status='applied', sent_at=? WHERE id=?", (now_ist().isoformat(), j["id"]))
    event(con, "applied", f"Applied to {j['company']} - {j['title']} (emailed {j['contact_email']})", j["id"])
k = con.execute("SELECT * FROM jobs WHERE company='Kochi Robotics'").fetchone()
if k:
    con.execute("UPDATE jobs SET status='needs_info', score=72, needs_info=?, packed_at=? WHERE id=?",
                ('["expected stipend", "earliest start date"]', now_ist().isoformat(), k["id"]))
    event(con, "needs_info", "Kochi Robotics - Robotics Software Intern: needs information from you", k["id"])
con.commit()

from hunter import web  # noqa: E402
print("Demo at http://127.0.0.1:8765")
web.serve(port=8765)
