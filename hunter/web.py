"""Local web app:  python -m hunter web   ->  http://127.0.0.1:8000

A JSON API over data/hunter.db plus the built React UI (web/dist). Listens on this computer only (127.0.0.1).
While it is open it also runs the full cycle every hour (find -> filter -> rank -> apply -> report)."""
import collections
import json
import logging
import shutil
import threading
import time
from datetime import datetime, timedelta

from fastapi import Body, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import details, filtering, learn, llm, mailer, pack, pipeline
from .common import CONFIG, HOME, MASTER, OUT, ROOT, VAULT, env, log, now_ist, today_str
from .db import connect, event, meta_get, meta_set
from .sources import boards

DIST = ROOT / "web" / "dist"
RESUME = ROOT / "profile" / "resumes" / "resume_main.pdf"
DOCS = VAULT / "documents"
OPEN = ("scored", "queued", "ready", "approval", "needs_info", "manual")
USER_STATUSES = ("", "saved", "applied", "interview", "offer", "rejected", "hidden")
COLS = ("id, source, company, title, location, url, posted_at, found_at, score, reason, pay, rounds, contact_email, "
        "domain, region, status, kind, competition, comp_why, company_type, work_mode, summary, applicants, "
        "user_status, user_note, note, needs_info, sent_at, vault_dir, packed_at, draft_id, duration")

app = FastAPI(title="InternSearch", docs_url=None, redoc_url=None, openapi_url=None)
from fastapi.middleware.gzip import GZipMiddleware  # noqa: E402
app.add_middleware(GZipMiddleware, minimum_size=2000)  # JSON lists shrink ~8x


# ---------------------------------------------------------------- password login (when WEB_PASSWORD is set)
# On your own PC (no WEB_PASSWORD) the site is open, it only listens on 127.0.0.1.
# On the cloud server WEB_PASSWORD is set: every page and API call needs a login cookie.
import asyncio  # noqa: E402
import hashlib  # noqa: E402
import hmac  # noqa: E402
import secrets  # noqa: E402

from fastapi import Request  # noqa: E402
from fastapi.responses import HTMLResponse, RedirectResponse  # noqa: E402

SESSION_DAYS = 30
_FAILS = collections.defaultdict(list)  # ip -> failed login times


def _secret():
    f = HOME / "data" / "session_secret"
    if not f.exists():
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(secrets.token_hex(32))
    return (f.read_text().strip() + (env("WEB_PASSWORD") or "")).encode()


def _token(exp):
    return f"{exp}.{hmac.new(_secret(), str(exp).encode(), hashlib.sha256).hexdigest()}"


def _valid(tok):
    try:
        exp, _sig = (tok or "").split(".", 1)
        return int(exp) > time.time() and hmac.compare_digest(tok, _token(int(exp)))
    except ValueError:
        return False


LOGIN_PAGE = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>InternSearch - sign in</title><style>
body{margin:0;min-height:100vh;display:grid;place-items:center;background:#e9eaf0;font-family:Inter,Segoe UI,system-ui,sans-serif;color:#0f172a}
form{background:#fff;border-radius:28px;padding:36px;width:min(360px,86vw);box-shadow:0 1px 2px #0001}
h1{font-size:22px;margin:0 0 6px;font-weight:600}p{margin:0 0 22px;color:#64748b;font-size:14px}
input{width:100%;box-sizing:border-box;border:1px solid #e2e8f0;border-radius:16px;padding:12px 14px;font-size:15px;outline:none}
input:focus{border-color:#8f84f5;box-shadow:0 0 0 3px #e6e2ff}
button{margin-top:14px;width:100%;border:0;border-radius:999px;background:#23262b;color:#fff;padding:13px;font-size:15px;cursor:pointer}
.err{color:#e11d48;font-size:13px;margin-top:10px}</style></head><body>
<form method="post" action="/api/login"><h1>InternSearch</h1><p>Sign in to review and approve your applications.</p>
<input type="password" name="password" placeholder="Password" autofocus required><button>Sign in</button>__ERR__</form></body></html>"""


# Set by serve() when the app listens on 127.0.0.1 only: then nobody else can reach it, and WEB_PASSWORD (kept in
# .env to encrypt the online site's data) must not lock you out of your own PC's site.
LOCAL_ONLY = False


@app.middleware("http")
async def _auth(request: Request, call_next):
    local = LOCAL_ONLY and request.client is not None and request.client.host in ("127.0.0.1", "::1")
    if local or not env("WEB_PASSWORD") or request.url.path in ("/api/login",):
        return await call_next(request)
    if _valid(request.cookies.get("is_session")):
        return await call_next(request)
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": "sign in first"}, status_code=401)
    return HTMLResponse(LOGIN_PAGE.replace("__ERR__", ""), status_code=200)


@app.post("/api/login", include_in_schema=False)
async def login(request: Request, password: str = Form("")):
    ip = request.headers.get("x-forwarded-for", request.client.host if request.client else "?").split(",")[0].strip()
    _FAILS[ip] = [t for t in _FAILS[ip] if t > time.time() - 900]
    if len(_FAILS[ip]) >= 8:
        return HTMLResponse(LOGIN_PAGE.replace("__ERR__", '<div class="err">Too many tries. Wait 15 minutes.</div>'), status_code=429)
    want = env("WEB_PASSWORD") or ""
    if not want or not hmac.compare_digest(password.encode(), want.encode()):
        _FAILS[ip].append(time.time())
        await asyncio.sleep(1)
        return HTMLResponse(LOGIN_PAGE.replace("__ERR__", '<div class="err">Wrong password.</div>'), status_code=401)
    _FAILS.pop(ip, None)
    r = RedirectResponse("/", status_code=303)
    secure = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
    r.set_cookie("is_session", _token(int(time.time()) + SESSION_DAYS * 86400), max_age=SESSION_DAYS * 86400,
                 httponly=True, secure=secure, samesite="lax")
    return r


@app.get("/api/logout", include_in_schema=False)
def logout():
    r = RedirectResponse("/", status_code=303)
    r.delete_cookie("is_session")
    return r


# ---------------------------------------------------------------- runner + hourly schedule
class Runner:
    def __init__(self):
        self.lock = threading.Lock()
        self.running = False
        self.stage = "idle"
        self.started = self.finished = ""
        self.error = ""
        self.lines = collections.deque(maxlen=300)

    def emit(self, record):
        self.lines.append(f"{time.strftime('%H:%M:%S')} {record.getMessage()}")

    def start(self, target, *args, stage="running"):
        with self.lock:
            if self.running:
                return False
            self.running, self.error, self.stage = True, "", stage
            self.started, self.finished = now_ist().isoformat(), ""
            self.lines.clear()
        threading.Thread(target=self._wrap, args=(target, args), daemon=True).start()
        return True

    def _wrap(self, target, args):
        con = connect()
        llm.reset_run()
        llm.use_db(con)
        try:
            target(con, *args)
            self.stage = "done"
        except Exception as e:  # shown in the UI, the app stays usable
            log.exception("run failed")
            self.error, self.stage = str(e), "failed"
            try:
                event(con, "error", f"Run failed: {e}")
            except Exception:
                pass
        finally:
            con.close()
            self.running, self.finished = False, now_ist().isoformat()


RUNNER = Runner()


class _Tap(logging.Handler):
    def emit(self, record):
        RUNNER.emit(record)


log.addHandler(_Tap(level=logging.INFO))


def _full_cycle(con, sources=None):
    RUNNER.stage = "finding, checking and applying"
    pipeline.run_cycle(con, sources=sources)


def _every():
    return int((CONFIG.get("schedule") or {}).get("every_minutes", 60))


def _next_run(con):
    last = meta_get(con, "last_run")
    if not last:
        return now_ist()
    return datetime.fromisoformat(last) + timedelta(minutes=_every())


def _scheduler():
    """Starts a full cycle whenever the last one is older than schedule.every_minutes (and auto mode is on)."""
    time.sleep(20)
    while True:
        try:
            con = connect()
            try:
                on = meta_get(con, "auto_enabled", "1") == "1"
                due = now_ist() >= _next_run(con)
            finally:
                con.close()
            if on and due and not RUNNER.running:
                RUNNER.start(_full_cycle, stage="hourly run")
        except Exception as e:
            log.warning("scheduler: %s", e)
        time.sleep(60)


def _rows(sql, args=()):
    con = connect()
    try:
        return [dict(r) for r in con.execute(sql, args).fetchall()]
    finally:
        con.close()


def _pack(job_id):
    f = OUT / "packs" / f"{job_id}.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else None


_NAMES = {}


def _pretty(company):
    """Board slugs ('hevodata') -> the name from startups.txt ('Hevo Data')."""
    c = (company or "").strip()
    if not c or c != c.lower() or " " in c:
        return c
    if not _NAMES:
        for line in (ROOT / "startups.txt").read_text(encoding="utf-8").splitlines():
            if line.strip() and not line.startswith("#"):
                for v in boards._variants(line.strip()):
                    _NAMES.setdefault(v, line.strip())
    return _NAMES.get(c, c.capitalize())


POST_SOURCES = {"telegram": "Telegram post", "linkedin-post": "LinkedIn post", "x-post": "X (Twitter) post",
                "web-post": "Startup / web post"}


def _origin(source, url):
    s, u = (source or "").lower(), (url or "").lower()
    if s.split(":")[0] in POST_SOURCES:
        return POST_SOURCES[s.split(":")[0]]
    if s.startswith("alert:"):
        return s.split(":", 1)[1].capitalize() + " alert"
    for b in filtering.BOARD_SOURCES:
        if b in s:
            return "Company careers page"
    if s.startswith("careers:"):
        return "Company careers page"
    for p in filtering.MASS_PORTALS:
        if p in u or p in s:
            return p.capitalize()
    names = {"jsearch": "Google Jobs", "unstop": "Unstop", "yc": "Y Combinator", "hn": "Hacker News", "hn-jobs": "Hacker News",
             "weworkremotely": "We Work Remotely", "workingnomads": "Working Nomads", "remoteok": "RemoteOK"}
    key = s.split(":")[0]
    return names.get(key, (source or "web").split(":")[0].capitalize())


def _facts(r):
    """Duration, stipend and how to apply, shown on every card (from the listing text when the AI hasn't said)."""
    text = r.get("description") or ""
    if not r.get("duration"):
        r["duration"] = details.duration((r.get("title") or "") + "\n" + text)
    label, per_month, unpaid = details.stipend(r.get("pay"), text)
    r["stipend"], r["stipend_month"], r["unpaid"] = label, per_month, unpaid
    r["months"] = details.months(r["duration"])
    r["how"] = details.apply_how(r)
    r["is_post"] = (r.get("source") or "").split(":")[0] in POST_SOURCES
    return r


def _job_out(r):
    r["company"] = _pretty(r["company"])
    r["kind"] = r.get("kind") or filtering.job_kind(r["title"])
    r["competition"] = r.get("competition") or "medium"
    r["posted"] = filtering.posted_label(r["posted_at"])
    r["origin"] = _origin(r["source"], r["url"])
    try:
        r["needs_info"] = json.loads(r.get("needs_info") or "[]")
    except ValueError:
        r["needs_info"] = []
    r["code"] = (r.get("id") or "")[:6].upper()  # short code for email commands (cloud mode)
    if "stipend" not in r:
        _facts(r)
    if r.get("draft_id") and r.get("contact_email"):
        r["draft_url"] = pipeline.draft_url(r["contact_email"])
    return r


# ---------------------------------------------------------------- overview (Today)
@app.get("/api/overview")
def overview(day: str = ""):
    day = day or today_str()
    con = connect()
    try:
        q = lambda sql, a=(): con.execute(sql, a).fetchone()[0]
        counts = {
            "found": q("SELECT COUNT(*) FROM jobs WHERE substr(found_at,1,10)=?", (day,)),
            "relevant": q("SELECT COUNT(*) FROM jobs WHERE substr(found_at,1,10)=? AND status NOT IN ('rejected','expired','new')", (day,)),
            "blocked": q("SELECT COUNT(*) FROM jobs WHERE substr(found_at,1,10)=? AND status='rejected' AND (note LIKE '%pay%' "
                         "OR note LIKE '%scam%' OR note LIKE '%course%')", (day,)),
            "filtered": q("SELECT COUNT(*) FROM jobs WHERE substr(found_at,1,10)=? AND status='rejected'", (day,)),
            "applied": q("SELECT COUNT(*) FROM emails WHERE day=? AND kind='initial' AND preview=0", (day,)),
            "replies": q("SELECT COUNT(*) FROM replies WHERE substr(received_at,1,10)=?", (day,)),
            "approval": q("SELECT COUNT(*) FROM jobs WHERE status='approval'"),
            "needs_info": q("SELECT COUNT(*) FROM jobs WHERE status='needs_info'"),
            "manual": q("SELECT COUNT(*) FROM jobs WHERE status='manual' AND COALESCE(user_status,'') NOT IN ('hidden','applied')"),
            "total_applied": q("SELECT COUNT(*) FROM emails WHERE kind='initial' AND preview=0"),
            "open_matches": q(f"SELECT COUNT(*) FROM jobs WHERE status IN ({','.join('?' * len(OPEN))}) AND score>=?",
                              (*OPEN, CONFIG["min_score"])),
        }
        events = [dict(r) for r in con.execute("SELECT at, kind, text, job_id FROM events WHERE day=? ORDER BY id DESC LIMIT 300", (day,))]
        applied = [_job_out(dict(r)) for r in con.execute(
            f"""SELECT {', '.join('j.' + c.strip() for c in COLS.split(','))}, e.to_addr, e.subject, e.sent_at AS emailed_at
                FROM emails e JOIN jobs j ON j.id=e.job_id WHERE e.day=? AND e.kind='initial' AND e.preview=0
                ORDER BY e.sent_at DESC""", (day,))]
        top = [_job_out(dict(r)) for r in con.execute(
            f"""SELECT {COLS} FROM jobs WHERE status IN ('ready','approval','needs_info','manual','queued')
                AND COALESCE(user_status,'') NOT IN ('hidden','applied') ORDER BY score DESC LIMIT 8""")]
        nxt = _next_run(con)
        sched = {"enabled": meta_get(con, "auto_enabled", "1") == "1", "every_minutes": _every(),
                 "last_run": meta_get(con, "last_run", ""), "next_run": nxt.isoformat()}
        days = [r[0] for r in con.execute("SELECT DISTINCT day FROM events ORDER BY day DESC LIMIT 60")]
    finally:
        con.close()
    return {"day": day, "counts": counts, "events": events, "applied": applied, "top": top, "schedule": sched,
            "days": days, "mode": mailer.sending_mode(), "setup": setup()}


def setup():
    """What still blocks automatic applying, in plain words."""
    acc = CONFIG["accounts"][0]
    items = [
        {"key": "resume", "ok": RESUME.exists(), "label": "Resume uploaded",
         "fix": "Documents > Upload resume (PDF). It is attached to every application."},
        {"key": "ai", "ok": bool(llm.provider()) or bool(env("HUNTER_FAKE")), "label": "AI key set (Gemini or Groq)",
         "fix": "Add GEMINI_API_KEY (free at aistudio.google.com/apikey) or GROQ_API_KEY to the .env file."},
        {"key": "gmail", "ok": bool(mailer.password(acc)), "label": f"Gmail app password for {acc['email']}",
         "fix": "Create one at myaccount.google.com/apppasswords (needs 2-Step Verification), put it in .env as "
                "GMAIL_APP_PASSWORD. Used to send applications, read job alerts and email you reports."},
        {"key": "send", "ok": mailer.sending_mode() == "live", "label": "Sending switched on (only after you approve)",
         "fix": "Add HUNTER_ALLOW_SEND=yes to the .env file. Applications still go out only when you press Approve & send."},
        {"key": "jsearch", "ok": bool(env("RAPIDAPI_KEY")), "label": "Google Jobs key (optional, adds LinkedIn/Naukri/Indeed listings)",
         "fix": "Free RapidAPI key for JSearch, as RAPIDAPI_KEY in .env.", "optional": True},
    ]
    if pipeline.drafts_mode():  # cloud: emails become Gmail drafts, sending is done by you in Gmail
        items = [i for i in items if i["key"] != "send"]
        items[2]["fix"] = "Add GMAIL_APP_PASSWORD in GitHub > Settings > Secrets and variables > Actions."
        items[1]["fix"] = "Add GEMINI_API_KEY (or GROQ_API_KEY) in GitHub > Settings > Secrets and variables > Actions."
        items[-1]["fix"] = "Free RapidAPI key for JSearch, as the RAPIDAPI_KEY secret in GitHub."
    return items


# ---------------------------------------------------------------- jobs
@app.get("/api/jobs")
def jobs(min_score: int = 0, include_hidden: bool = False):
    """Every open job, best first. Jobs the AI hasn't ranked yet ('new') come with a keyword estimate (est=true)."""
    rows = _rows(f"SELECT {COLS}, description FROM jobs WHERE status IN ({','.join('?' * len(OPEN))}, 'new') "
                 f"ORDER BY found_at DESC", OPEN)
    from .scoring import quick_score
    for r in rows:
        r["kind"] = r.get("kind") or filtering.job_kind(r["title"], r["description"])
        r["est"] = r["status"] == "new" or r["score"] is None
        if r["est"]:
            r["score"] = quick_score(r)
        _facts(r)
        r.pop("description", None)
    from . import company_check  # only real employers: course sellers, certificate mills, agencies never show
    con = connect()
    try:
        ok = company_check.shown(con)
    finally:
        con.close()
    # only openings from the last freshness.max_age_days (30): posted date, else the day it was found
    from . import matching
    fresh = lambda r: r.get("user_status") == "applied" or matching.recent({"posted_at": r.get("posted_at") or r.get("found_at")})
    rows = [_job_out(r) for r in rows if (r["score"] or 0) >= min_score and company_check.key(r["company"]) in ok and fresh(r)]
    try:  # company already applied to (you or a helper, any way): the website warns before a second application
        from . import applied as _applied
        con = connect()
        try:
            seen = _applied.applied_companies(con)
        finally:
            con.close()
        for r in rows:
            dom = (r.get("domain") or "").removeprefix("www.")
            hit = seen.get(_applied.co_norm(r.get("company"))) or (dom and seen.get("site:" + _applied._base_domain(dom)))
            if hit and r.get("user_status") != "applied":
                r["co_applied"] = hit
    except Exception as e:
        log.warning("applied companies for jobs failed: %s", e)
    try:  # the transparent resume match (matching.py) next to the AI fit score
        from . import intel
        con = connect()
        try:
            intel.setup(con)
            full = {r["id"]: dict(r) for r in con.execute(
                f"SELECT id, title, description, location, work_mode, kind FROM jobs WHERE id IN ({','.join('?' * len(rows))})",
                [r["id"] for r in rows])} if rows else {}
            sc = intel.scores(con, list(full.values()))
        finally:
            con.close()
        for r in rows:
            m = sc.get(r["id"])
            if m:
                r["match"] = {k: m[k] for k in ("score", "band", "parts", "matched", "missing", "exp_ok", "verdict", "advice")}
    except Exception as e:
        log.warning("match scores failed: %s", e)
    try:  # new company: the first job from it was found in the last 3 days (shown first, with a "New" badge)
        from .applied import co_norm
        con = connect()
        try:
            first = {}
            for c, f in con.execute("SELECT company, MIN(found_at) FROM jobs GROUP BY lower(company)"):
                k = co_norm(c)
                if k and (k not in first or (f or "") < first[k]):
                    first[k] = f or ""
        finally:
            con.close()
        since = (now_ist() - timedelta(days=3)).isoformat()
        for r in rows:
            r["new_co"] = first.get(co_norm(r.get("company")), "") >= since
    except Exception as e:
        log.warning("new companies failed: %s", e)
    rows.sort(key=lambda r: (r["est"], -(r["score"] or 0)))
    if not include_hidden:
        rows = [r for r in rows if r["user_status"] != "hidden"]
    return rows


@app.get("/api/jobs/{job_id}")
def job(job_id: str):
    r = _rows(f"SELECT {COLS}, description FROM jobs WHERE id=?", (job_id,))
    if not r:
        raise HTTPException(404, "job not found")
    out = _job_out(r[0])
    out["pack"] = _pack(job_id)
    out["emails"] = _rows("SELECT to_addr, subject, body, kind, sent_at FROM emails WHERE job_id=? ORDER BY sent_at", (job_id,))
    out["replies"] = _rows("SELECT from_addr, received_at, subject, summary, kind FROM replies WHERE job_id=?", (job_id,))
    return out


@app.post("/api/jobs/{job_id}/status")
def set_status(job_id: str, body: dict = Body(...)):
    st = body.get("user_status", "")
    if st not in USER_STATUSES:
        raise HTTPException(400, f"user_status must be one of {USER_STATUSES}")
    con = connect()
    try:
        con.execute("UPDATE jobs SET user_status=?, user_note=COALESCE(?, user_note) WHERE id=?", (st, body.get("note"), job_id))
        con.commit()
    finally:
        con.close()
    return {"ok": True}


@app.get("/api/queue/{status}")
def queue(status: str):
    if status not in ("approval", "needs_info", "manual", "ready"):
        raise HTTPException(400, "unknown queue")
    rows = _rows(f"SELECT {COLS} FROM jobs WHERE status=? AND COALESCE(user_status,'') NOT IN ('hidden') ORDER BY score DESC", (status,))
    from . import matching  # the same 30-day limit as the Jobs page
    out = []
    for r in rows:
        if r.get("user_status") != "applied" and not matching.recent({"posted_at": r.get("posted_at") or r.get("found_at")}):
            continue
        r = _job_out(r)
        r["pack"] = _pack(r["id"])
        out.append(r)
    return out


@app.post("/api/jobs/{job_id}/edit")
def edit_pack(job_id: str, body: dict = Body(...)):
    """Change the email (subject/body/recipient) before approving."""
    p = _pack(job_id)
    if not p:
        raise HTTPException(404, "no application built for this job")
    for k in ("subject", "email", "cover_note"):
        if isinstance(body.get(k), str) and body[k].strip():
            p[k] = body[k].strip()
    (OUT / "packs" / f"{job_id}.json").write_text(json.dumps(p, indent=1), encoding="utf-8")
    if body.get("to"):
        to = body["to"].strip().lower()
        from .contacts import valid_syntax
        if not valid_syntax(to):
            raise HTTPException(400, "that email address doesn't look valid")
        con = connect()
        try:
            con.execute("UPDATE jobs SET contact_email=? WHERE id=?", (to, job_id))
            con.commit()
        finally:
            con.close()
    return {"ok": True}


def _send_one(con, job_id):
    RUNNER.stage = "sending"
    n = pipeline.send(con, only_job=job_id)
    if not n:
        raise RuntimeError("not sent: check Setup (Gmail app password, HUNTER_ALLOW_SEND, resume) or the daily cap")
    pipeline.daily_report(con)


@app.post("/api/jobs/{job_id}/approve")
def approve(job_id: str):
    con = connect()
    try:
        j = con.execute("SELECT status, contact_email, company, title FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not j:
            raise HTTPException(404, "job not found")
        if not j["contact_email"]:
            raise HTTPException(400, "no email address for this job: add one with Edit, or apply on the job page")
        con.execute("UPDATE jobs SET status='ready', note='approved by you' WHERE id=?", (job_id,))
        con.commit()
        event(con, "approval", f"You approved {j['company']} - {j['title']}", job_id)
    finally:
        con.close()
    if not RUNNER.start(_send_one, job_id, stage="sending"):
        return {"ok": True, "message": "Approved. A run is in progress; it will be sent in the next send step."}
    return {"ok": True, "message": "Approved, sending now."}


@app.post("/api/jobs/{job_id}/skip")
def skip(job_id: str):
    con = connect()
    try:
        con.execute("UPDATE jobs SET status='closed', note='skipped by you', user_status='hidden' WHERE id=?", (job_id,))
        con.commit()
    finally:
        con.close()
    return {"ok": True}


@app.post("/api/jobs/{job_id}/answer")
def answer(job_id: str, body: dict = Body(...)):
    """Answers to 'needs information' are saved in profile/answers.yaml (reused for every future application),
    then the application is rebuilt with them."""
    ans = body.get("answers") or {}
    if not isinstance(ans, dict) or not any(str(v).strip() for v in ans.values()):
        raise HTTPException(400, "give at least one answer")
    for k, v in ans.items():
        if str(v).strip():
            pack.save_answer(str(k).strip()[:80], str(v).strip()[:1000])
    con = connect()
    try:
        con.execute("UPDATE jobs SET status='queued', needs_info='[]', note='answered by you' WHERE id=?", (job_id,))
        con.commit()
        event(con, "needs_info", f"You answered: {', '.join(ans)}", job_id)
    finally:
        con.close()

    def rebuild(c):
        RUNNER.stage = "rebuilding application"
        pipeline.PACKS_PER_RUN = 3
        pipeline.build_packs(c)
    RUNNER.start(rebuild, stage="rebuilding application")
    return {"ok": True}


@app.get("/api/answers")
def get_answers():
    return pack.answers()


@app.post("/api/answers")
def put_answers(body: dict = Body(...)):
    for k, v in (body or {}).items():
        pack.save_answer(str(k)[:80], str(v)[:1000])
    return pack.answers()


# ---------------------------------------------------------------- applications (everything sent)
@app.get("/api/applications")
def applications():
    rows = _rows(f"""SELECT {', '.join('j.' + c.strip() for c in COLS.split(','))}, e.to_addr, e.subject, e.sent_at AS emailed_at,
                     e.day, (SELECT COUNT(*) FROM emails f WHERE f.job_id=j.id AND f.kind='followup') AS followups,
                     (SELECT kind FROM replies r WHERE r.job_id=j.id ORDER BY received_at DESC LIMIT 1) AS reply_kind
                     FROM emails e JOIN jobs j ON j.id=e.job_id WHERE e.kind='initial' AND e.preview=0
                     ORDER BY e.sent_at DESC""")
    return [_job_out(r) for r in rows]


# ---------------------------------------------------------------- run control
@app.post("/api/search")
def search(body: dict = Body(default={})):
    sources = body.get("sources") or None
    if not RUNNER.start(_full_cycle, sources, stage="run started by you"):
        return JSONResponse({"ok": False, "message": "a run is already in progress"}, status_code=409)
    return {"ok": True}


@app.get("/api/search/status")
def search_status():
    return {"running": RUNNER.running, "stage": RUNNER.stage, "started": RUNNER.started,
            "finished": RUNNER.finished, "error": RUNNER.error, "log": list(RUNNER.lines)[-80:]}


@app.post("/api/schedule")
def schedule(body: dict = Body(...)):
    con = connect()
    try:
        meta_set(con, "auto_enabled", "1" if body.get("enabled") else "0")
        event(con, "run", "Hourly automation " + ("switched on" if body.get("enabled") else "paused") + " by you")
    finally:
        con.close()
    return {"ok": True}


# ---------------------------------------------------------------- stats + sources
@app.get("/api/stats")
def stats():
    con = connect()
    try:
        q = lambda sql, a=(): con.execute(sql, a).fetchone()[0]
        reasons = collections.Counter()
        for r in con.execute("SELECT note FROM jobs WHERE status='rejected'"):
            n = (r["note"] or "").lower()
            key = ("fee / paid program" if "pay" in n else "scam signs" if "scam" in n else
                   "course / training" if "course" in n else "unpaid" if "unpaid" in n else
                   "CGPA / % cutoff" if ("cgpa" in n or "throughout" in n) else
                   "location" if ("outside" in n or "another country" in n or "location" in n) else
                   "needs 3+ yrs" if "years" in n else "senior / not your role" if ("role" in n or "title" in n) else
                   "too old" if "older" in n else "other")
            reasons[key] += 1
        seen = collections.Counter(_origin(r["source"], r["url"]) for r in con.execute("SELECT source, url FROM jobs"))
        good = collections.Counter(_origin(r["source"], r["url"]) for r in con.execute(
            f"SELECT source, url FROM jobs WHERE status IN ({','.join('?' * len(OPEN))}, 'sent', 'replied')", OPEN))
        return {"total_seen": q("SELECT COUNT(*) FROM jobs"),
                "open": q(f"SELECT COUNT(*) FROM jobs WHERE status IN ({','.join('?' * len(OPEN))})", OPEN),
                "rejected": q("SELECT COUNT(*) FROM jobs WHERE status='rejected'"),
                "applied": q("SELECT COUNT(*) FROM emails WHERE kind='initial' AND preview=0"),
                "reject_reasons": dict(reasons.most_common()),
                "sources": [{"name": k, "seen": v, "relevant": good.get(k, 0)} for k, v in seen.most_common()],
                "learn": learn.what_to_learn(con),
                "last_run": meta_get(con, "last_run", "")}
    finally:
        con.close()


@app.get("/api/blocked")
def blocked(limit: int = 300):
    return _rows("""SELECT id, company, title, url, note, source, found_at FROM jobs WHERE status='rejected' AND (
                    note LIKE '%pay%' OR note LIKE '%scam%' OR note LIKE '%course%')
                    ORDER BY found_at DESC LIMIT ?""", (limit,))


SOURCE_LIST = [
    ("Company careers pages", "Thousands of Indian IT companies and startups (YC, Wikidata, GitHub startup lists, companies.yaml, "
     "and job boards found on Keka, Darwinbox, Zoho Recruit, Freshteam, Lever, Greenhouse, Ashby, Workable...). Each "
     "company's careers page or job board is re-checked on a rotating schedule; new openings in your roles go to Telegram",
     "API / web page (robots.txt obeyed)"),
    ("LinkedIn, Indeed, Naukri, Glassdoor", "Public job listings (no login), a few rotating searches every hour", "JobSpy"),
    ("Hiring posts", "Telegram job channels + LinkedIn / X posts and startup pages found by web search; the AI pulls out HR email, stipend, duration", "Web + AI"),
    ("Unstop", "Internships and fresher jobs (public API)", "API"),
    ("Internshala", "Internship and fresher-job category pages", "Web page"),
    ("Y Combinator", "Jobs at YC startups", "Web page"),
    ("Hacker News", "'Who is hiring' thread + YC job posts", "API"),
    ("Google Jobs (JSearch)", "Listings Google collects from LinkedIn, Naukri, Indeed, Glassdoor, Foundit and company sites", "API, key"),
    ("Adzuna India", "Indian job aggregator", "API, key"),
    ("Job-alert emails", "LinkedIn, Naukri, Internshala, Wellfound, Unstop, Cutshort, Instahyre, Indeed, Hirist, Foundit... alerts in your Gmail", "Gmail"),
    ("Remote boards", "Remotive, RemoteOK, Arbeitnow, Himalayas, Jobicy, We Work Remotely, Working Nomads", "API / RSS"),
]


@app.get("/api/sources")
def sources():
    return [{"name": n, "what": w, "how": h} for n, w, h in SOURCE_LIST]


@app.get("/api/companies")
def companies(limit: int = 200):
    """Watched companies: totals, plus the ones with openings in your roles (most recent first)."""
    from .sources import careers_crawl
    con = connect()
    try:
        out = careers_crawl.summary(con)
        out["last_run"] = meta_get(con, "careers_last", "")
        out["last_run_at"] = meta_get(con, "careers_last_at", "")
        south = careers_crawl._south_sql()
        region = f"CASE WHEN {south} THEN 'south' WHEN country='India' OR india=1 THEN 'india' ELSE 'other' END"
        q = lambda sql: con.execute(sql).fetchone()[0]
        out["south_companies"] = q(f"SELECT COUNT(*) FROM companies WHERE status IN ('tracked','new') AND {south}")
        out["checked_today"] = q("SELECT COUNT(*) FROM companies WHERE last_checked >= datetime('now', '-1 day')")
        # companies behind the openings on the page, plus every company with openings in your roles
        names = [r[0].lower() for r in con.execute(
            "SELECT DISTINCT company FROM jobs WHERE source LIKE 'careers:%' AND status IN "
            "('new','scored','queued','ready','manual','approval','needs_info')") if r[0]]
        rows = con.execute(
            f"""SELECT name, domain, website, ats, careers_url, city, country, last_checked, relevant, openings,
                       {region} AS region FROM companies
                WHERE status='tracked' AND (relevant>0 OR lower(name) IN ({','.join('?' * len(names)) or "''"}))
                ORDER BY {south} DESC, relevant DESC, last_checked DESC LIMIT ?""", (*names, max(limit, len(names) + 200)))
        out["companies_list"] = [dict(r) for r in rows]
        out["with_openings"] = [c for c in out["companies_list"] if c["relevant"]][:limit]
        return out
    finally:
        con.close()


# ---------------------------------------------------------------- documents (private library)
def _safe(rel):
    """Only files inside vault/ or profile/resumes/ can be read or deleted."""
    p = (HOME / rel).resolve()
    roots = [VAULT.resolve(), (ROOT / "profile" / "resumes").resolve()]
    if not any(p == r or r in p.parents for r in roots):
        raise HTTPException(403, "outside the documents library")
    return p


def _listing(base):
    out = []
    if not base.exists():
        return out
    for f in sorted(base.rglob("*")):
        if f.is_file():
            out.append({"path": f.resolve().relative_to(HOME.resolve()).as_posix() if HOME.resolve() in f.resolve().parents
                        else f.resolve().relative_to(ROOT.resolve()).as_posix(),
                        "name": f.name, "size": f.stat().st_size,
                        "modified": datetime.fromtimestamp(f.stat().st_mtime).isoformat(timespec="minutes")})
    return out


# ---------------------------------------------------------------- company intelligence
def _warm_directory():
    """Score every opening in the background when the server starts, so the first visit is fast."""
    def go():
        from . import intel
        con = connect()
        try:
            intel.directory_cached(con, fresh=True)
        except Exception as e:
            log.warning("warming the company directory failed: %s", e)
        finally:
            con.close()
    threading.Thread(target=go, daemon=True).start()


@app.on_event("startup")
def _startup_warm():
    _warm_directory()


@app.get("/api/directory")
def directory_api():
    """Every company with openings (checked employers only), every opening with its match score."""
    from . import intel
    con = connect()
    try:
        return intel.directory_cached(con)
    finally:
        con.close()


@app.get("/api/startups")
def startups_api():
    """Every Indian startup read so far: what it does, where, public emails, open roles, fit and reach estimate."""
    from . import startups
    con = connect()
    try:
        return startups.listing(con)
    finally:
        con.close()


@app.post("/api/startups/{key}/state")
def startups_state(key: str, body: dict = Body(...)):
    from . import startups
    con = connect()
    try:
        startups.set_state(con, key, body.get("state", ""))
        return {"ok": True}
    except ValueError as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.get("/api/applied/all")
def applied_all():
    """Every company anyone applied to or emailed, however it was noticed (Gmail, the extension, Jobs / Companies /
    Startups marks the hourly run stored), newest first: [{company, website, at, how, roles}] for the Applied page."""
    from . import applied as _applied
    con = connect()
    try:
        done = _applied.by_company(con)
        names = {r["key"]: (r["name"], r["domain"] or "") for r in con.execute("SELECT key, name, domain FROM companies")}
        if con.execute("SELECT 1 FROM sqlite_master WHERE name='startups'").fetchone():
            for r in con.execute("SELECT key, company_key, name, website FROM startups"):
                for k in (r["key"], r["company_key"]):
                    if k and k not in names:
                        names[k] = (r["name"], r["website"] or "")
    finally:
        con.close()
    out = []
    for key, e in done.items():
        name, site = names.get(key, ("", ""))
        if not name and key.startswith("mail:"):
            name = key[5:]
        out.append({"key": key, "company": name or key, "website": site, "at": e["at"] or "", "how": e["how"], "roles": e["roles"]})
    return sorted(out, key=lambda x: x["at"], reverse=True)


@app.post("/api/applied")
def applied_api(body: dict = Body(...)):
    """An application the website knows about: the extension saw a submission, or you pressed "I applied".
    Matched to a stored role (same id, same page, or company + role words). Undo with {"undo": true}."""
    from . import applied, intel
    con = connect()
    try:
        if body.get("undo"):
            applied.undo(con, body.get("company_key", ""), body.get("id"))
            got = {"company_key": body.get("company_key", "")}
        else:
            got = applied.mark(con, body.get("id", ""), body.get("url", ""), body.get("title", ""), body.get("company", ""),
                               body.get("company_key", ""), body.get("how", "manual"))
        intel._CACHE["data"] = None  # the lists change
        return {"ok": bool(got), "match": got}
    finally:
        con.close()


@app.get("/api/openings/{oid}")
def opening_api(oid: str):
    from . import intel
    con = connect()
    try:
        d = intel.opening_detail(con, oid)
    finally:
        con.close()
    if not d:
        raise HTTPException(404, "opening not found")
    return d


@app.get("/api/candidate")
def candidate_get():
    from . import candidate
    out = dict(candidate.load())
    # facts for the Startups page email, word for word from profile/master.yaml (never anything else)
    out["pitch"] = {
        "projects": [{"title": p["title"], "link": p.get("link", ""), "note": p.get("note", ""),
                      "bullets": [b["text"] for b in p.get("bullets", [])]} for p in MASTER.get("projects", [])],
        "experience": [{"role": e["role"], "company": e["company"], "dates": e.get("dates", ""),
                        "bullets": [b["text"] for b in e.get("bullets", [])]} for e in MASTER.get("experience", [])],
        "github": MASTER.get("github", ""), "portfolio": MASTER.get("portfolio_link", ""),
    }
    return out


@app.put("/api/candidate")
def candidate_put(body: dict = Body(...)):
    from . import candidate
    allowed = ("name", "headline", "skills", "education", "projects", "experience", "certifications", "domains",
               "experience_years", "level", "roles", "locations", "work_modes", "job_types")
    p = candidate.load()
    for k in allowed:
        if k in body:
            p[k] = body[k]
    p["source"] = "edited on the website"
    return candidate.save(p)


@app.post("/api/candidate/resume")
async def candidate_resume(file: UploadFile = File(...)):
    from . import candidate
    data = await file.read()
    if len(data) > 15 * 1024 * 1024:
        raise HTTPException(400, "file is larger than 15 MB")
    try:
        return candidate.from_resume(data, file.filename or "")
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/notifications")
def notifications_get():
    from . import intel
    con = connect()
    try:
        return intel.notifications(con)
    finally:
        con.close()


@app.post("/api/notifications/{nid}")
def notifications_set(nid: str, body: dict = Body(...)):
    from . import intel
    con = connect()
    try:
        intel.set_state(con, nid, body.get("state", "read"))
        return {"ok": True}
    except ValueError as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@app.get("/api/documents")
def documents():
    apps = []
    base = VAULT / "applications"
    if base.exists():
        for day in sorted(base.iterdir(), reverse=True):
            for d in sorted(day.iterdir()) if day.is_dir() else []:
                apps.append({"day": day.name, "folder": d.name, "files": _listing(d)})
    return {"resume": {"exists": RESUME.exists(), "path": "profile/resumes/resume_main.pdf",
                       "modified": datetime.fromtimestamp(RESUME.stat().st_mtime).isoformat(timespec="minutes") if RESUME.exists() else ""},
            "documents": _listing(DOCS), "applications": apps}


@app.post("/api/documents/upload")
async def upload(kind: str = Form("document"), file: UploadFile = File(...)):
    name = "".join(c for c in (file.filename or "file") if c.isalnum() or c in "._- ")[:120] or "file"
    data = await file.read()
    if len(data) > 15 * 1024 * 1024:
        raise HTTPException(400, "file is larger than 15 MB")
    if kind == "resume":
        if not data.startswith(b"%PDF"):
            raise HTTPException(400, "the resume must be a PDF")
        RESUME.parent.mkdir(parents=True, exist_ok=True)
        if RESUME.exists():
            (DOCS / "old resumes").mkdir(parents=True, exist_ok=True)
            shutil.copyfile(RESUME, DOCS / "old resumes" / f"resume_{now_ist():%Y%m%d_%H%M}.pdf")
        RESUME.write_bytes(data)
        con = connect()
        try:
            event(con, "run", "New resume uploaded; it is attached to every application from now on")
        finally:
            con.close()
        return {"ok": True}
    DOCS.mkdir(parents=True, exist_ok=True)
    (DOCS / name).write_bytes(data)
    return {"ok": True, "name": name}


@app.get("/api/documents/file")
def doc_file(path: str):
    p = _safe(path)
    if not p.is_file():
        raise HTTPException(404, "file not found")
    return FileResponse(p, filename=p.name)


@app.delete("/api/documents/file")
def doc_delete(path: str):
    p = _safe(path)
    if p == RESUME.resolve():
        raise HTTPException(400, "upload a new resume instead of deleting it")
    if p.is_file():
        p.unlink()
    return {"ok": True}


@app.get("/api/profile")
def profile():
    return {"name": MASTER["name"], "headline": MASTER.get("headline", ""), "email": MASTER.get("email"),
            "location": MASTER.get("location"), "academics": MASTER.get("academics", {}),
            "skills": {v["label"]: v["items"] for v in MASTER["skills"].values()},
            "projects": [p["title"] for p in MASTER.get("projects", [])],
            "experience": [f"{e['role']}, {e['company']}" for e in MASTER.get("experience", [])],
            "resume": RESUME.exists(), "min_score": CONFIG["min_score"], "auto_apply_score": CONFIG.get("auto_apply_score", 70),
            "report_to": (CONFIG.get("report") or {}).get("email_to"), "send_from": CONFIG["accounts"][0]["email"],
            "caps": {k: CONFIG["accounts"][0].get(k) for k in ("daily_cap", "warmup_cap", "per_run_cap")},
            "send_window": CONFIG["send_window_hours"], "mode": mailer.sending_mode(), "provider": llm.provider()}


def _autofill_profile():
    """Everything application forms usually ask, taken from profile/master.yaml (your resume) and your saved answers.
    The website lets you change any of it; the autofill extension fills forms with it."""
    m = MASTER
    name = m.get("name", "")
    first, _, last = name.partition(" ")
    loc = [x.strip() for x in (m.get("location") or "").split(",")]
    phone = m.get("phone", "")
    digits = "".join(c for c in phone if c.isdigit())
    edu = (m.get("education") or [{}])[0]
    ac = m.get("academics") or {}
    years = [y.strip() for y in str(edu.get("years", "")).split("-")]
    url = lambda v: v if not v or v.startswith("http") else "https://" + v
    deg = edu.get("degree", "")
    lead = (m.get("projects") or [{}])[0]
    exp = (m.get("experience") or [{}])[0]
    skills = [i for v in m.get("skills", {}).values() for i in v["items"]]
    why = (f"I am a {deg} student at {edu.get('school', '').split(',')[0]} (graduating {ac.get('graduation_year', '')}). "
           f"I built {lead.get('title', '').split(':')[0]}" + (f" ({lead.get('note')})" if lead.get("note") else "") +
           f", using {lead.get('stack', '')}. During my {exp.get('role', '')} internship at {exp.get('company', '')} "
           f"I built an OCR system and an LLM-powered RAG search engine that the team used daily. "
           f"I can start quickly and I learn fast.")
    p = {
        "full_name": name, "first_name": m.get("first_name") or first, "last_name": last, "email": m.get("email", ""),
        "phone": phone, "phone_local": digits[-10:], "phone_code": "+" + digits[:-10] if len(digits) > 10 else "+91",
        "city": loc[0] if loc else "", "state": loc[1] if len(loc) > 1 else "", "country": loc[-1] if len(loc) > 2 else "India",
        "pincode": "", "address": "", "dob": "", "gender": "",
        "linkedin": url(m.get("linkedin", "")), "github": url(m.get("github", "")),
        "portfolio": url(m.get("portfolio_link", "")) or url(m.get("github", "")),
        "college": edu.get("school", ""), "degree": deg, "major": "Data Science" if "Data Science" in deg else "",
        "start_year": years[0] if years and years[0] else "", "grad_year": str(ac.get("graduation_year", "")),
        "cgpa": str(ac.get("cgpa", "")), "hsc_percent": str(ac.get("hsc_percent", "")),
        "sslc_percent": str(ac.get("sslc_percent", "")),
        "experience_years": "0", "current_company": "", "current_title": "Student",
        "skills": ", ".join(skills), "languages": "English, Tamil",
        "headline": m.get("headline", ""), "why_hire": why,
        "expected_stipend": "", "expected_ctc": "", "notice_period": "Immediate", "available_from": "Immediately",
        "duration": "", "relocate": "Yes", "work_auth": "Yes", "sponsorship": "No", "hear_about": "Job board",
    }
    from_resume = [k for k, v in p.items() if v]
    keymap = {"stipend": "expected_stipend", "salary": "expected_ctc", "ctc": "expected_ctc", "start date": "available_from",
              "notice": "notice_period", "duration": "duration", "relocat": "relocate", "portfolio": "portfolio"}
    custom = []
    for q, a in pack.answers().items():  # answers you gave the hourly search
        k = next((v for w, v in keymap.items() if w in q.lower()), None)
        if k and not p.get(k):
            p[k] = str(a)
        else:
            custom.append({"q": q, "a": str(a)})
    return p, from_resume, custom


@app.get("/api/autofill")
def autofill():
    import base64
    p, from_resume, custom = _autofill_profile()
    jobs_ = []
    for r in _rows(f"SELECT id, company, title, url FROM jobs WHERE status IN ({','.join('?' * len(OPEN))})", OPEN):
        pk = _pack(r["id"])
        if pk and pk.get("cover_note"):
            jobs_.append({"id": r["id"], "company": _pretty(r["company"]), "title": r["title"], "url": r["url"],
                          "cover": pk["cover_note"]})
    resume = None
    if RESUME.exists():
        resume = {"name": f"{MASTER['name'].replace(' ', '_')}_Resume.pdf",
                  "b64": base64.b64encode(RESUME.read_bytes()).decode(), "modified": datetime.fromtimestamp(
                      RESUME.stat().st_mtime).isoformat(timespec="minutes")}
    return {"profile": p, "from_resume": from_resume, "custom": custom, "resume": resume, "jobs": jobs_}


@app.get("/api/extension.zip")
def extension_zip():
    from fastapi.responses import Response
    from .cloud import extension_zip as z
    return Response(z(), media_type="application/zip",
                    headers={"Content-Disposition": "attachment; filename=internsearch-autofill.zip"})


@app.get("/api/resume")
def resume():
    if not RESUME.exists():
        raise HTTPException(404, "no resume uploaded yet")
    return FileResponse(RESUME, media_type="application/pdf", filename=f"{MASTER['name'].replace(' ', '_')}_Resume.pdf")


# ---------------------------------------------------------------- UI
if (DIST / "assets").exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")


@app.get("/{path:path}", include_in_schema=False)
def ui(path: str):
    f = DIST / path
    if path and f.is_file() and DIST in f.resolve().parents:
        return FileResponse(f)
    if (DIST / "index.html").exists():
        return FileResponse(DIST / "index.html")
    return JSONResponse({"message": "UI not built yet: cd web && npm install && npm run build"})


def serve(host="127.0.0.1", port=8000):
    import uvicorn
    global LOCAL_ONLY
    LOCAL_ONLY = host in ("127.0.0.1", "localhost", "::1")
    con = connect()
    try:
        pipeline.hold_unapproved(con)
    finally:
        con.close()
    if env("HUNTER_NO_SCHEDULE") != "1":
        threading.Thread(target=_scheduler, daemon=True).start()
    uvicorn.run(app, host=host, port=port, log_level="warning")
