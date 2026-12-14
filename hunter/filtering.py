"""Cheap rule filter before spending LLM calls. Location never rejects; it only adds a boost."""
import re

from .common import CONFIG, age_days

EXP = re.compile(r"(\d+)\s*\+?\s*(?:-|to)?\s*\d*\s*\+?\s*(?:years?|yrs?)\s+(?:of\s+)?(?:\w+\s+){0,3}experience", re.I)
COUNT_LISTING = re.compile(r"\b\d+\s+.*\b(jobs|vacancies|openings)\b", re.I)
MONTH_YEAR = re.compile(r"\b(january|february|march|april|may|june|july|august|september|october|november|december)\s+\d{4}\b", re.I)


def listing_page(company, title):
    """True for aggregator listing pages ('2 LLM Developer Internship Jobs and Vacancies - 9 October 2026')."""
    c, t = (company or "").strip().lower(), title or ""
    if c in ("", "unknown", "n/a", "confidential") and re.search(r"jobs|vacancies", t, re.I):
        return True
    return bool(COUNT_LISTING.search(t) or MONTH_YEAR.search(t))


def _term_in(term, t):
    """A short plain word ('gis', 'iot', 'ocr', 'sde', 'vp') must be a whole word: 'gis' is not in 'registered' or
    'logistics'. Longer or spaced terms ('data scien', ' ai ') keep matching as written."""
    core = term.strip()
    if core.isalpha() and len(core) <= 4:
        return re.search(r"(?<![a-z])" + re.escape(core) + r"(?![a-z])", t) is not None
    return term in t


def title_ok(title):
    t = f" {title.lower()} "
    roles = CONFIG["roles"]
    if any(_term_in(x, t) for x in roles["exclude"]):
        return False, "senior/excluded title"
    if not any(_term_in(x, t) for x in roles["include"]):
        return False, "role not in target list"
    return True, ""


EXP_MIN = re.compile(r"(?:minimum|min\.?|at\s+least|atleast)\s+(?:of\s+)?(\d+)\s*\+?\s*(?:years?|yrs?)", re.I)
EXP_SHORT = re.compile(r"(?:experience|exp)\s*[:\-–]?\s*(\d+)\s*(?:\+|-|–|to)?\s*\d*\s*(?:years?|yrs?)", re.I)
FRESHER_OK = re.compile(r"\bfreshers?\b(?!\s+(?:not|need\s+not)\b)|\bnew\s+grad|\b(?:recent|fresh)\s+graduates?\b|\b0\s*(?:-|–|to)\s*\d+\s*(?:years?|yrs?)"
                        r"|\bno\s+(?:prior\s+)?(?:work\s+)?experience\s+(?:is\s+)?(?:required|needed)|\bentry[- ]level\b|\b20(?:25|26|27)\s+(?:batch|graduates?|pass[- ]?outs?)", re.I)
# "SDE 2", "SDET 3", "Engineer II", "L3": levels above entry
TITLE_LEVEL = re.compile(r"\b(?:sde|sdet|swe|engineer|developer|analyst|scientist|programmer)\s*[-–]?\s*(?:[2-9]|ii|iii|iv)\b"
                         r"|\b(?:level|l)\s*[-–]?\s*[2-9]\b|\bmid[- ]?(?:level|senior)\b|\bexperienced\b", re.I)


def experience_ok(text, kind="job"):
    """You're a fresher: a job that asks for 1+ years is dropped ("0-2 years" and "freshers can apply" are fine).
    Internships tolerate "1 year of coding experience" but not 2+ years."""
    text = text or ""
    limit = 2 if kind == "internship" else 1
    fresher = bool(FRESHER_OK.search(text))
    for rx in (EXP, EXP_MIN, EXP_SHORT):
        for m in rx.finditer(text):
            n = int(m.group(1))
            if n > 15:  # "40+ years of experience" is the company's history, not a requirement
                continue
            if n >= 3 or (n >= limit and not (fresher and n <= 1)):
                return False, f"needs {n}+ years"
    return True, ""


def level_ok(title):
    m = TITLE_LEVEL.search(title or "")
    return (False, f"above entry level ('{m.group(0).strip()}')") if m else (True, "")


SOUTH_CODES = re.compile(r"(?:^|[\s,(])(TN|KA|KL|TS|TG|AP|PY)(?:$|[\s,)])")  # Indeed India writes states as codes: "TN, India"


def _has(loc, words):
    """Whole-word match: "india" must not match "Indiana"."""
    return any(re.search(r"(?<![a-z])" + re.escape(w) + r"(?![a-z])", loc) for w in words)


def region(location):
    loc = (location or "").lower()
    lc = CONFIG["locations"]
    if SOUTH_CODES.search(location or "") and not _has(loc, lc.get("south_india_words") or []):
        return "tamil_nadu" if SOUTH_CODES.search(location).group(1) == "TN" else "south_india"
    if _has(loc, lc["tamil_nadu_words"]):
        return "tamil_nadu"
    if _has(loc, lc.get("south_india_words") or []):
        return "south_india"
    if _has(loc, lc["india_words"]):
        return "india"
    if _has(loc, lc["remote_words"]):
        return "remote"
    return "abroad" if loc.strip() else "unknown"


def is_remote(location, desc=""):
    """Remote if the location says so, or (no location given) the description says the job is remote."""
    loc = (location or "").lower()
    if any(w in loc for w in CONFIG["locations"]["remote_words"]):
        return True
    if not loc.strip():
        return bool(re.search(r"\b(fully remote|100% remote|remote (?:role|job|position|internship)|work from home|wfh)\b",
                              (desc or "")[:3000], re.I))
    return False


def location_boost(location):
    b = CONFIG["locations"]["boost"]
    r = region(location)
    south = b.get("south_india", 0) + b.get("india", 0)
    bonus = {"tamil_nadu": b["tamil_nadu"] + south, "south_india": south, "india": b.get("india", 0)}.get(r, 0)
    if is_remote(location):
        bonus = max(bonus, b["remote"])
    return bonus


def too_old(posted_at, source=""):
    """(True, note) if the posting is older than freshness.max_age_days. Unknown dates follow freshness.unknown_date.
    Openings read from a company's own careers page / job board are still open while they are listed there, so
    they get the longer freshness.careers_max_age_days."""
    fc = CONFIG.get("freshness") or {}
    age = age_days(posted_at)
    if age is None:
        return (fc.get("unknown_date") == "reject"), "posting date unknown"
    n = fc.get("max_age_days", 7)
    if (source or "").startswith("careers:"):
        n = fc.get("careers_max_age_days", 120)
    return age > n, f"older than {n} days"


def freshness_boost(posted_at):
    """+5 if posted within freshness.boost_days, 0 otherwise or if the date is unknown."""
    age = age_days(posted_at)
    return 5 if age is not None and age <= (CONFIG.get("freshness") or {}).get("boost_days", 2) else 0


def posted_label(posted_at):
    age = age_days(posted_at)
    return "unknown" if age is None else f"{int(age)}d ago"


# ---------------------------------------------------------------- strict fake / paid-program filter
# Anything that asks the candidate for money, or is a course dressed up as an internship, is dropped.
FEE = re.compile(
    r"(registration|enrol?l?ment|training|course|program(?:me)?|joining|processing|certificat(?:e|ion)|kit|security|"
    r"refundable|admission|onboarding|application|interview|placement|documentation|verification|laptop|internship)\s+(fee|fees|charges?|deposit|amount)\b"
    r"|\b(pay|deposit|invest)\s+(?:a\s+|the\s+)?(?:nominal\s+|one[- ]time\s+|small\s+)?(?:fee|amount|rs\.?|inr|₹)"
    r"|\b(?:rs\.?|inr|₹)\s?\d[\d,]*\s*(?:/-)?\s*(?:as|towards|for)\s+(?:the\s+)?(?:registration|training|course|certificate|kit)"
    r"|fee\s+(?:of|is)\s+(?:rs\.?|inr|₹)|paid\s+training\s+program|internship\s+fee|pay\s+(?:to|for)\s+(?:join|the\s+internship)",
    re.I)
COURSE_TITLE = re.compile(
    r"\b(course|bootcamp|boot camp|masterclass|workshop|certification program|training program(?:me)?|"
    r"summer training|winter training|industrial training|live project training|webinar|cohort|fellowship program)\b", re.I)
SCAM = re.compile(
    r"(whatsapp|telegram)\s+(only|us\s+on|at\s+\+?\d)|earn\s+(?:up\s*to\s+)?(?:rs\.?|₹)\s?\d[\d,]*\s*(?:per|/)\s*day"
    r"|no\s+interview\s+required|guaranteed\s+(?:job|placement)|100%\s+(?:job|placement)\s+(?:guarantee|assistance)"
    r"|data\s+entry\s+work\s+from\s+home|part[- ]time\s+online\s+job|daily\s+payout|captcha\s+typing|form\s+filling\s+job"
    r"|pay(?:ment)?\s+(?:via|through|by|on)\s+(?:upi|gpay|google\s*pay|phonepe|paytm)|payment\s+link|selected\s+directly\s+without"
    r"|task[- ]based\s+(?:work|job|earning)|(?:like|review|rating)\s+(?:and|&)?\s*(?:share|review|rate)?\s*tasks"
    r"|earn\s+(?:rs\.?|₹)\s?\d[\d,]*\s*(?:daily|per\s+day|a\s+day)", re.I)
UNPAID = re.compile(r"\bunpaid\b|\bno\s+stipend\b|\bwithout\s+stipend\b|\bstipend\s*:\s*(?:nil|none|0)\b|\bvolunteer(?:ing)?\s+(?:role|position|opportunity)\b", re.I)


# Training institutes, ed-techs, placement outfits and certificate mills that post "internships" to sell courses.
COURSE_COMPANY = re.compile(
    r"\b(trainings?|academy|academi|institute|edu(?:tech|cation|cations|care|verse|hub|nest)?|e-?learning|"
    r"learnings?|skills?|skilling|upskill\w*|courses?|tutorials?|coaching|classes|bootcamps?|certif\w*|"
    r"careers?|placements?|internships?|interns|mentors?|mentorship|campus|talent\s*(?:hub|hunt|bridge|xplore|explore|corner|zone|sprint|edge|acquisition|search|scout|ship|pro|solutions?)|"
    r"hr\s*(?:solutions?|consult\w*|services)|human\s+resources?|outsourcing\s+services|"
    r"job\s*(?:hub|point|guru|seekers?)|jobs|hiring\s*(?:hub|point)|recruit\w*|staffing|manpower|consultancy\s+services)\b", re.I)
# Well-known staffing / recruitment firms: they post roles for clients, not their own.
STAFFING_BRANDS = re.compile(
    r"\b(randstad|adecco|manpowergroup|teamlease|quess|ciel\s*hr|kelly\s*services|allegis|teksystems|hays|michael\s*page|"
    r"robert\s*half|careernet|abc\s*consultants|xpheno|mafoi|ma\s*foi|kforce|insight\s*global|aerotek|collabera|"
    r"randstad\s*india|people\s*prime|peopleprime|innovsource|genius\s*consultants|tekpillar|stafftrain)\b", re.I)
_REAL_LEARNING = re.compile(r"\b(machine|deep|reinforcement|federated)\s+learning\b", re.I)
NGO = re.compile(r"\b(foundation|trust|ngo|charitable|welfare|society|sansthan|samiti|seva|mission)\b", re.I)
# A "program" for "participants" with a curriculum, batches and seats is a course, whatever its title says.
COURSE_STRONG = re.compile(
    r"\bcurriculum\b|\bsyllabus\b|\benrol?l\s+(?:now|today|in\s+(?:the|our)\s+(?:course|program))\b"
    r"|\bbatch\s+(?:starts?|begins?|commences?)\b|\b(?:limited|few)\s+seats\b|\bseats?\s+(?:are\s+)?(?:limited|filling)\b"
    r"|\blive\s+(?:classes|lectures)\b|\bcourse\s+(?:fee|duration|modules?)\b"
    r"|\bpay\s+after\s+placement\b|\bincome\s+share\s+agreement\b|\bupskilling\s+program\b"
    r"|\btraining\s*(?:\+|cum|and|&)\s*internship\b|\binternship\s*(?:\+|cum|and|&)\s*training\b"
    r"|\bcertificate\s+(?:on|upon|after)\s+(?:successful\s+)?completion\s+of\s+(?:the\s+)?(?:course|training|program)", re.I)
COURSE_SOFT = re.compile(
    r"\blearning[- ]oriented\b|\b(?:program|internship)\s+(?:is\s+)?designed\s+(?:for|to)\b|\bmentor(?:ship|-led|ed)\b"
    r"|\bhands[- ]on\s+training\b|\blearn\s+(?:from\s+)?(?:industry\s+)?experts\b|\bmodules?\b|\bweek(?:ly)?\s+\d+\b"
    r"|\b(?:two|three|one|1|2|3)[- ]month\s+program\b|\bcertificate\s+of\s+completion\b|\bstrengthen\s+their\b"
    r"|\bopen\s+to\s+(?:all\s+)?(?:freshers\s+and\s+experienced|students\s+and\s+professionals)\b|\bself[- ]paced\b"
    r"|\bparticipants?\b|\brecorded\s+(?:lectures|sessions|videos)\b|\btraining\s+(?:modules?|content)\b"
    r"|\bproject[- ]based\s+learning\b|\bassignments?\b|\bdoubt\s+(?:clearing|sessions?)\b|\bplacement\s+assistance\b", re.I)


_BLOCKED_RE = (None, None)  # (blocklist it was built from, one compiled regex for every name)


def _blocked_company(company):
    global _BLOCKED_RE
    raw = list((CONFIG.get("paid_course_filter") or {}).get("companies") or [])
    if _BLOCKED_RE[0] != raw:  # built once, rebuilt only if the blocklist changes (was millions of regexes per run)
        names = {str(n).lower() for n in raw if n}
        alts = "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))
        _BLOCKED_RE = (raw, re.compile(r"(?<![a-z0-9])(?:" + alts + r")(?![a-z0-9])") if alts else None)
    rx = _BLOCKED_RE[1]
    return bool(rx and rx.search((company or "").lower()))


def course_check(job):
    """(False, why) for course sellers and certificate mills posing as internships, even when no fee is written."""
    company, title = job.get("company") or "", job.get("title") or ""
    desc = (job.get("description") or "")[:8000]
    if _blocked_company(company):
        return False, "course/training company (blocklist)"
    if COURSE_COMPANY.search(_REAL_LEARNING.sub(" ", company)):
        return False, "course/training/placement company"
    pay = f"{job.get('pay') or ''} {desc[-400:]}".lower()
    # only internships (a "Trust" or "Society" company hiring a salaried Software Engineer is a real job)
    if NGO.search(company) and re.search(r"intern|trainee|volunteer|fellow", title, re.I) and (UNPAID.search(pay) or "unpaid" in pay or "not listed" in pay or "stipend" not in pay):
        return False, "NGO certificate internship (unpaid)"
    m = COURSE_STRONG.search(desc)
    if m:
        before = desc[max(0, m.start() - 40):m.start()].lower()
        if not re.search(r"\b(no|not|never|without)\b[^.]*$", before):
            return False, f"course/training program ('{m.group(0)[:30]}')"
    soft = {x.group(0).lower() for x in COURSE_SOFT.finditer(desc)}
    if len(soft) >= 3:
        return False, f"course/training program ({', '.join(sorted(soft)[:3])})"
    return True, ""


_PAY_NEG = re.compile(r"\b(no|not|never|zero|without|free of|don't|do not|doesn't|does not|nor|cover|covers|covered|"
                      r"reimburs\w*|sponsor\w*|waived?|refunded)\b[^.]*$", re.I)
_PAY_WHO = re.compile(r"\b(you|your|candidates?|interns?|students?|applicants?|participants?|trainees?|selected|aspirants?)\b"
                      r"|(?:₹|\brs\.?|\binr|\$|\busd)\s?\d", re.I)
_PAY_TO_YOU = re.compile(r"^\W{0,10}(?:₹|rs\.?|inr|\$|usd)?\s?[\d,.]+\s*(?:usd|inr)?\s*(?:/|per)\s*(?:hour|hr|month|mo|annum|year|day)"
                         r"|^[^.]{0,30}\b(?:stipend|salary|ctc)\b", re.I)


def asks_to_pay(text):
    """The words where a page asks the candidate for money (a training / registration / certificate fee...), or "".
    "We never charge a registration fee" does not count. A stipend paid TO you is fine and never matches."""
    for m in FEE.finditer(text or ""):
        before = text[max(0, m.start() - 100):m.start()]
        if _PAY_NEG.search(before):
            continue  # "we never charge a fee", "we cover the application fees"
        if _PAY_TO_YOU.search(text[m.end():m.end() + 60]):
            continue  # "Pay amount: $25 per hour" is pay TO you
        if not _PAY_WHO.search(text[max(0, m.start() - 100):m.end() + 100]):
            continue  # "processing fees", "placement fees" of a business, not something you are asked to pay
        return m.group(0)[:40]
    return ""


def blocked_company(name):
    """On the course-seller blocklist (config paid_course_filter.companies), by name or website."""
    return _blocked_company(name)


def scam_check(job):
    """(False, why) for fee-charging / course / scam listings. Rules only; the AI double-checks later.
    Unpaid and paid internships are both fine: only listings that ask YOU to pay are blocked."""
    title, desc = job.get("title") or "", (job.get("description") or "")[:8000]
    if COURSE_TITLE.search(title):
        return False, "course/training, not a job"
    ok, why = course_check(job)
    if not ok:
        return False, why
    for src in (title, desc):
        hit = asks_to_pay(src)
        if hit:
            return False, f"asks candidate to pay ('{hit}')"
    m = SCAM.search(desc)
    if m:
        return False, f"scam sign ('{m.group(0)[:40]}')"
    return True, ""


# ---------------------------------------------------------------- academic cutoff (candidate CGPA vs posting)
CGPA_REQ = re.compile(r"(?:cgpa|gpa|cpi)\D{0,25}?(\d{1,2}(?:\.\d{1,2})?)\s*(?:/\s*10|out of 10|and above|\+|or above|or more)?"
                      r"|(\d{1,2}(?:\.\d{1,2})?)\s*(?:/\s*10\s*)?(?:cgpa|gpa|cpi)", re.I)
PCT_REQ = re.compile(r"(\d{2})\s*%\s*(?:and above|or above|or more|\+)?\s*(?:marks\s+)?(?:throughout|in all|aggregate|across|in\s+(?:10th|ssc|x)\b.*?(?:graduation|degree|b\.?\s?e|b\.?\s?tech))", re.I)


def academic_ok(text):
    """False if the posting states a CGPA/percentage cutoff above the candidate's (MASTER academics)."""
    from .common import MASTER
    ac = MASTER.get("academics") or {}
    cg = float(ac.get("cgpa") or 10)
    for m in CGPA_REQ.finditer(text or ""):
        v = float(m.group(1) or m.group(2))
        if 5 <= v <= 10 and v > cg + 0.05:
            return False, f"needs CGPA {v:g}+ (you have {cg:g})"
    for m in PCT_REQ.finditer(text or ""):
        v = int(m.group(1))
        if 50 <= v <= 95 and v > cg * 10:  # CGPA -> % (Anna University: x10)
            return False, f"needs {v}% throughout"
    return True, ""


# ---------------------------------------------------------------- labels for the web app
INTERN = re.compile(r"\bintern(ship)?s?\b|\btrainee\b|\bapprentice", re.I)
FRESHER = re.compile(r"\b(fresher|graduate|entry[- ]level|junior|associate|new grad|campus|0\s*-\s*[12]\s*(?:years|yrs))\b", re.I)
BOARD_SOURCES = ("greenhouse", "lever", "ashby", "workable", "smartrecruiters", "recruitee", "careers:")
MASS_PORTALS = ("linkedin", "naukri", "indeed", "internshala", "glassdoor", "foundit", "monster", "shine")


def job_kind(title, desc=""):
    if INTERN.search(title or ""):
        return "internship"
    if FRESHER.search(title or "") or FRESHER.search((desc or "")[:3000]):
        return "fresher"
    return "job"


def work_mode(location, desc=""):
    t = f"{location} {(desc or '')[:3000]}".lower()
    if "hybrid" in t:
        return "hybrid"
    if re.search(r"\bremote\b|work from home|\bwfh\b", t):
        return "remote"
    return "onsite"


APPLICANTS = re.compile(r"(?:over\s+)?(\d[\d,]*)\+?\s+applicants|(\d[\d,]*)\+?\s+(?:people\s+)?(?:have\s+)?applied", re.I)


def competition(job, company_type="", applicants=None):
    """(low|medium|high, why). Lower = fewer people likely competing. Heuristic, not a promise."""
    src = (job.get("source") or "").lower()
    text = f"{job.get('description') or ''}"[:6000]
    if applicants is None:
        m = APPLICANTS.search(text)
        applicants = int((m.group(1) or m.group(2)).replace(",", "")) if m else None
    if applicants is not None:
        lvl = "low" if applicants < 50 else "medium" if applicants < 150 else "high"
        return lvl, f"{applicants} applicants listed"
    pts, why = 0, []
    if any(b in src for b in BOARD_SOURCES):
        pts -= 2; why.append("posted only on the company's own careers page")
    if any(p in src or p in (job.get("url") or "").lower() for p in MASS_PORTALS):
        pts += 2; why.append("on a mass job portal")
    ct = (company_type or "").lower()
    if ct in ("startup", "ai_company"):
        pts -= 1; why.append("small company")
    elif ct in ("big_tech", "big_it_services", "conglomerate"):
        pts += 2; why.append("big brand")
    age = age_days(job.get("posted_at"))
    if age is not None and age <= 3:
        pts -= 1; why.append("posted in the last 3 days")
    elif age is not None and age > 14:
        pts += 1; why.append("open for 2+ weeks")
    if region(job.get("location")) == "remote" and "india" not in (job.get("location") or "").lower():
        pts += 2; why.append("worldwide remote")
    lvl = "low" if pts <= -2 else "medium" if pts <= 1 else "high"
    return lvl, "; ".join(why) or "no strong signal"


TITLE_YEARS = re.compile(r"(\d+)\s*(?:-|to)\s*\d+\s*(?:yrs?|years?)|(\d+)\s*\+\s*(?:yrs?|years?)", re.I)


OPEN_REMOTE = ["worldwide", "global", "anywhere", "apac", "asia pacific", "asia", "international", "full time", "full-time",
               "part time", "fully", "work", "from", "home", "first", "only", "friendly", "hybrid", "office", "ok", "time zone",
               "timezone", "ist", "flexible", "contract", "and", "or", "in", "the"]


def _remote_locked_abroad(location):
    """'Remote (US)', 'Remote - Germany': remote, but only for residents of another country."""
    lc = CONFIG["locations"]
    loc = f" {(location or '').lower()} "
    if _has(loc, lc["india_words"]):
        return False
    if _has(loc, lc.get("foreign_words") or []):
        return True
    rest = re.sub(r"[^a-z ]", " ", loc)
    for w in lc["remote_words"] + OPEN_REMOTE:
        rest = rest.replace(w, " ")
    return bool(rest.strip())  # "Zürich (Remote)": a place that isn't India


def location_ok(location, desc=""):
    """Remote: any location, unless it is limited to residents of another country.
    On-site / hybrid: South India only (onsite_only_south_india). Unknown location: kept; the AI check decides later."""
    lc = CONFIG["locations"]
    loc = (location or "").lower()
    if is_remote(location, desc):
        if _remote_locked_abroad(location):
            return False, "remote, but only for another country"
        if "hybrid" not in loc:
            return True, ""
    r = region(location)
    if r == "unknown":
        return True, ""
    if lc.get("onsite_only_south_india"):
        if r in ("tamil_nadu", "south_india"):
            return True, ""
        return False, "on-site outside South India"
    if lc.get("india_only") and r == "abroad":
        return False, "located outside India"
    return True, ""


def onsite_ok(work_mode_, location):
    """After the AI check: an on-site/hybrid job whose location is unknown or outside South India is dropped."""
    if work_mode_ == "remote" or not CONFIG["locations"].get("onsite_only_south_india"):
        return True, ""
    if is_remote(location) and "hybrid" not in (location or "").lower():
        return True, ""  # the listing itself says remote
    if region(location) in ("tamil_nadu", "south_india"):
        return True, ""
    return False, "on-site outside South India" if (location or "").strip() else "on-site, location not stated"


def check(job):
    nj = not_a_job(job.get("title"))
    if nj:
        return False, nj
    old, why = too_old(job.get("posted_at"), job.get("source"))
    if old:
        return False, why
    ok, why = location_ok(job.get("location"), job.get("description"))
    if not ok:
        return False, why
    m = TITLE_YEARS.search(job.get("title") or "")
    if m and int(m.group(1) or m.group(2)) >= 3:
        return False, f"needs {m.group(1) or m.group(2)}+ years"
    if re.search(r"\b(ii|iii|iv)\b", (job.get("title") or "").lower()):
        return False, "senior/excluded title"
    if listing_page(job.get("company"), job.get("title")):
        return False, "listing page, not a job"
    kind = job.get("kind") or job_kind(job["title"], job["description"])
    for fn, arg in ((title_ok, job["title"]), (level_ok, job["title"]), (scam_check, job),
                    (lambda t: experience_ok(t, kind), job["description"][:6000]),
                    (academic_ok, job["description"][:8000])):
        ok, why = fn(arg)
        if not ok:
            return False, why
    return True, ""


def norm_key(company, title):
    """Same job posted on several sites -> same key ('Acme Pvt Ltd' + 'ML Internship (Remote)' == 'ACME' + 'ML Intern - Chennai')."""
    c = re.sub(r"\b(pvt|private|ltd|limited|inc|llc|llp|corp|technologies|technology|tech|solutions|labs|india|software|"
               r"systems|services)\b", "", (company or "").lower())
    t = re.sub(r"\(.*?\)|\[.*?\]|\s[-|–]\s.*$", "", (title or "").lower())
    t = re.sub(r"\binternship\b", "intern", t)
    t = re.sub(r"\b(remote|hybrid|onsite|on-site|work from home|wfh|full[- ]time|part[- ]time|urgent|hiring|immediate joiner|"
               r"2025|2026|2027|batch)\b", "", t)
    return re.sub(r"[^a-z0-9]", "", c) + "|" + re.sub(r"[^a-z0-9]", "", t)


# ---------------------------------------------------------------- is this title a job at all?
# Careers pages also link blog posts, guides, result notices and "join our talent community" forms; those must
# never be shown as openings.
_ARTICLE = re.compile(
    r"\b(?:step[- ]by[- ]step|how to|tips (?:for|to|on)|best practices|webinar|case study|e-?book|blog|whitepaper|"
    r"press release|podcast|checklist|explained|what is|a guide|the guide|ultimate guide|guide to|"
    r"\d+ (?:reasons|things|steps|ways|tips|mistakes))\b"
    r"|^(?:must see|notification of results|notice no|declaration of results|result of|results? for the post)"
    r"|talent (?:community|network|pool)|not seeing what you|don'?t see (?:a|the|your)|general application|"
    r"open application|spontaneous application|future opportunit|submit your (?:cv|resume)|drop your (?:cv|resume)", re.I)
_JOB_WORD = re.compile(
    r"\b(?:engineer|developer|intern|internship|analyst|manager|associate|executive|specialist|lead|scientist|designer|"
    r"officer|consultant|trainee|architect|administrator|programmer|tester|technician|coordinator|assistant|head|"
    r"director|researcher|fellow|apprentice|representative|writer|editor|accountant|marketer|recruiter|trainer|"
    r"teacher|faculty|professor|nurse|operator|advisor|counsel+or|strategist|sde|swe|devops|qa)(?:s|es)?\b", re.I)


def site_title_ok(title):
    """A role read off a company's own website (not a job board) must name a job: 'Data Analytics', 'Fresher Jobs in
    Pune', '6 AI Career Lessons from ...' are section headings, link lists and articles."""
    t = title or ""
    return bool(_JOB_WORD.search(t)) and not re.search(r"\bjobs in\b|\bago\s*$|[{}<>$]", t, re.I)


_COURSE_TITLE = re.compile(
    r"\b(?:certification|certificate (?:course|program)|course|courses|colleges?|universit(?:y|ies)|admissions?|exams?|"
    r"syllabus|mock tests?|scholarships?|bootcamp|masterclass|degree program|online (?:mba|mca|degree)|top \d+)\b", re.I)


def course_like(title):
    """A course / college / exam page title (education portals list these under 'careers')."""
    t = title or ""
    return bool(_COURSE_TITLE.search(t)) and not re.search(r"\b(?:intern|engineer|developer|analyst|associate|executive|manager|teacher|faculty|professor|trainer|counsel+or)\b", t, re.I)


def not_a_job(title):
    """Why this 'opening' is not a job ('' when it looks like one)."""
    t = (title or "").strip()
    if len(t) < 3:
        return "no title"
    if course_like(t):
        return "a course / college / exam page, not a job"
    if _ARTICLE.search(t):
        return "an article / notice / talent-pool form, not a job"
    if t.endswith("?") and not _JOB_WORD.search(t):
        return "a question, not a job"
    if ":" in t and len(t.split()) >= 8 and not _JOB_WORD.search(t):
        return "an article title, not a job"
    return ""
