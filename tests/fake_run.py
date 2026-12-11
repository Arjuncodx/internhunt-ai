"""Offline end-to-end test with a fake AI and no real email:  python tests/fake_run.py
Uses a temporary folder (HUNTER_HOME), so your real data/ and vault/ are never touched."""
import os
import sys
import tempfile

os.environ["HUNTER_FAKE"] = "1"
os.environ["HUNTER_HOME"] = tempfile.mkdtemp(prefix="internsearch_test_")
os.environ["HUNTER_NOW"] = "2026-12-08T11:00"
for k in ("GMAIL_APP_PASSWORD", "HUNTER_ALLOW_SEND", "GEMINI_API_KEY", "GROQ_API_KEY", "RAPIDAPI_KEY"):
    os.environ.pop(k, None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from hunter import filtering, pipeline, report  # noqa: E402
from hunter.common import job_id, now_ist  # noqa: E402
from hunter.db import connect, upsert_job  # noqa: E402

SAMPLES = [  # (company, title, location, description, expected)
    ("Acme Analytics", "Data Science Intern", "Chennai, Tamil Nadu", "Python, ML. Stipend Rs 20,000/month. Mail careers@example.com", "pass"),
    ("Kochi Robotics", "Robotics Software Intern", "Kochi, Kerala", "ROS, Python, C++.", "pass"),
    ("Remote AI Co", "Machine Learning Intern", "Remote (Worldwide)", "LLMs, RAG, Python.", "pass"),
    ("Pune Data", "AI Engineer Intern", "Pune, Maharashtra", "on-site in Pune", "reject: on-site outside South India"),
    ("US Remote Inc", "ML Intern", "Remote (US)", "US residents only", "reject: remote locked to US"),
    ("BigCorp", "Senior Data Scientist", "Bengaluru", "7+ years experience", "reject: senior"),
    ("FeeCo", "Data Science Internship", "Hyderabad", "Pay a registration fee of Rs 999 to join", "reject: fee"),
    ("ShopX", "Marketing Executive", "Chennai", "not a tech role", "reject: role"),
    ("Acme Analytics Pvt Ltd", "Data Science Internship (Chennai)", "Chennai", "same job on another site", "dedup"),
]
con = connect()
for c, t, loc, d, expect in SAMPLES:
    url = f"https://example.com/{c}/{t}".replace(" ", "-")
    j = {"id": job_id(url), "source": "test", "company": c, "title": t, "location": loc, "url": url,
         "description": d, "posted_at": now_ist().isoformat(), "found_at": now_ist().isoformat(),
         "nkey": filtering.norm_key(c, t), "region": filtering.region(loc)}
    if con.execute("SELECT 1 FROM jobs WHERE nkey=?", (j["nkey"],)).fetchone():
        print(f"{'dedup':6} {c} | {t}   (expected: {expect})")
        continue
    upsert_job(con, j)
    ok, why = filtering.check(j)
    if not ok:
        con.execute("UPDATE jobs SET status='rejected', note=? WHERE id=?", (why, j["id"]))
    print(f"{'pass' if ok else 'reject':6} {c} | {t} {('- ' + why) if why else ''}   (expected: {expect})")
con.commit()

pipeline.score(con)
pipeline.build_packs(con)
pipeline.send(con)
print("\nAfter AI check + applications:")
for r in con.execute("SELECT company,title,score,status,contact_email,note FROM jobs ORDER BY score DESC"):
    print("  ", dict(r))
p = con.execute("SELECT id FROM jobs WHERE pack_dir!='' LIMIT 1").fetchone()
if p:
    import json
    from hunter.common import OUT
    pk = json.loads((OUT / "packs" / f"{p['id']}.json").read_text(encoding="utf-8"))
    print("\nSample email:\nSubject:", pk["subject"], "\n" + pk["email"])
u = report.build_update(con, "2000-01-01")
print("\nUpdate email subject:", u and u["subject"])
print("Daily summary subject:", report.build_daily(con, "live", 1)["subject"])
print("Events:", [r["text"] for r in con.execute("SELECT text FROM events")])
