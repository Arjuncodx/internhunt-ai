from hunter import intel, startups
from hunter.sources import startup_sources


def test_emails_kept_and_dropped():
    html = """<a href="mailto:careers@acme.ai">x</a> info@acme.ai partners@acme.ai noreply@acme.ai
              priya.k@acme.ai someone@other.com"""
    got = dict(startups.emails_in(html, "acme.ai", "contact"))
    assert got.get("careers@acme.ai") == "careers"
    assert got.get("info@acme.ai") == "general"
    assert "partners@acme.ai" not in got and "noreply@acme.ai" not in got
    assert "someone@other.com" not in got


def test_locate_tamil_nadu_city():
    city, district, state, pin = startups.locate("Our office: 12 Race Course Road, Coimbatore 641018", "")
    assert state == "Tamil Nadu" and city


def test_india_only():
    assert intel.in_india("Chennai, Tamil Nadu", strict=True)
    assert not intel.in_india("Indianapolis, Indiana", strict=True)
    assert not intel.in_india("Remote, United States", strict=True)


def test_directory_name_cleaned():
    assert startup_sources._nice("QKOPY ONLINE SERVICES PRIVATE LIMITED") == "Qkopy Online Services"
    assert startup_sources._nice("A &amp; B Labs") == "A & B Labs"


def test_ngo_rule_only_for_internships():
    from hunter import filtering
    job = {"company": "The Depository Trust & Clearing Corporation", "title": "Software Engineer", "description": "Build systems."}
    assert filtering.course_check(job)[0] or "NGO" not in filtering.course_check(job)[1]
    intern = {"company": "Hope Behind Tails Foundation", "title": "Data Science Intern", "description": "Certificate provided."}
    assert not filtering.course_check(intern)[0]


def test_compound_terms_from_profile_allowed():
    from hunter import pack
    assert pack._invented("I built an LLM-based tool.", "") == []
    assert pack._invented("I used Kubernetes-based deploys.", "")


def test_prune_clears_descriptions_of_other_roles():
    import sqlite3
    from hunter import openings
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.execute("CREATE TABLE jobs (id TEXT)")
    openings.setup(con)
    con.execute("INSERT INTO openings (id, company_key, title, location, description, closed_at) VALUES "
                "('a','k','Machine Learning Intern','Chennai','x'||?, ''), ('b','k','Registered Nurse','Chennai','y', '')", ("z" * 5000,))
    openings.prune(con)
    d = {r["id"]: r["description"] for r in con.execute("SELECT id, description FROM openings")}
    assert len(d["a"]) == openings.DESC_MAX and d["b"] == ""


def test_articles_courses_and_forms_are_not_jobs():
    from hunter.filtering import not_a_job
    for t in ("Adopting AI in Hiring: A Step-by-Step Guide to Smart, Ethical Integration",
              "Not seeing what you're looking for? Join Our Talent Community!", "Data Analytics Certification",
              "Top Data Science Colleges", "General Application", "Notice No. 35 - Declaration of Results"):
        assert not_a_job(t), t
    for t in ("Machine Learning Intern", "Data Analyst (Fresher)", "Graduate Engineer Trainee", "Launchpad Fellowship"):
        assert not not_a_job(t), t


def test_title_must_say_tech_role():
    from hunter import candidate, matching
    prof = candidate.load()
    job = lambda t: {"title": t, "description": "Python, SQL, machine learning. Freshers welcome.", "location": "Chennai"}
    assert matching.match(job("Team Leader"), prof)["score"] < 60
    assert matching.match(job("Intern - Talent Acquisition"), prof)["score"] < 60
    assert matching.match(job("Graduate Engineer Trainee"), prof)["score"] >= 60
    assert matching.match(job("AI Engineer Intern"), prof)["score"] >= 60


def test_course_catalogue_site_records_nothing():
    import sqlite3
    from hunter import openings
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    jobs = [{"id": "1", "title": "Data Science Certification"}, {"id": "2", "title": "Top Engineering Colleges"},
            {"id": "3", "title": "Data Scientist"}]
    openings.record(con, "site:edu.example", "Edu", jobs)
    assert con.execute("SELECT COUNT(*) FROM openings").fetchone()[0] == 0
    openings.record(con, "greenhouse:real", "Real", [{"id": "4", "title": "University Recruiting Coordinator"},
                                                      {"id": "5", "title": "Software Engineer"}])
    assert con.execute("SELECT COUNT(*) FROM openings WHERE company_key='greenhouse:real'").fetchone()[0] >= 1


def test_company_size_says_why():
    from hunter.intel import company_size
    assert company_size({"employees": 5000}, 3)[0] == "large"
    assert company_size({"listed": 1}, 0) == ("large", "listed on a stock exchange (Wikidata)")
    assert company_size({"employees": 300}, 0)[0] == "mid"
    assert company_size(None, 150) == ("large", "150 roles open worldwide")
    assert company_size(None, 25)[0] == "mid"
    assert company_size(None, 3) == ("small", "3 roles open")


def test_applied_company_moves_to_applied_list():
    import sqlite3
    from hunter import applied, openings
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    openings.setup(con)
    con.execute("CREATE TABLE companies (key TEXT, name TEXT, domain TEXT, status TEXT)")
    con.execute("""CREATE TABLE jobs (company TEXT, title TEXT, url TEXT, domain TEXT, sent_at TEXT, found_at TEXT,
                   user_status TEXT, status TEXT)""")
    con.execute("""INSERT INTO openings (id, company_key, company, title, url, closed_at) VALUES
                   ('o1', 'greenhouse:acme', 'Acme Robotics', 'Machine Learning Intern', 'https://job-boards.greenhouse.io/acme/jobs/1', ''),
                   ('o2', 'greenhouse:acme', 'Acme Robotics', 'Data Analyst', 'https://job-boards.greenhouse.io/acme/jobs/2', '')""")
    # the extension saw a submission on the role's own page (no id): matched by page
    got = applied.mark(con, url="https://job-boards.greenhouse.io/acme/jobs/1?gh_src=x", how="extension")
    assert got and got["company_key"] == "greenhouse:acme" and got["title"] == "Machine Learning Intern"
    # by company + role words in the page title
    assert applied.mark(con, title="Thank you for applying - Data Analyst at Acme Robotics", how="extension")["title"] == "Data Analyst"
    assert applied.mark(con, title="Some other company - Engineer") is None
    done = applied.by_company(con)
    assert len(done["greenhouse:acme"]["roles"]) == 2
    applied.undo(con, "greenhouse:acme")
    assert "greenhouse:acme" not in applied.by_company(con)


def test_fresher_level_strict():
    from hunter import matching as m
    ok = lambda t, d="": m.fresher_level({"title": t, "description": d})[0]
    assert ok("Machine Learning Intern") and ok("Graduate Engineer Trainee") and ok("Junior AI Engineer")
    assert ok("Software Engineer", "Freshers welcome") and ok("Software Engineer", "0-1 years experience")
    assert not ok("Senior Data Scientist") and not ok("Software Engineer", "3+ years")
    assert not ok("Data Analyst")  # says nothing about freshers: not shown


def test_recent_last_30_days():
    from datetime import datetime, timedelta
    from hunter import matching as m
    d = lambda n: (datetime.now() - timedelta(days=n)).strftime("%Y-%m-%d")
    assert m.recent({"posted_at": d(10)}) and m.recent({"first_seen": d(29)})
    assert not m.recent({"posted_at": d(45)}) and not m.recent({"first_seen": d(59)}) and not m.recent({})


def test_in_focus_your_field_only():
    from hunter import intel
    m = {"score": 70, "parts": {"role": [25, ""]}}
    assert intel.in_focus(m, "AI/ML Trainee")
    assert not intel.in_focus(m, "Lab Technician") and not intel.in_focus(m, "Mechanical Engineering Intern")
    assert intel.clean_title("Intern - Fullstack &amp; AI") == "Intern - Fullstack & AI"
