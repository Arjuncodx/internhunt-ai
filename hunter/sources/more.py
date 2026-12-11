"""More job sources. Every one is a public API, RSS feed, or a page its robots.txt allows. No login, ever.

India / startups: Unstop (public API), Internshala (category listing pages), Y Combinator startup jobs,
                  Hacker News job posts (YC startups), any startup careers page with schema.org JobPosting markup.
Remote:           Jobicy, We Work Remotely (RSS), Working Nomads.
LinkedIn / Indeed / Naukri / Glassdoor listings: sources/portals.py. "We are hiring" posts: sources/posts.py."""
import html
import json
import re
import time
import xml.etree.ElementTree as ET
from datetime import timedelta
from functools import lru_cache
from urllib.parse import urljoin, urlparse
from urllib import robotparser

import requests

from ..common import CONFIG, job_id, log, now_ist, strip_html, to_iso

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) InternSearch/1.0 personal job search"}
TIMEOUT = 30


@lru_cache(maxsize=20000)  # the careers crawler checks thousands of sites
def _robots(origin):
    rp = robotparser.RobotFileParser()
    try:
        r = requests.get(origin + "/robots.txt", headers=UA, timeout=10)
        if r.status_code >= 500:  # RFC 9309: robots.txt unreachable (server error) -> assume everything disallowed
            rp.disallow_all = True
        else:  # 200: its rules; 4xx (none / not public): RFC 9309 says crawling is allowed
            rp.parse(r.text.splitlines() if r.status_code == 200 else [])
    except requests.RequestException:
        rp.parse([])
    return rp


def allowed(url):
    """True if robots.txt of the site lets a generic crawler read this URL."""
    u = urlparse(url)
    return _robots(f"{u.scheme}://{u.netloc}").can_fetch("*", url)


def _get(url, **kw):
    if not allowed(url):
        log.info("robots.txt disallows %s, skipped", url)
        return None
    r = requests.get(url, headers=UA, timeout=TIMEOUT, **kw)
    if r.status_code != 200:
        log.info("%s -> HTTP %s", url, r.status_code)
        return None
    return r


def _job(source, company, title, location, url, desc, posted, **extra):
    j = {"id": job_id(url, company, title), "source": source, "company": (company or "").strip(),
         "title": (title or "").strip(), "location": (location or "").strip(), "url": url or "",
         "description": strip_html(desc)[:8000], "posted_at": to_iso(posted), "found_at": now_ist().isoformat()}
    j.update({k: v for k, v in extra.items() if v})
    return j


def _kw_ok(text):
    t = (text or "").lower()
    return any(k in t for k in CONFIG["remote_boards"]["keywords"])


def _ago(text):
    """'1 day ago', '3 weeks ago', 'Just now', 'Today' -> ISO time (approximate)."""
    t = (text or "").lower()
    m = re.search(r"(\d+)\s*(minute|hour|day|week|month)", t)
    if m:
        n, unit = int(m.group(1)), m.group(2)
        delta = {"minute": timedelta(minutes=n), "hour": timedelta(hours=n), "day": timedelta(days=n),
                 "week": timedelta(weeks=n), "month": timedelta(days=30 * n)}[unit]
        return (now_ist() - delta).isoformat()
    if any(w in t for w in ("just now", "today", "few hours", "hour ago")):
        return now_ist().isoformat()
    return ""


# ---------------------------------------------------------------- Unstop (robots.txt: Allow /api/public/*)
def unstop():
    out, seen = [], set()
    for q in CONFIG["india_sites"]["unstop_queries"]:
        for opp in ("internships", "jobs"):
            r = _get("https://unstop.com/api/public/opportunity/search-result",
                     params={"opportunity": opp, "per_page": 30, "oppstatus": "open", "searchTerm": q})
            if not r:
                continue
            for d in (r.json().get("data") or {}).get("data") or []:
                if d.get("id") in seen:
                    continue
                seen.add(d.get("id"))
                jd = d.get("jobDetail") or {}
                locs = [l.get("city") or l.get("name") or "" for l in (jd.get("locations") or []) if isinstance(l, dict)]
                loc = ", ".join(x for x in locs if x)
                if jd.get("type") in ("wfh", "remote") or d.get("region") == "online" and not loc:
                    loc = f"{loc} (Remote)" if loc else "Remote"
                pay = ""
                if jd.get("show_salary") and jd.get("max_salary"):
                    pay = f"\nStipend/salary: Rs {jd.get('min_salary') or ''}-{jd.get('max_salary')} {jd.get('pay_in') or ''}"
                if jd.get("paid_unpaid") == "unpaid":
                    pay += "\nUnpaid"
                skills = ", ".join(s.get("skill") or s.get("name") or "" for s in (d.get("required_skills") or [])
                                   if isinstance(s, dict))
                desc = f"{d.get('details') or ''}\nSkills: {skills}{pay}"
                org = d.get("organisation") or {}
                out.append(_job("unstop", org.get("name"), d.get("title"), loc, d.get("seo_url"), desc,
                                d.get("updated_at") or d.get("approved_date")))
            time.sleep(1)
    return out


# ---------------------------------------------------------------- Internshala (listing pages only)
_CARD = re.compile(r'<div class="container-fluid individual_internship[^"]*"[^>]*?data-href=\'([^\']+)\'([\s\S]*?)'
                   r'(?=<div class="container-fluid individual_internship|<div id="pagination|$)')


def _txt(pattern, block):
    m = re.search(pattern, block)
    return re.sub(r"\s+", " ", strip_html(m.group(1))).strip() if m else ""


def internshala():
    cfg = CONFIG["india_sites"]
    cats = cfg.get("internshala_pages") or []
    base = "https://internshala.com/internships/"
    pages = [f"{base}{p}/" for p in cats]
    pages += [f"{base}{p}/page-{n}/" for p in cats for n in range(2, int(cfg.get("internshala_depth", 1)) + 1)]
    if cfg.get("internshala_wfh"):  # remote internships have their own listing pages
        pages += [f"{base}work-from-home-{p.removesuffix('-internship')}-internships/" for p in cats]
    pages += [f"{base}{p}-in-{c}/" for p in cfg.get("internshala_city_pages") or [] for c in cfg.get("internshala_cities") or []]
    pages += [f"https://internshala.com/jobs/{p}/" for p in cfg.get("internshala_job_pages") or []]
    out, seen = [], set()
    for url in pages:
        r = _get(url)
        if not r:
            continue
        for href, block in _CARD.findall(r.text):
            link = urljoin("https://internshala.com", href)
            if link in seen:
                continue
            seen.add(link)
            title = _txt(r'class="job-title-href"[^>]*>([\s\S]*?)</a>', block)
            company = _txt(r'<p class="company-name">([\s\S]*?)</p>', block)
            loc = _txt(r'class="row-1-item locations">([\s\S]*?)</div>', block)
            pay = _txt(r"<span class='stipend'>([\s\S]*?)</span>", block) or _txt(r'class="ic-16-money"></i>\s*<span[^>]*>([\s\S]*?)</span>', block)
            dur = _txt(r'class="ic-16-calendar"></i>\s*<span>([\s\S]*?)</span>', block)
            about = _txt(r'<div class="about_job">[\s\S]*?<div class="text">([\s\S]*?)</div>', block)
            skills = ", ".join(re.sub(r"<[^>]+>", "", s).strip() for s in re.findall(r"<div class='job_skill'>([\s\S]*?)</div>", block))
            posted = _txt(r'status-(?:success|info|inactive)[^>]*>[\s\S]*?<span>([\s\S]*?)</span>', block)
            if "/internship/" in link and not re.search(r"\bintern", title, re.I):
                title = f"{title} Intern"  # Internshala lists internships by field only ("Machine Learning")
            if "work from home" in loc.lower():
                loc = "Remote (Work from home)"
            desc = f"{about}\nSkills: {skills}\nStipend/salary: {pay or 'not listed'}" + (f"\nDuration: {dur}" if dur else "")
            out.append(_job("internshala", company, title, loc, link, desc, _ago(posted)))
        time.sleep(1.5)
    return out


# ---------------------------------------------------------------- Y Combinator startup jobs
def yc_jobs():
    out = []
    for page in CONFIG["india_sites"].get("yc_pages") or []:
        r = _get(f"https://www.ycombinator.com/jobs/role/{page}")
        if not r:
            continue
        m = re.search(r'data-page="([^"]+)"', r.text)
        if not m:
            continue
        try:
            posts = json.loads(html.unescape(m.group(1)))["props"].get("jobPostings") or []
        except (ValueError, KeyError):
            continue
        for p in posts:
            if "citizen" in (p.get("visa") or "").lower():
                continue  # "US citizen/visa only"
            desc = (f"{p.get('companyOneLiner') or ''}. {p.get('type') or ''} {p.get('prettyRole') or ''} "
                    f"{p.get('roleSpecificType') or ''}. Experience: {p.get('minExperience') or ''}. "
                    f"Salary: {p.get('salaryRange') or 'not listed'}. Visa: {p.get('visa') or ''}. "
                    f"Skills: {', '.join(p.get('skills') or [])}. YC batch {p.get('companyBatchName') or ''}.")
            out.append(_job("yc", p.get("companyName"), p.get("title"), p.get("location"),
                            urljoin("https://www.ycombinator.com", p.get("url") or ""), desc, ""))
    return out


# ---------------------------------------------------------------- Hacker News job stories (YC startups)
def hn_jobs():
    r = requests.get("https://hacker-news.firebaseio.com/v0/jobstories.json", timeout=TIMEOUT)
    r.raise_for_status()
    out = []
    for sid in r.json()[:40]:
        try:
            it = requests.get(f"https://hacker-news.firebaseio.com/v0/item/{sid}.json", timeout=TIMEOUT).json() or {}
        except (requests.RequestException, ValueError):
            continue
        title = it.get("title") or ""
        if not _kw_ok(title):
            continue
        m = re.match(r"(.+?)\s+\((?:YC [^)]+)\)\s+(?:is\s+)?(?:hiring|looking for)\s+(?:an?\s+)?(.+)", title, re.I)
        company, role = (m.group(1), m.group(2)) if m else (title.split(" ")[0], title)
        loc = "Remote" if "remote" in title.lower() else ""
        role = role.strip(" -–—:")
        out.append(_job("hn-jobs", company, role[:120], loc, it.get("url") or f"https://news.ycombinator.com/item?id={sid}",
                        f"{title}\n{it.get('text') or ''}", it.get("time")))
    return out


# ---------------------------------------------------------------- remote boards
def jobicy():
    out = []
    for tag in ("python", "machine-learning", "data-science", "ai"):
        r = requests.get("https://jobicy.com/api/v2/remote-jobs", params={"count": 50, "tag": tag}, headers=UA, timeout=TIMEOUT)
        if r.status_code != 200:
            continue
        for j in r.json().get("jobs") or []:
            if not _kw_ok(j.get("jobTitle")):
                continue
            loc = f"{j.get('jobGeo') or 'Anywhere'} (Remote)"
            desc = f"{j.get('jobExcerpt') or ''}\n{j.get('jobDescription') or ''}\nLevel: {j.get('jobLevel') or ''}"
            out.append(_job("jobicy", j.get("companyName"), j.get("jobTitle"), loc, j.get("url"), desc, j.get("pubDate")))
    return out


def weworkremotely():
    out = []
    for cat in ("remote-programming-jobs", "remote-back-end-programming-jobs", "remote-full-stack-programming-jobs"):
        r = requests.get(f"https://weworkremotely.com/categories/{cat}.rss", headers=UA, timeout=TIMEOUT)
        if r.status_code != 200:
            continue
        for it in ET.fromstring(r.content).iter("item"):
            full = it.findtext("title") or ""
            company, _, title = full.partition(":")
            if not _kw_ok(title or full):
                continue
            region = it.findtext("region") or "Anywhere"
            out.append(_job("weworkremotely", company, (title or full).strip(), f"{region} (Remote)", it.findtext("link"),
                            it.findtext("description"), it.findtext("pubDate")))
    return out


def workingnomads():
    r = requests.get("https://www.workingnomads.com/api/exposed_jobs/", headers=UA, timeout=TIMEOUT)
    r.raise_for_status()
    out = []
    for j in r.json():
        if not _kw_ok(j.get("title")):
            continue
        out.append(_job("workingnomads", j.get("company_name"), j.get("title"), f"{j.get('location') or 'Anywhere'} (Remote)",
                        j.get("url"), j.get("description"), j.get("pub_date")))
    return out


# ---------------------------------------------------------------- startup careers pages (schema.org JobPosting)
def _jsonld_postings(page_html):
    for raw in re.findall(r'<script[^>]+application/ld\+json[^>]*>([\s\S]*?)</script>', page_html, re.I):
        try:
            data = json.loads(raw.strip())
        except ValueError:
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            d = stack.pop()
            if isinstance(d, list):
                stack += d
            elif isinstance(d, dict):
                if d.get("@type") == "JobPosting":
                    yield d
                stack += [v for k, v in d.items() if k in ("@graph", "itemListElement", "item")]


def career_pages():
    out = []
    for page in CONFIG.get("career_pages") or []:
        r = _get(page)
        if not r:
            continue
        for d in _jsonld_postings(r.text):
            org = d.get("hiringOrganization") or {}
            locs = d.get("jobLocation") or []
            locs = locs if isinstance(locs, list) else [locs]
            where = ", ".join(filter(None, (((l.get("address") or {}).get("addressLocality") if isinstance(l, dict) else "")
                                            for l in locs)))
            if d.get("jobLocationType") == "TELECOMMUTE":
                where = f"{where} (Remote)" if where else "Remote"
            dom = urlparse(page).netloc.removeprefix("www.")
            out.append(_job("careers:" + dom, org.get("name") if isinstance(org, dict) else dom, d.get("title"), where,
                            d.get("url") or page, d.get("description"), d.get("datePosted"), domain=dom))
    return out


FETCHERS = {"unstop": unstop, "internshala": internshala, "yc": yc_jobs, "hn-jobs": hn_jobs, "jobicy": jobicy,
            "weworkremotely": weworkremotely, "workingnomads": workingnomads, "career_pages": career_pages}


def fetch_all():
    jobs = []
    for name, fn in FETCHERS.items():
        try:
            got = fn()
            log.info("%s: %d jobs", name, len(got))
            jobs.extend(got)
        except Exception as e:  # one site down never stops the run
            log.warning("%s failed: %s", name, e)
    return jobs
