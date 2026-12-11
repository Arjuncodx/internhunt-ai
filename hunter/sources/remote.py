"""Free public job APIs with worldwide/remote coverage + Google-Jobs aggregator (JSearch)
+ Hacker News 'Who is hiring' threads. All official APIs, no scraping, no login."""
import re
import time
from datetime import datetime, timezone

import requests

from ..common import CONFIG, env, job_id, log, now_ist, strip_html, to_iso
from ..db import connect, meta_get, meta_set

UA = {"User-Agent": "hunter-job-agent/1.0 (personal job search)"}


def _kw_ok(text):
    t = (text or "").lower()
    return any(k in t for k in CONFIG["remote_boards"]["keywords"])


def _job(source, company, title, location, url, desc, posted):
    return {"id": job_id(url, company, title), "source": source, "company": company or "", "title": title or "",
            "location": location or "", "url": url or "", "description": strip_html(desc)[:8000],
            "posted_at": to_iso(posted), "found_at": now_ist().isoformat()}


def remotive():
    out = []
    for cat in ("data", "software-dev", "ai-ml"):
        r = requests.get("https://remotive.com/api/remote-jobs", params={"category": cat, "limit": 100},
                         headers=UA, timeout=30)
        if r.status_code != 200:
            continue
        for j in r.json().get("jobs", []):
            if _kw_ok(j.get("title")):
                out.append(_job("remotive", j.get("company_name"), j.get("title"),
                                j.get("candidate_required_location") or "Remote", j.get("url"),
                                j.get("description"), j.get("publication_date")))
    return out


def remoteok():
    r = requests.get("https://remoteok.com/api", headers=UA, timeout=30)
    r.raise_for_status()
    out = []
    for j in r.json()[1:]:  # first item is a legal notice
        if _kw_ok(j.get("position")):
            out.append(_job("remoteok", j.get("company"), j.get("position"), j.get("location") or "Remote",
                            j.get("url"), j.get("description"), j.get("date")))
    return out


def arbeitnow():
    r = requests.get("https://www.arbeitnow.com/api/job-board-api", headers=UA, timeout=30)
    r.raise_for_status()
    out = []
    for j in r.json().get("data", []):
        if _kw_ok(j.get("title")):
            loc = j.get("location", "") + (" (Remote)" if j.get("remote") else "")
            posted = datetime.fromtimestamp(j["created_at"], timezone.utc).isoformat() if j.get("created_at") else ""
            out.append(_job("arbeitnow", j.get("company_name"), j.get("title"), loc, j.get("url"),
                            j.get("description"), posted))
    return out


def himalayas():
    r = requests.get("https://himalayas.app/jobs/api", params={"limit": 100}, headers=UA, timeout=30)
    r.raise_for_status()
    out = []
    for j in r.json().get("jobs", []):
        if _kw_ok(j.get("title")):
            loc = ", ".join(j.get("locationRestrictions") or []) or "Remote"
            out.append(_job("himalayas", j.get("companyName"), j.get("title"), f"{loc} (Remote)",
                            j.get("applicationLink") or j.get("guid"), j.get("description"), j.get("pubDate")))
    return out


def hn_hiring():
    """Latest 'Ask HN: Who is hiring?' thread; each top comment is one company's post."""
    r = requests.get("https://hn.algolia.com/api/v1/search_by_date",
                     params={"query": "Ask HN: Who is hiring", "tags": "story,author_whoishiring", "hitsPerPage": 1},
                     timeout=30)
    r.raise_for_status()
    hits = r.json().get("hits", [])
    if not hits:
        return []
    story = hits[0]["objectID"]
    item = requests.get(f"https://hn.algolia.com/api/v1/items/{story}", timeout=60).json()
    out = []
    for c in item.get("children", []):
        text = strip_html(c.get("text") or "")
        first = text.split("\n")[0]
        if not _kw_ok(text[:600]) or not re.search(r"intern|junior|new grad|entry|graduate", text, re.I):
            continue
        parts = [p.strip() for p in first.split("|")]
        company = parts[0][:60] if parts else "HN company"
        title = next((p[:100] for p in parts[1:] if _kw_ok(p)), "Data/ML role (HN post)")
        loc = next((p for p in parts[1:] if re.search(r"remote|onsite|hybrid|,", p, re.I)), "")
        out.append(_job("hn", company, title, loc, f"https://news.ycombinator.com/item?id={c['id']}", text,
                        c.get("created_at")))
    return out


def _jsearch_saved_path():
    try:
        con = connect()
        try:
            return meta_get(con, "jsearch_path")
        finally:
            con.close()
    except Exception:
        return None


def _jsearch_save_path(path):
    try:
        con = connect()
        try:
            meta_set(con, "jsearch_path", path)
        finally:
            con.close()
    except Exception as e:
        log.warning("could not save JSearch path: %s", e)


JSEARCH_TIMEOUT = 25        # seconds per request, no retry
JSEARCH_BUDGET = 5 * 60     # seconds per run: no new query starts after this


def jsearch():
    if env("HUNTER_SKIP_JSEARCH") == "1":
        log.info("JSearch skipped (HUNTER_SKIP_JSEARCH=1)")
        return []
    key = env("RAPIDAPI_KEY")
    if not key:
        log.info("RAPIDAPI_KEY missing, skipping JSearch")
        return []
    cfg = CONFIG["jsearch"]
    if now_ist().hour not in cfg.get("run_hours", range(24)) and not env("HUNTER_FORCE_ALL"):
        return []
    base = cfg.get("base", "https://jsearch.p.rapidapi.com")
    started = time.time()

    def get(path, q, country):
        return requests.get(base + path,
                            params={"query": q, "num_pages": cfg["pages"], "date_posted": cfg["date_posted"],
                                    "country": country, "language": "en"},
                            headers={"X-RapidAPI-Key": key, "X-RapidAPI-Host": "jsearch.p.rapidapi.com"},
                            timeout=JSEARCH_TIMEOUT)

    paths = list(cfg.get("paths") or ["/search"])
    saved = _jsearch_saved_path()
    if saved in paths:  # last run's working path first
        paths.remove(saved)
        paths.insert(0, saved)
    path = None
    out = []
    for done, item in enumerate(cfg["queries"]):
        if time.time() - started > JSEARCH_BUDGET:
            log.info("JSearch budget reached after %d queries", done)
            break
        q, country = item["q"], item["country"]
        try:  # one failing query only skips that query
            if path is None:  # first query: find the first path that isn't a 404
                misses = []
                for p in paths:
                    r = get(p, q, country)
                    if r.status_code != 404:
                        path = p
                        break
                    misses.append((p, r.text[:300]))
                if path is None:
                    for p, body in misses:
                        log.warning("JSearch %s -> 404: %s", p, body)
                    log.warning("JSearch: no working path, skipping JSearch")
                    return []
                log.info("JSearch path: %s", path)
                if path != saved:
                    _jsearch_save_path(path)
            else:
                r = get(path, q, country)
            if r.status_code != 200:
                log.warning("JSearch '%s' (%s) -> %s: %s", q, country, r.status_code, r.text[:300])
                continue
            payload = r.json().get("data")
            jobs = payload.get("jobs", []) if isinstance(payload, dict) else (payload or [])
            for j in jobs:
                loc = j.get("job_location") or ", ".join(
                    x for x in (j.get("job_city"), j.get("job_state"), j.get("job_country")) if x)
                if j.get("job_is_remote"):
                    loc += " (Remote)"
                desc = j.get("job_description") or ""
                if j.get("job_salary_string"):
                    desc += f"\nSalary: {j['job_salary_string']}"
                elif j.get("job_min_salary"):
                    desc += f"\nSalary: {j['job_min_salary']}-{j.get('job_max_salary')} {j.get('job_salary_currency') or ''} per {j.get('job_salary_period') or ''}"
                dom = ""
                if j.get("employer_website"):
                    dom = re.sub(r"^https?://(www\.)?", "", j["employer_website"]).split("/")[0]
                job = _job(f"jsearch:{j.get('job_publisher', '')}", j.get("employer_name"), j.get("job_title"), loc,
                           j.get("job_apply_link"), desc, j.get("job_posted_at_datetime_utc"))
                job["domain"] = dom
                out.append(job)
        except Exception as e:
            log.warning("JSearch '%s' (%s) failed: %s", q, country, e)
            continue
    return out


FETCHERS = {"remotive": remotive, "remoteok": remoteok, "arbeitnow": arbeitnow, "himalayas": himalayas,
            "hn": hn_hiring, "jsearch": jsearch}


def fetch_all():
    jobs = []
    for name, fn in FETCHERS.items():
        try:
            got = fn()
            log.info("%s: %d jobs", name, len(got))
            jobs.extend(got)
        except Exception as e:
            log.warning("%s failed: %s", name, e)
    return jobs
