"""Applicant-tracking systems (ATS): recognise a company's job board from a link, and read its open jobs.

Every reader uses the board's public job list (the same JSON/XML the company's own careers page loads), through
polite.py: robots.txt obeyed, one request at a time per platform, no login.
SmartRecruiters is not read: its API's robots.txt allows only LinkedIn's crawler."""
import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

from ..common import job_id, now_ist, strip_html, to_iso
from . import polite

# ---------------------------------------------------------------- recognising a job board from any URL
# (ats, regex) - group 1 is the slug. Order matters: specific hosts first.
_PATTERNS = [
    ("greenhouse", r"(?:boards|job-boards)(?:\.eu)?\.greenhouse\.io/(?:embed/job_board(?:/js)?\?for=)?([a-z0-9_-]+)"),
    ("greenhouse", r"greenhouse\.io/embed/job_board(?:/js)?\?for=([a-z0-9_-]+)"),
    ("lever", r"jobs(?:\.eu)?\.lever\.co/([a-z0-9._-]+)"),
    ("ashby", r"jobs\.ashbyhq\.com/([a-z0-9._%-]+)"),
    ("workable", r"apply\.workable\.com/([a-z0-9_-]+)"),
    ("workable", r"(?<![\w.-])([a-z0-9-]+)\.workable\.com"),
    ("recruitee", r"(?<![\w.-])([a-z0-9-]+)\.recruitee\.com"),
    ("breezy", r"(?<![\w.-])([a-z0-9-]+)\.breezy\.hr"),
    ("teamtailor", r"(?<![\w.-])([a-z0-9-]+)\.teamtailor\.com"),
    ("personio", r"(?<![\w.-])([a-z0-9-]+)\.jobs\.personio\.(?:de|com)"),
    ("bamboohr", r"(?<![\w.-])([a-z0-9-]+)\.bamboohr\.com"),
    ("rippling", r"ats\.rippling\.com/([a-z0-9_-]+)"),
    ("keka", r"(?<![\w.-])([a-z0-9-]+)\.keka\.com/careers"),
    # Darwinbox: tenant, plus the company id from a candidatev2 link ("tenant/companyid"; most tenants use "main")
    ("darwinbox", r"(?<![\w.-])([a-z0-9-]+)\.darwinbox\.in(?:/ms/candidatev2/([a-z0-9_-]+))?"),
    # Workday: "tenant.wdN/site" from https://tenant.wdN.myworkdayjobs.com/[en-US/]Site/...
    ("workday", r"(?<![\w.-])([a-z0-9-]+\.wd\d+)\.myworkdayjobs\.com/(?:wday/cxs/[a-z0-9_-]+/|[a-z]{2}-[a-z]{2}/)?([a-z0-9_-]+)"),
    ("eightfold", r"(?<![\w.-])([a-z0-9-]+)\.eightfold\.ai"),
    ("zoho", r"(?<![\w.-])([a-z0-9-]+)\.zohorecruit\.in"),
    ("zohocom", r"(?<![\w.-])([a-z0-9-]+)\.zohorecruit\.com"),
    ("freshteam", r"(?<![\w.-])([a-z0-9-]+)\.freshteam\.com"),
]
_COMPILED = [(a, re.compile(p, re.I)) for a, p in _PATTERNS]
_NOT_SLUGS = {"www", "api", "app", "apply", "jobs", "careers", "boards", "embed", "help", "support", "static", "assets",
              "cdn", "status", "blog", "docs", "login", "signup", "demo", "en", "in", "us", "eu", "hire", "developers",
              "job-boards", "images", "img", "media", "marketing", "partners", "mail", "go", "info", "about", "press",
              "v1", "v0", "posting-api", "embed-job-board", "search", "careers-page", "ats", "integrations", "wday"}


def _slug_of(ats, m):
    """The board's slug from a pattern match. Workday and Darwinbox need two parts of the link."""
    slug = m.group(1).lower().strip("._-")
    if ats == "workday":
        site = (m.group(2) or "").lower()
        return f"{slug}/{site}" if site and site not in _NOT_SLUGS and slug.split(".")[0] not in _NOT_SLUGS else ""
    if ats == "darwinbox" and m.group(2) and m.group(2).lower() != "main":
        return f"{slug}/{m.group(2).lower()}"
    return slug


def detect(url_or_html, readable=True):
    """First job board found in a URL or a whole HTML page: (ats, slug), or (None, None).
    readable: only boards this module has a reader for."""
    text = (url_or_html or "").replace("\\/", "/")
    for ats, rx in _COMPILED:
        if readable and ats not in READERS:
            continue
        for m in rx.finditer(text):
            slug = _slug_of(ats, m)
            if ats == "ashby":
                slug = slug.replace("%20", " ")
            if slug and slug not in _NOT_SLUGS and not slug.isdigit() and len(slug) <= 60:
                return ats, slug
    return None, None


def detect_all(html_text):
    """Every distinct (ats, slug) on a page."""
    text = (html_text or "").replace("\\/", "/")
    out = []
    for ats, rx in _COMPILED:
        for m in rx.finditer(text):
            slug = _slug_of(ats, m)
            if slug and slug not in _NOT_SLUGS and not slug.isdigit() and (ats, slug) not in out:
                out.append((ats, slug))
    return out


# Hosted careers pages that list their openings as plain links in the HTML (read like any careers page).
_HOSTED = [
    (re.compile(r"careers\.kula\.ai/([a-z0-9_-]+)", re.I), "https://careers.kula.ai/{}"),
    (re.compile(r"(?<![\w.-])([a-z0-9-]+)\.hire\.trakstar\.com", re.I), "https://{}.hire.trakstar.com/"),
    (re.compile(r"(?<![\w.-])([a-z0-9-]+)\.applytojob\.com", re.I), "https://{}.applytojob.com/apply"),
]


def hosted_page(url_or_html):
    """URL of a hosted careers page found in a URL or page (Kula, Freshteam, Zoho Recruit...), or ''."""
    text = (url_or_html or "").replace("\\/", "/")
    for rx, tmpl in _HOSTED:
        for m in rx.finditer(text):
            slug = m.group(1).lower()
            if slug not in _NOT_SLUGS:
                return tmpl.format(slug)
    return ""


def board_url(ats, slug):
    """The human careers page of a board (shown in the web app)."""
    return {"greenhouse": f"https://job-boards.greenhouse.io/{slug}", "lever": f"https://jobs.lever.co/{slug}",
            "ashby": f"https://jobs.ashbyhq.com/{slug}", "workable": f"https://apply.workable.com/{slug}/",
            "recruitee": f"https://{slug}.recruitee.com/", "breezy": f"https://{slug}.breezy.hr/",
            "teamtailor": f"https://{slug}.teamtailor.com/jobs", "personio": f"https://{slug}.jobs.personio.de/",
            "bamboohr": f"https://{slug}.bamboohr.com/careers", "rippling": f"https://ats.rippling.com/{slug}/jobs",
            "keka": f"https://{slug}.keka.com/careers/",
            "darwinbox": f"https://{slug.split('/')[0]}.darwinbox.in/ms/candidatev2/{(slug.split('/') + ['main'])[1]}/careers/allJobs",
            "workday": f"https://{slug.split('/')[0]}.myworkdayjobs.com/{slug.split('/')[-1]}",
            "eightfold": f"https://{slug.split('/')[0]}.eightfold.ai/careers",
            "zoho": f"https://{slug}.zohorecruit.in/jobs/Careers", "zohocom": f"https://{slug}.zohorecruit.com/jobs/Careers", "freshteam": f"https://{slug}.freshteam.com/jobs"
            }.get(ats, "")


# ---------------------------------------------------------------- readers
def _job(ats, company, title, location, url, desc, posted, slug="", department=""):
    if isinstance(department, list):
        department = ", ".join(str(d.get("name", d) if isinstance(d, dict) else d) for d in department if d)
    elif isinstance(department, dict):
        department = department.get("label") or department.get("name") or ""
    return {"id": job_id(url, company, title), "source": f"careers:{ats}", "company": (company or slug or "").strip(),
            "title": (title or "").strip(), "location": (location or "").strip(), "url": url or "",
            "description": strip_html(desc or "")[:8000], "posted_at": to_iso(posted), "found_at": now_ist().isoformat(),
            "department": str(department or "").strip()[:80]}


def _where(*parts, remote=False):
    w = ", ".join(dict.fromkeys(p.strip() for p in parts if p and str(p).strip()))
    if remote:
        w = f"{w} (Remote)" if w else "Remote"
    return w


def greenhouse(slug, name=""):
    data = polite.get_json(f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true")
    if data is None:
        return None
    return [_job("greenhouse", j.get("company_name") or name or slug, j.get("title"), (j.get("location") or {}).get("name"),
                 j.get("absolute_url"), j.get("content"), j.get("first_published") or j.get("updated_at"),
                 department=j.get("departments") or [])
            for j in data.get("jobs", [])]


def lever(slug, name=""):
    data = polite.get_json(f"https://api.lever.co/v0/postings/{slug}?mode=json")
    if data is None or not isinstance(data, list):
        return None
    out = []
    for j in data:
        cats = j.get("categories") or {}
        loc = cats.get("location") or ", ".join(cats.get("allLocations") or [])
        remote = (j.get("workplaceType") or "").lower() == "remote"
        desc = (j.get("descriptionPlain") or "") + "\n" + "\n".join(
            strip_html(l.get("content", "")) for l in j.get("lists") or [])
        posted = datetime.fromtimestamp(j["createdAt"] / 1000, timezone.utc).isoformat() if j.get("createdAt") else ""
        out.append(_job("lever", name or slug, j.get("text"), _where(loc, remote=remote), j.get("hostedUrl"), desc, posted,
                        department=cats.get("team") or cats.get("department") or ""))
    return out


def ashby(slug, name=""):
    data = polite.get_json(f"https://api.ashbyhq.com/posting-api/job-board/{slug}?includeCompensation=true")
    if data is None:
        return None
    out = []
    for j in data.get("jobs", []):
        desc = j.get("descriptionPlain") or j.get("descriptionHtml") or ""
        comp = (j.get("compensation") or {}).get("compensationTierSummary")
        if comp:
            desc += f"\nCompensation: {comp}"
        out.append(_job("ashby", name or slug, j.get("title"), _where(j.get("location"), remote=bool(j.get("isRemote"))),
                        j.get("jobUrl"), desc, j.get("publishedAt"), department=j.get("department") or j.get("team") or ""))
    return out


def workable(slug, name=""):
    data = polite.post_json(f"https://apply.workable.com/api/v3/accounts/{slug}/jobs", {})
    if data is None:
        return None
    out = []
    for j in data.get("results", []):
        loc = j.get("location") or {}
        desc = " ".join(str(x) for x in (j.get("department") or []) + [j.get("type") or "", j.get("workplace") or ""])
        out.append(_job("workable", name or slug, j.get("title"),
                        _where(loc.get("city"), loc.get("region"), loc.get("country"), remote=bool(j.get("remote"))),
                        f"https://apply.workable.com/{slug}/j/{j.get('shortcode')}/", desc, j.get("published"),
                        department=j.get("department") or []))
    return out


def recruitee(slug, name=""):
    data = polite.get_json(f"https://{slug}.recruitee.com/api/offers/")
    if data is None:
        return None
    out = []
    for j in data.get("offers", []):
        where = j.get("location") or _where(j.get("city"), j.get("country"))
        out.append(_job("recruitee", j.get("company_name") or name or slug, j.get("title"), _where(where, remote=bool(j.get("remote"))),
                        j.get("careers_url") or j.get("url"), (j.get("description") or "") + "\n" + (j.get("requirements") or ""),
                        j.get("published_at") or j.get("created_at")))
    return out


def breezy(slug, name=""):
    data = polite.get_json(f"https://{slug}.breezy.hr/json")
    if data is None or not isinstance(data, list):
        return None
    out = []
    for j in data:
        loc = j.get("location") or {}
        where = loc.get("name") or _where(loc.get("city"), (loc.get("state") or {}).get("name") if isinstance(loc.get("state"), dict) else "",
                                          (loc.get("country") or {}).get("name") if isinstance(loc.get("country"), dict) else "")
        out.append(_job("breezy", (j.get("company") or {}).get("name") or name or slug, j.get("name"),
                        _where(where, remote=bool(loc.get("is_remote"))), j.get("url"),
                        f"{(j.get('type') or {}).get('name', '') if isinstance(j.get('type'), dict) else ''} {j.get('department') or ''}",
                        j.get("published_date")))
    return out


def teamtailor(slug, name=""):
    r = polite.get(f"https://{slug}.teamtailor.com/jobs.rss")
    if r is None or r.status_code != 200:
        return None
    try:
        root = ET.fromstring(r.content)
    except ET.ParseError:
        return None
    out = []
    for it in root.iter("item"):
        g = lambda tag: (it.findtext(tag) or "").strip()
        locs = [e.text or "" for e in it.iter() if e.tag.endswith("city") or e.tag.endswith("location")]
        remote = any("remote" in (e.text or "").lower() for e in it.iter() if e.tag.endswith("remoteStatus"))
        out.append(_job("teamtailor", name or slug, g("title"), _where(*locs, remote=remote), g("link"), g("description"),
                        g("pubDate")))
    return out


def personio(slug, name=""):
    for tld in ("de", "com"):
        r = polite.get(f"https://{slug}.jobs.personio.{tld}/xml")
        if r is not None and r.status_code == 200 and b"<position" in r.content:
            break
    else:
        return None
    try:
        root = ET.fromstring(r.content)
    except ET.ParseError:
        return None
    out = []
    for p in root.iter("position"):
        g = lambda tag: (p.findtext(tag) or "").strip()
        desc = "\n".join((d.findtext("value") or "") for d in p.iter("jobDescription"))
        out.append(_job("personio", name or slug, g("name"), g("office"), f"https://{slug}.jobs.personio.{tld}/job/{g('id')}",
                        f"{g('employmentType')} {g('seniority')} {g('schedule')}\n{desc}", g("createdAt")))
    return out


def bamboohr(slug, name=""):
    data = polite.get_json(f"https://{slug}.bamboohr.com/careers/list")
    if data is None or not isinstance(data, dict):
        return None
    out = []
    for j in data.get("result") or []:
        loc = j.get("location") or {}
        ats_loc = j.get("atsLocation") or {}
        where = _where(loc.get("city") or ats_loc.get("city"), loc.get("state") or ats_loc.get("state"),
                       ats_loc.get("country"), remote=bool(j.get("isRemote")))
        out.append(_job("bamboohr", name or slug, j.get("jobOpeningName"), where,
                        f"https://{slug}.bamboohr.com/careers/{j.get('id')}", f"{j.get('employmentStatusLabel') or ''} "
                        f"{j.get('departmentLabel') or ''}", "", department=j.get("departmentLabel") or ""))
    return out


def rippling(slug, name=""):
    data = polite.get_json(f"https://api.rippling.com/platform/api/ats/v1/board/{slug}/jobs")
    if data is None or not isinstance(data, list):
        return None
    out = []
    for j in data:
        loc = j.get("workLocation") or {}
        out.append(_job("rippling", name or slug, j.get("name"), loc.get("label") if isinstance(loc, dict) else str(loc),
                        j.get("url"), (j.get("department") or {}).get("label", "") if isinstance(j.get("department"), dict) else "",
                        ""))
    return out


def keka(slug, name=""):
    """Keka Hire: {slug}.keka.com/careers (robots.txt allows /careers only)."""
    base = f"https://{slug}.keka.com/careers"
    data = polite.get_json(f"{base}/api/jobs/default/active")
    if not isinstance(data, list):  # custom-themed portal: its id is on the careers page
        page = polite.get(f"{base}/")
        m = re.search(r"/ats/documents/([0-9a-f-]{36})/", page.text if page is not None else "")
        data = polite.get_json(f"{base}/api/embedjobs/default/active/{m.group(1)}") if m else None
    if not isinstance(data, list):
        return None
    out = []
    for j in data:
        locs = j.get("jobLocations") or []
        where = "; ".join(_where(l.get("city"), l.get("state"), l.get("countryName")) for l in locs if isinstance(l, dict))
        desc = f"Experience: {j.get('experience') or '?'}\n{j.get('description') or j.get('excerpt') or ''}"
        out.append(_job("keka", name or slug, j.get("title"), where, f"{base}/jobdetails/{j.get('id')}", desc,
                        j.get("publishedOn")))
    return out


def _zoho(slug, name, tld):
    page = polite.get(f"https://{slug}.zohorecruit.{tld}/jobs/Careers")
    if page is None or page.status_code != 200:
        return None
    import html as _html
    m = re.search(r'id="jobs"\s+value="([^"]*)"', page.text) or re.search(r'value="([^"]*)"\s+id="jobs"', page.text)
    if not m:
        return []
    try:
        data = json.loads(_html.unescape(m.group(1)))
    except ValueError:
        return []
    out = []
    for j in data:
        if str(j.get("Publish", "True")) == "False":
            continue
        desc = f"Experience: {j.get('Work_Experience') or '?'} | {j.get('Job_Type') or ''}\n{j.get('Job_Description') or ''}"
        out.append(_job("zoho", name or slug, j.get("Posting_Title") or j.get("Job_Opening_Name"),
                        _where(j.get("City"), j.get("State"), j.get("Country"), remote=str(j.get("Remote_Job")) == "True"),
                        f"https://{slug}.zohorecruit.{tld}/jobs/Careers/{j.get('id')}", desc, ""))
    return out


def zoho(slug, name=""):
    """Zoho Recruit careers page: the job list is a JSON value in the page (robots.txt allows /jobs/*)."""
    return _zoho(slug, name, "in")


def zohocom(slug, name=""):
    return _zoho(slug, name, "com")


_FT = re.compile(r'<a href="(/jobs/[^"]+)"[^>]*class="heading"[^>]*data-portal-location="([^"]*)"[^>]*'
                 r'data-portal-remote-location=(\w+)[^>]*>[\s\S]*?class="job-title">([^<]+)<', re.I)


def freshteam(slug, name=""):
    """Freshteam careers page HTML (robots.txt allows /jobs, not the JSON widget)."""
    page = polite.get(f"https://{slug}.freshteam.com/jobs")
    if page is None or page.status_code != 200:
        return None
    return [_job("freshteam", name or slug, title, _where(loc, remote=remote.lower() == "true"),
                 f"https://{slug}.freshteam.com{href}", "", "")
            for href, loc, remote, title in _FT.findall(page.text)]


# ---------------------------------------------------------------- boards added from career-ops (MIT): request shapes
# follow its providers (github.com/career-ops-hq/career-ops/tree/main/providers), rewritten for polite.py.
def _epoch(v):
    try:
        return datetime.fromtimestamp(int(float(v)), timezone.utc).isoformat() if v else ""
    except (TypeError, ValueError, OverflowError):
        return ""


WORKDAY_PAGES, WORKDAY_DETAILS = 10, 15
_WD_POSTED = re.compile(r"posted\s+(today|yesterday|(\d+)\s+days?\s+ago)", re.I)


def _wd_posted(text):
    m = _WD_POSTED.search(text or "")
    if not m:
        return ""  # "Posted 30+ Days Ago": no date
    days = 0 if m.group(1).lower() == "today" else 1 if m.group(1).lower() == "yesterday" else int(m.group(2))
    from datetime import timedelta
    return (now_ist() - timedelta(days=days)).isoformat()


def _wd_india(facets):
    """appliedFacets keeping only jobs in India: the board's "India" country value if it has one, else every site
    whose name says India. None: the board has no jobs in India."""
    exact, loose = None, None

    def walk(fs):
        nonlocal exact, loose
        for f in fs or []:
            vals = f.get("values") or []
            walk([v for v in vals if isinstance(v, dict) and "facetParameter" in v])
            leaf = [v for v in vals if isinstance(v, dict) and "id" in v]
            hit = [v["id"] for v in leaf if str(v.get("descriptor") or "").strip().lower() == "india"]
            if hit and not exact:
                exact = (f["facetParameter"], hit)
            some = [v["id"] for v in leaf if re.search(r"\bindia\b", str(v.get("descriptor") or ""), re.I)]
            if some and not loose:
                loose = (f["facetParameter"], some)

    walk(facets)
    best = exact or loose
    return {best[0]: best[1]} if best else None


def workday(slug, name=""):
    """Workday (multinationals' careers sites): only the board's jobs in India, 20 a page; the descriptions of
    roles in your field are opened (up to WORKDAY_DETAILS per board). Workday sits behind a strict firewall:
    one request at a time per site (polite.py), a handful of pages per run."""
    from .. import filtering
    host, _, site = slug.partition("/")
    tenant = host.split(".")[0]
    if not (tenant and site and "." in host):
        return None
    origin = f"https://{host}.myworkdayjobs.com"
    api = f"{origin}/wday/cxs/{tenant.replace('-', '_')}/{site}"
    hdr = {"Accept": "application/json", "Origin": origin, "Referer": f"{origin}/{site}/"}
    first = polite.post_json(f"{api}/jobs", {"limit": 1, "offset": 0, "searchText": "", "appliedFacets": {}}, headers=hdr)
    if not isinstance(first, dict):
        return None
    india = _wd_india(first.get("facets"))
    if india is None:
        return []
    out, offset = [], 0
    for _ in range(WORKDAY_PAGES):
        d = polite.post_json(f"{api}/jobs", {"limit": 20, "offset": offset, "searchText": "", "appliedFacets": india}, headers=hdr)
        rows = (d or {}).get("jobPostings") or []
        for j in rows:
            path = j.get("externalPath") or ""
            if not path:
                continue
            out.append(_job("workday", name or tenant, j.get("title"),
                            _where(j.get("locationsText"), remote=j.get("remoteType") == "Fully Remote"),
                            f"{origin}/{site}{path}", "", _wd_posted(j.get("postedOn")), slug=slug))
            out[-1]["_path"] = path
        offset += 20
        if len(rows) < 20:
            break
    budget = WORKDAY_DETAILS
    for j in out:
        path = j.pop("_path", "")
        if budget and filtering.title_ok(j["title"])[0]:
            budget -= 1
            info = (polite.get_json(f"{api}{path}", headers=hdr) or {}).get("jobPostingInfo") or {}
            j["description"] = strip_html(info.get("jobDescription") or "")[:8000]
            j["posted_at"] = to_iso(info.get("startDate")) or j["posted_at"]
            if info.get("location") and "Locations" in (j["location"] or ""):
                j["location"] = _where(info["location"], *(info.get("additionalLocations") or []))
    return out


EIGHTFOLD_PAGES = 15


def eightfold(slug, name=""):
    """Eightfold (careers sites of large employers: NetApp, Micron...): jobs in India only. Older tenants answer
    /api/apply/v2, migrated ones /api/pcsx (both allowed by their robots.txt). Slug "tenant" or "tenant/domain"."""
    tenant, _, domain = slug.partition("/")
    domain = domain or f"{tenant}.com"
    host = f"https://{tenant}.eightfold.ai"
    hdr = {"Accept": "application/json"}
    out, start, pcsx = [], 0, False
    for _ in range(EIGHTFOLD_PAGES):
        q = f"domain={domain}&start={start}&location=India"
        d = polite.get_json(f"{host}/api/pcsx/search?{q}" if pcsx else f"{host}/api/apply/v2/jobs?{q}&num=10", headers=hdr)
        if d is None and start == 0 and not pcsx:
            pcsx = True
            d = polite.get_json(f"{host}/api/pcsx/search?{q}", headers=hdr)
        if not isinstance(d, dict):
            return None if start == 0 else out
        d = d.get("data") if pcsx and isinstance(d.get("data"), dict) else d
        rows = d.get("positions") or []
        for p in rows:
            url = p.get("canonicalPositionUrl") or p.get("positionUrl") or f"/careers/job/{p.get('id')}"
            if url.startswith("/"):
                url = host + url
            locs = p.get("locations") or []
            where = p.get("location") or "; ".join(str(x) for x in locs if x)
            out.append(_job("eightfold", name or tenant, p.get("name") or p.get("posting_name"), where, url,
                            p.get("job_description") or "", _epoch(p.get("t_create") or p.get("postedTs")),
                            slug=slug, department=p.get("department") or ""))
        start += len(rows)
        if not rows or start >= int(d.get("count") or 0):
            break
    return out


READERS = {"greenhouse": greenhouse, "lever": lever, "ashby": ashby, "workable": workable, "recruitee": recruitee,
           "breezy": breezy, "teamtailor": teamtailor, "personio": personio, "bamboohr": bamboohr, "rippling": rippling,
           "keka": keka, "zoho": zoho, "zohocom": zohocom, "freshteam": freshteam,
           "workday": workday, "eightfold": eightfold}
# Not read: SmartRecruiters (its API's robots.txt admits only LinkedIn's crawler), TurboHire (robots.txt: Disallow: /
# for every bot), Darwinbox (its firewall turns away every non-browser client; recognised, never forced).


def read(ats, slug, name=""):
    """Open jobs on one board: list (maybe empty), or None when the board does not exist / cannot be read."""
    fn = READERS.get(ats)
    return fn(slug, name) if fn else None


# ---------------------------------------------------------------- any careers page (no known ATS)
_ROLE_WORD = re.compile(r"\b(intern(ship)?s?|trainee|apprentice|engineer|developer|scientist|analyst|programmer|architect|"
                        r"designer|devops|sre|qa|tester|fresher|graduate|associate|researcher|consultant|specialist|"
                        r"lead|manager|executive|administrator|technician|ml|ai|data)\b", re.I)
_NOT_JOB = re.compile(r"\b(blog|news|press|privacy|cookie|terms|login|sign ?in|sign ?up|contact|about|faq|pricing|"
                      r"webinar|case stud|whitepaper|ebook|podcast|event|award|read more|learn more|view all|see all|"
                      r"all jobs|open positions|openings|careers?|jobs?)\s*$", re.I)
_A = re.compile(r"<a\b[^>]*?href\s*=\s*[\"']([^\"'#]+)[\"'][^>]*>([\s\S]{1,400}?)</a>", re.I)


def jsonld_jobs(page_html):
    """schema.org JobPosting entries on a page (the markup Google Jobs reads)."""
    for raw in re.findall(r'<script[^>]+application/ld\+json[^>]*>([\s\S]*?)</script>', page_html or "", re.I):
        try:
            data = json.loads(raw.strip())
        except ValueError:
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            d = stack.pop()
            if isinstance(d, list):
                stack += d
            elif isinstance(d, dict):
                t = d.get("@type")
                if t == "JobPosting" or (isinstance(t, list) and "JobPosting" in t):
                    yield d
                stack += [v for k, v in d.items() if k in ("@graph", "itemListElement", "item", "mainEntity")]


def jsonld_to_job(d, page_url, company, fallback_loc=""):
    org = d.get("hiringOrganization") or {}
    locs = d.get("jobLocation") or []
    locs = locs if isinstance(locs, list) else [locs]
    parts = []
    for l in locs:
        a = (l.get("address") or {}) if isinstance(l, dict) else {}
        if isinstance(a, dict):
            parts += [a.get("addressLocality") or "", a.get("addressRegion") or "",
                      a.get("addressCountry") if isinstance(a.get("addressCountry"), str) else ""]
    remote = d.get("jobLocationType") == "TELECOMMUTE"
    where = _where(*parts, remote=remote) or fallback_loc
    name = org.get("name") if isinstance(org, dict) else ""
    from urllib.parse import urljoin
    return _job("page", name or company, d.get("title"), where, urljoin(page_url, d.get("url") or "") or page_url,
                d.get("description"), d.get("datePosted"))


def html_job_links(page_html, page_url):
    """(title, absolute url) of links on a careers page that look like single job openings."""
    from urllib.parse import urljoin, urlparse
    out, seen = [], set()
    base_host = urlparse(page_url).netloc.removeprefix("www.")
    for href, inner in _A.findall(page_html or ""):
        text = re.sub(r"\s+", " ", strip_html(inner)).strip()
        if not (6 <= len(text) <= 120) or not _ROLE_WORD.search(text) or _NOT_JOB.search(text):
            continue
        if href.startswith(("mailto:", "tel:", "javascript:")):
            continue
        url = urljoin(page_url, href)
        host = urlparse(url).netloc.removeprefix("www.")
        same_site = host == base_host or host.endswith("." + base_host.split(".", 1)[-1]) or detect(url)[0]
        if not same_site:
            continue
        if not re.search(r"job|career|opening|position|vacanc|role|apply|requisition|opportunit|hiring|/j/|/o/", url, re.I):
            continue
        key = (text.lower(), url)
        if key in seen:
            continue
        seen.add(key)
        out.append((text.split(" | ")[0][:120], url))
    return out[:200]
