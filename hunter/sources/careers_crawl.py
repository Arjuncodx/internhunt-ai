"""Careers-page crawler: checks the careers page / job board of every company in the companies table, on a
rotating schedule, and returns the openings in your roles.

Per run it reads the companies that are due (budget: careers_crawl.max_companies_per_run and .minutes_per_run),
most promising first: companies that had openings in your roles, then companies with Indian openings, then the rest.
  - job board (ATS) known  -> the board's public job list (ats.py)
  - plain careers page     -> schema.org JobPosting markup, else links that look like single openings
                              (a few new ones opened for details). Unchanged pages (ETag / same content) cost one
                              small request.
  - website only           -> the careers page is found first (discover_companies.find_careers)
When the next check happens depends on what was found: openings in your roles -> hours; Indian openings -> a day;
foreign-only or empty -> several days; errors back off up to a month. One broken site never stops a run."""
import hashlib
import random
import threading
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import timedelta

from ..common import CONFIG, log, now_ist, strip_html
from ..db import connect
from . import ats, discover_companies, polite

CFG = CONFIG.get("careers_crawl") or {}
_tls = threading.local()


def _con():
    c = getattr(_tls, "con", None)
    if c is None:
        c = _tls.con = connect()
    return c


def _filters():
    from .. import filtering
    return filtering


def _relevant(job):
    f = _filters()
    return f.title_ok(job.get("title") or "")[0]


def _india(job):
    f = _filters()
    return f.region(job.get("location")) in ("india", "tamil_nadu", "south_india") or (
        f.is_remote(job.get("location")) and not f._remote_locked_abroad(job.get("location")))


_ABROAD_TITLE = re.compile(r"\b(latin america|latam|emea|europe|european|north america|americas|usa?|united states|"
                           r"canada|uk|united kingdom|australia|anz|germany|france|spain|brazil|mexico|japan|singapore|"
                           r"philippines|poland|ireland|netherlands|us[- ]based|us only|eu only)\b", re.I)
_INDIA_REGIONS = ("india", "tamil_nadu", "south_india")


def company_in_india(con, name="", key=""):
    """True when the company is Indian or has posted at least one opening located in India."""
    row = con.execute("SELECT country, india FROM companies WHERE key=? OR (?<>'' AND lower(name)=lower(?)) LIMIT 1",
                      (key, name, name)).fetchone()
    return bool(row) and ((row["country"] or "").lower() == "india" or bool(row["india"]))


def for_india(job, co_india):
    """A careers-page opening the candidate can take: located in India, or remote at a company with an India presence.
    "Remote" at a US company that never hires in India, or a title naming another region, is dropped."""
    f = _filters()
    loc, title = job.get("location") or "", job.get("title") or ""
    if f.region(loc) in _INDIA_REGIONS:
        return True, ""
    if _ABROAD_TITLE.search(title) or _ABROAD_TITLE.search(loc):
        return False, "careers page: role for another country"
    if co_india and (not loc.strip() or (f.is_remote(loc) and not f._remote_locked_abroad(loc))):
        return True, ""
    return False, "careers page: company does not hire in India"


# ---------------------------------------------------------------- plain careers pages
def read_page(row, known_ids):
    """Jobs on a company's own careers page. Returns (jobs or None, etag, last_modified, page_hash, note)."""
    url = row["careers_url"]
    r = polite.get(url, etag=row["etag"] or "", last_modified=row["last_modified"] or "")
    if r is None:
        return None, "", "", "", "careers page not readable"
    if r.status_code == 304:
        return [], row["etag"], row["last_modified"], row["page_hash"], "unchanged"
    page = r.text
    h = hashlib.sha1(page.encode("utf-8", "ignore")).hexdigest()[:16]
    et, lm = r.headers.get("ETag", ""), r.headers.get("Last-Modified", "")
    if h == row["page_hash"]:
        return [], et, lm, h, "unchanged"
    a, s = ats.detect(page)
    if a and a in ats.READERS:  # the page now embeds a job board: read the board, and keep it from now on
        jobs = ats.read(a, s, row["name"])
        return jobs, et, lm, h, f"board:{a}:{s}"
    company = row["name"] or row["domain"]
    city = row["city"] or ""
    jobs = [ats.jsonld_to_job(d, r.url, company, city) for d in ats.jsonld_jobs(page)]
    if not jobs:
        from ..common import job_id
        links = ats.html_job_links(page, r.url)
        opened = 0
        for title, link in links:
            j = ats._job("page", company, title, "", link, "", "")
            j["id"] = job_id(link, company, title)
            if _relevant(j) and j["id"] not in known_ids and opened < int(CFG.get("details_per_page", 10)):
                opened += 1  # open new openings in your roles for location, date and description
                j = open_details(j, company, city)
            if not j["location"] and city:
                j["location"] = city
                j["description"] = (f"(Location not stated on the careers page; the company is based in {city}.)\n"
                                    + (j["description"] or ""))
            jobs.append(j)
    return jobs, et, lm, h, "page"


def _zoho_detail(page):
    """Zoho Recruit job pages carry the job as JavaScript-escaped JSON ("\x22Job_Description\x22:\x22...")."""
    if "Job_Description" not in page or "zohorecruit" not in page:
        return ""
    t = re.sub(r"\\x([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), page)
    t = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), t)
    t = t.replace("\\\\", "\\").replace('\\"', '"').replace("\\/", "/").replace("\\-", "-")
    m = re.search(r'"Job_Description"\s*:\s*"([\s\S]*?)"\s*,\s*"[A-Z][A-Za-z_]+"\s*:', t)
    if not m:
        return ""
    exp = re.search(r'"Work_Experience"\s*:\s*"([^"]*)"', t)
    text = strip_html(m.group(1).replace('\\"', '"').replace("\\n", "\n").replace("\\t", " "))
    text = re.sub(r"\\(\W)", r"\1", text)
    return (f"Experience: {exp.group(1)}\n" if exp else "") + text


def open_details(j, company, city=""):
    """Open one job's own page and fill in what the listing left out: description (needed to see "2+ years
    required"), location and date. Uses the page's JobPosting data when it has it, else the page text."""
    d = polite.get(j["url"])
    if d is None or d.status_code != 200:
        return j
    found = list(ats.jsonld_jobs(d.text))
    if found:
        jj = ats.jsonld_to_job(found[0], j["url"], company, city)
        jj["id"], jj["url"], jj["source"] = j["id"], j["url"], j["source"]
        jj["title"] = j["title"] or jj["title"]
        jj["location"] = jj["location"] or j["location"]
        jj["posted_at"] = jj["posted_at"] or j["posted_at"]
        return jj
    zoho = _zoho_detail(d.text)
    if zoho:
        j["description"] = zoho[:6000]
        return j
    body = re.sub(r"<(script|style|nav|header|footer)[^>]*>[\s\S]*?</(?:script|style|nav|header|footer)>", " ", d.text,
                  flags=re.I)
    j["description"] = strip_html(body)[:6000]
    return j


def _deepen(jobs, row, known_ids):
    """Board jobs that came without a description (Zoho Recruit, Freshteam, Workable, Breezy lists): open the new
    ones in your roles, so the experience and course checks can read them."""
    budget = int(CFG.get("details_per_page", 10))
    for i, j in enumerate(jobs):
        if budget <= 0:
            break
        if len(j.get("description") or "") < 200 and j.get("url") and j["id"] not in known_ids and _relevant(j):
            budget -= 1
            jobs[i] = open_details(j, row["name"] or j.get("company") or "", row["city"] or "")
    return jobs


# ---------------------------------------------------------------- one company
def check(row, known_ids):
    """Returns a dict with the outcome for this company (no DB writes except the careers finder)."""
    out = {"key": row["key"], "jobs": None, "note": "", "etag": row["etag"], "lm": row["last_modified"],
           "hash": row["page_hash"], "switch": None}
    try:
        if row["status"] in ("new", "no_careers"):  # website only: find its careers page first
            res = discover_companies.find_careers(_con(), row)
            out["note"] = res
            fresh = _con().execute("SELECT * FROM companies WHERE key=?", (row["key"],)).fetchone()
            if fresh["status"] == "merged":
                fresh = _con().execute("SELECT * FROM companies WHERE key=?", (f"{fresh['ats']}:{fresh['ats_slug']}",)).fetchone()
            if not fresh or fresh["status"] != "tracked":
                out["found_only"] = True
                return out
            row = fresh
            out["key"] = row["key"]
        if row["ats"] == "page":
            jobs, out["etag"], out["lm"], out["hash"], note = read_page(row, known_ids)
            if note.startswith("board:"):
                out["switch"] = note.split(":", 2)[1:]
            out["note"] = note
        else:
            jobs = ats.read(row["ats"], row["ats_slug"], row["name"] or "")
            out["note"] = row["ats"] if jobs is not None else f"{row['ats']} board not found or not readable"
            if jobs:
                jobs = _deepen(jobs, row, known_ids)
        if jobs is not None:
            for j in jobs:
                if not j["company"] or j["company"] == row["ats_slug"]:
                    j["company"] = row["name"] or j["company"]
                if row["domain"]:
                    j.setdefault("domain", row["domain"])
        out["jobs"] = jobs
    except Exception as e:  # one broken site never stops the run
        out["note"] = f"error: {type(e).__name__}: {str(e)[:120]}"
        log.debug("careers check %s failed: %s", row["key"], e)
    return out


def _schedule(con, row, res):
    now = now_ist()
    jobs = res["jobs"]
    if res.get("found_only"):
        return 0, 0
    if jobs is None:
        fails = (row["fails"] or 0) + 1
        days = min(2 ** fails, 30)
        status = "dead" if fails >= int(CFG.get("max_fails", 6)) else row["status"]
        con.execute("UPDATE companies SET fails=?, status=?, last_checked=?, next_check=?, last_result=? WHERE key=?",
                    (fails, status, now.isoformat(), (now + timedelta(days=days)).isoformat(), res["note"][:200], res["key"]))
        return 0, 0
    # "In your roles" counts only roles you can take (India, or remote at a company hiring in India): a US company
    # with ML roles in California is not promising, and must not be re-checked every few hours ahead of Indian ones.
    unchanged_ = res["note"] == "unchanged"
    in_india = any(_filters().region(j.get("location")) in _INDIA_REGIONS for j in jobs)
    india = in_india or (row["country"] or "").lower() == "india" or (unchanged_ and bool(row["india"]))
    rel = [j for j in jobs if _relevant(j) and for_india(j, india)[0]]
    if rel:
        hours = float(CFG.get("hours_if_relevant", 8))
    elif res["note"] == "unchanged":
        hours = 24 if (india or row["relevant_ever"]) else 72
    elif india:
        hours = float(CFG.get("hours_if_india", 24))
    elif jobs:
        hours = float(CFG.get("hours_if_foreign_only", 24 * 6))
    else:
        hours = float(CFG.get("hours_if_empty", 24 * 3))
    hours *= random.uniform(0.8, 1.2)  # spread checks out over time
    unchanged = res["note"] == "unchanged"
    openings = row["openings"] if unchanged else len(jobs)
    relevant = row["relevant"] if unchanged else len(rel)
    result = (f"unchanged since last check ({openings} openings)" if unchanged else
              f"{len(jobs)} openings, {len(rel)} in your roles")
    con.execute("""UPDATE companies SET fails=0, last_checked=?, next_check=?, last_result=?, openings=?, relevant=?,
                   relevant_ever=MAX(relevant_ever, ?), india=?, etag=?, last_modified=?, page_hash=? WHERE key=?""",
                (now.isoformat(), (now + timedelta(hours=hours)).isoformat(), result, openings, relevant, relevant,
                 1 if india else 0, res["etag"] or "", res["lm"] or "", res["hash"] or "", res["key"]))
    try:  # every opening (not only your roles), for the company view; new / closed tracking
        from .. import openings as _openings
        _openings.record(con, res["key"], row["name"] or "", jobs, unchanged=unchanged)
    except Exception as e:
        log.warning("recording openings of %s failed: %s", res["key"], e)
    if res.get("switch"):
        a, s = res["switch"]
        discover_companies._link_board(con, row, a, s)
    return len(jobs), len(rel)


# ---------------------------------------------------------------- one run
# Small Indian companies first: Indian job-board systems, Indian company lists, companies known to be in India.
# European boards found in the web index (Personio, Teamtailor...) wait behind them.
_INDIAN_FIRST = ("(country='India' OR ats IN ('keka','zoho','zohocom','freshteam') OR origin IN "
                 "('yc','wikidata','wikidata_south','wikidata_large','infopark','technopark','ulcyberpark','github_list','companies.yaml','config.yaml',"
                 "'commoncrawl:kula'))")


def _south_sql():
    """SQL that is 1 for a company in South India (its city, or a South Indian tech park / list)."""
    words = [w.replace("'", "") for w in CONFIG["locations"]["south_india_words"]]
    city = " OR ".join(f"lower(city) LIKE '%{w}%'" for w in words)
    return f"(origin IN ('infopark','technopark','ulcyberpark','wikidata_south') OR {city})"


def _fix_foreign_priority(con):
    """Once: older runs counted roles anywhere in the world as 'in your roles', so foreign companies sat at the top
    of the queue. Their counts are cleared; the next check of each company sets them again, India-only."""
    from ..db import meta_get, meta_set
    if meta_get(con, "india_relevance_v2"):
        return
    con.execute("""UPDATE companies SET relevant_ever=0, relevant=0, india=0
                   WHERE COALESCE(country,'')<>'India' AND origin LIKE 'commoncrawl:%'
                     AND ats NOT IN ('keka','zoho','zohocom','freshteam','page')""")
    meta_set(con, "india_relevance_v2", "1")
    con.commit()


def due(con, limit):
    _fix_foreign_priority(con)
    now = now_ist().isoformat()
    week = (now_ist() - timedelta(days=7)).isoformat()
    # companies a job site / Telegram / Internshala showed hiring this week come first of all (hiring_now.py)
    hot = f"(COALESCE(hiring_at,'') >= '{week}') DESC, "
    # startups whose own site was read come first (the Startups page shows their roles)
    st = ("(key IN (SELECT company_key FROM startups WHERE status='ok')) DESC, "
          if con.execute("SELECT 1 FROM sqlite_master WHERE name='startups'").fetchone() else "")
    tracked = con.execute("""SELECT * FROM companies WHERE status='tracked' AND (next_check='' OR next_check<=?)
                             ORDER BY """ + hot + st + """relevant_ever DESC, """ + _south_sql() + """ DESC, india DESC, """ + _INDIAN_FIRST + """ DESC,
                             (last_checked='') DESC, next_check LIMIT ?""",
                          (now, limit)).fetchall()
    # websites without a known careers page: new ones first, then ones whose last search failed long enough ago
    new_sites = con.execute("""SELECT * FROM companies WHERE status='new' OR (status='no_careers' AND next_check<=?)
                               ORDER BY """ + hot + """status='no_careers',
                               origin IN ('wikidata_large','wikidata','wikidata_south') DESC, """ + _south_sql() + """ DESC,
                               added_at LIMIT ?""",
                            (now, int(CFG.get("max_new_sites_per_run", 300)))).fetchall()
    return list(tracked), list(new_sites)


def crawl(con, max_companies=None, minutes=None, workers=None):
    max_companies = int(max_companies or CFG.get("max_companies_per_run", 1500))
    deadline = time.time() + 60 * float(minutes or CFG.get("minutes_per_run", 10))
    workers = int(workers or CFG.get("workers", 24))
    tracked, new_sites = due(con, max_companies)
    # new websites always get a share of the run: with tens of thousands of boards due, they would otherwise wait forever
    n_new = min(len(new_sites), int(max_companies * float(CFG.get("new_site_share", 0.35))))
    tracked = tracked[: max_companies - n_new]
    rows = tracked + new_sites[: max_companies - len(tracked)]
    random.shuffle(rows)  # mix job boards and websites so no single site's queue blocks the pool
    week = (now_ist() - timedelta(days=7)).isoformat()
    rows.sort(key=lambda r: (-((r["hiring_at"] or "") >= week), -(r["relevant_ever"] or 0)))  # hiring now first
    known_ids = {r["id"] for r in con.execute("SELECT id FROM jobs")}
    jobs, checked, openings, relevant, errors = [], 0, 0, 0, 0
    by_key = {r["key"]: r for r in rows}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {}
        it = iter(rows)
        for r in it:  # keep at most workers*2 in flight so the deadline can stop new work
            futures[pool.submit(check, r, known_ids)] = r
            if len(futures) >= workers * 2:
                break
        while futures:
            for f in as_completed(list(futures)):
                row = futures.pop(f)
                res = f.result()
                fresh = con.execute("SELECT * FROM companies WHERE key=?", (res["key"],)).fetchone() or row
                n, k = _schedule(con, fresh, res)
                con.commit()
                checked += 1
                openings += n
                relevant += k
                errors += res["jobs"] is None and not res.get("found_only")
                co_india = ((fresh["country"] or "").lower() == "india" or bool(fresh["india"])
                            or any(_filters().region(j.get("location")) in _INDIA_REGIONS for j in res["jobs"] or []))
                for j in res["jobs"] or []:
                    if _relevant(j) and for_india(j, co_india)[0]:
                        jobs.append(j)
                if time.time() < deadline:
                    nxt = next(it, None)
                    if nxt is not None:
                        futures[pool.submit(check, nxt, known_ids)] = nxt
                break
    log.info("careers crawl: %d companies checked (%d due), %d openings, %d in your roles, %d unreadable",
             checked, len(rows), openings, relevant, errors)
    from ..db import event, meta_set
    total = con.execute("SELECT COUNT(*) FROM companies WHERE status IN ('tracked','new')").fetchone()[0]
    text = (f"Checked the careers pages of {checked} companies ({total} watched): {openings} openings, "
            f"{relevant} in your roles")
    meta_set(con, "careers_last", text)
    meta_set(con, "careers_last_at", now_ist().isoformat())
    if checked:
        event(con, "found", text)
    return jobs


def fetch_all():
    """Source entry point for pipeline.discover(): refresh the company list (now and then), then crawl."""
    con = connect()
    try:
        try:
            discover_companies.refresh(con)
        except Exception as e:
            log.warning("company discovery failed: %s", e)
        try:  # companies job sites showed hiring freshers: their own careers pages first (hiring_now.py)
            from . import hiring_now
            hiring_now.run(con, minutes=float(CFG.get("hiring_now_minutes", 3)))
        except Exception as e:
            log.warning("hiring now failed: %s", e)
        return crawl(con)
    finally:
        con.close()


def summary(con):
    """Counts for the web app and the report."""
    q = lambda sql, a=(): con.execute(sql, a).fetchone()[0]
    by_ats = {r[0] or "?": r[1] for r in con.execute(
        "SELECT ats, COUNT(*) FROM companies WHERE status='tracked' GROUP BY ats ORDER BY 2 DESC")}
    by_origin = {r[0] or "?": r[1] for r in con.execute(
        "SELECT substr(origin,1,CASE WHEN instr(origin,':')>0 THEN instr(origin,':')-1 ELSE length(origin) END), COUNT(*) "
        "FROM companies GROUP BY 1 ORDER BY 2 DESC")}
    return {"companies": q("SELECT COUNT(*) FROM companies"),
            "tracked": q("SELECT COUNT(*) FROM companies WHERE status='tracked'"),
            "waiting_for_careers_page": q("SELECT COUNT(*) FROM companies WHERE status='new'"),
            "no_careers_page": q("SELECT COUNT(*) FROM companies WHERE status='no_careers'"),
            "checked": q("SELECT COUNT(*) FROM companies WHERE last_checked!=''"),
            "with_india_openings": q("SELECT COUNT(*) FROM companies WHERE india=1"),
            "with_openings_in_your_roles": q("SELECT COUNT(*) FROM companies WHERE relevant>0"),
            "by_job_board": by_ats, "by_origin": by_origin}
