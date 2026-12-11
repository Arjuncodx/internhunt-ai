"""Every opening on every watched company's careers page or job board, not only the ones in your roles.

The careers crawler calls record() each time it reads a company:
  - openings seen for the first time get first_seen;
  - openings seen again get last_seen (= verified live at that time) and their details refreshed;
  - openings that were open but are no longer listed get closed_at;
  - an unchanged page ("304 / same hash") re-verifies every open opening without re-reading it.
If the page can't be read, nothing changes: the openings keep their old last_seen, so the website can show
"not verified since <date>" instead of pretending they are live."""
import re

from datetime import timedelta

from .common import now_ist
from .filtering import not_a_job, site_title_ok

SCHEMA = """
CREATE TABLE IF NOT EXISTS openings (
  id TEXT PRIMARY KEY,               -- same id as the jobs table uses for this posting
  company_key TEXT, company TEXT, title TEXT, location TEXT, url TEXT, department TEXT,
  description TEXT, work_mode TEXT, kind TEXT, posted_at TEXT,
  first_seen TEXT, last_seen TEXT, closed_at TEXT DEFAULT '', updated_at TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS openings_company ON openings(company_key, closed_at);
CREATE INDEX IF NOT EXISTS openings_seen ON openings(first_seen);
"""


def setup(con):
    con.executescript(SCHEMA)


def _mode(j):
    loc = f"{j.get('location') or ''} {j.get('work_mode') or ''}".lower()
    if re.search(r"remote|work from home|anywhere", loc):
        return "remote"
    return "hybrid" if "hybrid" in loc else "onsite"


DESC_MAX = 3000      # characters of a description kept (the skills and requirements come early)
CLOSED_DAYS = 30     # closed openings are forgotten after this


def _keep_desc(j):
    """Only roles that could be yours keep their description (title in your roles, in India): the full text of
    every opening at every company made the saved data too big for GitHub (over 100 MB)."""
    from . import filtering, intel
    return bool(filtering.title_ok(j.get("title") or "")[0]) and intel.in_india(j.get("location") or "")


def prune(con):
    """Keep the database small: drop long-closed openings, keep descriptions only where they matter
    (your kind of role, in India, matching 40%+), and forget match results of openings that are gone."""
    setup(con)
    articles = [r["id"] for r in con.execute("SELECT id, title FROM openings") if not_a_job(r["title"])]
    for i in range(0, len(articles), 500):
        part = articles[i:i + 500]
        con.execute(f"DELETE FROM openings WHERE id IN ({','.join('?' * len(part))})", part)
    cut = (now_ist() - timedelta(days=CLOSED_DAYS)).isoformat()
    gone = con.execute("DELETE FROM openings WHERE closed_at!='' AND closed_at<?", (cut,)).rowcount
    con.execute("UPDATE openings SET description=substr(description, 1, ?) WHERE length(description)>?", (DESC_MAX, DESC_MAX))
    has_match = con.execute("SELECT 1 FROM sqlite_master WHERE name='match_cache'").fetchone()
    low = {r[0] for r in con.execute("SELECT id FROM match_cache WHERE score<40")} if has_match else set()
    blank = [r["id"] for r in con.execute("SELECT id, title, location FROM openings WHERE description!=''")
             if r["id"] in low or not _keep_desc(dict(r))]
    for i in range(0, len(blank), 500):
        part = blank[i:i + 500]
        con.execute(f"UPDATE openings SET description='' WHERE id IN ({','.join('?' * len(part))})", part)
    if has_match:
        con.execute("DELETE FROM match_cache WHERE id NOT IN (SELECT id FROM openings) AND id NOT IN (SELECT id FROM jobs)")
    con.commit()
    return {"not_jobs_removed": len(articles), "closed_removed": gone, "descriptions_cleared": len(blank)}


def record(con, company_key, company, jobs, unchanged=False):
    """Store one company's current openings. Returns (new, closed)."""
    setup(con)
    now = now_ist().isoformat()
    if unchanged:
        con.execute("UPDATE openings SET last_seen=? WHERE company_key=? AND closed_at=''", (now, company_key))
        return 0, 0
    from .filtering import course_like, job_kind
    if company_key.startswith("site:") and sum(1 for j in jobs or [] if course_like(j.get("title"))) >= 2:
        # a course catalogue / education portal (its "careers" section lists certifications and colleges): none of
        # its links are openings, including the ones titled like jobs ("Data Scientist" = a career guide)
        jobs = []
    seen, new = set(), 0
    old = {r["id"]: r for r in con.execute("SELECT id, title, location, description, closed_at FROM openings WHERE company_key=?",
                                           (company_key,))}
    for j in jobs or []:
        jid = j.get("id")
        if not jid or jid in seen or not_a_job(j.get("title")) or (company_key.startswith("site:") and not site_title_ok(j.get("title"))):
            continue  # blog posts, result notices, "join our talent community" forms are not openings
        seen.add(jid)
        full = j.get("description") or ""
        desc = full[:DESC_MAX] if _keep_desc(j) else ""
        row = (j.get("company") or company, j.get("title") or "", j.get("location") or "", j.get("url") or "",
               j.get("department") or "", desc, _mode(j), job_kind(j.get("title") or "", full), j.get("posted_at") or "")
        o = old.get(jid)
        if o is None:
            # the same opening already stored under another company record (one board listed twice): it keeps
            # its first source; this sighting only confirms it is still open
            cur = con.execute("""INSERT INTO openings (id, company_key, company, title, location, url, department, description,
                           work_mode, kind, posted_at, first_seen, last_seen) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                           ON CONFLICT(id) DO UPDATE SET last_seen=excluded.last_seen, closed_at=''""",
                              (jid, company_key, *row, now, now))
            new += 1 if cur.rowcount and not con.execute("SELECT 1 FROM openings WHERE id=? AND company_key!=?",
                                                         (jid, company_key)).fetchone() else 0
        else:
            changed = (o["title"], o["location"]) != (row[1], row[2]) or (desc and desc != (o["description"] or ""))
            con.execute("""UPDATE openings SET company=?, title=?, location=?, url=?, department=?,
                           description=CASE WHEN ?='' THEN description ELSE ? END, work_mode=?, kind=?,
                           posted_at=CASE WHEN ?='' THEN posted_at ELSE ? END, last_seen=?, closed_at='',
                           updated_at=CASE WHEN ? THEN ? ELSE updated_at END WHERE id=?""",
                        (row[0], row[1], row[2], row[3], row[4], desc, desc, row[6], row[7], row[8], row[8], now,
                         1 if changed and o["closed_at"] == "" else 0, now, jid))
    gone = [i for i, o in old.items() if o["closed_at"] == "" and i not in seen]
    for i in gone:
        con.execute("UPDATE openings SET closed_at=? WHERE id=?", (now, i))
    return new, len(gone)


def for_company(con, company_key, include_closed=False):
    setup(con)
    q = "SELECT * FROM openings WHERE company_key=?" + ("" if include_closed else " AND closed_at=''")
    return [dict(r) for r in con.execute(q + " ORDER BY first_seen DESC", (company_key,))]
