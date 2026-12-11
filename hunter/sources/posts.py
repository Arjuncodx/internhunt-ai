"""'We are hiring' posts, not just job-board listings: the startup founder's LinkedIn post with an HR email, the
Telegram channel that reposts openings, a startup's own careers page. The AI reads each post and pulls out
company, role, place, stipend, duration, the HR email and the apply link. Posts that are not a real opening
(ads, courses, 'pay to join', referral spam) are dropped.

Where posts come from:
- Telegram channels (public web preview t.me/s/<channel>, no login, no key).
- Web search (LinkedIn posts, X posts, startup careers pages, Naukri / Indeed / Glassdoor pages Google indexed),
  through a search API: TAVILY_API_KEY (free 1,000 searches a month, no card) or SERPER_API_KEY (free 2,500 once).
  Without a key this part is skipped.
Emails are only taken when written in the post; nothing is guessed."""
import json
import re
import time
from datetime import timedelta

import requests

from ..common import CONFIG, env, job_id, log, now_ist, parse_date, strip_html, to_iso
from ..llm import LLMBudgetExceeded, LLMBusy, ask_json

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) InternSearch/1.0 personal job search"}
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")


def _cfg():
    return CONFIG.get("posts") or {}


def _meta():
    from ..db import connect, meta_get, meta_set
    con = connect()
    return con, meta_get, meta_set


# ---------------------------------------------------------------- Telegram channels
_MSG = re.compile(r'<div class="tgme_widget_message [^"]*"[^>]*data-post="([^"]+)"([\s\S]*?)(?=<div class="tgme_widget_message_wrap|$)')


def telegram():
    out = []
    chans = _cfg().get("telegram_channels") or []
    if not chans:
        return out
    con, get, put = _meta()
    try:
        cutoff = now_ist() - timedelta(days=int(_cfg().get("max_age_days", 7)))
        for ch in chans:
            try:
                r = requests.get(f"https://t.me/s/{ch}", headers=UA, timeout=25)
            except requests.RequestException as e:
                log.info("telegram %s: %s", ch, e)
                continue
            if r.status_code != 200:
                continue
            for post, block in _MSG.findall(r.text):
                if get(con, f"post:https://t.me/{post}"):
                    continue  # read in an earlier run
                m = re.search(r'<div class="tgme_widget_message_text[^"]*"[^>]*>([\s\S]*?)</div>', block)
                if not m:
                    continue
                html_text = m.group(1)
                links = [l for l in re.findall(r'href="([^"]+)"', html_text) if l.startswith("http") and not l.startswith("https://t.me")]
                text = strip_html(html_text)
                when = re.search(r'<time datetime="([^"]+)"', block)
                dt = parse_date(when.group(1)) if when else None
                if dt and dt < cutoff:
                    continue
                if len(text) < 60:
                    continue
                out.append({"kind": "telegram", "where": ch, "url": f"https://t.me/{post}", "text": text[:2500],
                            "links": links[:6], "posted": when.group(1) if when else ""})
            time.sleep(1)
    finally:
        con.close()
    return out


# ---------------------------------------------------------------- web search (LinkedIn posts, startup pages...)
def _tavily(q):
    r = requests.post("https://api.tavily.com/search", timeout=40,
                      json={"api_key": env("TAVILY_API_KEY"), "query": q, "max_results": 10, "search_depth": "basic",
                            "time_range": "week", "include_answer": False})
    r.raise_for_status()
    return [{"url": x.get("url"), "title": x.get("title") or "", "text": x.get("content") or "",
             "posted": x.get("published_date") or ""} for x in r.json().get("results") or []]


def _serper(q):
    r = requests.post("https://google.serper.dev/search", timeout=30, headers={"X-API-KEY": env("SERPER_API_KEY")},
                      json={"q": q, "gl": "in", "num": 10, "tbs": "qdr:w"})
    r.raise_for_status()
    return [{"url": x.get("link"), "title": x.get("title") or "", "text": x.get("snippet") or "", "posted": x.get("date") or ""}
            for x in r.json().get("organic") or []]


def web_search():
    cfg = _cfg()
    fn = _tavily if env("TAVILY_API_KEY") else _serper if env("SERPER_API_KEY") else None
    if not fn:
        log.info("no TAVILY_API_KEY / SERPER_API_KEY: web search for hiring posts skipped")
        return []
    hours = cfg.get("search_hours") or list(range(24))
    if now_ist().hour not in hours and not env("HUNTER_FORCE_ALL"):
        return []
    queries = cfg.get("search_queries") or []
    con, get, put = _meta()
    out, seen = [], set()
    try:
        pos = int(get(con, "posts_q_pos") or 0)
        n = min(int(cfg.get("searches_per_run", 4)), len(queries))
        for i in range(n):
            q = queries[(pos + i) % len(queries)]
            try:
                res = fn(q)
            except Exception as e:
                log.warning("search '%s' failed: %s", q[:60], str(e)[:120])
                continue
            for x in res:
                u = x.get("url") or ""
                if not u or u in seen or get(con, "post:" + u):
                    continue
                seen.add(u)
                site = re.sub(r"^www\.", "", u.split("//")[-1].split("/")[0])
                out.append({"kind": "web", "where": site, "url": u, "text": f"{x['title']}\n{x['text']}"[:2500],
                            "links": [u], "posted": x.get("posted") or ""})
            time.sleep(1)
        put(con, "posts_q_pos", (pos + n) % max(1, len(queries)))
    finally:
        con.close()
    return out


# ---------------------------------------------------------------- AI: post -> job(s)
PROMPT = """TASK: POSTS
Below are social-media / channel / web posts. For each one decide whether it announces a REAL job or internship
opening, and pull out the facts. Only use what the post says; never invent an email or link.
NOT an opening: courses, trainings, webinars, 'pay to join' / registration-fee programs, referral codes, lists of
many companies with no details, motivational posts, people LOOKING for a job (open to work), ads.
Return JSON {{"posts": [{{"post": <number>, "opening": true|false, "jobs": [{{
  "company": "", "title": "role exactly as posted (e.g. 'Machine Learning Intern')",
  "location": "city / 'Remote' / '' if not stated", "kind": "internship" | "fresher" | "job",
  "stipend": "as written, '' if not stated, 'Unpaid' if unpaid", "duration": "e.g. '6 months', '' if not stated",
  "email": "application email written in the post, else ''", "apply_url": "apply / form link from the post, else ''",
  "experience": "e.g. '0-1 years', '' if not stated", "asks_fee": true|false,
  "details": "1-3 lines: what the work is, skills, eligibility (batch/degree), deadline"}}]}}]}}
POSTS:
{posts}"""


def _batch(items):
    blocks = []
    for i, it in enumerate(items, 1):
        links = "\n".join(f"LINK: {l}" for l in it.get("links") or [])
        blocks.append(f"POST {i} (from {it['where']}, {it['url']})\n{it['text']}\n{links}")
    res = ask_json(PROMPT.format(posts="\n\n".join(blocks)), 0.0)
    return (res or {}).get("posts") or []


def _clean_email(e, text):
    e = (e or "").strip().lower().rstrip(".")
    if not e or "@" not in e:
        found = [x.lower().rstrip(".") for x in EMAIL.findall(text or "")]
        e = found[0] if found else ""
    from ..contacts import valid_syntax
    return e if e and e in (text or "").lower() and valid_syntax(e) else ""  # only an address written in the post


def to_jobs(items):
    out = []
    con, get, put = _meta()
    try:
        for k in range(0, len(items), 8):
            chunk = items[k:k + 8]
            try:
                res = _batch(chunk)
            except (LLMBudgetExceeded, LLMBusy) as e:
                log.info("posts: AI unavailable (%s), the rest wait for the next run", e)
                break
            except Exception as e:
                log.warning("posts batch failed: %s", e)
                continue
            for p in res:
                try:
                    it = chunk[int(p.get("post")) - 1]
                except (TypeError, ValueError, IndexError):
                    continue
                if not p.get("opening"):
                    continue
                for j in p.get("jobs") or []:
                    title, company = (j.get("title") or "").strip(), (j.get("company") or "").strip()
                    if not title or not company:
                        continue
                    if j.get("asks_fee"):
                        j["details"] = f"Asks the candidate to pay a registration fee. {j.get('details') or ''}"
                    email = _clean_email(j.get("email"), it["text"])
                    link = (j.get("apply_url") or "").strip()
                    if link and link not in it["text"] and link not in (it.get("links") or []):
                        link = ""  # the AI may only use links that are in the post
                    lines = [j.get("details") or "",
                             f"Stipend/salary: {j['stipend']}" if j.get("stipend") else "",
                             f"Duration: {j['duration']}" if j.get("duration") else "",
                             f"Experience: {j['experience']}" if j.get("experience") else "",
                             f"Apply: {link}" if link else "", f"Email: {email}" if email else "",
                             f"\nOriginal post ({it['where']}):\n{it['text']}"]
                    src = "telegram" if it["kind"] == "telegram" else \
                        ("linkedin-post" if "linkedin.com" in it["where"] else "x-post" if it["where"] in ("x.com", "twitter.com")
                         else "web-post")
                    loc = j.get("location") or ""
                    if re.search(r"remote|work from home|wfh", loc, re.I) and "remote" not in loc.lower():
                        loc += " (Remote)"
                    url = link or it["url"]
                    out.append({"id": job_id(url, company, title), "source": f"{src}:{it['where']}", "company": company,
                                "title": title + (" Intern" if j.get("kind") == "internship" and not re.search(r"intern", title, re.I) else ""),
                                "location": loc, "url": url,
                                "description": "\n".join(x for x in lines if x)[:8000],
                                "posted_at": to_iso(it.get("posted")) or now_ist().isoformat(),
                                "found_at": now_ist().isoformat(), "contact_email": email,
                                "domain": email.split("@")[1] if email and not re.search(r"@(gmail|yahoo|outlook|hotmail|rediffmail)\.", email) else ""})
            for it in chunk:
                put(con, "post:" + it["url"], now_ist().isoformat())
    finally:
        con.close()
    return out


def _relevant(it):
    t = it["text"].lower()
    return bool(re.search(r"intern|fresher|hiring|opening|vacanc|apply|job|role|position|recruit", t)) and \
        any(k in t for k in CONFIG["remote_boards"]["keywords"] + ["software", "developer", "engineer", "data", "ai"])


def fetch_all():
    if not _cfg().get("enabled", True):
        return []
    items = []
    for fn in (telegram, web_search):
        try:
            got = fn()
            log.info("posts %s: %d new posts", fn.__name__, len(got))
            items += got
        except Exception as e:
            log.warning("posts %s failed: %s", fn.__name__, e)
    items = [it for it in items if _relevant(it)][: int(_cfg().get("max_posts_per_run", 80))]
    jobs = to_jobs(items) if items else []
    log.info("posts: %d openings from %d posts", len(jobs), len(items))
    return jobs
