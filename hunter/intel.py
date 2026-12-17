"""Company directory, every opening with its match score, and in-app notifications (for the website).

Openings come from the openings table (every opening the careers crawler saw, see openings.py) plus the
careers-page jobs already in the jobs table (so the directory works before the crawler has re-read a company).
Match scores (matching.py) are cached per opening and recomputed when your profile changes.
Companies judged course sellers, certificate-internship providers or staffing agencies (company_check) never appear."""
import json
import re
from datetime import datetime, timedelta
from functools import lru_cache

from . import candidate, company_check, filtering, matching, openings
from .common import now_ist

SCHEMA = """
CREATE TABLE IF NOT EXISTS match_cache (id TEXT PRIMARY KEY, version TEXT, score INTEGER, data TEXT);
CREATE TABLE IF NOT EXISTS notifications (
  id INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT UNIQUE, company TEXT, title TEXT, score INTEGER, band TEXT,
  experience TEXT, why TEXT, url TEXT, location TEXT, discovered_at TEXT, created_at TEXT,
  state TEXT DEFAULT 'new'                      -- new | read | saved | applied | dismissed
);
"""
JOB_OPEN = ("new", "scored", "queued", "ready", "manual", "approval", "needs_info")
BAD = ("course_seller", "certificate_internship", "staffing_agency")
NOTIFY_MIN = 75   # Strong or Excellent
FOCUS_MIN = 45    # below this a role is not your kind of work (its title is another field): never listed


def setup(con):
    con.executescript(SCHEMA)
    openings.setup(con)
    company_check.setup(con)
    cols = {r["name"] for r in con.execute("PRAGMA table_info(company_verdicts)")}
    for c in ("industry", "size"):
        if c not in cols:
            con.execute(f"ALTER TABLE company_verdicts ADD COLUMN {c} TEXT DEFAULT ''")


def _verdicts(con):
    return {r["key"]: dict(r) for r in con.execute("SELECT * FROM company_verdicts")}


def scores(con, rows, profile=None, ver=None):
    """{id: match dict} for rows (dicts with id, title, description, location, work_mode, kind); cached."""
    profile = profile or candidate.load()
    ver = ver or candidate.version()
    ids = [r["id"] for r in rows]
    cached = {}
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        for c in con.execute(f"SELECT id, version, data FROM match_cache WHERE id IN ({','.join('?' * len(part))})", part):
            if c["version"] == ver:
                cached[c["id"]] = json.loads(c["data"])
    todo = [r for r in rows if r["id"] not in cached]
    for n, r in enumerate(todo, 1):
        m = matching.match(r, profile)
        cached[r["id"]] = m
        con.execute("INSERT OR REPLACE INTO match_cache VALUES (?,?,?,?)", (r["id"], ver, m["score"], json.dumps(m)))
        if n % 200 == 0:
            con.commit()  # never hold the database for long: the crawler and startup reader write to it too
    con.commit()
    return cached


def _all_openings(con):
    """Open openings (openings table) + open careers-page jobs not in it yet. Dicts with company_key."""
    rows = {r["id"]: dict(r) for r in con.execute("SELECT * FROM openings WHERE closed_at=''")}
    # careers-page jobs: link them to their company row by name
    keys = {}
    for c in con.execute("SELECT key, lower(name) n FROM companies WHERE status='tracked'"):
        keys.setdefault(c["n"], c["key"])
    for j in con.execute(f"""SELECT id, company, title, location, url, description, work_mode, kind, posted_at, found_at
                             FROM jobs WHERE source LIKE 'careers:%' AND status IN ({','.join('?' * len(JOB_OPEN))})""", JOB_OPEN):
        if j["id"] in rows:
            continue
        k = keys.get((j["company"] or "").lower())
        if k:
            d = dict(j)
            d.update(company_key=k, department="", first_seen=j["found_at"], last_seen=j["found_at"], closed_at="")
            rows[j["id"]] = d
    return list(rows.values())


@lru_cache(maxsize=20000)  # the same few thousand locations repeat across ~300k openings
def in_india(location, strict=False):
    """True for a role located in India. strict (company of unknown country): the location must name India or an
    Indian place; a bare "Remote" doesn't count. Not strict (Indian company): anything not abroad counts."""
    loc = location or ""
    if matching.INDIA.search(loc) or matching.SOUTH.search(loc):
        return True
    if filtering.SOUTH_CODES.search(loc) and not strict:  # "TN" is Tamil Nadu only at an Indian company
        return True
    if matching.FOREIGN.search(loc):
        return False
    return not strict


def _region(city, country, india):
    from .common import CONFIG
    words = [w.lower() for w in CONFIG["locations"]["south_india_words"]]
    c = (city or "").lower()
    if c and any(w in c for w in words):
        return "south"
    return "india" if (country or "").lower() == "india" or india else "other"


def _no_fee(o):
    """False for a role that asks you to pay (training / registration / certificate fee). Only this strict rule here:
    these roles come from employers' own job boards, where the course-company guesses misfire ("module", "learning")."""
    from . import filtering
    return not filtering.asks_to_pay(f"{o.get('title') or ''}\n{(o.get('description') or '')[:8000]}")


def _bad_name(name):
    from . import filtering
    clean = filtering._REAL_LEARNING.sub("", name or "")
    return bool(filtering.STAFFING_BRANDS.search(name or "") or filtering.COURSE_COMPANY.search(clean)
                or filtering.blocked_company(name or ""))


def company_size(fact, openings_total, verdict_size=""):
    """('large' | 'mid' | 'small', why) from facts we can show: employees or a stock listing (Wikidata), the size an
    earlier company check found, or else how many roles it has open everywhere (a hiring-volume hint, said so)."""
    fact = fact or {}
    emp = fact.get("employees") or 0
    if emp >= 1000:
        return "large", f"{emp:,} employees (Wikidata)"
    if fact.get("listed"):
        return "large", "listed on a stock exchange (Wikidata)"
    if emp >= 200:
        return "mid", f"{emp:,} employees (Wikidata)"
    if verdict_size in ("1000+",):
        return "large", "1000+ employees (company check)"
    if verdict_size in ("201-1000",):
        return "mid", "201-1000 employees (company check)"
    if openings_total >= 100:
        return "large", f"{openings_total} roles open worldwide"
    if openings_total >= 20:
        return "mid", f"{openings_total} roles open worldwide"
    return "small", f"{openings_total} role{'s' if openings_total != 1 else ''} open" if openings_total else "size unknown"


_OTHER_FIELD = re.compile(
    r"\b(?:mechanical|civil|electrical|chemical|production|quality|mining|metallurg\w*|automobile|textile|biotech\w*|pharma\w*|"
    r"nurs\w*|medical|clinical|lab(?:oratory)? technician|ward|sales|marketing|talent|recruit\w*|human resources|hr|"
    r"finance|accounts?|accounting|audit|tax|teacher|faculty|legal|compliance|customer (?:support|service)|"
    r"operations? (?:associate|executive)|service operations?|content writ\w*|copywrit\w*|graphic|videograph\w*|"
    r"installer|technician|food technology|founders?'? office|professor|lecturer|electronics|equipment|semicon\w*|data entry|market research|affiliate|proposal)\b", re.I)


def clean_title(t):
    """'&amp;' -> '&', and the broken dash some sites send ('â€”' read wrongly) -> ' - '."""
    import html as _h
    t = _h.unescape(t or "")
    t = re.sub(r"\s*(?:�[-]*|â€[“”™]|[–—])\s*", " - ", t)
    return re.sub(r"\s{2,}", " ", t).strip(" -")


def in_focus(m, title=""):
    """Your kind of work: the TITLE names a field you want or a close relative (AI / ML / data / software, and
    DevOps / QA / frontend next to software), it is not another field's title (mechanical, sales, HR, nursing...),
    and it scores at least FOCUS_MIN."""
    if m["score"] < FOCUS_MIN or (title and _OTHER_FIELD.search(title)):
        return False
    fam = matching.families(title) if title else []
    if title and not fam:
        return False
    want = set(candidate.load().get("role_families") or [])
    return (not fam or fam[0] in want or bool(want & matching.RELATED.get(fam[0], set()))) and m["parts"]["role"][0] >= 15


_CACHE = {"at": 0.0, "ver": "", "data": None}
CACHE_SECONDS = 300


def directory_cached(con, fresh=False):
    """directory(), kept in memory for 5 minutes (it is rebuilt after every crawl anyway)."""
    import time
    ver = candidate.version()
    c = _CACHE
    if not fresh and c["data"] is not None and c["ver"] == ver and time.time() - c["at"] < CACHE_SECONDS:
        return c["data"]
    data = directory(con)
    _CACHE.update(at=time.time(), ver=ver, data=data)
    return data


def directory(con):
    """Companies with openings: {companies: [...], openings: [...], profile_version, generated_at}."""
    setup(con)
    prof, ver = candidate.load(), candidate.version()
    verdicts = _verdicts(con)
    rows = con.execute("""SELECT key, name, domain, website, origin, city, country, careers_url, ats, status, last_checked,
                                 next_check, last_result, openings, relevant, india, fails FROM companies
                          WHERE status='tracked' AND (openings > 0 OR key IN (SELECT DISTINCT company_key FROM openings
                                                                             WHERE closed_at=''))""").fetchall()
    # startups have their own page: never repeated here
    startup_keys = set()
    if con.execute("SELECT 1 FROM sqlite_master WHERE name='startups'").fetchone():
        startup_keys = {k for (k,) in con.execute("SELECT company_key FROM startups")}
    rows = [r for r in rows if r["key"] not in startup_keys and not (r["origin"] or "").startswith("startup:")]
    facts = {}
    if con.execute("SELECT 1 FROM sqlite_master WHERE name='company_facts'").fetchone():
        facts = {r["key"]: dict(r) for r in con.execute("SELECT * FROM company_facts")}
    from . import applied as _applied
    done = _applied.by_company(con)
    names = {r["key"]: r["name"] for r in rows}
    indian_co = {r["key"]: (r["country"] or "").lower() == "india" for r in rows}
    # India only, decided before scoring: roles abroad are never shown, so they are never scored either
    # fresher / intern roles from the last 30 days only: senior roles, roles asking 1+ years and old postings are
    # never shown (matching.fresher_level / matching.recent)
    ops = [o for o in _all_openings(con) if o["company_key"] in indian_co
           and in_india(o.get("location"), strict=not indian_co[o["company_key"]])
           and matching.recent(o) and matching.fresher_level(o)[0] and _no_fee(o)]
    for o in ops:
        o["kind"] = o.get("kind") or ""
    sc = scores(con, ops, prof, ver)
    # your field only: roles of an unrelated kind (sales, HR, accounts, nursing...) score 40 or less and are dropped
    ops = [o for o in ops if in_focus(sc[o["id"]], o.get("title") or "")]
    week = (now_ist() - timedelta(days=7)).isoformat()
    new_since = (now_ist() - timedelta(days=3)).isoformat()
    by_co = {}
    for o in ops:
        by_co.setdefault(o["company_key"], []).append(o)
    companies, out_ops = [], []
    for r in rows:
        v = verdicts.get(company_check.key(r["name"] or ""))
        if v and v["verdict"] in BAD:
            continue  # course seller / certificate mill / staffing agency: never shown
        if _bad_name(r["name"] or r["domain"] or ""):
            continue
        indian = (r["country"] or "").lower() == "india"
        # India only: roles abroad are dropped; a company of unknown country needs a role that says India
        mine = by_co.get(r["key"], [])
        if not mine and not done.get(r["key"]):
            continue  # no fresher / intern role from the last 30 days: not shown (unless you applied there)
        ms = [sc[o["id"]]["score"] for o in mine]
        size, size_why = company_size(facts.get(r["key"]), r["openings"] or 0, (v or {}).get("size") or "")
        companies.append({
            "key": r["key"], "name": r["name"] or r["domain"] or r["key"], "domain": r["domain"], "website": r["website"],
            "city": r["city"], "region": _region(r["city"], r["country"], r["india"]), "careers_url": r["careers_url"],
            "board": r["ats"], "source": r["origin"], "last_checked": r["last_checked"], "next_check": r["next_check"],
            "last_result": r["last_result"], "fails": r["fails"],
            "openings": len(mine), "stored": len(mine),
            "matches": sum(1 for s in ms if s >= 60), "strong": sum(1 for s in ms if s >= 75), "best": max(ms) if ms else 0,
            "new_week": sum(1 for o in mine if (o.get("first_seen") or "") >= week),
            # new company: its first role for you showed up in the last 3 days, or a job site showed it hiring now
            "new_co": bool(mine and min((o.get("first_seen") or "9") for o in mine) >= new_since)
                      or ("hiring_at" in r.keys() and (r["hiring_at"] or "") >= new_since and bool(mine)),
            "verified": v["verdict"] if v else "", "verify_reason": v["reason"] if v else "",
            "industry": (v or {}).get("industry") or "", "size": size, "size_why": size_why,
            "employees": (facts.get(r["key"]) or {}).get("employees") or 0,
            "listed": bool((facts.get(r["key"]) or {}).get("listed")), "total_openings": r["openings"] or 0,
            "applied": done.get(r["key"]),
        })
        for o in mine:
            m = sc[o["id"]]
            out_ops.append({  # compact: the full breakdown loads when a role is opened (/api/openings/{id})
                "id": o["id"], "company_key": r["key"], "title": clean_title(o["title"]), "location": o["location"], "url": o["url"],
                "department": o.get("department") or "", "work_mode": o.get("work_mode") or "", "kind": o.get("kind") or "",
                "posted_at": (o.get("posted_at") or "")[:10], "first_seen": (o.get("first_seen") or "")[:16],
                "last_seen": (o.get("last_seen") or "")[:16], "score": m["score"], "band": m["band"],
                "matched": m["matched"][:5], "missing": m["missing"][:4], "exp_ok": m["exp_ok"],
                "exp": m["parts"]["experience"][2],
            })
    closed = [dict(r) for r in con.execute("""SELECT id, company_key, company, title, closed_at FROM openings
                                              WHERE closed_at >= ? ORDER BY closed_at DESC LIMIT 100""",
                                           ((now_ist() - timedelta(days=14)).isoformat(),))]
    return {"companies": companies, "openings": out_ops, "closed": closed, "profile_version": ver,
            "generated_at": now_ist().isoformat()}


def opening_detail(con, oid):
    setup(con)
    r = con.execute("SELECT * FROM openings WHERE id=?", (oid,)).fetchone()
    if not r:
        r = con.execute("SELECT id, company, title, location, url, description, work_mode, kind, posted_at FROM jobs WHERE id=?",
                        (oid,)).fetchone()
    if not r:
        return None
    d = dict(r)
    d["kind"] = d.get("kind") or ""
    d["match"] = scores(con, [d])[oid]
    d["description"] = (d.get("description") or "")[:3000]
    return d


# ---------------------------------------------------------------- notifications
def make_notifications(con):
    """New in-app notifications: open jobs from checked employers that match your profile Strong or better and are
    open to freshers. Each job is announced once. Returns how many were added."""
    setup(con)
    ok = company_check.shown(con)
    # unread ones that no longer qualify (rules or your profile changed, company blocked) are withdrawn
    unread = [dict(r) for r in con.execute("""SELECT n.id nid, j.id, j.title, j.description, j.location, j.work_mode, j.kind, j.company
                                              FROM notifications n JOIN jobs j ON j.id = n.job_id WHERE n.state='new'""")]
    if unread:
        sc = scores(con, unread)
        for r in unread:
            m = sc[r["id"]]
            if m["score"] < NOTIFY_MIN or not m["exp_ok"] or company_check.key(r["company"]) not in ok or _bad_name(r["company"]):
                con.execute("DELETE FROM notifications WHERE id=?", (r["nid"],))
            else:
                con.execute("UPDATE notifications SET score=?, band=? WHERE id=?", (m["score"], m["band"], r["nid"]))
    known = {r["job_id"] for r in con.execute("SELECT job_id FROM notifications")}
    rows = [dict(r) for r in con.execute(f"""SELECT id, company, title, location, url, description, work_mode, kind,
                                                    found_at, reason, score AS ai FROM jobs
                                             WHERE status IN ({','.join('?' * len(JOB_OPEN))})
                                             AND COALESCE(user_status,'') NOT IN ('hidden','applied')""", JOB_OPEN)]
    rows = [r for r in rows if r["id"] not in known and company_check.key(r["company"]) in ok and not _bad_name(r["company"])]
    sc = scores(con, rows)
    n = 0
    for r in rows:
        m = sc[r["id"]]
        if m["score"] < NOTIFY_MIN or not m["exp_ok"]:
            continue
        why = (f"You have {', '.join(m['matched'][:4])}" if m["matched"] else m["parts"]["role"][2].capitalize())
        if m["missing"]:
            why += f"; it also asks for {', '.join(m['missing'][:3])}"
        con.execute("""INSERT OR IGNORE INTO notifications (job_id, company, title, score, band, experience, why, url, location,
                       discovered_at, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (r["id"], r["company"], r["title"], m["score"], m["band"], m["parts"]["experience"][2], why, r["url"],
                     r["location"], r["found_at"], now_ist().isoformat()))
        n += 1
    con.commit()
    return n


def notifications(con, limit=200):
    setup(con)
    return [dict(r) for r in con.execute("SELECT * FROM notifications ORDER BY id DESC LIMIT ?", (limit,))]


def set_state(con, nid, state):
    if state not in ("new", "read", "saved", "applied", "dismissed"):
        raise ValueError("unknown state")
    setup(con)
    if nid == "all":
        con.execute("UPDATE notifications SET state='read' WHERE state='new'")
    else:
        con.execute("UPDATE notifications SET state=? WHERE id=?", (state, int(nid)))
    con.commit()
