"""Is a company a real employer, or a course seller, certificate-internship mill or staffing agency?

Every company with an opening on the website is checked once (again after RECHECK_DAYS):
  1. its own home page (robots.txt obeyed) is scanned for course-selling signs; two or more different signs
     ("enroll now", "course fee", "internship certificate", "100% placement"...) is enough to block it;
  2. otherwise the AI reads the company name, its home page and one or two of its listings and answers
     employer / course_seller / certificate_internship / staffing_agency / unclear.
Only companies judged "employer" are shown on the website or sent to Telegram; anything else (including not yet
checked) is held back. A blocked company's postings are rejected with a note containing "course", so every later
posting from it is blocked too (pipeline.bad_companies)."""
import json
import logging
import re
import time

from . import filtering, llm
from .common import now_ist
from .sources import polite

log = logging.getLogger("hunter")

RECHECK_DAYS = 30
BATCH = 6
GOOD = "employer"
OPEN = ("new", "scored", "queued", "ready", "manual", "approval", "needs_info")

SCHEMA = """CREATE TABLE IF NOT EXISTS company_verdicts (
  key TEXT PRIMARY KEY, name TEXT, website TEXT, verdict TEXT, reason TEXT, how TEXT, checked_at TEXT)"""

# Signs on a company's own home page that it sells courses / certificates / placements, or supplies staff.
# Two different STRONG signs block the company without asking the AI; WEAK signs are only shown to the AI
# (a software company also says "book a demo", a hiring platform says "recruitment").
STRONG = re.compile(
    r"\b(enrol+ now|enrol+ today|course fees?|our courses|explore (?:our )?courses|all courses|"
    r"certification (?:course|program(?:me)?)s?|internship (?:program(?:me)?s? )?(?:with|and|\+|&) certificates?|"
    r"internship certificates?|certificate of internship|placement (?:guarantee|assistance)|"
    r"(?:100|hundred) ?% (?:placement|job (?:guarantee|assistance|assurance))|job guarantee|guaranteed (?:job|placement)|"
    r"pay after placement|batch(?:es)? start|upcoming batch(?:es)?|free demo class|free counsell?ing|"
    r"training (?:and|&) placement|industrial training|summer training|winter training|live (?:online )?classes|"
    r"virtual internships?|students? enrolled|alumni placed|hire from us|hire our (?:students|graduates)|"
    r"staffing (?:solutions|services|agency)|manpower (?:supply|services|solutions)|placement consultancy)", re.I)
WEAK = re.compile(
    r"\b(bootcamps?|learners|learn from (?:industry )?experts|recruitment (?:agency|services|solutions|consultants?)|"
    r"talent acquisition services|we hire for|our clients are hiring|skill development|upskilling|"
    r"career (?:launch|accelerator) program|certificate of completion|book a (?:free )?demo)", re.I)


def setup(con):
    con.execute(SCHEMA)
    cols = {r[1] for r in con.execute("PRAGMA table_info(company_verdicts)")}
    for c in ("industry", "size"):  # AI estimates, shown as such
        if c not in cols:
            con.execute(f"ALTER TABLE company_verdicts ADD COLUMN {c} TEXT DEFAULT ''")


def key(company):
    return filtering.norm_key(company or "", "").split("|")[0]


def _distinct(rx, text):  # "100% placement" and "100 % placement" are one sign
    return sorted({re.sub(r"[\s%]+", " ", m.group(1).lower()).strip() for m in rx.finditer(text or "")})


def signs(text):
    """Distinct strong course-selling / staffing signs in a page's text."""
    return _distinct(STRONG, text)


def hints(text):
    """Weaker signs, passed to the AI only."""
    return _distinct(WEAK, text)


def _visible(html):
    html = re.sub(r"(?is)<(script|style|noscript|svg)\b.*?</\1>", " ", html or "")
    title = re.search(r"(?is)<title[^>]*>(.*?)</title>", html)
    desc = re.search(r"""(?is)<meta[^>]+name=["']description["'][^>]+content=["']([^"']*)""", html)
    text = re.sub(r"\s+", " ", re.sub(r"(?s)<[^>]+>", " ", html))
    return (title.group(1).strip() if title else ""), (desc.group(1).strip() if desc else ""), text


def _website(con, company):
    r = con.execute("""SELECT website, domain FROM companies WHERE lower(name)=lower(?) AND COALESCE(website,domain,'')!=''
                       ORDER BY website!='' DESC LIMIT 1""", (company,)).fetchone()
    if not r:
        return ""
    return r["website"] or ("https://" + r["domain"])


def verdict(con, company):
    r = con.execute("SELECT verdict FROM company_verdicts WHERE key=?", (key(company),)).fetchone()
    return r["verdict"] if r else ""


def shown(con):
    """Keys of companies cleared to show."""
    setup(con)
    return {r["key"] for r in con.execute("SELECT key FROM company_verdicts WHERE verdict=?", (GOOD,))}


def _store(con, k, name, site, v, reason, how):
    con.execute("""INSERT OR REPLACE INTO company_verdicts (key, name, website, verdict, reason, how, checked_at)
                   VALUES (?,?,?,?,?,?,?)""", (k, name, site, v, (reason or "")[:300], how, now_ist().isoformat()))


def _block(con, company, why):
    note = f"course/training company or staffing agency (company check: {why})"[:300]
    for r in con.execute(f"SELECT id, company FROM jobs WHERE status IN ({','.join('?' * len(OPEN))})", OPEN).fetchall():
        if key(r["company"]) == key(company):
            con.execute("UPDATE jobs SET status='rejected', note=? WHERE id=?", (note, r["id"]))


PROMPT = """TASK: COMPANY CHECK
A fresher in India only wants openings from REAL EMPLOYERS: companies that build their own product or deliver
services to clients and hire people to do that work for a salary or stipend.
For each company below answer one verdict:
- "employer": a real business hiring for its own work (startups, product companies, IT services, agencies doing
  client work, large firms). A company that ALSO runs a small blog or free learning resources is still an employer.
- "course_seller": training institute, ed-tech/course seller, coaching centre, bootcamp, "industrial/summer
  training" provider, or any company whose "internships" are really a paid or certificate-led learning program.
- "certificate_internship": virtual/remote "internship" providers whose product is tasks + certificates + offer
  letters for students (CodSoft, Oasis Infobyte, Corizo, Bharat Intern, Prodigy InfoTech style), with no real work.
- "staffing_agency": recruitment / staffing / manpower / placement firm hiring on behalf of OTHER companies.
- "unclear": not enough information to tell.
Be strict: if the evidence points to selling courses, certificates or placements to students, do not say employer.
Use only the information given plus well-known facts about the company; do not guess from the name alone when
the page text says otherwise.

{blocks}

Also give, ONLY from the home page text or facts you are sure of (else "unknown"):
  "industry": 1-3 words (e.g. "Fintech", "AI / SaaS", "IT services", "Healthtech"),
  "size": one of "1-10", "11-50", "51-200", "201-1000", "1000+", "unknown".
Return JSON: {{"results": [{{"n": number, "verdict": one of the five, "reason": "under 15 words",
  "industry": "...", "size": "..."}}, ...]}}"""


def _ask(items):
    blocks = []
    for i, it in enumerate(items, 1):
        blocks.append(f"COMPANY {i}: {it['name']}\nWEBSITE: {it['site'] or 'unknown'}\n"
                      f"HOME PAGE: {it['page'][:900] or 'not available'}\n"
                      f"COURSE/STAFFING SIGNS ON HOME PAGE: {', '.join(it['signs']) or 'none'}\n"
                      f"THEIR LISTINGS: {it['jobs'][:700]}")
    res = llm.ask_json(PROMPT.format(blocks="\n\n".join(blocks)), 0.0)
    if isinstance(res, dict) and "verdict" in res:  # a single object instead of the list
        res = {"results": [res]}
    items_out = res.get("results", []) if isinstance(res, dict) else res if isinstance(res, list) else []
    out = {}
    for k, x in enumerate(items_out or [], 1):
        if isinstance(x, dict):
            try:
                n = int(x.get("n") or k)
            except (TypeError, ValueError):
                n = k
            out[n] = (str(x.get("verdict") or "unclear").strip().lower(), str(x.get("reason") or ""),
                      str(x.get("industry") or "")[:40], str(x.get("size") or ""))
    return out


def run(con, limit=240, deadline=None):
    """Check companies with open jobs that have no recent verdict. Returns {verdict: count}."""
    setup(con)
    cutoff = time.time() - RECHECK_DAYS * 86400
    known = {r["key"]: r["checked_at"] for r in con.execute("SELECT key, checked_at FROM company_verdicts")}
    todo, seen = [], set()
    rows = con.execute(f"""SELECT company, title, description FROM jobs WHERE status IN ({','.join('?' * len(OPEN))})
                           ORDER BY COALESCE(score,0) DESC""", OPEN).fetchall()
    try:  # companies in the Companies directory too, those with roles that match your resume first
        rows += con.execute("""SELECT o.company, o.title, o.description FROM openings o
                               LEFT JOIN match_cache m ON m.id = o.id WHERE o.closed_at=''
                               ORDER BY COALESCE(m.score,0) DESC""").fetchall()
    except Exception:  # tables not created yet
        pass
    by_co = {}
    for r in rows:
        k = key(r["company"])
        if not k:
            continue
        by_co.setdefault(k, []).append(r)
    for k, jobs in by_co.items():
        at = known.get(k)
        if at:
            try:
                from datetime import datetime
                if datetime.fromisoformat(at).timestamp() > cutoff:
                    continue
            except ValueError:
                pass
        if k in seen:
            continue
        seen.add(k)
        todo.append((k, jobs))
    todo = todo[:limit]
    counts, batch = {}, []

    def flush():
        if not batch:
            return
        try:
            answers = _ask(batch)
            if len(batch) > 1:  # companies the reply skipped: ask about each on its own
                for i, it in enumerate(batch, 1):
                    if i not in answers:
                        one = _ask([it])
                        if 1 in one:
                            answers[i] = one[1]
        except Exception as e:  # AI unavailable: these stay unchecked (held back) and are tried next run
            log.warning("company check: AI failed (%s); %d companies wait for the next run", e, len(batch))
            batch.clear()
            return
        for i, it in enumerate(batch, 1):
            if i not in answers:
                continue
            v, why, industry, size = (answers[i] + ("", ""))[:4]
            if v not in ("employer", "course_seller", "certificate_internship", "staffing_agency", "unclear"):
                v = "unclear"
            _store(con, it["key"], it["name"], it["site"], v, why, "ai")
            if industry.lower() not in ("", "unknown") or size in ("1-10", "11-50", "51-200", "201-1000", "1000+"):
                con.execute("UPDATE company_verdicts SET industry=?, size=? WHERE key=?",
                            ("" if industry.lower() == "unknown" else industry,
                             size if size in ("1-10", "11-50", "51-200", "201-1000", "1000+") else "", it["key"]))
            counts[v] = counts.get(v, 0) + 1
            if v in ("course_seller", "certificate_internship", "staffing_agency"):
                _block(con, it["name"], f"{v.replace('_', ' ')}: {why}")
        con.commit()
        batch.clear()

    for k, jobs in todo:
        if deadline and time.time() > deadline:
            break
        name = jobs[0]["company"]
        site = _website(con, name)
        page, found, weak = "", [], []
        if site:
            r = polite.get(site)
            if r is not None and r.status_code == 200:
                title, desc, text = _visible(r.text)
                page = f"{title} | {desc} | {text[:1200]}"
                found = signs(f"{title} {desc} {text[:20000]}")
                weak = hints(f"{title} {desc} {text[:20000]}")
        if len(found) >= 2:  # clearly selling courses / certificates / staff: no AI needed
            _store(con, k, name, site, "course_seller", "home page: " + ", ".join(found[:4]), "site")
            _block(con, name, "home page shows " + ", ".join(found[:3]))
            counts["course_seller (home page)"] = counts.get("course_seller (home page)", 0) + 1
            con.commit()
            continue
        listing = " || ".join(f"{j['title']}: {re.sub(r'\s+', ' ', (j['description'] or ''))[:300]}" for j in jobs[:2])
        batch.append({"key": k, "name": name, "site": site, "page": page, "signs": found + weak, "jobs": listing})
        if len(batch) >= BATCH:
            flush()
    flush()
    if counts:
        log.info("company check: %s", counts)
    return counts


def summary(con):
    setup(con)
    return {r["verdict"]: r["n"] for r in con.execute("SELECT verdict, COUNT(*) n FROM company_verdicts GROUP BY verdict")}
