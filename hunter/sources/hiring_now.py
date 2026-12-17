"""Companies hiring freshers right now: every company that LinkedIn, Internshala, Naukri, Indeed, Unstop, Telegram,
Google Jobs or a "we are hiring" post showed with a genuine opening in the last 30 days goes to the front of the
careers crawler, so its own careers page (often with more roles than the one posting) is read this hour.

For each such company:
  - known to the crawler (same website, or the same name)  -> marked hiring_at = now, checked in this run
  - website known from the posting (company site, HR email) -> added, then checked in this run
  - name only -> its website is looked up: <name>.com / .in / .co.in / .ai / .io / .tech, kept only when the
    site's own title or name says it is that company (parked domains and look-alikes are dropped). Nothing else is
    guessed, and a name that could not be matched is not tried again for 30 days.
Only postings that passed every filter (no course sellers, no pay-to-intern, no scams, fresher level, South India
or remote) count: rejected postings never pull a company in."""
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from ..common import log, now_ist
from ..db import meta_get, meta_set
from . import polite
from .discover_companies import add_site, domain_of

# hosts that are job sites / mail / link services, never the hiring company's own website
_NOT_COMPANY = re.compile(r"(?:^|\.)(?:gmail|googlemail|yahoo|outlook|hotmail|live|rediffmail|rediff|icloud|proton|protonmail|"
                          r"zoho|aol|yandex|mail|internshala|linkedin|naukri|naukrigulf|indeed|unstop|glassdoor|foundit|"
                          r"monster|shine|timesjobs|apna|workindia|cutshort|instahyre|hirist|wellfound|angel|angellist|"
                          r"telegram|t|google|forms|gle|bit|tinyurl|lnkd|jobs|careers|jooble|adzuna|jobrapido|jobleads|"
                          r"simplyhired|ziprecruiter|remotive|remoteok|himalayas|jobicy|arbeitnow|weworkremotely|"
                          r"freshersworld|freshersnow|naukri|github|notion|typeform|wix|wordpress|blogspot|medium)\.[a-z.]+$", re.I)
_SUFFIX = re.compile(r"\b(private|pvt|ltd|limited|llp|llc|inc|corp(oration)?|co|company|opc|\(opc\)|india|"
                     r"technologies|technology|tech|solutions|labs?|software|systems|services|infotech|consulting|"
                     r"global|group|ventures|innovations?|digital|it)\b\.?", re.I)
_PARKED = re.compile(r"domain (is )?for sale|buy this domain|parked (free|domain)|this domain (may be|is) for sale|"
                     r"godaddy|sedo|dan\.com|hugedomains|afternic|domain name is registered|coming soon", re.I)
_NO_NAME = re.compile(r"^\W*(confidential|stealth|undisclosed|our client|client of|a client|hiring|company|startup|"
                      r"mnc|leading|reputed|top|various|multiple|n/?a|unknown|private)\b", re.I)
_TLDS = (".com", ".in", ".co.in", ".ai", ".io", ".tech")
_STATUSES_OK = ("new", "scored", "queued", "ready", "manual", "approval", "needs_info", "sent", "expired", "closed")


def _norm(name):
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def _stem(name):
    """'Acme Labs Pvt Ltd' -> 'acme' (core words joined), 'Zeta Technologies' -> 'zeta'."""
    core = _SUFFIX.sub(" ", re.sub(r"&", " and ", (name or "").lower()))
    return re.sub(r"[^a-z0-9]", "", core)


def own_domain(job):
    """The company's own website from the posting: its domain field, else its HR email's domain."""
    for d in (job.get("domain") or "", (job.get("contact_email") or "").split("@")[-1] if "@" in (job.get("contact_email") or "") else ""):
        d = domain_of(d)
        if d and "." in d and not _NOT_COMPANY.search(d):
            return d
    return ""


def candidates(name):
    """Website guesses for a company name, most likely first (at most 8)."""
    full = _norm(name)
    stem = _stem(name)
    words = [w for w in re.findall(r"[a-z0-9]+", _SUFFIX.sub(" ", (name or "").lower())) if len(w) >= 2]
    bases = []
    for b in (stem, full, "".join(words), "-".join(words) if len(words) > 1 else "",
              stem + "tech" if stem and len(stem) <= 10 else ""):
        if b and 3 <= len(b) <= 30 and b not in bases:
            bases.append(b)
    out = []
    for b in bases[:3]:
        for t in _TLDS:
            out.append(b + t)
    return out[:8] if len(bases) > 1 else out[:6]


def _title_of(html):
    t = re.search(r"<title[^>]*>([\s\S]{0,300}?)</title>", html or "", re.I)
    og = re.search(r"<meta[^>]+property=[\"']og:site_name[\"'][^>]+content=[\"']([^\"']{1,120})", html or "", re.I)
    return f"{t.group(1) if t else ''} {og.group(1) if og else ''}"


def is_their_site(name, html):
    """The page's own title / site name carries the company name (not a parked or look-alike domain)."""
    if not html or _PARKED.search(html[:20000]):
        return False
    title = _norm(_title_of(html))
    stem, full = _stem(name), _norm(name)
    if not title:
        return False
    if full and len(full) >= 4 and full in title:
        return True
    return bool(stem and len(stem) >= 4 and stem in title)


def find_website(name):
    """https://<domain> whose home page names this company, or ''."""
    for host in candidates(name):
        r = polite.get(f"https://{host}/")
        if r is None:
            continue
        final = domain_of(r.url)
        if _NOT_COMPANY.search(final):
            continue
        if is_their_site(name, r.text[:300000]):
            return f"https://{final}"
    return ""


def _hiring_jobs(con, days=30):
    since = (now_ist() - timedelta(days=days)).isoformat()
    q = f"""SELECT company, domain, contact_email, location, source, found_at FROM jobs
            WHERE source NOT LIKE 'careers:%' AND found_at >= ? AND COALESCE(company,'') <> ''
              AND status IN ({','.join('?' * len(_STATUSES_OK))}) ORDER BY found_at DESC"""
    return [dict(r) for r in con.execute(q, (since, *_STATUSES_OK))]


def _mark(con, key, when):
    """Hiring now: this company's careers page is read in this run (unless it was read in the last 6 hours)."""
    recent = (now_ist() - timedelta(hours=6)).isoformat()
    con.execute("""UPDATE companies SET hiring_at=MAX(COALESCE(hiring_at,''), ?),
                   next_check=CASE WHEN COALESCE(last_checked,'') < ? THEN '' ELSE next_check END,
                   status=CASE WHEN status IN ('no_careers','dead') THEN 'new' ELSE status END, fails=0
                   WHERE key=?""", (when, recent, key))


def run(con, minutes=3.0, lookups=40):
    """Mark / add every company hiring freshers now. Returns counts. Never raises."""
    deadline = time.time() + 60 * minutes
    out = {"companies": 0, "marked": 0, "added": 0, "looked_up": 0, "found_site": 0}
    try:
        jobs = _hiring_jobs(con)
    except Exception as e:
        log.warning("hiring now: reading jobs failed: %s", e)
        return out
    by_co = {}
    for j in jobs:
        if _NO_NAME.search(j["company"]):
            continue
        k = _stem(j["company"]) or _norm(j["company"])
        if len(k) >= 3:
            by_co.setdefault(k, j)
    out["companies"] = len(by_co)
    names = {}
    for r in con.execute("SELECT key, name, domain FROM companies WHERE status NOT IN ('merged')"):
        s = _stem(r["name"])
        if s and len(s) >= 3:
            names.setdefault(s, r["key"])
    tried = json.loads(meta_get(con, "hiring_lookups") or "{}")
    month_ago = time.time() - 30 * 86400
    tried = {k: v for k, v in tried.items() if v > month_ago}
    need_lookup = []
    for stem, j in by_co.items():
        when = j["found_at"]
        dom = own_domain(j)
        key = None
        if dom:
            row = con.execute("SELECT key FROM companies WHERE domain=? AND status<>'merged' LIMIT 1", (dom,)).fetchone()
            if row:
                key = row["key"]
            elif add_site(con, f"https://{dom}", j["company"], f"hiring:{j['source'].split(':')[0]}", _city(j), "India"):
                key = f"site:{dom}"
                out["added"] += 1
        if not key:
            key = names.get(stem)
        if key:
            _mark(con, key, when)
            out["marked"] += 1
        elif stem not in tried:
            need_lookup.append((stem, j))
    con.commit()
    # websites for names only (parallel: every guess is a different site), within the time budget
    need_lookup = need_lookup[:lookups]
    if need_lookup and time.time() < deadline:
        with ThreadPoolExecutor(max_workers=12) as pool:
            found = list(pool.map(lambda sj: (sj, find_website(sj[1]["company"]) if time.time() < deadline else None),
                                  need_lookup))
        for (stem, j), site in found:
            if site is None:
                continue  # out of time: tried again next run
            out["looked_up"] += 1
            tried[stem] = time.time()
            if not site:
                continue
            out["found_site"] += 1
            if add_site(con, site, j["company"], f"hiring:{j['source'].split(':')[0]}", _city(j), "India"):
                out["added"] += 1
            row = con.execute("SELECT key FROM companies WHERE domain=? AND status<>'merged' LIMIT 1",
                              (domain_of(site),)).fetchone()
            if row:
                _mark(con, row["key"], j["found_at"])
                out["marked"] += 1
    meta_set(con, "hiring_lookups", json.dumps(tried))
    con.commit()
    log.info("hiring now: %s", out)
    return out


def _city(j):
    loc = (j.get("location") or "").split(",")[0].strip()
    return "" if re.search(r"remote|anywhere|india$|work from home", loc, re.I) else loc[:60]
