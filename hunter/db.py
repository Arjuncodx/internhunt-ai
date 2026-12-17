import sqlite3

from .common import DATA

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY,
  source TEXT, company TEXT, title TEXT, location TEXT, url TEXT,
  description TEXT, posted_at TEXT, found_at TEXT,
  score INTEGER, reason TEXT, pay TEXT, rounds TEXT, track TEXT,
  domain TEXT, contact_email TEXT, nkey TEXT, region TEXT,
  account TEXT, pack_dir TEXT, angle TEXT, gaps TEXT,
  status TEXT DEFAULT 'new',  -- new|rejected|expired|scored|queued|ready|approval|needs_info|manual|sent|replied|bounced|closed
  note TEXT
);
CREATE TABLE IF NOT EXISTS emails (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id TEXT, account TEXT, to_addr TEXT, subject TEXT, body TEXT,
  resume_file TEXT, kind TEXT, preview INTEGER DEFAULT 0,
  sent_at TEXT, day TEXT, message_id TEXT
);
CREATE TABLE IF NOT EXISTS replies (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  job_id TEXT, account TEXT, from_addr TEXT, received_at TEXT,
  subject TEXT, snippet TEXT, summary TEXT, kind TEXT, msg_key TEXT UNIQUE
);
CREATE TABLE IF NOT EXISTS events (            -- activity log shown day by day in the web app
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  at TEXT, day TEXT, kind TEXT, text TEXT, job_id TEXT
);
CREATE INDEX IF NOT EXISTS events_day ON events(day);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS companies (         -- every company whose careers page the crawler watches
  key TEXT PRIMARY KEY,                        -- 'keka:acme' for a job-board slug, 'site:acme.com' for a website
  name TEXT, domain TEXT, website TEXT,
  origin TEXT,                                 -- where we learned about it: yc, wikidata, commoncrawl:keka, companies.yaml...
  city TEXT, country TEXT,
  careers_url TEXT DEFAULT '', ats TEXT DEFAULT '', ats_slug TEXT DEFAULT '',
  status TEXT DEFAULT 'new',                   -- new|tracked|no_careers|blocked|dead
  added_at TEXT, last_checked TEXT DEFAULT '', next_check TEXT DEFAULT '',
  last_result TEXT DEFAULT '',                 -- e.g. '12 openings, 2 in your roles' or 'HTTP error'
  openings INTEGER DEFAULT 0, relevant INTEGER DEFAULT 0, relevant_ever INTEGER DEFAULT 0,
  india INTEGER DEFAULT 0,                     -- 1 once any opening was in India / remote
  fails INTEGER DEFAULT 0, etag TEXT DEFAULT '', last_modified TEXT DEFAULT '', page_hash TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS companies_due ON companies(status, next_check);
CREATE INDEX IF NOT EXISTS companies_domain ON companies(domain);
"""


def connect():
    DATA.mkdir(exist_ok=True)
    con = sqlite3.connect(DATA / "hunter.db", timeout=120)  # several jobs (web, crawler, startup reader) share it
    con.execute("PRAGMA journal_mode=WAL")  # readers never wait for a writer
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    cols = {r["name"] for r in con.execute("PRAGMA table_info(jobs)")}
    if "score_version" not in cols:  # scoring rules version; existing rows count as version 1
        con.execute("ALTER TABLE jobs ADD COLUMN score_version INTEGER DEFAULT 1")
    if "scored_at" not in cols:
        con.execute("ALTER TABLE jobs ADD COLUMN scored_at TEXT DEFAULT ''")
    for col in ("kind", "competition", "comp_why", "company_type", "work_mode", "summary", "user_status", "user_note",
                "packed_at", "needs_info", "sent_at", "vault_dir", "draft_id", "drafted_at", "notified_at", "duration"):
        if col not in cols:  # user_status = saved|applied|interview|offer|rejected|hidden
            con.execute(f"ALTER TABLE jobs ADD COLUMN {col} TEXT DEFAULT ''")
    if "applicants" not in cols:
        con.execute("ALTER TABLE jobs ADD COLUMN applicants INTEGER")
    ccols = {r["name"] for r in con.execute("PRAGMA table_info(companies)")}
    if "hiring_at" not in ccols:  # last time a job board / Telegram / Internshala showed this company hiring freshers
        con.execute("ALTER TABLE companies ADD COLUMN hiring_at TEXT DEFAULT ''")
    con.commit()
    return con


def meta_get(con, key, default=None):
    r = con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return r["value"] if r else default


def meta_set(con, key, value):
    con.execute("INSERT INTO meta(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, str(value)))
    con.commit()


def event(con, kind, text, job_id=""):
    """One line in the day's activity log (kind: run|found|filtered|applied|approval|needs_info|manual|reply|report|error)."""
    from .common import now_ist
    now = now_ist()
    con.execute("INSERT INTO events(at, day, kind, text, job_id) VALUES(?,?,?,?,?)",
                (now.isoformat(), now.strftime("%Y-%m-%d"), kind, text, job_id or ""))
    con.commit()


def upsert_job(con, job):
    """Insert a newly found job; ignore if already known. Returns True if new."""
    cur = con.execute(
        """INSERT OR IGNORE INTO jobs(id,source,company,title,location,url,description,posted_at,found_at,track,domain,contact_email,nkey,region)
           VALUES(:id,:source,:company,:title,:location,:url,:description,:posted_at,:found_at,:track,:domain,:contact_email,:nkey,:region)""",
        {"track": "posting", "domain": "", "contact_email": "", "nkey": "", "region": "", **job})
    return cur.rowcount == 1
