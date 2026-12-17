"""Offline tests for the careers-page crawler (no network: every HTTP call is faked).
Run:  python -m pytest tests/test_careers.py     or     python tests/test_careers.py"""
import json
import os
import sys
import tempfile

os.environ["HUNTER_FAKE"] = "1"
os.environ.setdefault("HUNTER_HOME", tempfile.mkdtemp(prefix="hunter_careers_"))
os.environ["HUNTER_NOW"] = "2026-12-09T11:00"
for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "GEMINI_API_KEY", "RAPIDAPI_KEY"):
    os.environ.pop(k, None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from hunter import pipeline, report  # noqa: E402
from hunter.common import now_ist  # noqa: E402
from hunter.db import connect, meta_get  # noqa: E402
from hunter.sources import ats, careers_crawl, discover_companies as dc, more, polite  # noqa: E402

NOW = now_ist().isoformat()

try:  # under pytest: every test gets the real network function back afterwards
    import pytest

    @pytest.fixture(autouse=True)
    def _restore_network():
        real = polite.request
        yield
        polite.request = real
except ImportError:
    pass


class Resp:
    def __init__(self, status=200, body="", url="", headers=None):
        self.status_code, self.url, self.headers = status, url, headers or {}
        self.text = body if isinstance(body, str) else json.dumps(body)
        self.content = self.text.encode()

    def json(self):
        return json.loads(self.text)


class FakeWeb:
    """url -> Resp. Unknown URLs are 404."""
    def __init__(self, pages):
        self.pages, self.calls = pages, []

    def __call__(self, method, url, **kw):
        self.calls.append((method, url, kw.get("etag", "")))
        for key, val in self.pages.items():
            if url.split("?")[0].rstrip("/") == key.rstrip("/"):
                r = val(kw) if callable(val) else val
                if isinstance(r, Resp):
                    r.url = r.url or url
                    return r
                return Resp(200, r, url)
        return Resp(404, "", url)


_CON = []


def fresh_db():
    """One shared connection with empty tables (a second open connection would hold write locks)."""
    if not _CON:
        _CON.append(connect())
    con = _CON[0]
    con.commit()
    con.execute("CREATE TABLE IF NOT EXISTS company_verdicts (key TEXT PRIMARY KEY, name TEXT, website TEXT, verdict TEXT, reason TEXT, how TEXT, checked_at TEXT)")
    for t in ("companies", "jobs", "meta", "events", "company_verdicts"):
        con.execute(f"DELETE FROM {t}")
    con.commit()
    return con


def use(web, monkeypatch=None):
    polite.request = web
    return web


# ---------------------------------------------------------------- recognising boards and pages
def test_detect_boards():
    assert ats.detect("https://jobs.lever.co/cred/abc-123") == ("lever", "cred")
    assert ats.detect('<script src="https://boards.greenhouse.io/embed/job_board/js?for=razorpay">') == ("greenhouse", "razorpay")
    assert ats.detect("https://job-boards.greenhouse.io/sarvam") == ("greenhouse", "sarvam")
    assert ats.detect("https://jobs.ashbyhq.com/sarvam") == ("ashby", "sarvam")
    assert ats.detect("https://apply.workable.com/acme/j/ABC/") == ("workable", "acme")
    assert ats.detect("https://acme.recruitee.com/o/ml-intern") == ("recruitee", "acme")
    assert ats.detect("https://www.lever.co/pricing") == (None, None)
    assert ats.detect("https://jobs.lever.co/") == (None, None)
    assert ats.detect("https://loop.keka.com/careers/jobdetails/1") == ("keka", "loop")
    assert ats.detect("https://acme.zohorecruit.in/jobs/Careers") == ("zoho", "acme")
    assert ats.detect("https://acme.freshteam.com/jobs") == ("freshteam", "acme")
    assert ats.detect("https://www.keka.com/careers") == (None, None)


def test_hosted_pages():
    assert ats.hosted_page("https://careers.kula.ai/cashfree?jobs=true") == "https://careers.kula.ai/cashfree"
    assert ats.hosted_page("https://example.com/careers") == ""


def test_html_job_links_keeps_openings_only():
    page = """<nav><a href="/careers">Careers</a><a href="/blog">Blog</a><a href="/about">About us</a></nav>
      <a href="/careers/ml-intern-chennai">Machine Learning Intern - Chennai</a>
      <a href="/careers/senior-backend">Senior Backend Engineer</a>
      <a href="https://jobs.lever.co/acme/123">Data Analyst Intern</a>
      <a href="https://twitter.com/acme">Follow our engineers</a>
      <a href="/careers/view-all">View all</a>"""
    links = ats.html_job_links(page, "https://acme.in/careers")
    titles = [t for t, _ in links]
    assert "Machine Learning Intern - Chennai" in titles
    assert "Senior Backend Engineer" in titles
    assert "Data Analyst Intern" in titles
    assert not any(t in titles for t in ("Careers", "Blog", "About us", "View all", "Follow our engineers"))


def test_jsonld_jobposting():
    page = """<script type="application/ld+json">{"@context":"https://schema.org","@graph":[{"@type":"JobPosting",
      "title":"AI Engineer Intern","datePosted":"2026-12-05","description":"<p>LLMs</p>",
      "hiringOrganization":{"@type":"Organization","name":"Acme AI"},
      "jobLocation":{"@type":"Place","address":{"addressLocality":"Chennai","addressCountry":"IN"}}}]}</script>"""
    found = list(ats.jsonld_jobs(page))
    assert len(found) == 1
    j = ats.jsonld_to_job(found[0], "https://acme.in/careers", "acme")
    assert j["title"] == "AI Engineer Intern" and j["company"] == "Acme AI"
    assert "Chennai" in j["location"] and j["source"] == "careers:page" and j["posted_at"].startswith("2026-12-05")


def test_indian_board_readers():
    keka_jobs = [{"id": "7", "title": "AI/ML Intern", "description": "<p>RAG</p>", "experience": "0 - 1 years",
                  "jobLocations": [{"city": "Chennai", "state": "TN", "countryName": "India"}],
                  "publishedOn": "2026-12-08T05:40:05.283Z"}]
    zoho_list = json.dumps([{"id": "9", "Posting_Title": "Data Analyst Intern", "City": "Coimbatore", "State": "TN",
                             "Country": "India", "Remote_Job": "False", "Publish": "True", "Job_Description": "SQL"}])
    import html as _h
    ft = ('<a href="/jobs/abc/ml-intern" class="heading" data-portal-title="x" data-portal-location="Hyderabad, India" '
          'data-portal-job-type="2" data-portal-remote-location=false><div class="job-title">ML Intern</div></a>')
    use(FakeWeb({
        "https://acme.keka.com/careers/api/jobs/default/active": keka_jobs,
        "https://custom.keka.com/careers": "fetch('/ats/documents/3c648902-7075-4758-8ad3-c077e36641f4/careerportal/x.html')",
        "https://custom.keka.com/careers/api/embedjobs/default/active/3c648902-7075-4758-8ad3-c077e36641f4": keka_jobs,
        "https://acme.zohorecruit.in/jobs/Careers": f'<input type="hidden" id="jobs" value="{_h.escape(zoho_list)}">',
        "https://acme.freshteam.com/jobs": ft,
    }))
    k = ats.read("keka", "acme", "Acme")
    assert k[0]["title"] == "AI/ML Intern" and k[0]["location"] == "Chennai, TN, India"
    assert k[0]["url"] == "https://acme.keka.com/careers/jobdetails/7" and k[0]["posted_at"].startswith("2026-12-08")
    assert ats.read("keka", "custom")[0]["title"] == "AI/ML Intern"  # custom-themed portal
    z = ats.read("zoho", "acme")
    assert z[0]["title"] == "Data Analyst Intern" and "Coimbatore" in z[0]["location"]
    f = ats.read("freshteam", "acme")
    assert f[0]["title"] == "ML Intern" and f[0]["location"] == "Hyderabad, India"
    assert f[0]["url"] == "https://acme.freshteam.com/jobs/abc/ml-intern"
    assert ats.read("keka", "nobody") is None


def test_github_lists_json_and_markdown():
    con = fresh_db()
    real = dc.requests.get
    pages = {"https://l/a.json": '{"Acme": "http://acme.in", "Bad": "http://not up yet"}',
             "https://l/b.json": '{"companies": [{"name": "Zed", "domain": "zed.ai"}]}',
             "https://l/c.md": "* [Kappa](https://kappa.io) - AI  * [GitHub](https://github.com/x)"}
    dc.requests.get = lambda url, **kw: Resp(200, pages[url], url)
    old = dc.CFG.get("github_lists")
    dc.CFG["github_lists"] = list(pages)
    try:
        assert dc.from_github_lists(con) == 3
    finally:
        dc.requests.get = real
        dc.CFG["github_lists"] = old
    keys = {r[0] for r in con.execute("SELECT key FROM companies")}
    assert keys == {"site:acme.in", "site:zed.ai", "site:kappa.io"}


# ---------------------------------------------------------------- careers page finder
def test_finder_links_website_to_its_job_board():
    con = fresh_db()
    dc.add_site(con, "https://acme.in", "Acme", "test", "Chennai", "India")
    use(FakeWeb({
        "https://acme.in": '<a href="/#top">Home</a><a href="/careers">Careers</a>',
        "https://acme.in/careers": 'Join our team! <iframe src="https://jobs.lever.co/acme"></iframe>',
    }))
    row = con.execute("SELECT * FROM companies WHERE key='site:acme.in'").fetchone()
    assert dc.find_careers(con, row) == "lever board: acme"
    site = con.execute("SELECT * FROM companies WHERE key='site:acme.in'").fetchone()
    board = con.execute("SELECT * FROM companies WHERE key='lever:acme'").fetchone()
    assert site["status"] == "merged" and board["status"] == "tracked"
    assert board["name"] == "Acme" and board["city"] == "Chennai"


def test_finder_does_not_take_home_page_as_careers_page():
    con = fresh_db()
    dc.add_site(con, "https://beta.in", "Beta", "test")
    use(FakeWeb({
        "https://beta.in": '<a href="/#careers">Careers</a> We are a career platform',
        "https://beta.in/jobs": "<h1>Current openings</h1><a href='/jobs/data-analyst'>Data Analyst</a>",
    }))
    row = con.execute("SELECT * FROM companies WHERE key='site:beta.in'").fetchone()
    res = dc.find_careers(con, row)
    assert res == "careers page: https://beta.in/jobs", res
    assert con.execute("SELECT ats FROM companies WHERE key='site:beta.in'").fetchone()[0] == "page"


def test_finder_gives_up_politely():
    con = fresh_db()
    dc.add_site(con, "https://gamma.in", "Gamma", "test")
    web = use(FakeWeb({"https://gamma.in": "<p>We make widgets</p>"}))
    row = con.execute("SELECT * FROM companies WHERE key='site:gamma.in'").fetchone()
    assert dc.find_careers(con, row) == "no careers page"
    assert con.execute("SELECT status FROM companies WHERE key='site:gamma.in'").fetchone()[0] == "no_careers"
    assert len(web.calls) <= 2 + int(dc.CFG.get("max_pages_per_new_site", 4))  # home + a few guesses + sitemap


def test_finder_tries_careers_subdomain_when_home_page_is_blocked():
    con = fresh_db()
    dc.add_site(con, "https://delta.in", "Delta", "test")
    use(FakeWeb({"https://careers.delta.in/": "<h1>Careers at Delta</h1><a href='/jobs/ml-intern'>ML Intern</a>"}))
    row = con.execute("SELECT * FROM companies WHERE key='site:delta.in'").fetchone()
    assert dc.find_careers(con, row).startswith("careers page: https://careers.delta.in")
    assert con.execute("SELECT status FROM companies WHERE key='site:delta.in'").fetchone()[0] == "tracked"


def test_sites_without_careers_page_are_tried_again_later():
    con = fresh_db()
    dc.add_site(con, "https://eps.in", "Eps", "test")
    con.execute("UPDATE companies SET status='no_careers', next_check='2026-01-01T00:00:00+05:30' WHERE key='site:eps.in'")
    con.execute("INSERT INTO companies (key, name, website, domain, status, next_check) "
                "VALUES ('site:zeta.in', 'Zeta', 'https://zeta.in', 'zeta.in', 'no_careers', '2099-01-01T00:00:00+05:30')")
    con.commit()
    _, sites = careers_crawl.due(con, 10)
    assert [r["key"] for r in sites] == ["site:eps.in"]  # its wait is over; zeta's is not


def test_robots_txt_is_obeyed():
    real_allowed, real_session = more.allowed, polite._session
    try:
        more.allowed = lambda url: False
        polite._session = lambda: (_ for _ in ()).throw(AssertionError("must not fetch"))
        assert polite.get("https://blocked.example/careers") is None
    finally:
        more.allowed, polite._session = real_allowed, real_session


# ---------------------------------------------------------------- crawling
LEVER_JOBS = [
    {"text": "Machine Learning Intern", "hostedUrl": "https://jobs.lever.co/acme/1", "createdAt": 1765000000000,
     "categories": {"location": "Chennai, India"}, "descriptionPlain": "Python, PyTorch", "lists": []},
    {"text": "Senior Staff Engineer", "hostedUrl": "https://jobs.lever.co/acme/2", "createdAt": 1765000000000,
     "categories": {"location": "Chennai, India"}, "descriptionPlain": "10 years", "lists": []},
    {"text": "Data Scientist", "hostedUrl": "https://jobs.lever.co/acme/3", "createdAt": 1765000000000,
     "categories": {"location": "Berlin, Germany"}, "descriptionPlain": "", "lists": []},
]


def test_crawl_reads_board_and_schedules_next_check():
    con = fresh_db()
    dc.add_board(con, "lever", "acme", "Acme", origin="test")
    use(FakeWeb({"https://api.lever.co/v0/postings/acme": LEVER_JOBS}))
    jobs = careers_crawl.crawl(con, max_companies=10, minutes=1, workers=2)
    titles = sorted(j["title"] for j in jobs)
    assert titles == ["Machine Learning Intern"]  # role filter + open to India (the Berlin role is dropped)
    assert all(j["source"] == "careers:lever" and j["company"] == "Acme" for j in jobs)
    row = con.execute("SELECT * FROM companies WHERE key='lever:acme'").fetchone()
    # "in your roles" counts only roles you can take: the Berlin ML role is not one
    assert row["openings"] == 3 and row["relevant"] == 1 and row["india"] == 1
    assert row["next_check"] > NOW and row["last_result"].startswith("3 openings")
    # not due again until next_check
    assert careers_crawl.crawl(con, max_companies=10, minutes=1, workers=2) == []


def test_crawl_backs_off_and_stops_on_dead_boards():
    con = fresh_db()
    dc.add_board(con, "lever", "gone", "Gone", origin="test")
    use(FakeWeb({}))
    for _ in range(int(careers_crawl.CFG.get("max_fails", 6))):
        con.execute("UPDATE companies SET next_check='' WHERE key='lever:gone'")
        careers_crawl.crawl(con, max_companies=10, minutes=1, workers=1)
    row = con.execute("SELECT * FROM companies WHERE key='lever:gone'").fetchone()
    assert row["status"] == "dead" and row["fails"] >= 6


def test_crawl_survives_a_broken_site():
    con = fresh_db()
    dc.add_board(con, "lever", "acme", "Acme", origin="test")
    dc.add_board(con, "greenhouse", "boom", "Boom", origin="test")

    def explode(kw):
        raise RuntimeError("site exploded")
    use(FakeWeb({"https://api.lever.co/v0/postings/acme": LEVER_JOBS,
                 "https://boards-api.greenhouse.io/v1/boards/boom/jobs": explode}))
    jobs = careers_crawl.crawl(con, max_companies=10, minutes=1, workers=2)
    assert len(jobs) == 1  # the Chennai intern; the Berlin role is not open to India
    assert con.execute("SELECT fails FROM companies WHERE key='greenhouse:boom'").fetchone()[0] == 1


def test_careers_page_unchanged_costs_one_request():
    con = fresh_db()
    page = "<h1>Open positions</h1><a href='/careers/ai-intern'>AI Engineer Intern</a>"
    dc.add_company(con, "site:delta.in", "Delta", "https://delta.in", "test", city="Chennai", ats_name="page",
                   careers_url="https://delta.in/careers")
    web = use(FakeWeb({"https://delta.in/careers": Resp(200, page, headers={"ETag": '"v1"'}),
                       "https://delta.in/careers/ai-intern": "<p>Build agents. Stipend 20k.</p>"}))
    jobs = careers_crawl.crawl(con, max_companies=5, minutes=1, workers=1)
    assert [j["title"] for j in jobs] == ["AI Engineer Intern"]
    assert jobs[0]["location"] == "Chennai" and "Stipend 20k" in jobs[0]["description"]
    con.execute("UPDATE companies SET next_check=''")
    web.pages["https://delta.in/careers"] = lambda kw: Resp(304 if kw.get("etag") == '"v1"' else 200, page)
    n = len(web.calls)
    assert careers_crawl.crawl(con, max_companies=5, minutes=1, workers=1) == []
    assert len(web.calls) == n + 1 and web.calls[-1][2] == '"v1"'  # conditional request, nothing else


# ---------------------------------------------------------------- discovery and notification
def test_add_site_dedups_by_domain_and_board_links():
    con = fresh_db()
    assert dc.add_site(con, "https://www.acme.in/", "Acme", "yc")
    assert not dc.add_site(con, "http://acme.in", "Acme again", "wikidata")
    assert dc.add_site(con, "https://jobs.lever.co/zeta", "Zeta", "list")  # a job-board link becomes a board
    assert con.execute("SELECT status FROM companies WHERE key='lever:zeta'").fetchone()[0] == "tracked"


def test_own_lists_import_companies_yaml():
    con = fresh_db()
    dc.from_own_lists(con)
    n = con.execute("SELECT COUNT(*) FROM companies WHERE origin='companies.yaml'").fetchone()[0]
    assert n > 0


def _job(con, jid, score, status="queued", source="careers:lever", found=None, company="Acme", checked=True):
    from hunter import company_check
    con.execute("""INSERT INTO jobs(id,source,company,title,location,url,description,posted_at,found_at,score,status)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (jid, source, company, f"ML Intern {jid}", "Chennai", f"https://x/{jid}", "d", NOW, found or NOW, score, status))
    if checked:  # the company was checked: a real employer
        company_check._store(con, company_check.key(company), company, "", "employer", "", "test")
    con.commit()


def test_only_last_30_days_everywhere():
    from datetime import timedelta
    from hunter import filtering
    from hunter.common import now_ist
    d = lambda n: (now_ist() - timedelta(days=n)).isoformat()
    for src in ("internshala", "careers:keka"):                    # job sites and companies' own boards alike
        assert not filtering.too_old(d(20), src)[0]
        assert filtering.too_old(d(45), src)[0]


def test_new_matches_go_to_telegram_once():
    con = fresh_db()
    _job(con, "old1", 90, found="2026-11-01T10:00:00+05:30")
    sent = []
    real = report.telegram
    report.telegram = lambda text: sent.append(text) or True
    os.environ.update(TELEGRAM_BOT_TOKEN="t", TELEGRAM_CHAT_ID="c")
    try:
        assert pipeline.notify_new_matches(con) == 0  # first run: old matches are not announced
        assert meta_get(con, "notify_started")
        _job(con, "new1", 85)
        _job(con, "low1", 30)
        _job(con, "rej1", 90, status="rejected")
        _job(con, "web1", 70, source="internshala")
        assert pipeline.notify_new_matches(con) == 2
        assert len(sent) == 1 and "new1" in sent[0] and "web1" in sent[0] and "old1" not in sent[0]
        assert sent[0].index("new1") < sent[0].index("web1")  # careers-page openings first
        assert "company careers page" in sent[0]
        assert pipeline.notify_new_matches(con) == 0 and len(sent) == 1
        _job(con, "new2", 88, company="Unchecked Co", checked=False)  # a company not yet checked waits
        assert pipeline.notify_new_matches(con) == 0
    finally:
        report.telegram = real
        os.environ.pop("TELEGRAM_BOT_TOKEN"), os.environ.pop("TELEGRAM_CHAT_ID")


def test_telegram_failure_retries_next_run():
    con = fresh_db()
    pipeline.notify_new_matches(con)
    _job(con, "n2", 80)
    real = report.telegram
    os.environ.update(TELEGRAM_BOT_TOKEN="t", TELEGRAM_CHAT_ID="c")
    try:
        report.telegram = lambda text: False
        assert pipeline.notify_new_matches(con) == 0
        report.telegram = lambda text: True
        assert pipeline.notify_new_matches(con) == 1
    finally:
        report.telegram = real
        os.environ.pop("TELEGRAM_BOT_TOKEN"), os.environ.pop("TELEGRAM_CHAT_ID")


def _post(company, title, desc="", pay=""):
    return {"company": company, "title": title, "description": desc, "pay": pay, "location": "Remote"}


def test_course_sellers_and_certificate_mills_are_dropped():
    from hunter.filtering import course_check, check
    bad = [_post("MHTECHIN", "Junior Data Analyst"),                              # blocklist
           _post("Codsoft", "Python Development Intern"),
           _post("Skyline Training Institute", "Machine Learning Intern"),       # name says training
           _post("DataMinds Academy", "AI Intern"),
           _post("Career Solutions", "Data Science Intern"),                      # placement outfit
           _post("Hope Behind Tails Foundation", "AI Intern", "Stipend/salary: Unpaid", "unpaid"),  # NGO certificate mill
           _post("Acme AI", "ML Intern", "Our 8-week curriculum covers Python and ML."),
           _post("Acme AI", "ML Intern", "Training cum internship with live projects."),
           _post("Acme AI", "ML Intern", "A two-month program for participants, mentorship by experts, with assignments."),
           ]
    for job in bad:
        assert not course_check(job)[0], job
        assert not check({**job, "posted_at": "", "source": "internshala"})[0], job
    good = [_post("Acme Machine Learning Labs", "ML Intern", "Open to currently enrolled students. Stipend 20000."),
            _post("Sarvam AI", "AI Research Intern", "Work on LLM evaluation with the research team."),
            _post("Akshaya Patra Foundation", "Data Analyst Intern", "Stipend: Rs 15,000/month", "Rs 15,000/month"),
            _post("Acme AI", "ML Intern", "We will never ask for a curriculum fee."),  # negated
            ]
    for job in good:
        assert course_check(job)[0], (job, course_check(job))


def test_ai_check_rejects_training_companies():
    from hunter import scoring
    job = {"id": "x", "company": "Zenotalent", "title": "AI Intern", "location": "Remote", "description": ""}
    res = scoring._post(job, {"score": 95, "reason": "fits", "training_company": True})
    assert res["score"] == 0 and "course" in res["reject"]
    assert scoring._post(job, {"score": 95, "reason": "fits"})["reject"] == ""


def test_careers_openings_must_be_open_to_india():
    from hunter.sources.careers_crawl import for_india
    assert for_india({"title": "ML Intern", "location": "Bengaluru, Karnataka"}, False)[0]
    assert for_india({"title": "ML Intern", "location": "Remote"}, True)[0]           # Indian company, remote
    assert for_india({"title": "ML Intern", "location": ""}, True)[0]
    assert not for_india({"title": "Data Engineer", "location": "Remote"}, False)[0]  # US company "remote"
    assert not for_india({"title": "Junior Data Analyst – Latin America", "location": "Global - Remote"}, True)[0]
    assert not for_india({"title": "Data Analyst", "location": "Remote (US)"}, True)[0]
    assert not for_india({"title": "Data Analyst", "location": "London, UK"}, True)[0]


def test_crawl_drops_foreign_only_remote_roles():
    con = fresh_db()
    dc.add_board(con, "lever", "usco", "US Co", origin="test")
    use(FakeWeb({"https://api.lever.co/v0/postings/usco": [
        {"text": "Machine Learning Intern", "hostedUrl": "https://jobs.lever.co/usco/1", "categories": {"location": "Remote"},
         "descriptionPlain": "ML", "createdAt": 1765000000000},
        {"text": "Data Scientist", "hostedUrl": "https://jobs.lever.co/usco/2", "categories": {"location": "New York, NY"},
         "descriptionPlain": "DS", "createdAt": 1765000000000}]}))
    assert careers_crawl.crawl(con, max_companies=10, minutes=1, workers=1) == []


def test_commoncrawl_reads_older_snapshots_and_resumes():
    con = fresh_db()
    snaps = ["https://index.commoncrawl.org/CC-MAIN-2026-47-index", "https://index.commoncrawl.org/CC-MAIN-2026-43-index"]
    got = {snaps[0]: ["https://acme.keka.com/careers/jobdetails/1"],
           snaps[1]: ["https://acme.keka.com/careers/", "https://beta.keka.com/careers/jobdetails/7"]}
    calls = []

    def fake_get(url, params=None, **kw):
        calls.append((url, params["page"]))
        if params["page"] > 0:
            return Resp(400, "")
        return Resp(200, "\n".join(json.dumps({"url": u}) for u in got[url]))
    real_get, real_cols, real_sleep = dc.requests.get, dc._cc_collections, dc.time.sleep
    dc.requests.get, dc._cc_collections, dc.time.sleep = fake_get, (lambda: snaps), (lambda s: None)
    try:
        n = dc.from_commoncrawl(con, targets=["keka"], max_pages=5)
        assert n == 2  # acme from the newest snapshot, beta only from the older one
        assert {r["key"] for r in con.execute("SELECT key FROM companies")} == {"keka:acme", "keka:beta"}
        before = len(calls)
        assert dc.from_commoncrawl(con, targets=["keka"], max_pages=5) == 0
        assert len(calls) == before  # both snapshots remembered: nothing asked again
    finally:
        dc.requests.get, dc._cc_collections, dc.time.sleep = real_get, real_cols, real_sleep


def test_csv_and_html_company_lists():
    con = fresh_db()
    real = dc.requests.get
    pages = {"https://l/pune.csv": "name,website,careers_url,ats,ats_slug\n"
                                   "Druva,https://www.druva.com,https://www.druva.com/careers,greenhouse,druva\n"
                                   "Icertis,https://www.icertis.com,https://www.icertis.com/careers/,,\n",
             "https://l/funding.csv": "company_name,company_domain,city\nPurplle,purplle.com,Mumbai\n",
             "https://l/blr.md": '<li><strong><a href="http://sharechat.com">ShareChat</a>: </strong>social</li>'}
    dc.requests.get = lambda url, **kw: Resp(200, pages[url], url)
    old = dc.CFG.get("github_lists")
    dc.CFG["github_lists"] = list(pages)
    try:
        assert dc.from_github_lists(con) == 4
    finally:
        dc.requests.get = real
        dc.CFG["github_lists"] = old
    keys = {r[0] for r in con.execute("SELECT key FROM companies")}
    assert keys == {"greenhouse:druva", "site:icertis.com", "site:purplle.com", "site:sharechat.com"}
    assert con.execute("SELECT city FROM companies WHERE key='site:purplle.com'").fetchone()[0] == "Mumbai"


def test_fresher_only_experience_rules():
    from hunter.filtering import experience_ok, level_ok, check
    for text in ("Requires 2+ years of experience in Python.", "1-3 years of relevant experience",
                 "Minimum 1 year in backend development", "Experience: 2 - 5 Years", "at least 3 years"):
        assert not experience_ok(text, "job")[0], text
    for text in ("Freshers welcome. 0-1 years of experience.", "Experience: 0-2 years", "No experience required.",
                 "2026 batch graduates; 1 year of experience is a plus for freshers"):
        assert experience_ok(text, "job")[0], text
    assert experience_ok("1 year of coding experience (projects count)", "internship")[0]
    assert not experience_ok("2+ years of experience", "internship")[0]
    for title in ("SDET 3 - Model Evaluation", "SDE 2", "Data Scientist - 2", "Software Engineer II", "ML Engineer L3",
                  "Experienced Python Developer"):
        assert not level_ok(title)[0], title
    for title in ("SDE 1", "Software Engineer I", "ML Intern", "AI Engineer (Fresher)", "Python Developer 2026 batch"):
        assert level_ok(title)[0], title
    job = {"company": "Acme", "title": "AI Engineer", "location": "Bengaluru", "source": "careers:lever",
           "posted_at": "", "description": "We need 2+ years of experience building LLM apps."}
    assert check(job) == (False, "needs 2+ years")


def test_ai_check_drops_jobs_not_open_to_freshers():
    from hunter import scoring
    job = {"id": "x", "company": "Acme", "title": "Backend Engineer", "location": "Bengaluru", "description": ""}
    assert "not open to freshers" in scoring._post(job, {"score": 90, "fresher_ok": False})["reject"]
    assert "2+ years" in scoring._post(job, {"score": 90, "fresher_ok": True, "min_years": 2})["reject"]
    assert scoring._post(job, {"score": 90, "fresher_ok": True, "min_years": 0})["reject"] == ""
    intern = {**job, "title": "Backend Intern"}
    assert scoring._post(intern, {"score": 90, "fresher_ok": False, "min_years": 0})["reject"] == ""


def test_board_jobs_without_description_are_opened():
    con = fresh_db()
    dc.add_board(con, "freshteam", "acme", "Acme", origin="test")
    listing = ('<a href="/jobs/ab12/ml-intern" class="heading" data-portal-location="Chennai" '
               'data-portal-remote-location=false><div class="job-title">ML Intern</div></a>'
               '<a href="/jobs/cd34/hr-executive" class="heading" data-portal-location="Chennai" '
               'data-portal-remote-location=false><div class="job-title">HR Executive</div></a>')
    detail = ('<script type="application/ld+json">{"@type": "JobPosting", "title": "ML Intern", '
              '"description": "Build RAG pipelines with Python. Stipend 20000.", "datePosted": "2026-12-01", '
              '"jobLocation": {"address": {"addressLocality": "Chennai", "addressCountry": "India"}}}</script>')
    web = use(FakeWeb({"https://acme.freshteam.com/jobs": listing, "https://acme.freshteam.com/jobs/ab12/ml-intern": detail}))
    jobs = careers_crawl.crawl(con, max_companies=10, minutes=1, workers=1)
    assert [j["title"] for j in jobs] == ["ML Intern"]
    assert "RAG pipelines" in jobs[0]["description"]
    assert not any("hr-executive" in u for _, u, _ in web.calls)  # only openings in your roles are opened


def test_zoho_job_page_description_is_decoded():
    page = ('<html>zohorecruit<script>var d = "{\\x22Job_Description\\x22:\\x22<p>Build ML models.\\u2019s '
            '2+ years<\\/p>\\x22,\\x22Work_Experience\\x22:\\x221-3 years\\x22,\\x22City\\x22:\\x22Pune\\x22}";</script>')
    text = careers_crawl._zoho_detail(page)
    assert text.startswith("Experience: 1-3 years") and "Build ML models" in text and "2+ years" in text


def test_south_india_parks_are_read():
    con = fresh_db()
    links = "".join(f'<a href="https://co{i}.in">Company {i}</a>' for i in range(4))
    use(FakeWeb({
        "https://technopark.in/api/paginated-companies": {"last_page": 1, "data": [{"id": 7, "company": "Kerala AI Labs"}]},
        "https://technopark.in/company-details/7": '<div data-page="{&quot;props&quot;:{&quot;company&quot;:'
                                                   '{&quot;website&quot;:&quot;https://keralaai.in&quot;}}}"></div>',
    }))
    real_get = polite.get
    pages = iter([links, links, ""])  # two directory pages, then the end
    polite.get = lambda url, **kw: Resp(200, next(pages, ""), url) if "infopark" in url else real_get(url, **kw)
    try:
        assert dc.from_infopark(con) == 4
    finally:
        polite.get = real_get
    assert dc.from_technopark(con) == 1
    row = con.execute("SELECT * FROM companies WHERE domain='keralaai.in'").fetchone()
    assert row["city"] == "Thiruvananthapuram" and row["origin"] == "technopark"
    assert meta_get(con, "technopark_complete") == "1"
    assert dc.from_technopark(con) == 0  # already read: no second visit


def test_home_page_links_to_other_companies_boards_are_ignored():
    row = {"name": "Acme Labs Pvt Ltd", "domain": "acme.in", "website": "https://acme.in"}
    assert dc._same_company(row, "acme") and dc._same_company(row, "acmelabs")
    assert not dc._same_company(row, "wayground") and not dc._same_company(row, "files")


def test_hiring_agencies_are_filtered():
    from hunter.filtering import course_check
    assert not course_check({"company": "talentxplore", "title": "ML Engineer"})[0]
    assert not course_check({"company": "Prime HR Solutions", "title": "Intern"})[0]
    assert course_check({"company": "Talentica Software", "title": "Intern"})[0]


def test_company_check_blocks_course_sellers_and_shows_only_checked_employers():
    from hunter import company_check, llm
    con = fresh_db()
    company_check.setup(con)
    con.execute("DELETE FROM company_verdicts")
    for jid, co in (("c1", "Acme Robotics"), ("c2", "SkillNest Interns"), ("c3", "Quiet Labs")):
        con.execute("INSERT INTO jobs (id, source, company, title, location, url, description, status, score) "
                    "VALUES (?, 'careers:keka', ?, 'ML Intern', 'Chennai', 'https://x/' || ?, 'Build models.', 'scored', 80)",
                    (jid, co, jid))
    con.execute("INSERT INTO companies (key, name, domain, website, origin, status) VALUES "
                "('site:skillnest.in', 'SkillNest Interns', 'skillnest.in', 'https://skillnest.in', 'test', 'tracked')")
    con.commit()
    use(FakeWeb({"https://skillnest.in": "<title>SkillNest</title> Enroll now! Internship certificate for every student. "
                                         "100% placement assistance.",
                 "https://skillnest.in/robots.txt": ""}))
    real = llm.ask_json
    llm.ask_json = lambda prompt, *a, **k: {"results": [{"n": 1, "verdict": "employer", "reason": "robotics product"},
                                                        {"n": 2, "verdict": "unclear", "reason": "no info"}]}
    try:
        counts = company_check.run(con)
    finally:
        llm.ask_json = real
    assert counts.get("course_seller (home page)") == 1  # blocked from its own home page, without the AI
    status = {r["id"]: r["status"] for r in con.execute("SELECT id, status FROM jobs")}
    assert status["c2"] == "rejected" and status["c1"] == "scored"
    shown = company_check.shown(con)
    assert company_check.key("Acme Robotics") in shown and company_check.key("Quiet Labs") not in shown  # unclear: held back
    assert "course" in con.execute("SELECT note FROM jobs WHERE id='c2'").fetchone()["note"]  # blocks later postings too


def test_startup_lists_with_careers_links_and_boards():
    rows = [{"name": "Keyloop", "website": "https://keyloop.com", "careers": "https://jobs.lever.co/keyloop?x=1", "area": "Madhapur"},
            {"name": "Micron", "atsProvider": "greenhouse", "atsSlug": "micron"},
            {"Company": "Snitch", "Website": "https://www.snitch.co.in", "Career Link": "https://snitch.keka.com/careers/", "City Hub": "Bengaluru"},
            {"name": "Plain Co", "website": "plainco.in"}]
    out = [dc._row_pair(r, "Hyderabad") for r in rows]
    assert out[0][1].startswith("https://jobs.lever.co/keyloop") and out[0][2] == "Madhapur"
    assert "greenhouse" in out[1][1] and out[1][2] == "Hyderabad"
    assert "keka.com" in out[2][1] and out[2][2] == "Bengaluru"
    assert out[3] == ("Plain Co", "https://plainco.in", "Hyderabad")


if __name__ == "__main__":
    real_request = polite.request
    failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print("ok  ", name)
            except Exception as e:
                failed += 1
                import traceback
                print("FAIL", name, "-", repr(e))
                traceback.print_exc()
            finally:
                polite.request = real_request
    print(f"\n{failed} failed" if failed else "\nall passed")
    sys.exit(1 if failed else 0)


# ---------------------------------------------------------------- deeper company search (Dec 2026)
def test_foreign_only_company_is_not_promising():
    """A US company with ML roles only in the US: not 'in your roles', and checked again only after weeks."""
    con = fresh_db()
    dc.add_board(con, "lever", "usml", "US ML", origin="test")
    use(FakeWeb({"https://api.lever.co/v0/postings/usml": [
        {"text": "Machine Learning Intern", "hostedUrl": "https://jobs.lever.co/usml/1", "categories": {"location": "San Francisco, CA"},
         "descriptionPlain": "ML", "createdAt": 1765000000000}]}))
    careers_crawl.crawl(con, max_companies=10, minutes=1, workers=1)
    row = con.execute("SELECT * FROM companies WHERE key='lever:usml'").fetchone()
    assert row["relevant"] == 0 and row["relevant_ever"] == 0 and row["india"] == 0
    assert row["next_check"] > (now_ist() + __import__("datetime").timedelta(days=20)).isoformat()


def test_new_websites_get_a_share_of_every_run():
    con = fresh_db()
    for i in range(20):
        dc.add_board(con, "lever", f"b{i}", f"B{i}", origin="test")
    for i in range(10):
        dc.add_site(con, f"https://new{i}.in", f"New{i}", "test", country="India")
    tracked, new = careers_crawl.due(con, 10)
    assert len(new) == 10  # due() returns both; crawl() keeps 35% of the run for the new websites
    use(FakeWeb({}))
    careers_crawl.CFG["new_site_share"] = 0.35
    careers_crawl.crawl(con, max_companies=10, minutes=1, workers=2)
    tried = con.execute("SELECT COUNT(*) FROM companies WHERE key LIKE 'site:new%' AND status<>'new'").fetchone()[0]
    assert tried >= 3


def test_hiring_now_marks_known_companies_and_adds_new_sites():
    from hunter.sources import hiring_now
    con = fresh_db()
    dc.add_board(con, "keka", "zentrix", "Zentrix Technologies", origin="test")
    con.execute("UPDATE companies SET next_check='2099-01-01', last_checked='2026-12-01' WHERE key='keka:zentrix'")
    rows = [("Zentrix Technologies Pvt Ltd", "", "", "Chennai", "linkedin", "scored"),     # known by name
            ("Kovai Labs", "kovailabs.in", "", "Coimbatore", "internshala", "manual"),     # new: website known
            ("Mint Robotics", "", "hr@mintrobotics.co.in", "Remote", "telegram:x", "approval"),  # new: from HR email
            ("FeeCourse Academy", "feecourse.in", "", "Chennai", "unstop", "rejected"),      # rejected: never pulled in
            ("Confidential", "", "", "Chennai", "naukri", "scored")]                         # no name: skipped
    for i, (co, dom, mail, loc, src, st) in enumerate(rows):
        con.execute("INSERT INTO jobs(id, source, company, title, location, url, found_at, domain, contact_email, status) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?)", (f"h{i}", src, co, "ML Intern", loc, f"https://x/{i}", NOW, dom, mail, st))
    con.commit()
    use(FakeWeb({}))
    out = hiring_now.run(con, minutes=0.2, lookups=0)
    z = con.execute("SELECT * FROM companies WHERE key='keka:zentrix'").fetchone()
    assert z["hiring_at"] and z["next_check"] == ""  # checked in this run
    assert con.execute("SELECT origin FROM companies WHERE domain='kovailabs.in'").fetchone()["origin"] == "hiring:internshala"
    assert con.execute("SELECT 1 FROM companies WHERE domain='mintrobotics.co.in'").fetchone()
    assert not con.execute("SELECT 1 FROM companies WHERE domain='feecourse.in'").fetchone()
    assert out["marked"] == 3
    tracked, new = careers_crawl.due(con, 50)
    assert tracked[0]["key"] == "keka:zentrix" and {r["domain"] for r in new[:2]} == {"kovailabs.in", "mintrobotics.co.in"}


def test_hiring_now_website_lookup_needs_the_company_name_on_the_site():
    from hunter.sources import hiring_now
    assert hiring_now.candidates("Kovai Labs Pvt Ltd")[0] == "kovai.com"
    assert hiring_now.is_their_site("Kovai Labs", "<title>Kovai Labs | AI for factories</title>")
    assert not hiring_now.is_their_site("Kovai Labs", "<title>kovai.com is for sale</title> buy this domain")
    assert not hiring_now.is_their_site("Kovai Labs", "<title>Welcome to nginx</title>")
    assert hiring_now.own_domain({"domain": "", "contact_email": "jobs@gmail.com"}) == ""
    assert hiring_now.own_domain({"domain": "internshala.com", "contact_email": "hr@acme.ai"}) == "acme.ai"


def test_common_crawl_table_keeps_employers_only():
    from hunter.sources import cc_table
    ok = ["acmesoft.in", "zentrix.co.in", "kovailabs.in"]
    bad = ["iitm.ac.in", "tn.gov.in", "brightacademy.in", "stjosephschool.in", "ameenhospital.in", "skilltraining.in",
           "jobsalert.in", "xyzplacement.in"]
    assert all(cc_table._good_domain(d) for d in ok)
    assert not any(cc_table._good_domain(d) for d in bad)
    ranges = [["a", "com,a)/", "com,z)/"], ["b", "il,co,x)/", "in,co,m)/"], ["c", "in,co,m)/x", "info,a)/"], ["d", "uk,a)/", "uk,z)/"]]
    assert [f.rsplit("/", 1)[-1] for f in cc_table.files_for(ranges, "in,")] == ["b", "c"]
    assert [f.rsplit("/", 1)[-1] for f in cc_table.files_for(ranges, "com,keka,")] == ["a"]


def test_common_crawl_careers_paths_and_resumed_index(monkeypatch):
    """Careers pages under /about-us/ or /en/ count; a throttled index read keeps what answered and resumes."""
    import gzip, re
    from hunter.sources import cc_table
    rx = re.compile(cc_table.CAREERS_PATH)
    for path in ("/careers", "/about-us/careers.html", "/en/jobs/", "/internships", "/company/join-us"):
        assert rx.match(path), path
    for path in ("/careers/ml-engineer-123", "/blog/careers-tips", "/products"):
        assert not rx.match(path), path
    con = fresh_db()
    paths = [f"cc-index/x/subset=warc/part-{i}.parquet" for i in range(4)]

    class R:
        status_code, content = 200, gzip.compress("\n".join(paths).encode())

        def raise_for_status(self):
            pass
    monkeypatch.setattr(cc_table.requests, "get", lambda *a, **k: R())
    answered = {"part-0", "part-1"}

    class Duck:
        def execute(self, sql, args):
            name = args[0].rsplit("/", 1)[-1].split(".")[0]
            if name not in answered:
                raise IOError("503 slow down")
            self.row = (f"in,{name})", f"in,{name})~")
            return self

        def fetchone(self):
            return self.row

        def close(self):
            pass
    monkeypatch.setattr(cc_table, "_duck", Duck)
    monkeypatch.setattr(cc_table.time, "sleep", lambda s: None)
    try:
        cc_table._ranges(con, "CC-X")
        assert False, "should fail while files are missing"
    except RuntimeError:
        pass
    assert len(__import__("json").loads(cc_table.meta_get(con, "cct_part:CC-X"))) == 2  # kept for next run
    answered.update({"part-2", "part-3"})
    assert len(cc_table._ranges(con, "CC-X")) == 4
    assert cc_table.meta_get(con, "cct_ranges:CC-X") and not cc_table.meta_get(con, "cct_part:CC-X")


def test_web_search_keeps_company_careers_pages(monkeypatch):
    from hunter.sources import posts
    con = fresh_db()
    monkeypatch.setenv("TAVILY_API_KEY", "x")
    monkeypatch.setattr(posts, "_tavily", lambda q: [
        {"url": "https://kovailabs.in/careers", "text": ""}, {"url": "https://www.naukri.com/jobs-in-chennai", "text": ""},
        {"url": "https://brightacademy.in/careers", "text": ""}, {"url": "https://jobs.lever.co/acme", "text": ""}])
    monkeypatch.setitem(dc.CFG, "board_search_queries", ["q"])
    monkeypatch.setattr(dc.time, "sleep", lambda s: None)
    dc.from_web_search(con)
    keys = {r[0] for r in con.execute("SELECT key FROM companies")}
    assert "site:kovailabs.in" in keys and "lever:acme" in keys
    assert not any("naukri" in k or "brightacademy" in k for k in keys)
    assert con.execute("SELECT careers_url FROM companies WHERE key='site:kovailabs.in'").fetchone()[0] == "https://kovailabs.in/careers"
