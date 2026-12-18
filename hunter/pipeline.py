import json
import random
import re
import shutil
import time
from datetime import date

from . import contacts, details, filtering, liveness, mailer, pack, report, scoring, tailor
from .common import COMPANIES, CONFIG, MASTER, OUT, ROOT, VAULT, HOME, env, fake_mode, job_id, log, now_ist, today_str
from .db import event, meta_get, meta_set, upsert_job
from . import llm
from .llm import LLMBudgetExceeded, LLMBusy, ask_json
from .sources import adzuna, alerts, careers_crawl, more, portals, posts, remote

SCORE_PER_RUN = int(env("HUNTER_MAX_SCORE", "120"))  # AI-ranked per run, BATCH jobs per call
BATCH = int(env("HUNTER_SCORE_BATCH", "6"))
INTERN_BOOST = int((CONFIG.get("prefer") or {}).get("internship_boost", 6))  # internships first
PACKS_PER_RUN = int(env("HUNTER_MAX_PACKS", "10"))
RUN_DEADLINE = time.time() + 25 * 60  # score() and build_packs() start no new job after this


def _past_deadline(stage):
    if time.time() < RUN_DEADLINE:
        return False
    log.warning("run deadline (25 min) reached, %s stops here", stage)
    return True


# ---------------------------------------------------------------- expire
def expire_old(con):
    """Open jobs whose posting is older than freshness.max_age_days become 'expired' (left out of DIGEST and WhatsApp).
    The cold-email track is retired: any cold job still open is closed."""
    con.execute("UPDATE jobs SET status='closed' WHERE track='cold' AND status!='closed'")
    n = 0
    for r in con.execute("SELECT id, posted_at, source FROM jobs WHERE status IN ('new','scored','queued','ready','manual','approval','needs_info') "
                         "AND COALESCE(user_status,'') NOT IN ('applied','interview','offer')").fetchall():
        old, why = filtering.too_old(r["posted_at"], r["source"])
        if old and why.startswith("older"):
            con.execute("UPDATE jobs SET status='expired', note=? WHERE id=?", (why, r["id"]))
            n += 1
    con.commit()
    if n:
        log.info("expired %d jobs older than %s days", n, (CONFIG.get("freshness") or {}).get("max_age_days", 7))
    return n


def refilter_existing(con):
    """Run today's rule filter on open jobs, so new rules also apply to jobs found before they existed.
    Rule-rejected jobs that today's rules accept (e.g. a place name added) are reopened."""
    # unpaid internships are allowed (only listings asking YOU to pay are blocked): bring back ones removed earlier
    # (not the NGO certificate ones: those stay rejected, re-opening them each run only rejected them again)
    con.execute("UPDATE jobs SET status='new', note='' WHERE status='rejected' AND note LIKE '%unpaid%' "
                "AND note NOT LIKE 'NGO certificate%'")
    for r in con.execute("SELECT id, title FROM jobs WHERE status='rejected' AND note LIKE 'NGO certificate%'").fetchall():
        if not re.search(r"intern|trainee|volunteer|fellow", r["title"] or "", re.I):  # a salaried job, not an NGO internship
            con.execute("UPDATE jobs SET status='new', note='' WHERE id=?", (r["id"],))
    bad = bad_companies(con)  # postings blocked only because their company once had an unpaid listing
    for r in con.execute("SELECT id, company FROM jobs WHERE status='rejected' AND note LIKE 'same company:%'").fetchall():
        if _co(r["company"]) not in bad:
            con.execute("UPDATE jobs SET status='new', note='' WHERE id=?", (r["id"],))
    # careers-page openings rejected as old under the short limit: still listed by the company, so look again
    careers_limit = f"older than {(CONFIG.get('freshness') or {}).get('careers_max_age_days', 120)} days"
    con.execute("UPDATE jobs SET status='new', note='' WHERE status='rejected' AND source LIKE 'careers:%' "
                "AND note LIKE 'older than%' AND note != ?", (careers_limit,))
    for r in con.execute("SELECT * FROM jobs WHERE status='rejected' AND (note LIKE 'located outside%' OR "
                         "note LIKE 'remote, but%' OR note LIKE 'on-site outside%' OR note='role not in target list' OR note LIKE 'needs %+ years')").fetchall():
        j = dict(r)
        j["title"], j["description"] = j.get("title") or "", j.get("description") or ""
        if filtering.check(j)[0]:
            con.execute("UPDATE jobs SET status='new', note='' WHERE id=?", (j["id"],))
    for co in bad_companies(con):
        for r in con.execute("SELECT id, company FROM jobs WHERE status IN ('new','scored','queued','ready','manual')").fetchall():
            if _co(r["company"]) == co:
                con.execute("UPDATE jobs SET status='rejected', note='same company: charged fees / course / scam before' WHERE id=?", (r["id"],))
    notes = {}
    for r in con.execute("SELECT * FROM jobs WHERE status IN ('new','scored','queued','ready','manual')").fetchall():
        j = dict(r)
        j["title"], j["description"] = j.get("title") or "", j.get("description") or ""
        ok, why = filtering.check(j)
        if not ok:
            con.execute("UPDATE jobs SET status='rejected', note=? WHERE id=?", (why, j["id"]))
            notes[why] = notes.get(why, 0) + 1
            log.info("re-filter rejected %s | %s: %s", j["company"], j["title"][:70], why)
    from .sources.careers_crawl import company_in_india, for_india
    for r in con.execute("SELECT * FROM jobs WHERE source LIKE 'careers:%' AND status IN "
                         "('new','scored','queued','ready','manual')").fetchall():
        ok, why = for_india(dict(r), company_in_india(con, r["company"]))
        if not ok:
            con.execute("UPDATE jobs SET status='rejected', note=? WHERE id=?", (why, r["id"]))
            notes[why] = notes.get(why, 0) + 1
    con.commit()
    if notes:
        log.info("re-filter: rejected %d existing jobs (%s)", sum(notes.values()),
                 ", ".join(f"{k}: {v}" for k, v in notes.items()))
    return sum(notes.values())


# ---------------------------------------------------------------- fee-charging companies
_FRAUD_NOTE = ("to pay", "fee", "scam", "course")  # not "pay": that also matches "unpaid", which is allowed


def _co(company):
    return filtering.norm_key(company, "").split("|")[0]


def bad_companies(con):
    """Companies with any posting rejected for fees / scam / course: every posting from them is blocked."""
    out = set()
    for r in con.execute("SELECT company, note FROM jobs WHERE status='rejected'"):
        n = (r["note"] or "").lower()
        if any(w in n for w in _FRAUD_NOTE) and _co(r["company"]):
            out.add(_co(r["company"]))
    return out


def block_company(con, company, why):
    n = 0
    for r in con.execute("SELECT id, company FROM jobs WHERE status NOT IN ('rejected','expired')").fetchall():
        if _co(r["company"]) == _co(company):
            con.execute("UPDATE jobs SET status='rejected', note=? WHERE id=?", (f"same company: {why}", r["id"]))
            n += 1
    if n:
        log.info("blocked %d more postings from %s (%s)", n, company, why)


# ---------------------------------------------------------------- discover
def discover(con, sources=None):
    expire_old(con)  # start of every run
    refilter_existing(con)
    # careers = every watched company's careers page / job board (includes the companies.yaml boards)
    fetchers = {"careers": careers_crawl.fetch_all, "adzuna": adzuna.fetch_all, "remote": remote.fetch_all,
                "india": more.fetch_all, "portals": portals.fetch_all, "posts": posts.fetch_all,
                "alerts": alerts.fetch_all}
    if sources and "boards" in sources:  # old name for the company boards
        sources = list(sources) + ["careers"]
    found = []
    # all sources at once, each with a time limit: one hung site must never use up the hour
    from concurrent.futures import ThreadPoolExecutor, wait
    limits = (CONFIG.get("source_minutes") or {})
    todo = {n: f for n, f in fetchers.items() if not sources or n in sources}
    pool = ThreadPoolExecutor(max_workers=max(1, len(todo)), thread_name_prefix="source")
    futs = {pool.submit(fn): name for name, fn in todo.items()}
    started = time.time()
    for fut, name in futs.items():
        left = 60 * float(limits.get(name, limits.get("default", 12))) - (time.time() - started)
        done, _ = wait([fut], timeout=max(1, left))
        if not done:
            log.warning("source %s took too long, skipped this run", name)
            continue
        try:
            got = fut.result()
            log.info("source %s: %d", name, len(got))
            found += got
        except Exception as e:
            log.warning("source %s failed: %s", name, e)
    pool.shutdown(wait=False, cancel_futures=True)
    known = {r["nkey"] for r in con.execute("SELECT nkey FROM jobs WHERE nkey!=''")}
    blocked = bad_companies(con)
    new = rejected = 0
    for j in found:
        j["nkey"] = filtering.norm_key(j["company"], j["title"])
        if j["nkey"] in known:  # same job seen on another site (or again): only fill in what was missing
            d = details.duration(j["title"] + "\n" + j["description"])
            if d:
                con.execute("UPDATE jobs SET duration=? WHERE nkey=? AND COALESCE(duration,'')=''", (d, j["nkey"]))
            if j.get("contact_email"):
                con.execute("UPDATE jobs SET contact_email=? WHERE nkey=? AND COALESCE(contact_email,'')='' "
                            "AND status NOT IN ('sent','replied','approval')", (j["contact_email"], j["nkey"]))
            continue
        j["region"] = filtering.region(j["location"])
        if upsert_job(con, j):
            known.add(j["nkey"])
            con.execute("UPDATE jobs SET duration=? WHERE id=?", (details.duration(j["title"] + "\n" + j["description"]), j["id"]))
            ok, why = filtering.check(j)
            if ok and _co(j["company"]) in blocked:
                ok, why = False, "same company: charged fees / course / scam before"
            if not ok:
                con.execute("UPDATE jobs SET status='rejected', note=? WHERE id=?", (why, j["id"]))
                rejected += 1
            else:
                new += 1
    con.commit()
    log.info("discover: %d raw, %d new passing filter, %d rejected", len(found), new, rejected)
    srcs = {}
    for j in found:
        srcs[j["source"].split(":")[0]] = srcs.get(j["source"].split(":")[0], 0) + 1
    event(con, "found", f"Checked {len(found)} listings from {len(srcs)} sources: {new} new and relevant, "
                        f"{rejected} filtered out (fake/paid, wrong role or location, senior), the rest already seen")
    return new


# ---------------------------------------------------------------- score
def score(con):
    """Score 'new' jobs, then re-score older-version scores (highest first), all within HUNTER_MAX_SCORE.
    HUNTER_RESCORE_FIRST=1 puts the re-scores first."""
    def new_jobs(limit):  # internships and the best keyword matches get the AI first
        rows = con.execute("SELECT * FROM jobs WHERE status='new' ORDER BY found_at DESC LIMIT 2000").fetchall()
        rows = sorted(rows, key=lambda r: (filtering.job_kind(r["title"], r["description"]) != "internship",
                                           -scoring.quick_score(dict(r))))
        return rows[:limit]

    def old_version(limit):
        return con.execute("""SELECT * FROM jobs WHERE status IN ('scored','queued','ready','manual')
                              AND COALESCE(score_version,1) < ? ORDER BY score DESC LIMIT ?""",
                           (scoring.SCORING_VERSION, limit)).fetchall()

    if env("HUNTER_RESCORE_FIRST") == "1":
        first = old_version(SCORE_PER_RUN)
        then = new_jobs(SCORE_PER_RUN - len(first)) if SCORE_PER_RUN - len(first) > 0 else []
    else:
        first = new_jobs(SCORE_PER_RUN)
        then = old_version(SCORE_PER_RUN - len(first)) if SCORE_PER_RUN - len(first) > 0 else []
    n = rescored = fails = 0
    last_err = ""
    todo = list(first) + list(then)
    results, stop = {}, False
    k = 0
    while k < len(todo):  # several jobs per AI call (more on Gemini: the day's allowance counts requests)
        if stop or _past_deadline("scoring"):
            break
        size = llm.batch_size(BATCH)
        chunk = [dict(r) for r in todo[k:k + size]]
        k += size
        try:
            results.update(scoring.score_batch(chunk))
        except LLMBudgetExceeded:
            break
        except Exception as e:
            log.warning("batch score failed (%s), scoring one by one", e)
        for j in chunk:  # anything the batch answer missed
            if j["id"] in results:
                continue
            try:
                results[j["id"]] = scoring.score(j)
            except LLMBudgetExceeded:
                stop = True
                break
            except Exception as e:
                log.warning("score failed %s: %s", j["id"], e)
                fails, last_err = fails + 1, str(e)
    for j in todo:
        if j["id"] not in results:
            continue
        s = results[j["id"]]
        again = j["status"] != "new"
        if j["track"] == "cold":  # hand-picked companies: no boosts, between min_score and 80
            total = min(80, max(s["score"], CONFIG["min_score"]))
        else:  # location + freshness + company type together add at most +10; final score at most 95
            boost = min(10, filtering.location_boost(j["location"]) + filtering.freshness_boost(j["posted_at"])
                        + s.get("company_adjust", 0))
            if filtering.job_kind(j["title"], j["description"]) == "internship":
                boost += INTERN_BOOST
            total = max(0, min(95, s["score"] + boost, s.get("cap", 100)))
        comp, comp_why = filtering.competition(dict(j), s.get("company_type", ""), s.get("applicants"))
        if s.get("middleman") and comp == "low":
            comp = "medium"
        wm = s.get("work_mode") or filtering.work_mode(j["location"], j["description"])
        if filtering.is_remote(j["location"]) and "hybrid" not in (j["location"] or "").lower():
            wm = "remote"  # the listing itself says remote
        con.execute("""UPDATE jobs SET kind=?, competition=?, comp_why=?, company_type=?, work_mode=?, summary=?, applicants=?
                       WHERE id=?""",
                    (filtering.job_kind(j["title"], j["description"]), comp, comp_why, s.get("company_type", ""),
                     wm, s.get("summary", ""), s.get("applicants"), j["id"]))
        loc_ok, loc_why = filtering.onsite_ok(wm, j["location"])
        if not loc_ok and not s.get("reject"):
            s["reject"] = loc_why
        if s.get("reject"):  # strict: fee / scam / course / CGPA cutoff never reach the feed (unpaid is fine)
            con.execute("UPDATE jobs SET status='rejected', note=?, score=?, reason=?, score_version=?, scored_at=? WHERE id=?",
                        (s["reject"], total, s["reason"], scoring.SCORING_VERSION, now_ist().isoformat(), j["id"]))
            log.info("AI rejected %s | %s: %s", j["company"], j["title"][:60], s["reject"])
            if any(w in s["reject"].lower() for w in _FRAUD_NOTE):
                block_company(con, j["company"], s["reject"])
                event(con, "filtered", f"Blocked {j['company']}: {s['reject']}", j["id"])
            n += 1
            continue
        if again:  # keep the job's place in the flow; only drop it if it no longer qualifies
            status = "scored" if total < CONFIG["min_score"] else j["status"]
            log.info("rescored %s | %s: %s -> %s (%s)", j["company"], j["title"][:60], j["score"], total, s["reason"])
            rescored += 1
        else:
            status = "queued" if total >= CONFIG["min_score"] else "scored"
        con.execute("""UPDATE jobs SET score=?, reason=?, pay=?, rounds=?, status=?, score_version=?, scored_at=?,
                       contact_email=COALESCE(NULLIF(contact_email,''),?), domain=COALESCE(NULLIF(domain,''),?) WHERE id=?""",
                    (total, s["reason"], s["pay"], s["rounds"], status, scoring.SCORING_VERSION, now_ist().isoformat(),
                     s["contact_email"], s["domain"], j["id"]))
        n += 1
    con.commit()
    log.info("scored %d (%d re-scored)", n, rescored)
    if fails and not n:
        _ai_problem(con, last_err)


def notify_new_matches(con):
    """Every new good match goes to the Telegram group as soon as it is scored, once. Openings found on a company's
    own careers page are marked as such (few other applicants see those). Returns how many were announced."""
    from .common import env as _env
    ncfg = CONFIG.get("notify") or {}
    if not ncfg.get("telegram_new_matches", True):
        return 0
    if not meta_get(con, "notify_started"):  # first run with this feature: don't flood the group with old matches
        from datetime import timedelta
        cutoff = (now_ist() - timedelta(hours=2)).isoformat()
        con.execute("UPDATE jobs SET notified_at='before' WHERE COALESCE(notified_at,'')='' AND found_at<?", (cutoff,))
        meta_set(con, "notify_started", now_ist().isoformat())
        con.commit()
    floor = int(ncfg.get("min_score", CONFIG["min_score"]))
    rows = con.execute("""SELECT * FROM jobs WHERE COALESCE(notified_at,'')='' AND COALESCE(score,0)>=?
                          AND status NOT IN ('rejected','expired','closed','new')
                          AND COALESCE(user_status,'') NOT IN ('hidden','applied','rejected')
                          ORDER BY (source LIKE 'careers:%') DESC, score DESC""", (floor,)).fetchall()
    from . import company_check  # only companies checked to be real employers (others wait for their check)
    ok = company_check.shown(con)
    rows = [r for r in rows if company_check.key(r["company"]) in ok]
    if not rows:
        return 0
    if not (_env("TELEGRAM_BOT_TOKEN") and _env("TELEGRAM_CHAT_ID")):
        return 0  # not set up: nothing to send, keep them for when it is
    top = rows[: int(ncfg.get("max_per_message", 15))]
    lines = [f"New openings for you ({len(rows)}):", ""]
    for j in top:
        where = "company careers page" if (j["source"] or "").startswith("careers:") else (j["source"] or "").split(":")[0]
        lines.append(f"[{j['score']}] {j['company']} | {j['title']} | {j['location'] or 'location not stated'}")
        lines.append(f"   via {where}: {j['url']}")
    if len(rows) > len(top):
        lines.append(f"\n+{len(rows) - len(top)} more on the website")
    if not report.telegram("\n".join(lines)):
        return 0  # Telegram unreachable: try again next run
    stamp = now_ist().isoformat()
    con.executemany("UPDATE jobs SET notified_at=? WHERE id=?", [(stamp, j["id"]) for j in rows])
    con.commit()
    event(con, "found", f"Sent {len(rows)} new matches to Telegram")
    return len(rows)


def _ai_problem(con, err):
    """Shown at the top of the website: the AI step failed for every job this run."""
    if "401" in err or "403" in err or "not valid" in err.lower():
        msg = ("The AI key is not working, so new jobs could not be checked or applications written. "
               "Fix: put the correct GEMINI_API_KEY in GitHub (Settings > Secrets and variables > Actions).")
    else:
        msg = f"The AI step failed this run ({err[:120]}). It will try again next hour."
    event(con, "error", msg)


# ---------------------------------------------------------------- packs
_SKIP_LOGGED = set()
RESUMES = ROOT / "profile" / "resumes"


def resume_file(acc):
    """The resume this account attaches (profile/resumes/resume_<id>.pdf), or None if missing."""
    f = RESUMES / f"resume_{acc['id']}.pdf"
    return f if f.exists() else None


def resume_for(j, acc):
    """The resume attached to this application: one tailored to the job (your own facts, re-ordered so the skills
    this job names come first; config tailored_resume, on by default), else the one you uploaded."""
    base = resume_file(acc)
    if not CONFIG.get("tailored_resume", True):
        return base
    try:
        return tailor.make(j, acc["email"], OUT / "resumes" / f"{j['id']}.pdf")
    except Exception as e:
        log.warning("tailored resume failed for %s, using the uploaded one: %s", j.get("id"), e)
        return base


def _resume_accounts():
    accs = []
    for a in CONFIG["accounts"]:
        if resume_file(a):
            accs.append(a)
        elif a["id"] + ":resume" not in _SKIP_LOGGED:
            _SKIP_LOGGED.add(a["id"] + ":resume")
            log.warning("no resume uploaded yet (profile/resumes/resume_%s.pdf): nothing can be sent", a["id"])
    return accs


def _usable_accounts():
    usable = []
    for a in _resume_accounts():
        if mailer.password(a):
            usable.append(a)
        elif a["id"] not in _SKIP_LOGGED:
            _SKIP_LOGGED.add(a["id"])
            log.warning("account %s has no %s in .env: nothing can be sent", a["email"], a["env_password"])
    return usable


def _assign_account(con, score_):
    return (_usable_accounts() or _resume_accounts() or CONFIG["accounts"])[0]


def write_pack_files(j, p, acc):
    """Readable copy of the application in vault/packs/<job>/README.md (vault/ is private: never committed)."""
    d = VAULT / "packs" / f"{j['id']}"
    d.mkdir(parents=True, exist_ok=True)
    md = [f"# {j['company']} - {j['title']}", "",
          f"- **Score:** {j['score']}  |  **Location:** {j['location'] or '?'}  |  **Pay:** {j['pay']}  |  **Rounds:** {j['rounds']}",
          f"- **Job link:** {j['url']}", f"- **Send to:** {j['contact_email'] or 'no email found - apply on the job page'}",
          f"- **Send from:** {acc['email']}", f"- **Why you fit:** {p['angle']}", "",
          "## Email", f"**Subject:** {p['subject']}", "", "```", p["email"], "```", "",
          "## Portal cover note", "```", p["cover_note"], "```", "", "## Interview prep"]
    for qa in p["interview"]:
        md += [f"**Q: {qa['q']}**", "", qa["a"], ""]
    if p["gaps"]:
        md += ["## Gaps (don't claim these; learn or prepare an honest answer)", ", ".join(p["gaps"]), ""]
    if p.get("needs_info"):
        md += ["## Information the posting asks for that your profile doesn't have", *[f"- {x}" for x in p["needs_info"]], ""]
    if p["problems"]:
        md += ["## Guard warnings (review before sending)", *[f"- {x}" for x in p["problems"]]]
    (d / "README.md").write_text("\n".join(md), encoding="utf-8")
    return d.relative_to(HOME).as_posix()


FREE_MAIL = ("gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "yahoo.com", "yahoo.co.in",
             "rediffmail.com", "icloud.com", "proton.me", "protonmail.com", "zoho.com", "zohomail.in")
_GMAIL_SENT = {}  # target -> (emailed?, checked at): Gmail's Sent folder, re-checked after an hour


def _emailed_in_gmail(addr):
    """You emailed this address, or anyone at its company's domain, from Gmail within company_cooldown_days: by hand or
    through InternSearch. Read from Gmail's Sent folder, so applications written outside InternSearch count too.
    Personal mail domains (gmail.com...) count only for the exact address."""
    addr = (addr or "").strip().lower()
    if "@" not in addr:
        return False
    dom = addr.rsplit("@", 1)[1]
    targets = [addr] + ([f"@{dom}"] if dom not in FREE_MAIL else [])
    todo = [t for t in targets if t not in _GMAIL_SENT or time.time() - _GMAIL_SENT[t][1] > 3600]
    if todo:
        from datetime import timedelta
        since = now_ist().date() - timedelta(days=CONFIG.get("company_cooldown_days", 30))
        try:
            hit = mailer.emailed_since(CONFIG["accounts"][0], todo, since)
        except Exception as e:
            log.warning("Gmail Sent check failed (%s): going by InternSearch's own records", e)
            hit = set()
        for t in todo:
            _GMAIL_SENT[t] = (t in hit, time.time())
    return any(_GMAIL_SENT[t][0] for t in targets)


def _recently_emailed(con, company, addr, job_id_):
    """Same company (or same address) already emailed within company_cooldown_days: one application per company.
    Counts InternSearch's own sends and anything in Gmail's Sent folder to that address or company domain."""
    days = CONFIG.get("company_cooldown_days", 30)
    for r in con.execute("""SELECT e.to_addr, j.company FROM emails e JOIN jobs j ON j.id=e.job_id
                            WHERE e.kind='initial' AND e.preview=0 AND e.job_id!=? AND julianday(?) - julianday(e.day) < ?""",
                         (job_id_, today_str(), days)):
        if (addr and r["to_addr"] == addr) or _co(r["company"]) == _co(company):
            return True
    from . import applied as _applied  # applied any other way, by you or a helper (site, extension, Gmail, website marks)
    seen = _applied.applied_companies(con, days)
    dom = addr.rsplit("@", 1)[-1].lower() if "@" in (addr or "") else ""
    if _applied.co_norm(company) in seen or (dom and dom not in _applied.FREE_MAIL and "site:" + _applied._base_domain(dom) in seen):
        return True
    return _emailed_in_gmail(addr)


def decide(j, p):
    """Where a built application goes next:
    ready      -> sent automatically (score >= auto_apply_score, email found, guards clean, nothing missing)
    approval   -> waits for your OK in the web app (score below auto_apply_score, or a guard warning)
    needs_info -> the posting asks for something your profile doesn't have; answer it in the web app
    manual     -> no email address anywhere: apply on the job page (cover note ready)"""
    if p.get("needs_info"):
        return "needs_info"
    if not j["contact_email"]:
        return "manual"
    if CONFIG.get("require_approval", True):
        return "approval"  # everything waits for your Approve & send
    if p["problems"] or (j["score"] or 0) < CONFIG.get("auto_apply_score", 70):
        return "approval"
    return "ready"


def build_packs(con):
    if not CONFIG.get("packs_enabled", True):
        log.info("packs paused")
        return
    rows = con.execute("SELECT * FROM jobs WHERE status='queued' ORDER BY score DESC, found_at DESC").fetchall()
    # HR email known first (the email to them gets written and drafted), then internships
    rows = sorted(rows, key=lambda r: (not r["contact_email"], filtering.job_kind(r["title"], r["description"]) != "internship"))
    tried = 0
    for row in rows:
        if tried >= PACKS_PER_RUN or _past_deadline("pack building"):
            break
        j = dict(row)
        tried += 1
        try:
            if not j["contact_email"] or not contacts.deliverable(j["contact_email"]):
                j["contact_email"] = "" if fake_mode() else contacts.find(j)
            if fake_mode() and not j["contact_email"] and "Remote" not in (j["location"] or ""):
                j["contact_email"] = "careers@example.com"
            if j["contact_email"] and _recently_emailed(con, j["company"], j["contact_email"], j["id"]):
                con.execute("UPDATE jobs SET status='closed', note='already applied to this company recently' WHERE id=?", (j["id"],))
                con.commit()
                continue
            if CONFIG.get("check_open_before_writing", True) and not fake_mode():
                live, why = liveness.check(j)
                if live == "closed":
                    con.execute("UPDATE jobs SET status='closed', note=? WHERE id=?", (f"posting closed: {why}", j["id"]))
                    con.commit()
                    log.info("skipped, posting closed (%s): %s %s", why, j["company"], j["title"])
                    continue
            acc = _assign_account(con, j["score"])
            p = pack.make(j, kind=j["track"])
        except LLMBudgetExceeded:
            break
        except LLMBusy:
            log.info("pack deferred (models busy), will retry next run: %s %s", j["company"], j["title"])
            continue
        except Exception as e:
            log.warning("pack failed %s: %s", j["id"], e)
            continue
        pack_dir = write_pack_files(j, p, acc)
        (OUT / "packs").mkdir(parents=True, exist_ok=True)
        (OUT / "packs" / f"{j['id']}.json").write_text(json.dumps(p, indent=1), encoding="utf-8")
        status = decide(j, p)
        note = ("needs: " + "; ".join(p["needs_info"])) if status == "needs_info" else \
               ("check: " + "; ".join(p["problems"])[:300]) if p["problems"] else ""
        con.execute("""UPDATE jobs SET status=?, contact_email=?, account=?, pack_dir=?, angle=?, gaps=?, packed_at=?,
                       needs_info=?, note=? WHERE id=?""",
                    (status, j["contact_email"], acc["id"], pack_dir, p["angle"], json.dumps(p["gaps"]),
                     now_ist().isoformat(), json.dumps(p.get("needs_info") or []), note, j["id"]))
        con.commit()
        label = {"ready": "ready to send", "approval": "application ready, waiting for your approval", "needs_info": "needs information from you",
                 "manual": "apply yourself (no email found)"}[status]
        event(con, status, f"{j['company']} - {j['title']}: {label}" + (f" ({note})" if status == "needs_info" else ""), j["id"])
        log.info("pack %s %s -> %s", j["company"], j["title"], status)


# ---------------------------------------------------------------- cloud mode: Gmail drafts + email commands
def drafts_mode():
    """GitHub Actions run (HUNTER_DELIVERY=drafts): applications become Gmail drafts; you press Send in Gmail."""
    return env("HUNTER_DELIVERY") == "drafts"


def draft_url(to_addr):
    acc = CONFIG["accounts"][0]["email"]
    return f"https://mail.google.com/mail/u/{acc}/#search/in%3Adrafts+to%3A{to_addr}"


def code(jid):
    return (jid or "")[:6].upper()


def make_drafts(con, limit=20):
    """Every application waiting for approval gets a Gmail draft (email + resume). Nothing is sent."""
    acc = CONFIG["accounts"][0]
    if not resume_file(acc) and not CONFIG.get("tailored_resume", True):
        log.warning("no resume in profile/resumes: drafts are made without it")
    rows = con.execute("""SELECT * FROM jobs WHERE status='approval' AND COALESCE(draft_id,'')='' AND contact_email!=''
                          ORDER BY score DESC LIMIT ?""", (limit,)).fetchall()
    made = 0
    for j in rows:
        f = OUT / "packs" / f"{j['id']}.json"
        if not f.exists():
            continue
        if _recently_emailed(con, j["company"], j["contact_email"], j["id"]):
            con.execute("UPDATE jobs SET status='closed', note='already applied to this company recently' WHERE id=?", (j["id"],))
            continue
        p = json.loads(f.read_text(encoding="utf-8"))
        pdf = resume_for(dict(j), acc)
        try:
            mid = mailer.save_draft(acc, j["contact_email"], p["subject"], p["email"], pdf)
        except Exception as e:
            log.warning("draft failed %s: %s", j["id"], e)
            event(con, "error", f"Could not save the Gmail draft for {j['company']}: {e}", j["id"])
            break
        con.execute("UPDATE jobs SET draft_id=?, drafted_at=? WHERE id=?", (mid, now_ist().isoformat(), j["id"]))
        con.commit()
        event(con, "approval", f"{j['company']} - {j['title']}: email ready in Gmail Drafts (to {j['contact_email']}), "
                               "check it and press Send", j["id"])
        made += 1
    con.commit()
    if made:
        log.info("saved %d Gmail drafts", made)
    return made


def sync_drafts(con):
    """Drafts you sent become 'sent' applications; drafts you deleted become 'skipped'."""
    from datetime import datetime
    rows = con.execute("SELECT * FROM jobs WHERE status='approval' AND COALESCE(draft_id,'')!=''").fetchall()
    if not rows:
        return
    acc = CONFIG["accounts"][0]
    items = [(j["id"], j["draft_id"], j["contact_email"], datetime.fromisoformat(j["drafted_at"] or now_ist().isoformat()))
             for j in rows]
    try:
        states = mailer.draft_states(acc, items)
    except Exception as e:
        log.warning("draft check failed: %s", e)
        return
    for j in rows:
        st = states.get(j["id"])
        if st == "sent":
            f = OUT / "packs" / f"{j['id']}.json"
            p = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {"subject": "", "email": ""}
            con.execute("""INSERT INTO emails(job_id,account,to_addr,subject,body,resume_file,kind,preview,sent_at,day,message_id)
                           VALUES(?,?,?,?,?,?,'initial',0,?,?,?)""",
                        (j["id"], acc["id"], j["contact_email"], p["subject"], p["email"], "resume", now_ist().isoformat(),
                         today_str(), j["draft_id"]))
            con.execute("UPDATE jobs SET status='sent', sent_at=?, user_status='applied' WHERE id=?",
                        (now_ist().isoformat(), j["id"]))
            event(con, "applied", f"You sent the application to {j['company']} - {j['title']} ({j['contact_email']})", j["id"])
        elif st == "gone":
            con.execute("UPDATE jobs SET status='closed', note='you deleted the draft', user_status='hidden' WHERE id=?", (j["id"],))
            event(con, "approval", f"You deleted the draft for {j['company']} - {j['title']}: skipped", j["id"])
    con.commit()


_ANSWER = re.compile(r"^\s*([A-Fa-f0-9]{6})\s*[-.#]\s*(\d+)\s*[:=]\s*(.+?)\s*$")
_ACTION = re.compile(r"^\s*(APPLIED|SKIP|NOT INTERESTED)\s*[:\-]?\s*([A-Fa-f0-9]{6})\b", re.I)


def apply_commands(con):
    """Your emails to yourself with 'InternSearch' in the subject:
       AB12CD-1: 15000 per month     answer question 1 of job AB12CD (from Needs info)
       APPLIED AB12CD                you applied on the company's form
       SKIP AB12CD                   not interested"""
    try:
        msgs = mailer.read_commands(CONFIG["accounts"][0])
    except Exception as e:
        log.warning("reading your answer emails failed: %s", e)
        return 0
    n = 0
    for key, text in msgs:
        if meta_get(con, "cmd:" + key):
            continue
        answered = {}
        for line in text.splitlines():
            m = _ACTION.match(line)
            if m:
                jid = _by_code(con, m.group(2))
                if jid:
                    if m.group(1).upper() == "APPLIED":
                        con.execute("UPDATE jobs SET user_status='applied' WHERE id=?", (jid,))
                        event(con, "applied", f"You applied yourself: {_name(con, jid)}", jid)
                    else:
                        con.execute("UPDATE jobs SET status='closed', note='skipped by you', user_status='hidden' WHERE id=?", (jid,))
                        event(con, "approval", f"Skipped by you: {_name(con, jid)}", jid)
                    n += 1
                continue
            m = _ANSWER.match(line)
            if m:
                jid = _by_code(con, m.group(1))
                if not jid:
                    continue
                qs = json.loads(con.execute("SELECT needs_info FROM jobs WHERE id=?", (jid,)).fetchone()[0] or "[]")
                i = int(m.group(2)) - 1
                if 0 <= i < len(qs):
                    pack.save_answer(str(qs[i]).strip()[:80], m.group(3)[:1000])
                    answered.setdefault(jid, []).append(qs[i])
        for jid, qs in answered.items():
            con.execute("UPDATE jobs SET status='queued', needs_info='[]', note='answered by you' WHERE id=? AND status='needs_info'", (jid,))
            event(con, "needs_info", f"You answered by email for {_name(con, jid)}: {', '.join(qs)}", jid)
            n += 1
        meta_set(con, "cmd:" + key, now_ist().isoformat())
    con.commit()
    return n


def _mark(con, jid, what, answers=None, who="website"):
    """One mark from the website / an email command: applied, skipped, or answers {question number (1-based): text}."""
    row = con.execute("SELECT user_status, status, needs_info FROM jobs WHERE id=?", (jid,)).fetchone()
    if not row:
        return False
    if what == "applied":
        if row["user_status"] == "applied":
            return False
        con.execute("UPDATE jobs SET user_status='applied' WHERE id=?", (jid,))
        event(con, "applied", f"You applied ({who}): {_name(con, jid)}", jid)
    elif what == "skipped":
        if row["user_status"] == "hidden":
            return False
        con.execute("UPDATE jobs SET status='closed', note='skipped by you', user_status='hidden' WHERE id=?", (jid,))
        event(con, "approval", f"Skipped by you ({who}): {_name(con, jid)}", jid)
    elif what == "answered":
        qs = json.loads(row["needs_info"] or "[]")
        done = []
        for i, v in (answers or {}).items():
            i = int(i) - 1
            if 0 <= i < len(qs) and str(v).strip():
                pack.save_answer(str(qs[i]).strip()[:80], str(v).strip()[:1000])
                done.append(qs[i])
        if not done:
            return False
        con.execute("UPDATE jobs SET status='queued', needs_info='[]', note='answered by you' WHERE id=? AND status='needs_info'", (jid,))
        event(con, "needs_info", f"You answered ({who}) for {_name(con, jid)}: {', '.join(done)}", jid)
    else:
        return False
    return True


def apply_shared(con):
    """Applied / Not interested / answers saved on the website by anyone (shared through the sync issue)."""
    from . import sync
    try:
        recs = sync.records(sync.comments(), sync.key())
    except Exception as e:
        log.warning("reading website marks failed: %s", e)
        return 0
    n = 0
    from . import applied as _applied
    _applied.setup(con)
    for r in recs:
        tag = f"sync:{r['_cid']}:{r.get('id') or r.get('key') or r.get('code')}:{r['what']}"
        if r["what"] == "startup" and r.get("key") and not meta_get(con, tag):
            try:  # Startups page: emailed / applied / saved / skip, by anyone on the website
                from . import startups as _startups
                _startups.set_state(con, r["key"], r.get("state") or "")
                n += 1
            except Exception as e:
                log.info("shared startup mark %s skipped: %s", r.get("key"), e)
            meta_set(con, tag, now_ist().isoformat())
            continue
        if r["what"] == "applied" and r.get("id") and not meta_get(con, tag) \
                and not con.execute("SELECT 1 FROM jobs WHERE id=?", (r["id"],)).fetchone():
            o = con.execute("SELECT * FROM openings WHERE id=?", (r["id"],)).fetchone()
            if o:  # a role on the Companies / Startups pages
                who = (r.get("by") or "").strip()
                _applied.record(con, o["company_key"], o["company"], o["id"], o["title"], o["url"],
                                f"{who} marked it applied" if who else "manual")
                n += 1
                meta_set(con, tag, now_ist().isoformat())
                continue
        if r["what"] not in ("applied", "skipped", "answered"):
            continue  # e.g. "profile": the shared Profile page, used only by the website
        if meta_get(con, tag):
            continue
        jid = r.get("id") if r.get("id") and con.execute("SELECT 1 FROM jobs WHERE id=?", (r["id"],)).fetchone() \
            else _by_code(con, r.get("code") or "")
        if jid and _mark(con, jid, r["what"], r.get("answers")):
            n += 1
        meta_set(con, tag, now_ist().isoformat())
    con.commit()
    if n:
        log.info("website marks applied: %d", n)
    return n


_STOP = {"the", "and", "for", "pvt", "ltd", "private", "limited", "inc", "llp", "llc", "technologies", "technology",
         "solutions", "services", "india", "intern", "internship", "job", "role", "fresher", "with", "your", "you",
         "application", "applied", "thank", "thanks", "team", "hiring", "careers", "jobs", "from", "this", "that",
         "com", "www", "http", "https", "net", "org", "mail", "noreply", "reply", "new", "apply", "now"}


def _tok(text):
    return {w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) > 2 and w not in _STOP}


def detect_applied(con, limit=15):
    """You (or a helper) applied on a company's site and it emailed a confirmation: find those emails in Gmail and
    mark the job applied, so nobody has to press "I applied". The AI checks each email is really a confirmation
    (not a job alert or newsletter) and picks which of your jobs it is about."""
    open_jobs = [dict(r) for r in con.execute(
        "SELECT id, company, title, url, domain FROM jobs WHERE coalesce(user_status,'') NOT IN ('applied','hidden','interview') "
        "AND status NOT IN ('sent','replied') AND found_at >= date('now','-90 day')")]
    # roles on the Companies / Startups pages (openings the careers crawler keeps) count too: index their companies
    # by name words, so an email only gets the roles of the companies it names
    from . import applied as _applied
    _applied.setup(con)
    done_roles = {r[0] for r in con.execute("SELECT opening_id FROM applications WHERE opening_id!=''")}
    co_words = {}
    for r in con.execute("SELECT DISTINCT company_key, company FROM openings WHERE closed_at=''"):
        w = _tok(r["company"])
        if w:
            co_words[r["company_key"]] = (w, r["company"])
    if not open_jobs and not co_words:
        return 0
    n = asked = 0
    for acc in _usable_accounts()[:1] or CONFIG["accounts"][:1]:
        try:
            msgs = mailer.fetch_confirmations(acc)
        except Exception as e:
            log.warning("reading confirmation emails failed: %s", e)
            return 0
        for m in msgs:
            if meta_get(con, "confirm:" + m["key"]) or asked >= limit:
                continue
            text = f"{m['from']} {m['subject']} {m['snippet'][:1500]}"
            words = _tok(text)
            dom = m["from"].split("@")[-1]
            # shortlist: jobs whose company name (or website) shows up in the email
            cands = sorted(((len(_tok(j["company"]) & words) * 3 + len(_tok(j["title"]) & words)
                             + (5 if j.get("domain") and j["domain"] in dom else 0), j) for j in open_jobs),
                           key=lambda x: -x[0])
            cands = [j for s, j in cands if s >= 3][:12]
            named = [k for k, (w, _) in co_words.items() if w <= words][:4]
            for key in named:
                rows = [dict(r) for r in con.execute(
                    "SELECT id, company, title, url, company_key FROM openings WHERE company_key=? AND closed_at=''", (key,))]
                rows = sorted((r for r in rows if r["id"] not in done_roles),
                              key=lambda r: -len(_tok(r["title"]) & words))[:8]
                cands += [{**r, "opening": True} for r in rows]
            cands = cands[:20]
            if not cands:
                meta_set(con, "confirm:" + m["key"], "no job")
                continue
            asked += 1
            listing = "\n".join(f"{i + 1}. {j['company']} | {j['title']}" for i, j in enumerate(cands))
            try:
                res = ask_json(f"""TASK: APPLIED
Is this email a confirmation that the candidate SUBMITTED an application (e.g. "your application has been
submitted / received", "thank you for applying")? Job alerts, recommendations, newsletters, "apply now" invitations,
interview invites and rejections are NOT confirmations. If it is one, which job below is it for? Match company and role;
if none fits, use 0.
Return JSON {{"confirmation": true|false, "job": <number from the list or 0>, "why": "a few words"}}
FROM: {m['from']}
SUBJECT: {m['subject']}
BODY: {m['snippet'][:1800]}
JOBS:
{listing}""", 0.0)
            except (LLMBudgetExceeded, LLMBusy) as e:
                log.info("applied-check paused: %s", e)
                return n
            k = res.get("job") if isinstance(res.get("job"), int) else 0
            if res.get("confirmation") and 1 <= k <= len(cands):
                j = cands[k - 1]
                if j.get("opening"):
                    _applied.record(con, j["company_key"], j["company"], j["id"], j["title"], j["url"], "email")
                    done_roles.add(j["id"])
                con.execute("UPDATE jobs SET user_status='applied' WHERE id=?", (j["id"],))
                event(con, "applied", f"Applied (found the confirmation email from {m['from']}): {j['company']} - {j['title']}", j["id"])
                open_jobs = [x for x in open_jobs if x["id"] != j["id"]]
                n += 1
                meta_set(con, "confirm:" + m["key"], j["id"])
            else:
                meta_set(con, "confirm:" + m["key"], "not a confirmation" if not res.get("confirmation") else "no job")
            con.commit()
    if n:
        log.info("marked %d job(s) applied from confirmation emails", n)
    return n


def detect_gmail_applications(con):
    """Gmail is the record of what you applied to, so nobody presses "I applied":
    - every application-like email in Sent (to a company address, or a personal one with "application" in the
      subject) counts for that company, and the matching job on the Jobs page is marked applied;
    - every "we received your application" email counts for the company it names.
    The first run looks back 45 days, later runs 3 days. Returns how many new applications were recorded.

    Reads the main account and every inbox in config watch_inboxes (read only: those are never used to send), so
    an application emailed by any of you counts for everyone."""
    inboxes = [CONFIG["accounts"][0]] + [w for w in (CONFIG.get("watch_inboxes") or []) if w.get("email") and w.get("env_password") and mailer.password(w)]
    ours = {i["email"].lower() for i in inboxes}
    total = 0
    for n, acc in enumerate(inboxes):
        try:
            total += _gmail_applications(con, acc, ours, "" if n == 0 else ":" + acc["email"].lower())
        except Exception as e:  # one inbox failing (wrong app password) doesn't stop the others
            log.warning("Gmail application check failed for %s: %s", acc["email"], e)
    return total


def _gmail_applications(con, acc, ours, sfx):
    from . import applied as _applied
    first = not meta_get(con, "gmail_apps_v2" + sfx)  # v2: wider confirmations, a fresh 45-day look
    days = 45 if first else 3
    seen = json.loads(meta_get(con, "gmail_sent_seen" + sfx) or "[]")
    me = acc["email"].lower()
    mine = lambda addrs: [a for a in addrs if a.lower() not in ours]  # emails between the two of you don't count
    msgs = mailer.sent_messages(acc, days=days, skip=set() if first else set(seen),
                                wants_body=lambda subj, addrs: _applied.external(mine(addrs), me))
    for m in msgs:
        m["to"] = [(nm, a) for nm, a in m["to"] if a.lower() not in ours]
    sent = _applied.from_sent(con, msgs, me)
    meta_set(con, "gmail_sent_seen" + sfx, json.dumps(list(dict.fromkeys(seen + [m["key"] for m in msgs]))[-3000:]))
    confirmed = _applied.from_confirmations(con, mailer.fetch_confirmations(acc, days=days))
    who = f" ({acc['email']})" if sfx else ""
    for co, role in sent:
        event(con, "applied", f"You emailed {co}" + (f" about {role}" if role else "") + f" (seen in Gmail Sent{who})")
    for co, role in confirmed:
        event(con, "applied", f"{co} confirmed your application" + (f" for {role}" if role else "") + who)
    meta_set(con, "gmail_apps_v2" + sfx, now_ist().isoformat())
    con.commit()
    if sent or confirmed:
        log.info("applications from Gmail%s: %d sent, %d confirmed", who, len(sent), len(confirmed))
    return len(sent) + len(confirmed)


def detect_sent(con, limit=60):
    """Emails to an HR address you wrote yourself (the website's Email HR button opens Gmail): once Gmail's Sent
    folder has an email to that address, the job is applied. Nobody presses "I applied"."""
    from datetime import datetime
    rows = con.execute("""SELECT id, company, title, contact_email, found_at FROM jobs WHERE contact_email!=''
                          AND COALESCE(user_status,'') NOT IN ('applied','hidden','interview') AND status NOT IN ('sent','replied')
                          AND COALESCE(draft_id,'')='' AND found_at >= date('now','-60 day') ORDER BY found_at DESC LIMIT ?""",
                       (limit,)).fetchall()
    if not rows:
        return 0
    items = [(r["id"], r["contact_email"], datetime.fromisoformat(r["found_at"])) for r in rows]
    try:
        done = mailer.sent_to(CONFIG["accounts"][0], items)
    except Exception as e:
        log.warning("sent-mail check failed: %s", e)
        return 0
    for r in rows:
        if r["id"] in done:
            con.execute("UPDATE jobs SET user_status='applied', status='sent', sent_at=? WHERE id=?", (now_ist().isoformat(), r["id"]))
            event(con, "applied", f"You emailed {r['contact_email']} from Gmail: {r['company']} - {r['title']}", r["id"])
    con.commit()
    return len(done)


def _by_code(con, c):
    r = con.execute("SELECT id FROM jobs WHERE upper(substr(id,1,6))=? ORDER BY found_at DESC LIMIT 1", (c.upper(),)).fetchone()
    return r["id"] if r else None


def _name(con, jid):
    r = con.execute("SELECT company, title FROM jobs WHERE id=?", (jid,)).fetchone()
    return f"{r['company']} - {r['title']}" if r else jid


# ---------------------------------------------------------------- send
def _cap(con, acc):
    start = meta_get(con, "start_date") or today_str()
    meta_set(con, "start_date", start)
    days = (date.fromisoformat(today_str()) - date.fromisoformat(start)).days
    return acc["warmup_cap"] if days < CONFIG["warmup_days"] else acc["daily_cap"]


def _sent_today(con, acc_id):
    return con.execute("SELECT COUNT(*) n FROM emails WHERE account=? AND day=? AND kind='initial'",
                       (acc_id, today_str())).fetchone()["n"]


def _slug(text):
    return re.sub(r"[^A-Za-z0-9]+", "-", text or "").strip("-")[:50] or "x"


def archive(j, p, acc, pdf, to_addr):
    """Everything about one application in vault/applications/<date>/<company>__<role>/: what was sent, to whom,
    the job post and the resume that was attached. vault/ never leaves this computer."""
    d = VAULT / "applications" / today_str() / f"{_slug(j['company'])}__{_slug(j['title'])}"
    d.mkdir(parents=True, exist_ok=True)
    (d / "email.txt").write_text(f"From: {MASTER['name']} <{acc['email']}>\nTo: {to_addr}\nDate: {now_ist():%d %b %Y %H:%M} IST\n"
                                 f"Subject: {p['subject']}\nAttachment: {MASTER['name'].replace(' ', '_')}_Resume.pdf\n\n{p['email']}\n",
                                 encoding="utf-8")
    (d / "job.md").write_text(f"# {j['title']} - {j['company']}\n\n- Location: {j['location']}\n- Pay: {j['pay']}\n"
                              f"- Match score: {j['score']}\n- Source: {j['source']}\n- Link: {j['url']}\n\n## Why it matched\n"
                              f"{j['reason']}\n\n## Job description\n{j['description']}\n\n## Cover note\n{p['cover_note']}\n\n"
                              "## Interview prep\n" + "\n".join(f"**{q['q']}**\n{q['a']}\n" for q in p["interview"]),
                              encoding="utf-8")
    if pdf:
        shutil.copyfile(pdf, d / f"{MASTER['name'].replace(' ', '_')}_Resume.pdf")
    return d.relative_to(HOME).as_posix()


def send(con, only_job=None):
    """Send 'ready' applications: highest score first, within the send window, the per-run cap and the daily cap.
    only_job: send this one job now (the web app's Approve & send), still within the daily cap."""
    mode = mailer.sending_mode()
    if mode == "dry_run":
        log.info("dry_run: not sending anything")
        return 0
    h = now_ist().hour
    lo, hi = CONFIG["send_window_hours"]
    if not only_job and not lo <= h < hi:
        log.info("outside the send window (%s:00-%s:00 IST): applications wait for the next run", lo, hi)
        return 0
    sent = 0
    for acc in _usable_accounts():
        cap = CONFIG["preview_per_day"] if mode == "preview" else _cap(con, acc)
        left = cap - _sent_today(con, acc["id"])
        quota = min(left, acc.get("per_run_cap", 4))
        if left <= 0:
            log.info("daily cap reached for %s (%d)", acc["email"], cap)
            continue
        if only_job:
            rows = con.execute("SELECT * FROM jobs WHERE id=? AND status='ready'", (only_job,)).fetchall()
        else:  # with require_approval, only jobs you approved in the web app are ever sent
            only_approved = " AND note='approved by you'" if CONFIG.get("require_approval", True) else ""
            rows = con.execute(f"SELECT * FROM jobs WHERE status='ready'{only_approved} ORDER BY score DESC LIMIT ?",
                               (max(0, quota),)).fetchall()
        for n, j in enumerate(rows):
            j = dict(j)
            if _recently_emailed(con, j["company"], j["contact_email"], j["id"]):
                con.execute("UPDATE jobs SET status='closed', note='already applied to this company recently' WHERE id=?", (j["id"],))
                con.commit()
                continue
            p = json.loads((OUT / "packs" / f"{j['id']}.json").read_text(encoding="utf-8"))
            pdf = resume_for(j, acc)
            if n:
                time.sleep(random.uniform(40, 110))  # human-like spacing between applications
            try:
                mid = mailer.send(acc, j["contact_email"], p["subject"], p["email"], pdf)
            except mailer.SendingLocked as e:
                log.info("send locked: %s", e)
                return sent
            except Exception as e:
                log.warning("send failed %s: %s", j["id"], e)
                event(con, "error", f"Could not send to {j['company']} ({j['contact_email']}): {e}", j["id"])
                continue
            log.info("sent (%s) %s -> %s | %s", mode, acc["email"], j["contact_email"], p["subject"])
            con.execute("""INSERT INTO emails(job_id,account,to_addr,subject,body,resume_file,kind,preview,sent_at,day,message_id)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                        (j["id"], acc["id"], j["contact_email"], p["subject"], p["email"], str(pdf), "initial",
                         int(mode == "preview"), now_ist().isoformat(), today_str(), mid))
            if mode == "live":
                vdir = archive(j, p, acc, pdf, j["contact_email"])
                con.execute("UPDATE jobs SET status='sent', sent_at=?, vault_dir=?, user_status='applied' WHERE id=?",
                            (now_ist().isoformat(), vdir, j["id"]))
                event(con, "applied", f"Applied to {j['company']} - {j['title']} (emailed {j['contact_email']})", j["id"])
            else:
                con.execute("UPDATE jobs SET status='approval', note='previewed' WHERE id=?", (j["id"],))
            con.commit()
            sent += 1
    return sent


def followups(con):
    if mailer.sending_mode() != "live" or not CONFIG.get("auto_followup", False):
        return
    rows = con.execute("""SELECT e.*, j.company, j.title FROM emails e JOIN jobs j ON j.id=e.job_id
                          WHERE e.kind='initial' AND e.preview=0 AND j.status='sent'
                          AND julianday(?) - julianday(e.day) >= ?
                          AND NOT EXISTS (SELECT 1 FROM emails f WHERE f.job_id=e.job_id AND f.kind='followup')""",
                       (today_str(), CONFIG["followup_after_days"])).fetchall()
    for e in rows[:10]:
        acc = mailer.account(e["account"])
        body = (f"Hi,\n\nFollowing up on my application for the {e['title']} role at {e['company']}. I'm still interested and "
                f"happy to do a short call or a test task if that helps.\n\n{pack.signature()}")
        try:
            mid = mailer.send(acc, e["to_addr"], "Re: " + e["subject"], body, reply_to_msgid=e["message_id"])
        except Exception as ex:
            log.warning("followup failed: %s", ex)
            continue
        con.execute("""INSERT INTO emails(job_id,account,to_addr,subject,body,kind,sent_at,day,message_id)
                       VALUES(?,?,?,?,?,'followup',?,?,?)""",
                    (e["job_id"], e["account"], e["to_addr"], "Re: " + e["subject"], body, now_ist().isoformat(), today_str(), mid))
        con.commit()
        event(con, "applied", f"Follow-up sent to {e['company']} ({e['to_addr']})", e["job_id"])


# ---------------------------------------------------------------- replies
def check_replies(con):
    addr_to_job = {r["to_addr"]: r["job_id"] for r in con.execute("SELECT to_addr, job_id FROM emails WHERE preview=0")}
    if not addr_to_job:
        return
    # a reply often comes from a person at the company, not from careers@: match the company's domain too
    dom_to_job = {a.split("@")[1]: j for a, j in addr_to_job.items()
                  if a.split("@")[1] not in ("gmail.com", "yahoo.com", "outlook.com", "hotmail.com", "rediffmail.com")}
    for acc in CONFIG["accounts"]:
        try:
            msgs = mailer.fetch_replies(acc, set(addr_to_job), set(dom_to_job))
        except Exception as e:
            log.warning("IMAP %s failed: %s", acc["id"], e)
            continue
        for m in msgs:
            if con.execute("SELECT 1 FROM replies WHERE msg_key=?", (m["key"],)).fetchone():
                continue
            if m["bounce"]:
                bad = next((a for a in addr_to_job if a in m["snippet"].lower()), None)
                if bad:
                    con.execute("UPDATE jobs SET status='bounced' WHERE id=?", (addr_to_job[bad],))
                con.execute("INSERT OR IGNORE INTO replies(job_id,account,from_addr,received_at,subject,snippet,summary,kind,msg_key) VALUES(?,?,?,?,?,?,?,?,?)",
                            (addr_to_job.get(bad), acc["id"], m["from"], now_ist().isoformat(), m["subject"], "", "bounced", "bounce", m["key"]))
                continue
            res = ask_json(f"""TASK: REPLY
A recruiter replied to a job application. Classify and summarise.
Return JSON {{"kind": "interview|positive|question|rejection|auto-reply|unsubscribe|other",
"summary": "one line: what they want and any date/time", "rounds": "interview rounds if mentioned else 'not mentioned'"}}
SUBJECT: {m['subject']}
BODY: {m['snippet']}""", 0.0)
            jid = addr_to_job.get(m["from"]) or dom_to_job.get(m["from"].split("@")[-1])
            con.execute("INSERT OR IGNORE INTO replies(job_id,account,from_addr,received_at,subject,snippet,summary,kind,msg_key) VALUES(?,?,?,?,?,?,?,?,?)",
                        (jid, acc["id"], m["from"], now_ist().isoformat(), m["subject"], m["snippet"][:500],
                         res.get("summary", ""), res.get("kind", "other"), m["key"]))
            if jid:
                st = "closed" if res.get("kind") in ("rejection", "unsubscribe") else "replied"
                con.execute("UPDATE jobs SET status=? WHERE id=?", (st, jid))
                if res.get("rounds") and res["rounds"] != "not mentioned":
                    con.execute("UPDATE jobs SET rounds=? WHERE id=?", (res["rounds"], jid))
                if res.get("kind") in ("interview", "positive", "question"):
                    con.execute("UPDATE jobs SET user_status='interview' WHERE id=? AND ?='interview'", (jid, res.get("kind")))
                event(con, "reply", f"Reply from {m['from']}: {res.get('kind', 'other')} - {res.get('summary', '')}", jid)
            con.commit()


# ---------------------------------------------------------------- report
def daily_report(con, force=False):
    """After every run: email you only what is new (applications sent, approvals, missing info, replies).
    Once a day (daily_summary_hour, or --report-now): the full daily summary email."""
    mode = mailer.sending_mode()
    report.export_csv(con)
    rcfg = CONFIG.get("report") or {}
    now = now_ist()
    runs = int(meta_get(con, f"runs_{today_str()}") or 0) + 1
    meta_set(con, f"runs_{today_str()}", runs)

    emails = rcfg.get("email", True)  # report.email: false = no update / summary emails; everything is on the website
    last = meta_get(con, "last_update_at") or now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
    upd = report.build_update(con, last)
    if upd:
        if emails:
            try:
                if mailer.send_self(upd["subject"], upd["text"], upd["html"]):
                    event(con, "report", f"Update emailed to {rcfg.get('email_to')}: {upd['subject']}")
            except Exception as e:
                log.warning("update email failed: %s", e)
        report.telegram(upd["text"])  # the Telegram group (if set up) gets every update, email or not
    meta_set(con, "last_update_at", now.isoformat())

    summary_hour = rcfg.get("daily_summary_hour", CONFIG.get("report_hour", 21))
    if not force and (now.hour < summary_hour or meta_get(con, "reported") == today_str()):
        return None
    s = report.build_daily(con, mode, runs)
    OUT.mkdir(exist_ok=True)
    (OUT / f"summary_{today_str()}.txt").write_text(s["text"], encoding="utf-8")
    try:
        if emails and mailer.send_self(s["subject"], s["text"], s["html"]):
            event(con, "report", f"Daily summary emailed to {rcfg.get('email_to')}")
    except Exception as e:
        log.warning("daily summary email failed: %s", e)
    report.telegram(s["text"])
    report.whatsapp(s["text"])
    meta_set(con, "reported", today_str())
    return s["text"]


def hold_unapproved(con):
    """require_approval: anything marked ready but not approved by you goes back to the Approvals list."""
    if CONFIG.get("require_approval", True):
        con.execute("UPDATE jobs SET status='approval' WHERE status='ready' AND COALESCE(note,'')!='approved by you'")
        con.commit()


# ---------------------------------------------------------------- Startups page
def refresh_startups(con, minutes=10.0):
    """Within `minutes`: the small startup directories once a day, a slice of the big resumable ones
    (beststartup.in, Kerala Startup Mission), then read the due startups' own sites (hunter/startups.py)."""
    from . import startups
    from .sources import startup_sources
    if minutes < 1:
        log.info("startups: no time left this run")
        return {}
    end = time.time() + minutes * 60
    out = {}
    if meta_get(con, "startup_sources_day") != today_str():
        out["quick"] = startup_sources.run_quick(con)
        try:
            startup_sources.load_pincodes()
        except Exception as e:
            log.warning("PIN code file failed: %s", e)
        meta_set(con, "startup_sources_day", today_str())
    half = end - minutes * 60 / 2  # the directories get at most half the time, reading sites the rest
    for name, fn in (("beststartup", startup_sources.from_beststartup), ("ksum", startup_sources.from_ksum),
                     ("fund_pages", startup_sources.from_fund_pages)):
        if time.time() >= half:
            break
        try:  # each resumes where the last run stopped
            out[name] = fn(con, deadline=min(half, time.time() + minutes * 60 * 0.25))
        except Exception as e:
            log.warning("startup source %s failed: %s", name, e)
    con.commit()
    left = max((end - time.time()) / 60, minutes / 2)
    if left >= 1:
        # 40 different startups' sites at once (each site still gets one request at a time): ~135 read a minute
        out["read"] = startups.run(limit=4000, workers=40, minutes=left)
    log.info("startups: %s", out)
    return out


# ---------------------------------------------------------------- one full cycle (hourly)
def run_cycle(con, force_report=False, sources=None):
    """discover -> AI check + rank -> build applications -> send -> follow-ups -> replies -> report."""
    global RUN_DEADLINE
    RUN_DEADLINE = time.time() + 40 * 60
    started = now_ist()
    event(con, "run", "Hourly run started")
    hold_unapproved(con)
    cloud = drafts_mode()
    if cloud:  # what you did since the last run: sent/deleted drafts, answers and commands you emailed
        apply_shared(con)
        apply_commands(con)
        sync_drafts(con)
    new = discover(con, sources)
    score(con)
    try:  # every company with an opening: real employer, or course seller / certificate mill / staffing agency?
        from . import company_check
        company_check.run(con, deadline=time.time() + 8 * 60)
    except Exception as e:
        log.warning("company check failed: %s", e)
    try:  # in-app notifications: new Strong / Excellent matches from checked employers
        from . import intel
        intel.directory_cached(con, fresh=True)  # score new openings now, not on the next visit
        n = intel.make_notifications(con)
        if n:
            event(con, "found", f"{n} new strong match{'es' if n > 1 else ''} for your resume (see the bell)")
    except Exception as e:
        log.warning("in-app notifications failed: %s", e)
    try:  # new good matches reach the Telegram group right away, before the slower steps
        notify_new_matches(con)
    except Exception as e:
        log.warning("Telegram new-match message failed: %s", e)
    try:  # the Startups page: collect Indian startups from the directories, then read a batch of their sites.
        # A fixed slice before the applications are written: those stop at RUN_DEADLINE and go on next hour.
        refresh_startups(con, minutes=8)
    except Exception as e:
        log.warning("startup reading failed: %s", e)
    build_packs(con)
    sent = 0
    if cloud:
        make_drafts(con)
    else:
        sent = send(con)
    followups(con)
    try:
        check_replies(con)
    except Exception as e:
        log.warning("reply check failed: %s", e)
    try:  # emails to HR you sent yourself from Gmail
        detect_sent(con)
    except Exception as e:
        log.warning("sent check failed: %s", e)
    try:  # applications you submitted on company sites: their confirmation emails mark them applied
        detect_applied(con)
    except Exception as e:
        log.warning("applied check failed: %s", e)
    try:  # emails you sent to startups' addresses: they move to the Applied list
        from . import applied as _applied
        _applied.detect_startup_emails(con)
    except Exception as e:
        log.warning("startup sent check failed: %s", e)
    try:  # everything in Gmail: what you sent and what companies confirmed, recorded as applications
        detect_gmail_applications(con)
    except Exception as e:
        log.warning("Gmail application check failed: %s", e)
    text = daily_report(con, force=force_report)
    mins = (now_ist() - started).total_seconds() / 60
    event(con, "run", f"Run finished in {mins:.0f} min: {new} new jobs passed the filter"
                      + ("" if cloud else f", {sent} applications sent"))
    meta_set(con, "last_run", now_ist().isoformat())
    return text
