"""Find a real, deliverable hiring email. Order:
1. an address written in the job description ("send your resume to hr@acme.in"),
2. an address published on the company's own website (careers / jobs / contact / about pages),
and the domain must accept mail (MX record). Name patterns are never guessed: guessed addresses bounce
and get the sending Gmail account flagged."""
import re
from functools import lru_cache

import requests

from .common import log

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
GOOD = ["career", "job", "hr", "talent", "recruit", "hiring", "people", "intern", "campus", "work", "join", "apply", "resume", "cv"]
BAD = ["noreply", "no-reply", "donotreply", "support", "sales", "privacy", "abuse", "legal", "billing", "accounts",
       "press", "media", "security", "grievance", "invest", "example", "sentry", "wixpress", "domain.com", "yourname",
       "email.com", "test@", "user@", "name@", "unsubscribe", "bounce", "notification", "mailer", "webmaster", "dpo@",
       "compliance", "partner", "customer", "help@", "feedback", "orders", "refund"]
PATHS = ["/careers", "/careers/", "/jobs", "/join-us", "/work-with-us", "/contact", "/contact-us", "/about", "/about-us", ""]
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) InternSearch/1.0 personal job search"}
JOB_BOARD_DOMAINS = ("internshala.com", "unstop.com", "linkedin.com", "naukri.com", "indeed.com", "glassdoor", "wellfound.com",
                     "greenhouse.io", "lever.co", "ashbyhq.com", "workable.com", "smartrecruiters.com", "ycombinator.com")


def valid_syntax(addr):
    a = (addr or "").lower()
    return bool(a) and EMAIL.fullmatch(a) is not None and not any(b in a for b in BAD) \
        and not a.endswith((".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"))


@lru_cache(maxsize=512)
def has_mx(domain):
    try:
        import dns.resolver
        return len(dns.resolver.resolve(domain, "MX", lifetime=8)) > 0
    except Exception:
        return False


def deliverable(addr):
    return valid_syntax(addr) and has_mx(addr.split("@")[1].lower())


def _rank(addr, bonus=0):
    local = addr.split("@")[0].lower()
    return sum(g in local for g in GOOD) * 10 + bonus


def from_text(text, prefer_domain=""):
    """Best application address written in a job description, or ''."""
    found = {}
    for e in EMAIL.findall(text or ""):
        e = e.lower().rstrip(".")
        if not valid_syntax(e) or any(d in e for d in JOB_BOARD_DOMAINS):
            continue
        found[e] = _rank(e, 5 if prefer_domain and e.endswith(prefer_domain) else 0)
    for e in sorted(found, key=found.get, reverse=True):
        if deliverable(e):
            return e
    return ""


@lru_cache(maxsize=256)
def from_website(domain):
    domain = (domain or "").lower().removeprefix("www.").strip("/")
    if not domain or any(d in domain for d in JOB_BOARD_DOMAINS):
        return ""
    found = {}
    for path in PATHS:
        try:
            r = requests.get(f"https://{domain}{path}", headers=UA, timeout=15)
        except requests.RequestException:
            continue
        if r.status_code != 200 or "text/html" not in r.headers.get("content-type", ""):
            continue
        page = r.text.replace("&#64;", "@").replace("%40", "@")
        for e in EMAIL.findall(page):
            e = e.lower().rstrip(".")
            if e.split("@")[1].endswith(domain.split(":")[0]) and valid_syntax(e):
                found[e] = max(found.get(e, 0), _rank(e, 5 if "career" in path or "job" in path else 0))
        if any(v >= 10 for v in found.values()):
            break  # a careers/hr address is good enough; don't crawl further
    if not found:
        return ""
    best = max(found, key=found.get)
    if found[best] == 0:  # only generic info@/hello@/contact@: usable, a person forwards it
        log.info("only a generic email on %s: %s", domain, best)
    return best if deliverable(best) else ""


def find(job):
    """Best deliverable address for this job, or '' (then it goes to the apply-yourself list)."""
    if job.get("contact_email") and deliverable(job["contact_email"]):
        return job["contact_email"]
    hit = from_text(job.get("description"), job.get("domain") or "")
    if hit:
        return hit
    try:
        return from_website(job.get("domain") or "")
    except Exception as e:
        log.warning("contact lookup failed for %s: %s", job.get("domain"), e)
        return ""
