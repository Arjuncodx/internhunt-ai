"""Companies you have applied to (or emailed), so the Companies and Startups lists move them to an Applied list and
show only companies you haven't approached yet.

An application is recorded when:
- the Autofill extension saw the company's site confirm your submission (the website passes it on),
- a confirmation email arrived in Gmail (pipeline.detect_applied),
- Gmail's Sent folder has an email from you to a startup's address (detect_startup_emails),
- you pressed "I applied" yourself,
- or the job on the Jobs page is already marked applied (matched by company name / website)."""
import json
import re
from datetime import timedelta

from .common import log, now_ist

SCHEMA = """CREATE TABLE IF NOT EXISTS applications (
  company_key TEXT, opening_id TEXT DEFAULT '', company TEXT DEFAULT '', title TEXT DEFAULT '', url TEXT DEFAULT '',
  how TEXT DEFAULT '', at TEXT DEFAULT '', PRIMARY KEY (company_key, opening_id));"""

HOW = {"extension": "their site confirmed your submission", "email": "a confirmation email arrived",
       "sent": "you emailed them from Gmail", "manual": "you marked it applied", "jobs": "marked applied on the Jobs page",
       "startup": "marked on the Startups page"}
_STOP = {"the", "and", "for", "pvt", "ltd", "private", "limited", "inc", "llp", "technologies", "technology",
         "solutions", "services", "india", "intern", "internship", "job", "jobs", "fresher", "apply", "careers", "com",
         "www", "http", "https", "role"}


def setup(con):
    con.executescript(SCHEMA)


def _toks(s):
    return {w for w in re.findall(r"[a-z0-9]{3,}", (s or "").lower()) if w not in _STOP}


def _page(u):
    u = re.sub(r"^https?://(www\.)?", "", (u or "").lower()).split("#")[0].split("?")[0]
    return u.rstrip("/")


def record(con, company_key, company="", opening_id="", title="", url="", how="manual"):
    """Remember one application. Returns True if it is new."""
    setup(con)
    cur = con.execute("""INSERT OR IGNORE INTO applications(company_key, opening_id, company, title, url, how, at)
                         VALUES(?,?,?,?,?,?,?)""", (company_key, opening_id or "", company or "", title or "", url or "",
                                                    how, now_ist().isoformat()))
    con.commit()
    if cur.rowcount:
        log.info("applied: %s - %s (%s)", company, title, how)
    return bool(cur.rowcount)


def find_opening(con, opening_id="", url="", title="", company=""):
    """The opening an application belongs to: same id, else same page, else the company named in the page title
    and most of the role's words. None if nothing fits well."""
    if opening_id:
        r = con.execute("SELECT * FROM openings WHERE id=?", (opening_id,)).fetchone()
        if r:
            return r
    k = _page(url)
    if k:
        for r in con.execute("SELECT * FROM openings WHERE url LIKE ?", (f"%{k.split('/', 1)[-1][-60:]}%",)):
            if _page(r["url"]) == k:
                return r
    words = _toks(f"{title} {company} {url}")
    if not words:
        return None
    best, best_s = None, 0.0
    for r in con.execute("SELECT * FROM openings WHERE closed_at=''"):
        c = _toks(r["company"])
        if not c or not c <= words:
            continue  # the company must be named
        t = _toks(r["title"])
        s = len(t & words) / max(1, len(t))
        if s > best_s:
            best, best_s = r, s
    return best if best_s >= 0.5 else None


def mark(con, opening_id="", url="", title="", company="", company_key="", how="manual"):
    """Record an application from what the website / extension knows. Returns {company_key, company, title} or None."""
    r = find_opening(con, opening_id, url, title, company)
    if r:
        record(con, r["company_key"], r["company"], r["id"], r["title"], r["url"], how)
        return {"company_key": r["company_key"], "company": r["company"], "title": r["title"]}
    if company_key:  # a company with no stored role (e.g. applied on its careers page)
        record(con, company_key, company, opening_id, title, url, how)
        return {"company_key": company_key, "company": company, "title": title}
    return None


def undo(con, company_key, opening_id=None):
    setup(con)
    if opening_id is None:
        con.execute("DELETE FROM applications WHERE company_key=?", (company_key,))
    else:
        con.execute("DELETE FROM applications WHERE company_key=? AND opening_id=?", (company_key, opening_id))
    con.commit()


def by_company(con):
    """{company_key: {"at", "how", "roles": [{"title", "at", "how", "url"}]}} for every company you approached:
    the applications table, jobs marked applied on the Jobs page (matched by company website or name), and startups
    marked emailed / applied / replied."""
    setup(con)
    out = {}

    def add(key, title, at, how, url=""):
        e = out.setdefault(key, {"at": at, "how": how, "roles": []})
        if at and (not e["at"] or at > e["at"]):
            e["at"], e["how"] = at, how
        if title and not any(x["title"] == title for x in e["roles"]):
            e["roles"].append({"title": title, "at": at, "how": how, "url": url})

    for r in con.execute("SELECT * FROM applications"):
        add(r["company_key"], r["title"], r["at"], HOW.get(r["how"], r["how"]), r["url"])
    # Jobs page: user_status applied / interview / offer / sent emails
    keys_by_dom, keys_by_name = {}, {}
    for r in con.execute("SELECT key, name, domain FROM companies WHERE status='tracked'"):
        if r["domain"]:
            keys_by_dom.setdefault(r["domain"], r["key"])
        if r["name"]:
            keys_by_name.setdefault(r["name"].strip().lower(), r["key"])
    for r in con.execute("""SELECT company, title, url, domain, COALESCE(sent_at, found_at) at FROM jobs
                            WHERE user_status IN ('applied','interview','offer') OR status IN ('sent','replied')"""):
        key = keys_by_dom.get((r["domain"] or "").removeprefix("www.")) or keys_by_name.get((r["company"] or "").strip().lower())
        if key:
            add(key, r["title"], r["at"] or "", HOW["jobs"], r["url"])
    if con.execute("SELECT 1 FROM sqlite_master WHERE name='startups'").fetchone():
        for r in con.execute("""SELECT key, company_key, user_state, user_at FROM startups
                                WHERE user_state IN ('emailed','applied','replied')"""):
            how = {"emailed": "you emailed them", "applied": "you applied", "replied": "they replied"}[r["user_state"]]
            add(r["company_key"] or r["key"], "", r["user_at"] or "", how)
            if r["company_key"] and r["company_key"] != r["key"]:
                add(r["key"], "", r["user_at"] or "", how)
    return out


def detect_startup_emails(con, limit=80):
    """Startups whose public address got an email from you (Gmail Sent): marked Emailed, so they move to the
    Applied list by themselves."""
    from . import mailer
    from .common import CONFIG
    if not con.execute("SELECT 1 FROM sqlite_master WHERE name='startups'").fetchone():
        return 0
    rows = con.execute("""SELECT key, name, emails FROM startups WHERE status='ok' AND emails!='[]'
                          AND COALESCE(user_state,'') IN ('', 'saved') ORDER BY (user_state='saved') DESC, read_at DESC
                          LIMIT ?""", (limit,)).fetchall()
    since = now_ist() - timedelta(days=60)
    items = []
    for r in rows:
        for e in json.loads(r["emails"] or "[]")[:3]:
            items.append((f"{r['key']}|{e['email']}", e["email"], since))
    if not items:
        return 0
    try:
        done = mailer.sent_to(CONFIG["accounts"][0], items)
    except Exception as e:
        log.warning("startup sent-mail check failed: %s", e)
        return 0
    keys = {d.split("|", 1)[0] for d in done}
    for k in keys:
        con.execute("UPDATE startups SET user_state='emailed', user_at=? WHERE key=?", (now_ist().isoformat(), k))
    con.commit()
    if keys:
        log.info("startups emailed from Gmail: %d", len(keys))
    return len(keys)
