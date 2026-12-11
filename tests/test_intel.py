"""Offline tests for openings tracking, the rule-based match score, the resume profile and in-app notifications.
Run:  python -m pytest tests/test_intel.py"""
import io
import os
import sys
import tempfile
import zipfile

os.environ["HUNTER_FAKE"] = "1"
os.environ.setdefault("HUNTER_HOME", tempfile.mkdtemp(prefix="hunter_intel_"))
os.environ["HUNTER_NOW"] = "2026-12-09T11:00"
for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "GEMINI_API_KEY", "RAPIDAPI_KEY"):
    os.environ.pop(k, None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from hunter import candidate, company_check, intel, matching, openings  # noqa: E402
from hunter.common import now_ist  # noqa: E402
from hunter.db import connect  # noqa: E402

PROFILE = {"skills_canonical": ["Python", "Machine Learning", "LLMs", "RAG", "FastAPI"], "role_families": ["ai_ml", "data", "software"],
           "experience_years": 0, "locations": ["Madurai", "Chennai"], "work_modes": ["remote", "onsite"]}


def _db():
    con = connect()
    intel.setup(con)
    for t in ("openings", "notifications", "match_cache", "company_verdicts"):
        con.execute(f"DELETE FROM {t}")
    con.execute("DELETE FROM jobs")
    con.commit()
    return con


def _op(i, title="ML Intern", loc="Chennai"):
    return {"id": f"o{i}", "company": "Acme", "title": title, "location": loc, "url": f"https://acme.example/jobs/{i}",
            "description": "Python and machine learning", "posted_at": "", "department": "Engineering"}


def test_openings_new_updated_closed():
    con = _db()
    assert openings.record(con, "lever:acme", "Acme", [_op(1), _op(2)]) == (2, 0)
    first = con.execute("SELECT first_seen FROM openings WHERE id='o1'").fetchone()[0]
    # o2 disappears, o1 changes title, o3 is new
    new, closed = openings.record(con, "lever:acme", "Acme", [_op(1, "ML Engineer Intern"), _op(3)])
    assert (new, closed) == (1, 1)
    r = dict(con.execute("SELECT * FROM openings WHERE id='o1'").fetchone())
    assert r["first_seen"] == first and r["updated_at"] and r["title"] == "ML Engineer Intern"
    assert con.execute("SELECT closed_at FROM openings WHERE id='o2'").fetchone()[0]
    assert {o["id"] for o in openings.for_company(con, "lever:acme")} == {"o1", "o3"}
    # a page that answered "not modified" keeps everything open
    assert openings.record(con, "lever:acme", "Acme", [], unchanged=True) == (0, 0)
    assert len(openings.for_company(con, "lever:acme")) == 2


def test_match_is_rule_based_and_explained():
    good = matching.match({"title": "Machine Learning Intern", "description": "Python, machine learning, LLMs and RAG. Freshers welcome.",
                           "location": "Chennai"}, PROFILE)
    assert good["band"] in ("Excellent", "Strong") and good["exp_ok"]
    assert set(good["matched"]) == {"Python", "Machine Learning", "LLMs", "RAG"} and not good["missing"]
    assert sum(p[0] for p in good["parts"].values()) >= good["score"]
    assert sum(p[1] for p in good["parts"].values()) == 100
    # same listing, same profile: same score (no randomness)
    assert matching.match({"title": "Machine Learning Intern", "description": "Python, machine learning, LLMs and RAG. Freshers welcome.",
                           "location": "Chennai"}, PROFILE)["score"] == good["score"]
    gap = matching.match({"title": "Backend Developer", "description": "Java, Kubernetes, Kafka, Go and PostgreSQL required.",
                          "location": "Pune"}, PROFILE)
    assert gap["score"] < 60 and "Kubernetes" in gap["missing"]


def test_match_hard_stops():
    senior = matching.match({"title": "Senior ML Engineer", "description": "Python, LLMs", "location": "Remote"}, PROFILE)
    assert not senior["exp_ok"] and senior["score"] <= 45
    years = matching.match({"title": "ML Engineer", "description": "Python. 3+ years of experience required.", "location": "Remote"}, PROFILE)
    assert not years["exp_ok"] and years["band"] == "Low"
    abroad = matching.match({"title": "ML Intern", "description": "Python, machine learning", "location": "Berlin, Germany"}, PROFILE)
    assert abroad["score"] <= 50
    assert matching.band(90) == "Excellent" and matching.band(75) == "Strong" and matching.band(60) == "Potential" and matching.band(59) == "Low"


def test_resume_docx_text_and_skills():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", "<w:document><w:body><w:p><w:r><w:t>Skills: Python, PyTorch, LangChain</w:t></w:r></w:p>"
                                        "<w:p><w:r><w:t>Built a RAG chatbot with FastAPI</w:t></w:r></w:p></w:body></w:document>")
    text = candidate.text_of(buf.getvalue(), "cv.docx")
    assert "PyTorch" in text and "RAG chatbot" in text
    assert {"Python", "PyTorch", "LangChain", "RAG", "FastAPI"} <= matching.skills_in(text)
    try:
        candidate.text_of(b"not a resume", "cv.txt")
        assert False
    except ValueError:
        pass


def test_notifications_once_and_states():
    con = _db()
    now = now_ist().isoformat()
    for jid, title, desc in [("j1", "Machine Learning Intern", "Python, machine learning, LLMs, RAG. Freshers welcome."),
                             ("j2", "Senior Backend Engineer", "Java, 5+ years of experience")]:
        con.execute("""INSERT INTO jobs(id,source,company,title,location,url,description,posted_at,found_at,score,status)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?)""", (jid, "careers:lever", "Acme", title, "Remote", f"https://x/{jid}", desc, now, now, 80, "queued"))
    company_check._store(con, company_check.key("Acme"), "Acme", "", "employer", "", "test")
    con.commit()
    real = candidate.load
    candidate.load = lambda: dict(PROFILE)
    try:
        assert intel.make_notifications(con) == 1      # only the strong, fresher-friendly one
        assert intel.make_notifications(con) == 0      # never repeated
    finally:
        candidate.load = real
    n = intel.notifications(con)
    assert len(n) == 1 and n[0]["job_id"] == "j1" and n[0]["state"] == "new" and n[0]["why"]
    intel.set_state(con, n[0]["id"], "saved")
    assert intel.notifications(con)[0]["state"] == "saved"
    intel.set_state(con, "all", "read")  # 'all' only marks new ones read
    assert intel.notifications(con)[0]["state"] == "saved"


def test_unchecked_or_bad_company_gets_no_notification():
    con = _db()
    now = now_ist().isoformat()
    con.execute("""INSERT INTO jobs(id,source,company,title,location,url,description,posted_at,found_at,score,status)
                   VALUES('j9','careers:lever','CertMill','Machine Learning Intern','Remote','https://x/j9',
                          'Python, machine learning, LLMs, RAG. Freshers welcome.',?,?,90,'queued')""", (now, now))
    company_check._store(con, company_check.key("CertMill"), "CertMill", "", "certificate_internship", "", "test")
    con.commit()
    real = candidate.load
    candidate.load = lambda: dict(PROFILE)
    try:
        assert intel.make_notifications(con) == 0
    finally:
        candidate.load = real


def test_same_opening_under_two_company_records_keeps_first_source():
    con = _db()
    openings.record(con, "lever:acme", "Acme", [_op(1)])
    assert openings.record(con, "page:acme.example", "Acme", [_op(1), _op(1)]) == (0, 0)
    assert con.execute("SELECT company_key FROM openings WHERE id='o1'").fetchone()[0] == "lever:acme"
