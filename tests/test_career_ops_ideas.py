"""Offline tests for the ideas taken from career-ops: the still-open check, the tailored resume and What to learn.
Run:  python -m pytest tests/test_career_ops_ideas.py"""
import json
import os
import sys
import tempfile
from types import SimpleNamespace

os.environ["HUNTER_FAKE"] = "1"
os.environ.setdefault("HUNTER_HOME", tempfile.mkdtemp(prefix="hunter_coi_"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from hunter import learn, liveness, tailor  # noqa: E402
from hunter.common import now_ist  # noqa: E402
from hunter.db import connect  # noqa: E402


# ---------------------------------------------------------------- still open?
def test_closed_phrases():
    for t in ["This job is no longer accepting applications.", "Sorry, this position has been filled.",
              "The internship has expired", "Applications closed", "This job is closed",
              "The job you are looking for may have closed", "Job not found", "Closed on 12 Dec"]:
        assert liveness.closed_phrase(liveness.visible_text(f"<p>{t}</p>")), t


def test_open_phrases_are_not_closed():
    for t in ["Applications accepted until the position has been filled.", "Apply now. We review applications as they come.",
              "Applications closed? Don't see what you're looking for? Join our talent pool.",
              "The form has been filled out", "No longer accepting applications from agencies.",
              "Applications will be closed on 30 Dec", "We work on closed-loop control systems."]:
        assert not liveness.closed_phrase(liveness.visible_text(f"<p>{t}</p>")), t


def test_script_text_is_ignored():
    page = "<script>var msg='This job is no longer available'</script><h1>ML Intern</h1><button>Apply</button>"
    assert not liveness.closed_phrase(liveness.visible_text(page))


def _resp(status, text, url):
    return SimpleNamespace(status_code=status, text=text, url=url, history=[])


def test_check_page(monkeypatch):
    monkeypatch.setattr(liveness.ats, "detect", lambda u: (None, None))
    pages = {}
    monkeypatch.setattr(liveness.polite, "request", lambda m, u, **k: pages.get(u))
    job = lambda u: {"url": u, "title": "Machine Learning Intern"}
    pages["https://x.in/jobs/12345"] = _resp(404, "", "https://x.in/jobs/12345")
    assert liveness.check(job("https://x.in/jobs/12345"))[0] == "closed"
    pages["https://x.in/jobs/22345"] = _resp(200, "<h1>Machine Learning Intern</h1><p>Apply now</p>", "https://x.in/jobs/22345")
    assert liveness.check(job("https://x.in/jobs/22345"))[0] == "open"
    landing = "<h1>Careers at X</h1>" + "<p>We build products people love and hire across many teams.</p>" * 10
    pages["https://x.in/jobs/32345"] = _resp(200, landing, "https://x.in/careers")
    assert liveness.check(job("https://x.in/jobs/32345"))[0] == "closed"
    pages["https://x.in/jobs/42345"] = _resp(200, "<p>Please sign in to continue</p>", "https://x.in/login")
    assert liveness.check(job("https://x.in/jobs/42345"))[0] == "unknown"
    assert liveness.check(job("https://x.in/jobs/52345"))[0] == "unknown"  # unreadable
    pages["https://x.in/jobs/62345"] = _resp(200, "<title>Just a moment...</title>", "https://x.in/jobs/62345")
    assert liveness.check(job("https://x.in/jobs/62345"))[0] == "unknown"


def test_check_ats_board(monkeypatch):
    monkeypatch.setattr(liveness.ats, "read", lambda kind, slug, name="": [
        {"url": "https://acme.com/careers?gh_jid=7654321"}])
    assert liveness.check({"url": "https://job-boards.greenhouse.io/acme/jobs/7654321"})[0] == "open"
    monkeypatch.setattr(liveness.polite, "request", lambda *a, **k: None)
    assert liveness.check({"url": "https://job-boards.greenhouse.io/acme/jobs/1111111"})[0] == "closed"


# ---------------------------------------------------------------- tailored resume
def test_tailor_puts_job_skills_first(tmp_path):
    p = tailor.plan({"title": "Backend Developer Intern", "description": "FastAPI, REST APIs, React and AWS."})
    assert p["skill_rows"][0] == "web"
    p2 = tailor.plan({"title": "Data Analyst Intern", "description": "Data analytics, data visualization and GIS."})
    assert p2["skill_rows"][0] == "data"
    # nothing added or dropped, only re-ordered
    from hunter.common import MASTER
    assert sorted(p["skill_rows"]) == sorted(MASTER["skills"])
    assert sorted(p["bullet_order"]) == sorted(b["id"] for g in ("projects", "experience") for x in MASTER[g] for b in x["bullets"])
    out = tailor.make({"title": "Data Analyst Intern", "description": "SQL"}, "me@example.com", tmp_path / "r.pdf")
    assert out.exists() and out.stat().st_size > 2000


# ---------------------------------------------------------------- what to learn
def test_what_to_learn():
    con = connect()
    now = now_ist().isoformat()
    rows = [("a1", "Data Science Intern", "Need SQL and Docker. Python.", 80, "scored", "[]"),
            ("a2", "ML Intern", "SQL, Git required", 70, "queued", json.dumps(["Docker"])),
            ("a3", "AI Intern", "Kubernetes", 40, "scored", "[]"),          # weak match: not counted
            ("a4", "Data Intern", "Tableau", 90, "rejected", "[]")]         # thrown out: not counted
    for i, t, d, s, st, g in rows:
        con.execute("INSERT OR REPLACE INTO jobs(id, title, company, description, score, status, gaps, found_at) "
                    "VALUES(?,?,?,?,?,?,?,?)", (i, t, "Co", d, s, st, g, now))
    con.commit()
    got = {x["skill"]: x for x in learn.what_to_learn(con)["skills"]}
    assert got["SQL"]["jobs"] == 2 and got["Docker"]["jobs"] == 2
    assert "Python" not in got and "Kubernetes" not in got and "Tableau" not in got


# ---------------------------------------------------------------- more job boards (Workday, Eightfold) + board search
def test_board_links_recognised():
    from hunter.sources import ats
    assert ats.detect("https://nvidia.wd5.myworkdayjobs.com/en-US/NVIDIAExternalCareerSite/job/India/X_JR1") == \
        ("workday", "nvidia.wd5/nvidiaexternalcareersite")
    assert ats.detect("https://nvidia.wd5.myworkdayjobs.com/wday/cxs/nvidia/NVIDIAExternalCareerSite/jobs")[1] == \
        "nvidia.wd5/nvidiaexternalcareersite"
    assert ats.detect("https://netapp.eightfold.ai/careers?domain=netapp.com") == ("eightfold", "netapp")
    assert ats.detect("https://esds.darwinbox.in/ms/candidatev2/main/careers", readable=False) == ("darwinbox", "esds")
    assert ats.detect("https://esds.darwinbox.in/ms/candidatev2/main/careers") == (None, None)  # recognised, not read


def test_workday_india_filter_and_dates():
    from hunter.sources import ats
    facets = [{"facetParameter": "locationMainGroup", "values": [
        {"facetParameter": "locations", "values": [{"descriptor": "India, Pune", "id": "p"}, {"descriptor": "US, Austin", "id": "a"}]},
        {"facetParameter": "locationHierarchy1", "values": [{"descriptor": "India", "id": "in"}, {"descriptor": "Spain", "id": "es"}]}]}]
    assert ats._wd_india(facets) == {"locationHierarchy1": ["in"]}
    assert ats._wd_india([{"facetParameter": "locations", "values": [{"descriptor": "Bengaluru, India", "id": "b"}]}]) == {"locations": ["b"]}
    assert ats._wd_india([{"facetParameter": "locations", "values": [{"descriptor": "Indiana, US", "id": "x"}]}]) is None
    assert ats._wd_posted("Posted 30+ Days Ago") == ""
    assert ats._wd_posted("Posted Today")[:10] == now_ist().isoformat()[:10]


def test_board_web_search(monkeypatch):
    from hunter.sources import discover_companies as dc, posts
    monkeypatch.setenv("TAVILY_API_KEY", "test")
    monkeypatch.setitem(dc.CFG, "board_search_queries", ["site:jobs.lever.co intern India"])
    monkeypatch.setattr(posts, "_tavily", lambda q: [
        {"url": "https://jobs.lever.co/acmeai/1234-5678", "text": "ML intern, Bengaluru"},
        {"url": "https://example.com/blog", "text": "apply at https://job-boards.greenhouse.io/zetaindia/jobs/1"}])
    monkeypatch.setattr(dc.time, "sleep", lambda s: None)
    con = connect()
    assert dc.from_web_search(con) == 2
    keys = {r[0] for r in con.execute("SELECT key FROM companies WHERE origin='websearch'")}
    assert keys == {"lever:acmeai", "greenhouse:zetaindia"}


# ---------------------------------------------------------------- applications you emailed yourself (Gmail Sent)
def test_cooldown_counts_gmail_sent(monkeypatch):
    from hunter import pipeline
    pipeline._GMAIL_SENT.clear()
    asked = []

    def fake(acc, targets, since):
        asked.extend(targets)
        return {t for t in targets if t in ("@kritilabs.com", "friend@gmail.com")}
    monkeypatch.setattr(pipeline.mailer, "emailed_since", fake)
    con = connect()
    assert pipeline._recently_emailed(con, "Kriti Labs", "careers@kritilabs.com", "x1")   # same company domain
    assert pipeline._recently_emailed(con, "Someone", "friend@gmail.com", "x2")           # exact address
    assert not pipeline._recently_emailed(con, "Other", "other@gmail.com", "x3")          # gmail.com is not a company
    assert "@gmail.com" not in asked
    n = len(asked)
    pipeline._recently_emailed(con, "Kriti Labs", "careers@kritilabs.com", "x1")
    assert len(asked) == n  # cached within the hour


# ---------------------------------------------------------------- pay text must never crash the website build
def test_stipend_ignores_rs_inside_words():
    from hunter import details
    text = "Own month-end revenue reporting across OEMs, publishers, businesses and markets. Stipend is not mentioned."
    assert details.stipend(None, text) == ("", None, False)
    assert details.stipend("Rs, as per norms", "") [1] is None
    assert details.stipend("₹15,000 - ₹20,000 per month", "")[1] == 15000
    assert details.stipend("Rs. 10k/month", "")[1] == 10000
    assert details.stipend("INR 6 LPA", "")[1] == 50000


# ---------------------------------------------------------------- you never pay to intern (stipend paid TO you is fine)
def test_asks_to_pay():
    from hunter import filtering
    assert filtering.asks_to_pay("Interns pay a registration fee of Rs 999 to join the program")
    assert filtering.asks_to_pay("A training fee of ₹4,999 is charged for the certificate")
    assert not filtering.asks_to_pay("We never charge a registration fee. Stipend: ₹15,000 per month")
    assert not filtering.asks_to_pay("Paid internship with a monthly stipend of 20k")
    assert filtering.blocked_company("NullClass") and filtering.blocked_company("nullclass.com")
    assert not filtering.blocked_company("Zoho")


def test_startup_site_that_charges_interns_is_blocked(monkeypatch):
    from hunter import startups

    class R:
        def __init__(self, url, text): self.url, self.text, self.status_code = url, text, 200
    pages = {"https://acme.in": '<html><a href="/careers">Careers</a> Acme builds AI products. Chennai, Tamil Nadu, India' + " x" * 200,
             "https://acme.in/careers": "<html>Internship program: pay a registration fee of Rs 1,499 to get your certificate.</html>"}
    monkeypatch.setattr(startups.polite, "get", lambda u, **k: R(u, pages[u]) if u in pages else None)
    res = startups.read({"key": "acme.in", "name": "Acme", "website": "https://acme.in", "city": ""})
    assert res["status"] == "blocked" and "pay" in res["reason"]
    pages["https://acme.in/careers"] = "<html>AI intern. Stipend ₹15,000 per month. We never charge any fee.</html>"
    assert startups.read({"key": "acme.in", "name": "Acme", "website": "https://acme.in", "city": ""})["status"] == "ok"
    assert startups.read({"key": "nullclass.com", "name": "NullClass", "website": "https://acme.in", "city": ""})["status"] == "blocked"
    # a customer fee on the home page is not a fee for interns
    pages["https://acme.in"] = pages["https://acme.in"].replace("Acme builds AI products.", "Acme card: joining fee of Rs 499 for you.")
    assert startups.read({"key": "acme.in", "name": "Acme", "website": "https://acme.in", "city": ""})["status"] == "ok"


def test_github_list_js_file(monkeypatch):
    from hunter.sources import discover_companies as dc
    js = 'var data=[{"company_name": "Zoho", "web_url": "https://www.zoho.com/"}, {"company_name": "Kissflow", "web_url": "https://kissflow.com"}];'

    class R:
        status_code, text = 200, js
        def json(self): raise ValueError
    monkeypatch.setattr(dc.requests, "get", lambda *a, **k: R())
    monkeypatch.setitem(dc.CFG, "github_lists", [{"url": "https://x/source.js", "city": "Chennai"}])
    added = []
    monkeypatch.setattr(dc, "add_site", lambda con, link, name, *a: added.append((name, link)) or 1)

    class C:
        def commit(self): pass
    assert dc.from_github_lists(C()) == 2 and ("Kissflow", "https://kissflow.com") in added


def test_asks_to_pay_no_false_alarms():
    from hunter import filtering
    for ok in ["Ensure timely interview feedback and follow-ups with candidates",
               "how hardware documentation feeds into these submissions",
               "makes the application feel considered",
               "Model interest accruals, processing fee (PF) yields",
               "Negotiate commissions, placement fees and campaign terms that attract partners",
               "Perks: we cover your RBT exam and application fees",
               "Expected Pay Amount: $25.00 USD Per Hour",
               "We do not charge any fees/money in terms of caution deposit or training charges from candidates"]:
        assert not filtering.asks_to_pay(ok), ok
    for bad in ["Course fees: Rs. 29,999/- (Including 18% GST)",
                "participants will complete registration and submit the applicable program fee",
                "Selected interns must pay a one-time registration fee"]:
        assert filtering.asks_to_pay(bad), bad


def test_paid_internship_means_they_pay_you():
    from hunter import filtering
    assert not filtering.asks_to_pay("Our 10-week paid internship program for students starts in June")
    assert not filtering.asks_to_pay("Expected Pay Amount:\xa0 \xa0 $25.00 USD Per Hour")


# ---------------------------------------------------------------- Gmail marks applications: sent and confirmed
def test_gmail_marks_sent_and_confirmed_applications():
    from hunter import applied
    con = connect()
    con.execute("DELETE FROM applications") if con.execute("SELECT 1 FROM sqlite_master WHERE name='applications'").fetchone() else None
    con.execute("""INSERT OR REPLACE INTO jobs (id, company, title, url, source, status, found_at, contact_email, domain)
                   VALUES ('gm1', 'Shenll', 'Data Engineer (Microsoft Fabric / Databricks)', 'https://x/1', 'test', 'scored',
                           '2026-12-01', '', 'shenll.com'),
                          ('gm2', 'iamneo', 'Program Coordinator', 'https://x/2', 'test', 'scored', '2026-12-01', '', ''),
                          ('gm3', 'Shenll', 'Sales Head', 'https://x/3', 'test', 'scored', '2026-12-01', '', 'shenll.com')""")
    me = "me@gmail.com"
    sent = [{"key": "<a@x>", "to": [("", "info@shenll.com")], "subject": "Application – Data Engineer (Microsoft Fabric / Databricks), Chennai | Arjun A",
             "text": "Dear Shenll Engineering Team, I'm applying for the Data Engineer role", "files": ["Arjun_A_Resume.pdf"], "date": ""},
            {"key": "<b@x>", "to": [("", "friend@gmail.com")], "subject": "Final Guide.pdf", "text": "unified application", "files": [], "date": ""}]
    new = applied.from_sent(con, sent, me)
    assert [c for c, _ in new] == ["Shenll"]
    assert applied.from_sent(con, sent, me) == []  # the same email is recorded once
    confs = [{"from": "no-reply@kekamail.com", "name": "iamneo Hiring team", "subject": "Application for Program Coordinator received",
              "snippet": "Thank you for applying to iamneo for the role of Program Coordinator through our career portal.", "key": "<c@x>"}]
    assert applied.from_confirmations(con, confs) == [("iamneo", "Program Coordinator")]
    st = {r["id"]: r["user_status"] for r in con.execute("SELECT id, user_status FROM jobs WHERE id LIKE 'gm%'")}
    assert st == {"gm1": "applied", "gm2": "applied", "gm3": st["gm3"]} and st["gm3"] != "applied"
    keys = applied.by_company(con)
    assert "site:shenll.com" in keys and any(k.startswith("name:iamneo") for k in keys)


# ---------------------------------------------------------------- two computers, one Applied list
def test_helper_marks_reach_applied_list_and_block_repeats(monkeypatch):
    from hunter import applied, openings, pipeline, startups, sync
    con = connect()
    applied.setup(con)
    con.executescript(openings.SCHEMA) if hasattr(openings, "SCHEMA") else openings.setup(con)
    startups.setup(con) if hasattr(startups, "setup") else None
    con.execute("""INSERT OR REPLACE INTO openings (id, company_key, company, title, url, first_seen, last_seen)
                   VALUES ('op9', 'site:zentrix.ai', 'Zentrix', 'ML Intern', 'https://zentrix.ai/jobs/1', '2026-12-01', '2026-12-12')""")
    con.execute("""INSERT OR REPLACE INTO jobs (id, company, title, url, source, status, found_at, contact_email, domain)
                   VALUES ('zx2', 'Zentrix', 'Data Intern', 'https://x/zx2', 'test', 'scored', '2026-12-01', 'hr@zentrix.ai', 'zentrix.ai')""")
    con.commit()
    recs = [{"what": "applied", "id": "op9", "code": "", "at": 1, "by": "Apshana", "_cid": 501}]
    monkeypatch.setattr(sync, "comments", lambda *a, **k: [])
    monkeypatch.setattr(sync, "records", lambda cs, k: recs)
    monkeypatch.setattr(sync, "key", lambda *a: b"k" * 32)
    assert pipeline.apply_shared(con) == 1
    e = applied.by_company(con).get("site:zentrix.ai")
    assert e and "Apshana" in e["how"]
    # the Jobs page warns on Zentrix's other job, and the hourly mailer won't write to Zentrix again
    assert "zentrix" in applied.applied_companies(con)
    assert pipeline._recently_emailed(con, "Zentrix", "hr@zentrix.ai", "zx2")


def test_gmail_replies_shortlists_and_newsletters():
    from hunter import applied, startups
    con = connect()
    applied.setup(con)
    if hasattr(startups, "setup"):
        startups.setup(con)
    con.execute("INSERT OR REPLACE INTO startups (key, name, user_state) VALUES ('seaportai.com', 'SeaportAI', '')")
    msgs = [
        {"from": "jobs-noreply@linkedin.com", "name": "LinkedIn", "subject": "ARJUN, your application was sent to Flam",
         "snippet": "Your application was sent to Flam", "key": "<l1>"},
        {"from": "student@updates.internshala.com", "name": "Internshala", "subject": "Assignment from Honhr",
         "snippet": "Good news! Honhr is interested in your application and has sent you an assignment", "key": "<i1>"},
        {"from": "donotreply@email.indiacampus.accenture.com", "name": "donotreply.indiacampus",
         "subject": "Accenture Recruitment Process Update",
         "snippet": "Thank you for your interest in pursuing a career with Accenture. We cannot proceed with your candidature", "key": "<a1>"},
        {"from": "careers@seaportai.com", "name": "Seaport AI Careers", "subject": "Thank you for applying to Seaport AI",
         "snippet": "We have received your application.", "key": "<s1>"},
        {"from": "noreply@updates.tcsion.com", "name": "TCS iON", "subject": "Your Profile Is Missing Out on These Jobs",
         "snippet": "Thank you for your interest", "key": "<t1>"},
    ]
    got = [c for c, _ in applied.from_confirmations(con, msgs)]
    assert got == ["Flam", "Honhr", "Accenture", "Seaport AI"]
    assert con.execute("SELECT user_state FROM startups WHERE key='seaportai.com'").fetchone()[0] == "applied"
    assert applied.co_norm("Seaport AI") == applied.co_norm("SeaportAI Pvt Ltd") == "seaport"


# ---------------------------------------------------------------- a second (watch-only) inbox counts for everyone
def test_gmail_applications_reads_every_inbox(monkeypatch):
    from hunter import pipeline
    from hunter import applied as _applied
    monkeypatch.setitem(pipeline.CONFIG, "watch_inboxes", [{"email": "helper@gmail.com", "env_password": "GMAIL_APP_PASSWORD_2"},
                                                           {"email": "", "env_password": "X"}])
    monkeypatch.setattr(pipeline.mailer, "password", lambda acc: "pw")
    main = pipeline.CONFIG["accounts"][0]["email"]
    read, recorded = [], []

    def sent(acc, days, skip, wants_body):
        read.append(acc["email"])
        # an email to the other person must not count, one to a company must
        return [{"key": acc["email"] + "1", "subject": "Application", "text": "", "files": [],
                 "to": [("", main), ("", "helper@gmail.com"), ("HR", "hr@acme.example")]}]
    monkeypatch.setattr(pipeline.mailer, "sent_messages", sent)
    monkeypatch.setattr(pipeline.mailer, "fetch_confirmations", lambda acc, days: [])
    monkeypatch.setattr(_applied, "from_sent", lambda con, msgs, me: recorded.extend(a for m in msgs for _, a in m["to"]) or [("Acme", "")])
    monkeypatch.setattr(_applied, "from_confirmations", lambda con, msgs: [])
    assert pipeline.detect_gmail_applications(connect()) == 2
    assert read == [main, "helper@gmail.com"]           # the empty entry is skipped
    assert recorded == ["hr@acme.example"] * 2           # your own two addresses never count as applications
