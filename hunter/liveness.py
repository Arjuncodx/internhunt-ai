"""Is a posting still open? Checked just before an application is written, so no email or cover note is spent on a
job that has closed. Rules follow career-ops' liveness classifier (github.com/career-ops-hq/career-ops, MIT):
"Still open? It checks that the posting is still live before you write a word."

closed   - the company's job board (Greenhouse, Lever, Ashby... read through its public API) no longer lists the
           job's id,
         - the page answers 404 / 410,
         - the link lost its job id on the way (redirected to a general careers page that doesn't name the role),
         - or the page says so: "no longer accepting applications", "this job has expired", "position has been
           filled", "applications closed"... A phrase that follows "until / once / when / if..." in the same
           sentence doesn't count ("accepted until the position has been filled" means it is still open).
open     the page loads and says none of that
unknown  can't tell (robots.txt says no, blocked, bot check, sign-in wall, network error, no link): treated as
         open, never as closed. Only a clear signal closes a job.
One polite request per job (robots.txt obeyed, one request at a time per site)."""
import re
import unicodedata
from urllib.parse import urlparse

from .common import log
from .sources import ats, polite

_ROLE = r"(?:job|position|role|posting|opening|vacancy|requisition|listing|internship)"
CLOSED_TEXT = re.compile("|".join([
    rf"\b{_ROLE}\s+(?:is\s+|has\s+)?no\s+longer\s+(?:available|open|active|accepting|posted|listed|vacant)",
    rf"\b{_ROLE}\b(?:\s+\w+){{0,3}}\s+has\s+been\s+(?:filled|closed|removed)\b(?!\s+out)",
    rf"\b(?:this|the)\s+{_ROLE}\s+(?:posting\s+|listing\s+)?(?:has\s+)?expired\b",
    rf"\b(?:this|the)\s+{_ROLE}\s+(?:listing\s+|posting\s+)?is\s+(?:now\s+)?closed\b(?!-|\s+to\s+external)",
    r"\bno\s+longer\s+accepting\s+applications\b(?!\s+(?:from|via|by|through))",
    rf"\b{_ROLE}\s+(?:listing\s+|posting\s+)?not\s+found\b",
    rf"\bsorry,?\s+this\s+{_ROLE}\s+(?:was|has\s+been)\s+removed",
    r"\b(?:the\s+)?page\s+you\s+are\s+looking\s+for\s+(?:doesn't|does\s+not)\s+exist",
    rf"\bthe\s+{_ROLE}\s+you\s+are\s+looking\s+for\s+(?:may\s+have|has)\s+(?:closed|expired)",
    r"\bapplications?\s+(?:are\s+|have\s+|is\s+)?(?:now\s+)?closed\b(?!\s*\?)",
    r"(?<!will\sbe\s)\bclosed\s+on\s+(?:\d{1,2}\s+[a-z]{3}|[a-z]{3}\w*\s+\d{1,2})",
    r"\bapplication\s+(?:deadline|window)\s+has\s+passed\b",
]), re.I)
_CONDITION = re.compile(r"\b(?:until|once|when|after|before|unless|if|as\s+soon\s+as|till)\b", re.I)
BOT_CHECK = re.compile(r"just a moment|performing security verification|checking your browser before|verify you are (?:not a )?human|"
                       r"enable javascript and cookies to continue|attention required|please complete the security check|cf-ray", re.I)
SIGN_IN = re.compile(r"\b(?:sign\s?in|log\s?in|login)\b", re.I)
_HIDDEN = re.compile(r"<(script|style|noscript|template)\b[\s\S]*?</\1>", re.I)
JOB_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|(?<![0-9a-z])\d{5,}(?![0-9])", re.I)
VISIBLE_CHARS = 20_000  # a "closed" banner sits near the top; lists of other jobs further down are ignored


def visible_text(page_html):
    text = re.sub(r"<[^>]+>|&nbsp;|\s+", " ", _HIDDEN.sub(" ", page_html or ""))
    text = unicodedata.normalize("NFKD", text.replace("’", "'").replace("‘", "'"))
    return "".join(c for c in text if not unicodedata.combining(c))[:VISIBLE_CHARS]


def closed_phrase(text):
    """The first closure phrase in a page's text that isn't conditional ("until the position has been filled")."""
    for m in CLOSED_TEXT.finditer(text or ""):
        before = re.split(r"[.!?;:]\s", text[max(0, m.start() - 120):m.start()])[-1]
        if _CONDITION.search(" ".join(before.split()[-10:])):
            continue
        return m.group(0).strip()
    return ""


def _names_title(text, title):
    words = [w for w in re.findall(r"[a-z0-9+#]+", (title or "").lower()) if len(w) > 2]
    if not words:
        return True
    low = text.lower()
    return title.lower() in low or sum(w in low for w in words) >= 0.6 * len(words)


def _via_ats(url):
    """The board's own API, for job links on boards we can read: 'open' / 'closed' / '' (can't tell).
    Matched on the job's id (digits or a UUID, anywhere in the link), so branded links (?gh_jid=...) work too."""
    kind, slug = ats.detect(url)
    if not kind:
        return ""
    ids = {i.lower() for i in JOB_ID.findall(url)}
    if not ids:
        return ""
    jobs = ats.read(kind, slug)
    if jobs is None:  # board gone or unreadable: don't guess
        return ""
    for j in jobs:
        link = (j.get("url") or "").lower()
        if any(i in link for i in ids):
            return "open"
    return "closed"


def check(job):
    """('open' | 'closed' | 'unknown', why)."""
    url = (job.get("url") or "").strip()
    if not url.startswith("http"):
        return "unknown", "no link"
    try:
        via = _via_ats(url)
    except Exception as e:  # a reader bug must never close a job
        log.debug("liveness ats check failed %s: %s", url, e)
        via = ""
    if via == "closed":
        return "closed", "no longer listed on the company's job board"
    if via == "open":
        return "open", "listed on the company's job board"
    r = polite.request("GET", url, allow_redirects=True)
    if r is None:  # robots.txt, network error, 403 / 429 / 5xx
        return "unknown", "could not read the page"
    if r.status_code in (404, 410):
        return "closed", f"the job page is gone (HTTP {r.status_code})"
    if r.status_code != 200:
        return "unknown", f"HTTP {r.status_code}"
    text = visible_text(r.text)
    if BOT_CHECK.search(text[:3000]):
        return "unknown", "the site showed a bot check"
    phrase = closed_phrase(text)
    if phrase:
        return "closed", f'the page says "{phrase}"'
    asked_ids = {i.lower() for i in JOB_ID.findall(url)}
    if asked_ids and not any(i in r.url.lower() for i in asked_ids):  # redirected somewhere without the job's id
        if SIGN_IN.search(urlparse(r.url).path) or SIGN_IN.search(text[:2000]):
            return "unknown", "the link now asks you to sign in"
        if len(text) >= 300 and not _names_title(text, job.get("title")):
            return "closed", "the job link now goes to a general careers page"
        return "unknown", "redirected away from the job"
    return "open", "page loads, nothing says it closed"
