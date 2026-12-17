"""Startups: a deep read of every Indian startup's own website, for the Startups page.

For each startup (from the startup directories in discover_companies / startup_sources, Indian ones only) it reads
the home page and up to three more pages of the same site (careers, contact, about), politely (robots.txt, a gap
between requests to one site, a clear user agent), and keeps:
  - what the startup does (its own meta description), and how close that is to AI / LLM, software and data work
  - public contact emails written on its own pages (role mailboxes like careers@ / hr@ first). Emails a site hides
    from robots (Cloudflare email protection and similar) are left hidden.
  - its careers page or job board (handed to the careers crawler, which then reads every opening)
  - whether its careers page asks for interns / freshers
  - where it is: city, district, state (PIN code on its pages, the directory's city, or known city names)
Course sellers, certificate-internship providers and staffing agencies (company_check) are left out.
Nothing here is guessed: a field the site doesn't show stays empty."""
import html as _html
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from urllib.parse import urljoin, urlparse

from . import company_check, filtering, matching
from .common import DATA, log, now_ist
from .db import connect
from .sources import ats, polite
from .sources.discover_companies import _board_or_hosted, _career_links, _clean, _set, domain_of

SCHEMA = """CREATE TABLE IF NOT EXISTS startups (
  key TEXT PRIMARY KEY, name TEXT, website TEXT, company_key TEXT, sources TEXT DEFAULT '',
  state TEXT DEFAULT '', district TEXT DEFAULT '', city TEXT DEFAULT '', pincode TEXT DEFAULT '',
  about TEXT DEFAULT '', llm REAL DEFAULT 0, ai REAL DEFAULT 0, software REAL DEFAULT 0, data REAL DEFAULT 0,
  emails TEXT DEFAULT '[]', careers_url TEXT DEFAULT '', linkedin TEXT DEFAULT '', fresher_signal INTEGER DEFAULT 0,
  hiring_signal INTEGER DEFAULT 0, status TEXT DEFAULT 'new', reason TEXT DEFAULT '', read_at TEXT DEFAULT '',
  next_read TEXT DEFAULT '', fails INTEGER DEFAULT 0, added_at TEXT DEFAULT '',
  user_state TEXT DEFAULT '', user_at TEXT DEFAULT '', note TEXT DEFAULT '');
CREATE INDEX IF NOT EXISTS startups_status ON startups(status, next_read);"""

# directory origins that list startups (not large enterprises)
STARTUP_ORIGINS = ("github_list", "technopark", "infopark", "ulcyberpark", "yc", "companies.yaml", "config.yaml",
                   "commoncrawl:keka", "commoncrawl:zoho", "commoncrawl:zohocom", "commoncrawl:freshteam")
STARTUP_ORIGIN_PREFIX = "startup:"   # sources added for this page (startup_sources.py) use origin "startup:<name>"
# also read: small Indian (.in) companies with a careers page (cc_table.py, origin cc:in) and companies job sites
# showed hiring freshers (hiring_now.py, origin hiring:<site>)


def setup(con):
    con.executescript(SCHEMA)


# ---------------------------------------------------------------- what the startup does
LLM = re.compile(r"\b(llms?|large language models?|generative ai|gen ?ai|gpt[- ]?\d?|rag|retrieval[- ]augmented|ai agents?|"
                 r"agentic|conversational ai|chatbots?|voice ai|copilots?|foundation models?|prompt engineering|langchain|"
                 r"vector (?:db|database|search)|ai assistants?|knowledge assistants?)\b", re.I)
AI = re.compile(r"\b(artificial intelligence|ai[- ](?:powered|driven|first|native|based|led|enabled)|machine learning|"
                r"deep learning|computer vision|nlp|natural language processing|neural networks?|ml models?|"
                r"predictive (?:analytics|models?)|ai/ml|ml/ai|ai)\b", re.I)
SOFTWARE = re.compile(r"\b(saas|software|platform|web apps?|mobile apps?|api|apis|cloud|devops|full[- ]stack|"
                      r"product engineering|erp|crm|b2b|developers?|engineering team|tech stack|digital products?)\b", re.I)
DATA_RX = re.compile(r"\b(data analytics|analytics|business intelligence|dashboards?|data science|data engineering|"
                  r"insights|big data|data platform|reporting|power bi|tableau|data-driven|data driven)\b", re.I)


def _strength(rx, text, full):
    """0..1: how much of the text is about this (distinct terms and repeats, saturating)."""
    found = [m.group(0).lower() for m in rx.finditer(text)]
    if not found:
        return 0.0
    return round(min(1.0, (len(set(found)) * 0.22 + len(found) * 0.04) / full), 2)


def domains(text):
    t = text[:60000]
    return {"llm": _strength(LLM, t, 1.0), "ai": _strength(AI, t, 1.2), "software": _strength(SOFTWARE, t, 1.6),
            "data": _strength(DATA_RX, t, 1.4)}


# ---------------------------------------------------------------- where it is
# known cities -> (district, state). Used when no PIN code is written on the site.
CITIES = {
    "chennai": ("Chennai", "Tamil Nadu"), "coimbatore": ("Coimbatore", "Tamil Nadu"), "madurai": ("Madurai", "Tamil Nadu"),
    "tiruchirappalli": ("Tiruchirappalli", "Tamil Nadu"), "trichy": ("Tiruchirappalli", "Tamil Nadu"),
    "salem": ("Salem", "Tamil Nadu"), "tirunelveli": ("Tirunelveli", "Tamil Nadu"), "tiruppur": ("Tiruppur", "Tamil Nadu"),
    "erode": ("Erode", "Tamil Nadu"), "vellore": ("Vellore", "Tamil Nadu"), "thoothukudi": ("Thoothukudi", "Tamil Nadu"),
    "tuticorin": ("Thoothukudi", "Tamil Nadu"), "thanjavur": ("Thanjavur", "Tamil Nadu"), "dindigul": ("Dindigul", "Tamil Nadu"),
    "hosur": ("Krishnagiri", "Tamil Nadu"), "kanchipuram": ("Kanchipuram", "Tamil Nadu"), "chengalpattu": ("Chengalpattu", "Tamil Nadu"),
    "sriperumbudur": ("Kanchipuram", "Tamil Nadu"), "nagercoil": ("Kanyakumari", "Tamil Nadu"), "karur": ("Karur", "Tamil Nadu"),
    "namakkal": ("Namakkal", "Tamil Nadu"), "kumbakonam": ("Thanjavur", "Tamil Nadu"), "sivakasi": ("Virudhunagar", "Tamil Nadu"),
    "pollachi": ("Coimbatore", "Tamil Nadu"), "puducherry": ("Puducherry", "Puducherry"), "pondicherry": ("Puducherry", "Puducherry"),
    "bengaluru": ("Bengaluru Urban", "Karnataka"), "bangalore": ("Bengaluru Urban", "Karnataka"), "mysuru": ("Mysuru", "Karnataka"),
    "mysore": ("Mysuru", "Karnataka"), "mangaluru": ("Dakshina Kannada", "Karnataka"), "mangalore": ("Dakshina Kannada", "Karnataka"),
    "hubballi": ("Dharwad", "Karnataka"), "hubli": ("Dharwad", "Karnataka"), "dharwad": ("Dharwad", "Karnataka"),
    "belagavi": ("Belagavi", "Karnataka"), "belgaum": ("Belagavi", "Karnataka"), "manipal": ("Udupi", "Karnataka"),
    "udupi": ("Udupi", "Karnataka"), "davangere": ("Davanagere", "Karnataka"), "tumakuru": ("Tumakuru", "Karnataka"),
    "kochi": ("Ernakulam", "Kerala"), "cochin": ("Ernakulam", "Kerala"), "kakkanad": ("Ernakulam", "Kerala"),
    "ernakulam": ("Ernakulam", "Kerala"), "kalamassery": ("Ernakulam", "Kerala"), "thiruvananthapuram": ("Thiruvananthapuram", "Kerala"),
    "trivandrum": ("Thiruvananthapuram", "Kerala"), "technopark": ("Thiruvananthapuram", "Kerala"), "kozhikode": ("Kozhikode", "Kerala"),
    "calicut": ("Kozhikode", "Kerala"), "thrissur": ("Thrissur", "Kerala"), "kannur": ("Kannur", "Kerala"), "kollam": ("Kollam", "Kerala"),
    "palakkad": ("Palakkad", "Kerala"), "kottayam": ("Kottayam", "Kerala"), "malappuram": ("Malappuram", "Kerala"),
    "hyderabad": ("Hyderabad", "Telangana"), "secunderabad": ("Hyderabad", "Telangana"), "gachibowli": ("Rangareddy", "Telangana"),
    "hitec city": ("Rangareddy", "Telangana"), "warangal": ("Hanumakonda", "Telangana"), "visakhapatnam": ("Visakhapatnam", "Andhra Pradesh"),
    "vizag": ("Visakhapatnam", "Andhra Pradesh"), "vijayawada": ("NTR", "Andhra Pradesh"), "guntur": ("Guntur", "Andhra Pradesh"),
    "tirupati": ("Tirupati", "Andhra Pradesh"), "kakinada": ("Kakinada", "Andhra Pradesh"), "nellore": ("Nellore", "Andhra Pradesh"),
    "amaravati": ("Guntur", "Andhra Pradesh"),
    "mumbai": ("Mumbai", "Maharashtra"), "navi mumbai": ("Thane", "Maharashtra"), "thane": ("Thane", "Maharashtra"),
    "pune": ("Pune", "Maharashtra"), "nagpur": ("Nagpur", "Maharashtra"), "nashik": ("Nashik", "Maharashtra"),
    "new delhi": ("New Delhi", "Delhi"), "delhi": ("Delhi", "Delhi"), "gurugram": ("Gurugram", "Haryana"), "gurgaon": ("Gurugram", "Haryana"),
    "noida": ("Gautam Buddha Nagar", "Uttar Pradesh"), "lucknow": ("Lucknow", "Uttar Pradesh"), "kolkata": ("Kolkata", "West Bengal"),
    "ahmedabad": ("Ahmedabad", "Gujarat"), "gandhinagar": ("Gandhinagar", "Gujarat"), "surat": ("Surat", "Gujarat"),
    "vadodara": ("Vadodara", "Gujarat"), "jaipur": ("Jaipur", "Rajasthan"), "indore": ("Indore", "Madhya Pradesh"),
    "bhopal": ("Bhopal", "Madhya Pradesh"), "chandigarh": ("Chandigarh", "Chandigarh"), "mohali": ("SAS Nagar", "Punjab"),
    "bhubaneswar": ("Khordha", "Odisha"), "guwahati": ("Kamrup Metropolitan", "Assam"), "patna": ("Patna", "Bihar"),
    "ranchi": ("Ranchi", "Jharkhand"), "dehradun": ("Dehradun", "Uttarakhand"), "goa": ("North Goa", "Goa"), "panaji": ("North Goa", "Goa"),
}
_CITY_RX = re.compile(r"(?<![a-z])(" + "|".join(sorted(map(re.escape, CITIES), key=len, reverse=True)) + r")(?![a-z])", re.I)
STATES = ["Tamil Nadu", "Kerala", "Karnataka", "Telangana", "Andhra Pradesh", "Puducherry"]
SOUTH = set(STATES)
_PIN = re.compile(r"(?<![\d+])([1-9]\d{2})\s?(\d{3})(?!\d)")
_PIN_CTX = re.compile(r"india|road|street|nagar|floor|layout|tamil|kerala|karnataka|telangana|andhra|pin|address|office|"
                      r"chennai|bengaluru|bangalore|hyderabad|kochi|coimbatore|madurai|park|phase|sector|block|colony", re.I)
_pins = None
_pin_lock = threading.Lock()


def _pincodes():
    """data/pincodes.json {pin: [district, state]} if downloaded (startup_sources.load_pincodes), else {}."""
    global _pins
    with _pin_lock:
        if _pins is None:
            p = DATA / "pincodes.json"
            try:
                _pins = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
            except ValueError:
                _pins = {}
        return _pins


def locate(text, source_city=""):
    """(city, district, state, pincode) from a PIN code on the site, the directory's city, or a known city name."""
    pins = _pincodes()
    for m in _PIN.finditer(text or ""):
        ctx = text[max(0, m.start() - 120):m.end() + 40]
        if not _PIN_CTX.search(ctx):
            continue
        pin = m.group(1) + m.group(2)
        if pin in pins:
            d, s = pins[pin]
            cm = _CITY_RX.search(ctx)
            return (cm.group(1).title() if cm else d), d, s, pin
    for t in (source_city, text):
        m = _CITY_RX.search(t or "")
        if m:
            d, s = CITIES[m.group(1).lower()]
            return m.group(1).title(), d, s, ""
    return "", "", "", ""


FOREIGN_ONLY = re.compile(r"\b(inc\.|llc|gmbh|b\.v\.|s\.a\.|pty ltd|delaware|san francisco|new york|london|berlin|"
                          r"singapore|dubai|toronto)\b", re.I)
INDIA_SIGNS = re.compile(r"\+91|\bindia\b|pvt\.? ltd|private limited|\bllp\b|gstin|\bcin\b|bharat", re.I)


# ---------------------------------------------------------------- emails
_EMAIL = re.compile(r"(?<![\w.+-])([a-z0-9][a-z0-9._%+-]{0,40}@[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,10})(?![\w-])", re.I)
_OBF = [(re.compile(r"\s*[\[(\{]\s*at\s*[\])\}]\s*", re.I), "@"), (re.compile(r"\s*[\[(\{]\s*dot\s*[\])\}]\s*", re.I), ".")]
CAREERS_BOX = re.compile(r"^(careers?|jobs?|hr|hiring|recruit\w*|talent\w*|people|join\w*|apply|resumes?|cv|work|"
                         r"internships?|interns?|hr\.\w+|\w+\.hr|humanresources?)$", re.I)
GENERAL_BOX = re.compile(r"^(info|contact\w*|hello|hi|hey|team|connect|enquir\w*|inquir\w*|reach\w*|office|admin|"
                         r"founders?|ceo|cto|director|management)$", re.I)
# a person's address looks like a name: "nathan@", "priya.k@" (not "editors@", "influencers@", "sales@")
PERSON_BOX = re.compile(r"^[a-z]{2,15}(?:[._][a-z]{1,15})?$", re.I)
NOT_A_PERSON = re.compile(r"(?:s|ers|ors|ing|ness|ops|desk|team|media|events|sales|support|care|help|partner|business|"
                          r"orders|booking|enquiry|services|operations|finance|investors?|vendor\w*|editor\w*|"
                          r"influencer\w*|planner\w*|happiness|success|growth|marketing|social|brand|content|studio|"
                          r"design|tech|dev|product|community|alumni|students?|admissions?|courses?|academy|training)$", re.I)
SKIP_BOX = re.compile(r"^(noreply|no-reply|donotreply|privacy|legal|abuse|security|billing|accounts?|invoices?|"
                      r"grievance\w*|compliance|dpo|press|media|marketing|newsletter|unsubscribe|webmaster|postmaster)$", re.I)
FREE_MAIL = ("gmail.com", "outlook.com", "yahoo.com", "yahoo.co.in", "hotmail.com", "rediffmail.com", "zoho.com", "proton.me")


def _root(host):
    parts = (host or "").lower().split(".")
    if len(parts) >= 3 and parts[-2] in ("co", "org", "net", "ac", "gov", "edu") and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def emails_in(html, site_host, page_kind):
    """Public emails on one page: [(email, kind)]. Only the company's own domain, or a free-mail address written
    on its careers / contact page."""
    text = html or ""
    for rx, rep in _OBF:
        text = rx.sub(rep, text)
    found = set(re.findall(r"mailto:([^\"'?>\s]+)", text, re.I)) | set(_EMAIL.findall(re.sub(r"<[^>]+>", " ", text)))
    out = []
    for e in found:
        e = e.strip().strip(".").lower()
        if not _EMAIL.fullmatch(e) or re.search(r"\.(png|jpe?g|gif|webp|svg|css|js)$", e) or "example." in e:
            continue
        local, dom = e.split("@", 1)
        if SKIP_BOX.match(local) or re.search(r"sentry|wixpress|cloudflare|godaddy|domain|wordpress|@2x", e):
            continue
        own = _root(dom) == _root(site_host)
        if not own and not (dom in FREE_MAIL and page_kind in ("careers", "contact")):
            continue
        if CAREERS_BOX.match(local):
            kind = "careers"
        elif GENERAL_BOX.match(local):
            kind = "general"
        elif PERSON_BOX.match(local) and not NOT_A_PERSON.search(local.split(".")[0].split("_")[0]):
            kind = "person"
        else:
            continue  # sales@, partners@, editors@...: not for job seekers
        out.append((e, kind))
    return out


# ---------------------------------------------------------------- one startup
_TAG = re.compile(r"<(script|style|noscript|svg)[\s\S]*?</\1>", re.I)
FRESHER = re.compile(r"\b(interns?|internships?|freshers?|graduate trainee|trainees?|entry[- ]level|campus|new grads?|"
                     r"0\s*-\s*[12]\s*years?)\b", re.I)
NO_OPENINGS = re.compile(r"\bno (current |open )?(openings|positions|vacancies)\b|not hiring (right )?now|"
                         r"no open roles", re.I)
HIRING = re.compile(r"\b(we'?re hiring|we are hiring|open positions|current openings|open roles|join our team|apply now)\b", re.I)


CAREERS_PATH = re.compile(r"(?:^|/)(?:careers?|jobs|join-?us|join-?our-?team|hiring|openings|work-?with-?us|life-?at[\w-]*|"
                          r"current-?openings|vacancies)(?:/|$|\.html?$|\.php$)", re.I)


def _text(html):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", _TAG.sub(" ", html or ""))).strip()


def _meta(html):
    for pat in (r'<meta[^>]+(?:name|property)=["\'](?:og:)?description["\'][^>]+content=["\']([^"\']{20,400})',
                r'<meta[^>]+content=["\']([^"\']{20,400})["\'][^>]+(?:name|property)=["\'](?:og:)?description'):
        m = re.search(pat, html or "", re.I)
        if m:
            return re.sub(r"\s+", " ", _html.unescape(_html.unescape(m.group(1)))).strip()
    m = re.search(r"<title[^>]*>([^<]{3,160})</title>", html or "", re.I)
    return re.sub(r"\s+", " ", _html.unescape(m.group(1))).strip() if m else ""


_LINK = re.compile(r"<a\b[^>]*?href\s*=\s*[\"']([^\"'#]+)[\"'][^>]*>([\s\S]{0,200}?)</a>", re.I)


def _pick(html, base, rx_href, rx_text):
    host = urlparse(base).netloc
    for href, inner in _LINK.findall(html or ""):
        url = urljoin(base, href.strip().replace("&amp;", "&"))
        if not url.startswith("http") or _root(urlparse(url).netloc) != _root(host):
            continue
        txt = re.sub(r"<[^>]+>|\s+", " ", inner).strip()
        if rx_href.search(urlparse(url).path) or rx_text.search(txt):
            return url.split("#")[0]
    return ""


def read(row):
    """Read one startup's site. row: dict with key, name, website, city, company_key. Returns a result dict."""
    site = row["website"] if (row["website"] or "").startswith("http") else "https://" + (row["website"] or row["key"])
    home = polite.get(site)
    if (home is None or home.status_code >= 400) and site.startswith("https://"):
        home = polite.get(site.replace("https://", "http://", 1))
    if home is None or home.status_code >= 400 or len(home.text or "") < 300:
        return {"status": "unreachable", "reason": "home page not readable (or robots.txt says no)"}
    base, host = home.url, urlparse(home.url).netloc
    pages = {"home": home.text}
    careers = next((u for u in _career_links(home.text, base)
                    if ats.detect(u)[0] or ats.hosted_page(u) or CAREERS_PATH.search(urlparse(u).path)), "")
    contact = _pick(home.text, base, re.compile(r"contact|reach|get-in-touch|connect", re.I), re.compile(r"^\W*contact", re.I))
    about = _pick(home.text, base, re.compile(r"about|company|who-we-are|our-story", re.I), re.compile(r"^\W*about", re.I))
    root = f"{urlparse(base).scheme}://{host}"
    if not contact:
        contact = root + "/contact"
    for kind, url in (("careers", careers), ("contact", contact), ("about", about)):
        if not url or ats.detect(url)[0] or urlparse(url).netloc != host:
            continue  # job boards are read by the careers crawler; other sites are not this startup's pages
        r = polite.get(url)
        if r is not None and r.status_code == 200 and r.text:
            pages[kind] = r.text
    text_all = " ".join(_text(h) for h in pages.values())
    # course sellers / certificate mills / agencies
    strong = company_check.signs(text_all[:80000])
    if len(strong) >= 2 or filtering.STAFFING_BRANDS.search(row["name"] or ""):
        return {"status": "blocked", "reason": "site sells courses / certificate internships or is an agency: " + ", ".join(strong[:3])}
    if filtering.blocked_company(row["name"] or "") or filtering.blocked_company(host):
        return {"status": "blocked", "reason": "course / certificate-internship seller (blocklist)"}
    # careers page only: a home page's fees are for customers (a fintech's "joining fee" for its card)
    fee = filtering.asks_to_pay(_text(pages.get("careers", "")))
    if fee:  # an "internship" you pay for is a course, whatever the site calls it
        return {"status": "blocked", "reason": f"asks interns to pay ('{fee}')"}
    city, district, state, pin = locate(text_all, row.get("city") or "")
    if not state and FOREIGN_ONLY.search(text_all[:20000]) and not INDIA_SIGNS.search(text_all):
        return {"status": "not_india", "reason": "no sign of an Indian office on the site"}
    emails = {}
    for kind, h in pages.items():
        for e, k in emails_in(h, host, kind):
            if k == "person" and kind not in ("careers", "contact"):
                continue  # a person's address counts only if the startup put it on its careers / contact page
            emails.setdefault(e, {"email": e, "kind": k, "page": kind})
    order = {"careers": 0, "general": 1, "person": 2}
    em = sorted(emails.values(), key=lambda x: (order[x["kind"]], x["email"]))[:6]
    lk = re.search(r"https?://(?:[a-z]{2,3}\.)?linkedin\.com/company/[A-Za-z0-9_\-%.]+", home.text or "")
    ctext = _text(pages.get("careers", ""))
    return {
        "status": "ok", "reason": "", "about": _meta(home.text)[:300], **domains(_text(home.text) + " " + _text(pages.get("about", ""))),
        "emails": em, "careers_url": careers, "linkedin": lk.group(0) if lk else "",
        "fresher_signal": int(bool(FRESHER.search(ctext))), "hiring_signal": 0 if NO_OPENINGS.search(ctext) else int(bool(HIRING.search(ctext) or careers)),
        "city": city, "district": district, "state": state, "pincode": pin, "careers_page_html": pages.get("careers", ""),
    }


def _save(con, row, res):
    now = now_ist()
    if res["status"] != "ok":
        fails = (row.get("fails") or 0) + (1 if res["status"] == "unreachable" else 0)
        days = 7 * min(fails, 4) if res["status"] == "unreachable" else 60
        con.execute("UPDATE startups SET status=?, reason=?, read_at=?, next_read=?, fails=? WHERE key=?",
                    (res["status"], res["reason"], now.isoformat(), (now + timedelta(days=days)).isoformat(), fails, row["key"]))
        return
    con.execute("""UPDATE startups SET status='ok', reason='', about=?, llm=?, ai=?, software=?, data=?, emails=?, careers_url=?,
                   linkedin=?, fresher_signal=?, hiring_signal=?, city=CASE WHEN ?!='' THEN ? ELSE city END,
                   district=CASE WHEN ?!='' THEN ? ELSE district END, state=CASE WHEN ?!='' THEN ? ELSE state END,
                   pincode=?, read_at=?, next_read=?, fails=0 WHERE key=?""",
                (res["about"], res["llm"], res["ai"], res["software"], res["data"], json.dumps(res["emails"]), res["careers_url"],
                 res["linkedin"], res["fresher_signal"], res["hiring_signal"], res["city"], res["city"], res["district"],
                 res["district"], res["state"], res["state"], res["pincode"], now.isoformat(),
                 (now + timedelta(days=14)).isoformat(), row["key"]))
    # hand the careers page / job board to the careers crawler (it reads every opening on its schedule)
    ck = row.get("company_key")
    crow = con.execute("SELECT * FROM companies WHERE key=?", (ck,)).fetchone() if ck else None
    if crow is not None and crow["status"] in ("new", "no_careers") and res["careers_url"]:
        try:
            hit = _board_or_hosted(con, crow, res["careers_url"]) or (
                _board_or_hosted(con, crow, res["careers_page_html"], strict=False) if res["careers_page_html"] else None)
            if hit and "board" in hit:
                nk = con.execute("SELECT ats, ats_slug FROM companies WHERE key=?", (ck,)).fetchone()
                if nk and nk["ats"] and nk["ats_slug"]:
                    con.execute("UPDATE startups SET company_key=? WHERE key=?", (f"{nk['ats']}:{nk['ats_slug']}", row["key"]))
            elif not hit:
                _set(con, ck, status="tracked", careers=_clean(res["careers_url"]), ats_name="page",
                     result="careers page found (startup read)", days=0)
        except Exception as e:
            log.warning("linking careers page of %s failed: %s", row["key"], e)


# ---------------------------------------------------------------- the list of startups
def seed(con):
    """Indian startups from the startup directories -> startups table (new ones only). Returns how many were added."""
    setup(con)
    origins = ",".join("?" * len(STARTUP_ORIGINS))
    rows = con.execute(f"""SELECT key, name, website, domain, city, country, origin FROM companies
                           WHERE status != 'merged' AND COALESCE(website,'') != ''
                           AND (origin IN ({origins}) OR origin LIKE ? OR origin IN ('cc:in') OR origin LIKE 'hiring:%')
                           AND (country='India' OR origin LIKE ? OR origin IN ('technopark','infopark','ulcyberpark',
                                'commoncrawl:keka','commoncrawl:zoho','commoncrawl:zohocom','commoncrawl:freshteam'))""",
                       (*STARTUP_ORIGINS, STARTUP_ORIGIN_PREFIX + "%", STARTUP_ORIGIN_PREFIX + "%")).fetchall()
    n = 0
    now = now_ist().isoformat()
    for r in rows:
        dom = (r["domain"] or domain_of(r["website"])).lower()
        if not dom or ats.detect(r["website"])[0]:
            continue
        key = re.sub(r"^www\.", "", dom)
        city = r["city"] or ""
        c, d, s, _ = locate("", city)
        cur = con.execute("""INSERT OR IGNORE INTO startups (key, name, website, company_key, sources, city, district, state,
                             added_at, status) VALUES (?,?,?,?,?,?,?,?,?, 'new')""",
                          (key, r["name"] or key, r["website"], r["key"], r["origin"], c or city, d, s, now))
        if cur.rowcount:
            n += 1
        else:
            con.execute("""UPDATE startups SET sources = CASE WHEN instr(sources, ?) = 0 THEN sources || ',' || ? ELSE sources END
                           WHERE key=?""", (r["origin"], r["origin"], key))
    con.commit()
    return n


def due(con, limit):
    """Startups to read now: never read first (South India first, Tamil Nadu before all), then the oldest."""
    now = now_ist().isoformat()
    week = (now_ist() - timedelta(days=7)).isoformat()  # companies job sites showed hiring this week: first
    return [dict(r) for r in con.execute("""SELECT * FROM startups WHERE status NOT IN ('blocked','not_india')
              AND (status='new' OR next_read <= ?)
              ORDER BY status!='new', (key IN (SELECT domain FROM companies WHERE COALESCE(hiring_at,'') >= ?)) DESC,
                       state!='Tamil Nadu', state NOT IN ('Kerala','Karnataka','Telangana','Andhra Pradesh','Puducherry'),
                       state='', read_at LIMIT ?""", (now, week, limit))]


def run(limit=400, workers=12, minutes=None):
    """Read `limit` due startups with `workers` sites at a time (each site still gets its polite gap)."""
    con = connect()
    setup(con)
    con.execute("PRAGMA journal_mode=WAL")
    added = seed(con)
    rows = due(con, limit)
    con.close()
    deadline = time.time() + minutes * 60 if minutes else None
    counts = {"added": added}
    lock = threading.Lock()

    def one(row):
        if deadline and time.time() > deadline:
            return
        try:
            res = read(row)
        except Exception as e:
            res = {"status": "unreachable", "reason": f"error: {type(e).__name__}"}
        c = connect()
        try:
            _save(c, row, res)
            c.commit()
        except Exception as e:
            log.warning("saving startup %s failed: %s", row["key"], e)
        finally:
            c.close()
        with lock:
            counts[res["status"]] = counts.get(res["status"], 0) + 1
            if res["status"] == "ok" and res.get("emails"):
                counts["with_email"] = counts.get("with_email", 0) + 1

    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(one, rows))
    log.info("startups read: %s", counts)
    return counts


# ---------------------------------------------------------------- for the website
USER_STATES = ("", "saved", "emailed", "applied", "replied", "skip")


def reach(s, roles, good_roles):
    """Chance to hear back: an ESTIMATE from what the site shows (not a promise). (0..100, [reasons])."""
    pts, why = 0, []
    kinds = {e["kind"] for e in s["emails"]}
    if "careers" in kinds:
        pts += 30; why.append("a careers / HR email on their site")
    elif "person" in kinds:
        pts += 20; why.append("a named contact on their careers or contact page")
    elif "general" in kinds:
        pts += 15; why.append("a general contact email")
    if roles:
        pts += 20; why.append(f"{roles} open role{'s' if roles > 1 else ''} right now")
    if good_roles:
        pts += 10; why.append(f"{good_roles} of them match your resume")
    if s["fresher_signal"]:
        pts += 15; why.append("their careers page mentions interns or freshers")
    elif s["hiring_signal"]:
        pts += 5; why.append("they have a careers page")
    if s["state"] == "Tamil Nadu":
        pts += 10; why.append("in Tamil Nadu")
    elif s["state"] in SOUTH:
        pts += 6; why.append("in South India")
    return min(100, pts), why


def listing(con):
    """Every readable Indian startup for the Startups page."""
    setup(con)
    from . import applied as _applied
    done = _applied.by_company(con)
    bad = {r["key"] for r in con.execute("SELECT key FROM company_verdicts WHERE verdict IN "
                                         "('course_seller','certificate_internship','staffing_agency')")} \
        if con.execute("SELECT name FROM sqlite_master WHERE name='company_verdicts'").fetchone() else set()
    roles = {}
    try:
        # fresher / intern roles from the last 30 days only (matching.fresher_level / recent)
        for r in con.execute("""SELECT o.company_key, o.id, o.title, o.location, o.url, o.first_seen, o.posted_at, o.kind,
                                       o.description, COALESCE(m.score, 0) score
                                FROM openings o LEFT JOIN match_cache m ON m.id = o.id WHERE o.closed_at=''
                                AND o.company_key IN (SELECT company_key FROM startups WHERE status='ok')"""):
            r = dict(r)
            if not matching.recent(r) or not matching.fresher_level(r)[0]:
                continue
            if filtering.asks_to_pay(f"{r['title'] or ''}\n{(r['description'] or '')[:8000]}"):
                continue  # asks you to pay: a course dressed as a role
            roles.setdefault(r["company_key"], []).append(r)
        # scored against your profile (cached); roles of another field (sales, HR...) are dropped like on Companies
        from . import intel
        flat = [x for rs in roles.values() for x in rs]
        sc = intel.scores(con, flat)
        for k in list(roles):
            roles[k] = [{**{a: b for a, b in x.items() if a != "description"}, "score": sc[x["id"]]["score"],
                         "title": intel.clean_title(x["title"])}
                        for x in roles[k] if intel.in_focus(sc[x["id"]], x.get("title") or "")]
    except Exception:
        pass
    meta = {}
    if con.execute("SELECT name FROM sqlite_master WHERE name='startup_meta'").fetchone():
        for m in con.execute("SELECT * FROM startup_meta"):
            meta[m["domain"]] = dict(m)
    out = []
    days3 = (now_ist() - timedelta(days=3)).isoformat()
    for r in con.execute("SELECT * FROM startups WHERE status='ok'"):
        s = dict(r)
        if company_check.key(s["name"] or "") in bad or filtering.STAFFING_BRANDS.search(s["name"] or "") \
                or filtering.blocked_company(s["name"] or "") or filtering.blocked_company(s["key"] or ""):
            continue
        s["emails"] = json.loads(s["emails"] or "[]")
        rs = [x for x in roles.get(s["company_key"], []) if not matching_abroad(x["location"])]
        # your best roles first; among similar matches, the newest first
        rs.sort(key=lambda x: -(x["score"] + _fresh_bonus(x.get("posted_at") or x.get("first_seen"))))
        good = sum(1 for x in rs if x["score"] >= 60)
        s["reach"], s["reach_why"] = reach(s, len(rs), good)
        s["roles"] = [{k: x.get(k) or "" for k in ("id", "title", "location", "url", "score", "first_seen", "posted_at", "kind")}
                      for x in rs[:30]]
        s["roles_count"], s["roles_good"] = len(rs), good
        s["best_role"] = rs[0]["score"] if rs else 0
        # what the directory that listed it says (sector / technology tags) lifts the reading of its own site
        m = meta.get(s["key"]) or {}
        tagtext = f"{m.get('tech', '')} {m.get('sector', '')}"
        s["tags"] = tagtext.strip(" ,")[:160]
        if re.search(r"\bAI\b|artificial intelligence|machine learning|\bML\b|deep ?tech|computer vision|\bNLP\b", tagtext, re.I):
            s["ai"] = max(s["ai"], 0.5)
        if re.search(r"generative|\bLLM|GenAI|large language", tagtext, re.I):
            s["llm"] = max(s["llm"], 0.5)
        if re.search(r"big data|analytics|data science", tagtext, re.I):
            s["data"] = max(s["data"], 0.45)
        if re.search(r"IT/ITeS|software|SaaS|web tech|mobile app|enterprise", tagtext, re.I):
            s["software"] = max(s["software"], 0.45)
        if not s.get("district") and m.get("district"):
            s["district"] = m["district"]
        # how close its work is to yours (AI / LLM first, then data, then software)
        s["fit"] = round(max(100 * s["llm"], 85 * s["ai"], 70 * s["data"], 65 * s["software"]))
        s.pop("careers_page_html", None)
        # real hiring signs: open roles read from its own careers page, a careers page, a careers / HR inbox,
        # or a site that says it is hiring. Others are still listed, behind "Show all".
        s["genuine"] = bool(s["roles_count"] or s["careers_url"] or s["hiring_signal"]
                            or any(e.get("kind") == "careers" for e in s["emails"]))
        s["applied"] = done.get(s["company_key"]) or done.get(s["key"])
        # new: a role for you first seen on its careers page in the last 3 days
        s["new_co"] = any((x.get("first_seen") or "") >= days3 for x in rs)
        out.append(s)
    return {"startups": out, "generated_at": now_ist().isoformat(),
            "counts": {r["status"]: r["n"] for r in con.execute("SELECT status, COUNT(*) n FROM startups GROUP BY status")}}


def _fresh_bonus(when):
    """+8 for a role posted / first seen in the last 2 weeks, +4 within a month."""
    try:
        age = (now_ist().replace(tzinfo=None) - datetime.fromisoformat((when or "")[:19])).days
    except ValueError:
        return 0
    return 8 if age <= 14 else 4 if age <= 31 else 0


def matching_abroad(location):
    from . import intel
    return not intel.in_india(location)


def set_state(con, key, state):
    if state not in USER_STATES:
        raise ValueError("unknown state")
    con.execute("UPDATE startups SET user_state=?, user_at=? WHERE key=?", (state, now_ist().isoformat() if state else "", key))
    con.commit()
