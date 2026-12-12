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


def applied_companies(con, days=60):
    """{lowercase company name or "site:<domain>": {"at", "how"}} for every company applied to in the last `days` days,
    by you or a helper, any way (Gmail, the extension, "I applied", the Jobs, Companies and Startups pages)."""
    from datetime import timedelta as _td
    cut = (now_ist() - _td(days=days)).isoformat()
    names = {}
    for r in con.execute("SELECT key, name, domain FROM companies WHERE status='tracked'"):
        names[r["key"]] = (r["name"] or "", (r["domain"] or "").removeprefix("www."))
    if con.execute("SELECT 1 FROM sqlite_master WHERE name='startups'").fetchone():
        for r in con.execute("SELECT key, company_key, name FROM startups"):
            names.setdefault(r["company_key"] or r["key"], (r["name"] or "", r["key"]))
    out = {}
    for key, e in by_company(con).items():
        if (e.get("at") or "") < cut:
            continue
        hit = {"at": e.get("at") or "", "how": e.get("how") or ""}
        name, dom = names.get(key, ("", ""))
        if key.startswith("site:"):
            dom = dom or key[5:]
        if key.startswith("name:"):
            name = name or key[5:].replace("-", " ")
        if co_norm(name):
            out[co_norm(name)] = hit
        if dom:
            out["site:" + _base_domain(dom)] = hit
    for r in con.execute("SELECT company, at, how FROM applications WHERE at >= ?", (cut,)):
        if co_norm(r["company"]):
            out.setdefault(co_norm(r["company"]), {"at": r["at"], "how": HOW.get(r["how"], r["how"])})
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


# ---------------------------------------------------------------- Gmail is the record of what you applied to
# Every application-like email in your Sent folder, and every "thank you for applying" email a company sends you,
# counts as an application to that company, whether or not InternSearch had found the job. Nobody presses anything.
import hashlib  # noqa: E402

FREE_MAIL = ("gmail.com", "googlemail.com", "outlook.com", "hotmail.com", "live.com", "yahoo.com", "yahoo.co.in",
             "rediffmail.com", "icloud.com", "proton.me", "protonmail.com", "zoho.com", "zohomail.in")
# hiring systems and job sites that send mail for many companies: the company is read from the text, not the domain
MAIL_SERVICES = re.compile(r"(?:^|\.)(?:kekamail|ashbyhq|greenhouse-mail|greenhouse|lever|recooty|adp|myworkday|workday|"
                           r"smartrecruiters|zohorecruit|freshteam|darwinbox|icims|successfactors|taleo|workable|"
                           r"breezy|recruitee|teamtailor|bamboohr|jobvite|hirist|cutshort|instahyre|indeed|unstop|linkedin|"
                           r"naukri|internshala|wellfound|foundit|glassdoor|apna|sendgrid|mailgun|amazonses|tcsion|"
                           r"ambitionbox|gradpartners|codolio|shine|timesjobs|monsterindia|hirect|superset)\.[a-z.]+$", re.I)
# job sites and newsletters that only advertise: their mail never means you applied anywhere
NEWSLETTER = re.compile(r"(?:^|\.)(?:tcsion|ambitionbox|gradpartners|codolio|unstop\.news|mailers\.internshala|"
                        r"match\.indeed|hi\.wellfound)\.?[a-z.]*$", re.I)


def co_norm(name):
    """'Seaport AI', 'SeaportAI Pvt Ltd' -> 'seaport': the same company whatever way it is written (as store.js coName)."""
    n = re.sub(r"&", " and ", (name or "").lower())
    n = re.sub(r"\b(private|pvt|ltd|limited|llp|llc|inc|corp(oration)?|co|company|technologies|technology|tech|solutions|"
               r"labs?|software|systems|india|global|ai)\b\.?", " ", n)
    n = re.sub(r"[^a-z0-9]+", "", n)
    while len(n) > 5:  # 'seaportai', 'zentrixtech': the same ending written as one word
        m = re.sub(r"(?:ai|tech|labs?|technologies|solutions|software|systems|india|pvtltd|ltd|inc)$", "", n)
        if m == n or len(m) < 3:
            break
        n = m
    return n
_NOT_COMPANY = re.compile(r"(?:^|\.)(?:tce\.edu|example\.com|googlemail\.com)$", re.I)
_APPLY_SUBJ = re.compile(r"\b(appl(?:y|ying|ied|ication)s?|intern(?:ship)?s?|fresher|resume|cv|opening|position|role|"
                         r"job|hiring|candidature|vacanc(?:y|ies))\b", re.I)
_APPLY_TEXT = re.compile(r"\b(?:i(?:'m| am)?\s+(?:writing to |would like to |want to |wish to |'d like to )?apply\w*|applying for|"
                         r"application for|my (?:resume|cv)|resume (?:is )?attached|attached (?:my |is my )?(?:resume|cv)|"
                         r"room for an intern|intern or fresher|(?:intern|internship|fresher) (?:role|position|opening))\b", re.I)


def _base_domain(dom):
    parts = dom.lower().removeprefix("www.").split(".")
    n = 3 if len(parts) >= 3 and parts[-2] in ("co", "ac", "org", "net", "gov", "com", "edu") and len(parts[-1]) == 2 else 2
    return ".".join(parts[-n:])


def _company_by_domain(con, dom):
    """(company_key, name) of a company or startup at this domain, else ("site:<domain>", Name-from-domain)."""
    base = _base_domain(dom)
    for d in dict.fromkeys((dom, base)):
        r = con.execute("SELECT key, name FROM companies WHERE domain IN (?,?) LIMIT 1", (d, "www." + d)).fetchone()
        if r:
            return r["key"], r["name"] or d
        if con.execute("SELECT 1 FROM sqlite_master WHERE name='startups'").fetchone():
            r = con.execute("SELECT key, company_key, name FROM startups WHERE key=?", (d,)).fetchone()
            if r:
                return r["company_key"] or r["key"], r["name"] or d
    return f"site:{base}", base.split(".")[0].replace("-", " ").title()


def _company_by_name(con, name):
    n = (name or "").strip()
    for q in ("SELECT key, name FROM companies WHERE lower(name)=? LIMIT 1",):
        r = con.execute(q, (n.lower(),)).fetchone()
        if r:
            return r["key"], r["name"]
    if con.execute("SELECT 1 FROM sqlite_master WHERE name='startups'").fetchone():
        r = con.execute("SELECT key, company_key, name FROM startups WHERE lower(name)=? LIMIT 1", (n.lower(),)).fetchone()
        if r:
            return r["company_key"] or r["key"], r["name"]
    return "name:" + re.sub(r"[^a-z0-9]+", "-", n.lower()).strip("-"), n


def role_from_subject(subject):
    """'Application – Data Engineer (Fabric), Chennai | Arjun A' -> 'Data Engineer (Fabric), Chennai'."""
    s = re.sub(r"^\s*(?:(?:re|fwd?)\s*:\s*)+", "", subject or "", flags=re.I)
    s = re.sub(r"^(?:subject:\s*)?(?:job\s+)?(?:application|apply(?:ing)?)\s*(?:for\s+(?:the\s+)?|to\s+|[-–:|]\s*)?(?:the\s+)?",
               "", s, flags=re.I)
    s = re.split(r"\s[|]\s|\s[-–]\s|\s[-–]$", s + " ")[0]
    return re.sub(r"\s+(?:position|role)$", "", s.strip(" -–|:"), flags=re.I)[:90]


def is_application(subject, text, files, addr):
    """Does this sent email apply for a job / internship? Personal addresses (gmail.com...) need the subject to say
    so; company addresses need the subject or the opening lines."""
    dom = addr.rsplit("@", 1)[-1]
    attached_cv = any(re.search(r"resume|\bcv\b|curriculum", f or "", re.I) for f in files)
    if dom in FREE_MAIL:
        return bool(_APPLY_SUBJ.search(subject) and (_APPLY_TEXT.search(text) or attached_cv))
    return bool(_APPLY_SUBJ.search(subject) or _APPLY_TEXT.search(text[:1200]) or attached_cv)


def external(addrs, me):
    return any(a != me.lower() and not _NOT_COMPANY.search(a.rsplit("@", 1)[-1]) and "daemon" not in a for a in addrs)


def _mark_jobs(con, company="", role="", addr="", domain=""):
    """Jobs on the Jobs page that this application is for: the same HR address, or the same company (by name or
    website) with most of the role's words. Returns how many were marked."""
    n = 0
    if addr:
        n += con.execute("""UPDATE jobs SET user_status='applied' WHERE lower(contact_email)=?
                            AND COALESCE(user_status,'') NOT IN ('applied','interview','offer')""", (addr,)).rowcount
    words = _toks(role)
    if not words:
        return n
    rows = con.execute("""SELECT id, title FROM jobs WHERE COALESCE(user_status,'') NOT IN ('applied','interview','offer','hidden')
                          AND (lower(company)=? OR (?!='' AND domain IN (?, ?)))""",
                       ((company or "").strip().lower(), domain, domain, "www." + domain)).fetchall()
    for r in rows:
        t = _toks(r["title"])
        if t and len(t & words) / len(t) >= 0.5:
            con.execute("UPDATE jobs SET user_status='applied' WHERE id=?", (r["id"],))
            n += 1
    return n


def from_sent(con, msgs, me):
    """Record every application you emailed (Gmail Sent). Returns [(company, role)] newly recorded."""
    setup(con)
    new = []
    for m in msgs:
        for name, addr in m["to"]:
            if not external([addr], me) or not is_application(m["subject"], m["text"], m["files"], addr):
                continue
            dom = addr.rsplit("@", 1)[-1]
            if dom in FREE_MAIL:
                j = con.execute("SELECT company FROM jobs WHERE lower(contact_email)=? ORDER BY found_at DESC LIMIT 1",
                                (addr,)).fetchone()
                key, company = f"mail:{addr}", (j["company"] if j else (name or addr.split("@")[0]))
            else:
                key, company = _company_by_domain(con, dom)
            role = role_from_subject(m["subject"])
            oid = "mail:" + hashlib.md5(f"{m['key']}|{addr}".encode()).hexdigest()[:12]
            if record(con, key, company, oid, role, f"mailto:{addr}", "sent"):
                new.append((company, role))
            _mark_jobs(con, company, role, addr, "" if dom in FREE_MAIL else _base_domain(dom))
            if dom not in FREE_MAIL and con.execute("SELECT 1 FROM sqlite_master WHERE name='startups'").fetchone():
                con.execute("""UPDATE startups SET user_state='emailed', user_at=? WHERE key IN (?,?)
                               AND COALESCE(user_state,'') IN ('','saved')""", (now_ist().isoformat(), dom, _base_domain(dom)))
            _mark_startup(con, key, company, "" if dom in FREE_MAIL else dom)
    con.commit()
    return new


_CONF = [re.compile(p, re.I) for p in (
    r"applying to (?P<co>[^.,\n]{2,60}?) for the (?:role|position) of (?P<role>[^.\n]{2,90}?)(?: through|\.|,|$)",
    r"appl(?:ying|ication) for the (?P<role>[^.\n]{2,90}?) (?:role|position|opening|job) at (?P<co>[^.!,\n]{2,60})",
    r"application for (?P<role>[^.\n]{2,90}?) at (?P<co>[^.\n]{2,60}?) (?:has been|was|is) ",
    r"applying for the (?P<role>[^.\n]{2,90}?) at (?P<co>[^.!,\n]{2,60})",
    r"(?:applying to|interest in (?:a career at |joining |working (?:at|with) )?) ?(?P<co>[A-Z][\w&®.' -]{1,50}?)(?:[.!,]| for | through|$)",
    r"(?:hr|hiring|talent|recruiting) team (?:at|of) (?P<co>[A-Z][^.\n]{1,50}?)(?: using|\.|,)",
    r"application was sent to (?P<co>[A-Z][^.\n,!]{1,50}?)(?:\s{2}|[.,!\n]|$)",                    # LinkedIn
    r"(?P<co>[A-Z][\w&.' -]{1,40}?) is interested in your application",                         # Internshala
    r"(?:interview|career|candidature) with (?P<co>[A-Z][^.\n,]{1,60}?)(?: private limited| pvt| ltd|[.,]|$)",
    r"application for (?:the )?(?P<role>[^.\n]{2,90}?) (?:role|position)\b",
    r"\bposition:\s*(?P<role>[^\n|]{2,80})",
)]
_SUBJ_CO = re.compile(r"^(?P<co>[^-–|:]{2,40}?)\s*[-–|:]\s*(?:we have received|thank|application)", re.I)
_NOT_A_NAME = re.compile(r"^(?:the|our|a|an|this|your|us|you|it|joining|pursuing|attending)\b|\bposition\b|\brole\b|"
                         r"\b(?:career|with|working|applying)\b", re.I)
_SENDER_JUNK = re.compile(r"\s*(?:[-–|]\s*)?\b(?:hiring|recruit\w*|talent|careers?|team|hr|jobs|people|notifications?|"
                          r"private limited|pvt\.? ?ltd\.?|limited|inc\.?|llc)\b.*$", re.I)


def confirmation_facts(m):
    """(company, role) from a confirmation email, '' where unknown."""
    text = f"{m.get('snippet') or ''}"
    co = role = ""
    for rx in _CONF:
        x = rx.search(text)
        if not x:
            continue
        g = x.groupdict()
        if not co and g.get("co") and not _NOT_A_NAME.search(g["co"].strip()):
            co = g["co"].strip(" .!'’")
        if not role and g.get("role"):
            role = g["role"].strip(" .")
        if co and role:
            break
    if not co:
        x = _SUBJ_CO.search(m.get("subject") or "")
        if x and not _NOT_A_NAME.search(x.group("co")):
            co = x.group("co").strip()
    if not co and not MAIL_SERVICES.search(m.get("from", "").rsplit("@", 1)[-1]):
        co = _SENDER_JUNK.sub("", m.get("name") or "").strip(" -–|")
        co = re.sub(r"\s+india$", "", co, flags=re.I)
    return co[:60], role[:90]


def _mark_startup(con, key, name="", dom=""):
    """The Startups page shows this startup under Applied (its own site, its name, or its company key)."""
    if not con.execute("SELECT 1 FROM sqlite_master WHERE name='startups'").fetchone():
        return
    keys = {k for k in (dom, _base_domain(dom) if dom else "", key, key[5:] if key.startswith("site:") else "") if k}
    n = co_norm(name)
    rows = con.execute("SELECT key, name, company_key FROM startups WHERE COALESCE(user_state,'') IN ('','saved')").fetchall() \
        if n else []
    keys |= {r["key"] for r in rows if co_norm(r["name"]) == n}
    for k in keys:
        con.execute("""UPDATE startups SET user_state='applied', user_at=? WHERE (key=? OR company_key=?)
                       AND COALESCE(user_state,'') IN ('','saved')""", (now_ist().isoformat(), k, k))


def from_confirmations(con, msgs):
    """Record the application each 'we received your application' email confirms. Returns [(company, role)] new."""
    setup(con)
    new = []
    for m in msgs:
        dom = m.get("from", "").rsplit("@", 1)[-1].lower()
        if NEWSLETTER.search(dom):
            continue
        co, role = confirmation_facts(m)
        if not co and MAIL_SERVICES.search(dom):
            x = re.match(r"(?:assignment|interview|message) from (?P<co>[A-Z][\w&.' -]{1,40})$", m.get("subject") or "", re.I)
            co = x.group("co").strip() if x else ""
        if dom and dom not in FREE_MAIL and not MAIL_SERVICES.search(dom):
            key, name = _company_by_domain(con, dom)  # the company's own mail domain names it best
            co = co or name
        elif co:
            key, name = _company_by_name(con, co)
        else:
            continue  # a job site's mail that names no company (e.g. "Indeed Application: Data Science Intern")
        oid = "conf:" + hashlib.md5(m["key"].encode()).hexdigest()[:12]
        if record(con, key, co or name, oid, role, "", "email"):
            new.append((co or name, role))
        _mark_jobs(con, co or name, role)
        _mark_startup(con, key, co or name, "" if dom in FREE_MAIL or MAIL_SERVICES.search(dom) else dom)
    con.commit()
    return new
