"""Find companies to watch, and find each company's careers page.

Where companies come from (all public, machine-readable, no login):
  companies.yaml / startups.txt   your own lists
  yc                              Y Combinator companies based in India (yc-oss open data, GitHub Pages)
  wikidata                        Indian software / IT companies with an official website (Wikidata query service)
  github lists                    public "Indian startups" lists on GitHub (raw files)
  commoncrawl:<ats>               company job boards on Keka, Darwinbox, Zoho Recruit, Freshteam, Lever, Greenhouse,
                                  Ashby, Workable, ... found in the Common Crawl URL index
Discovery APIs (yc-oss, Wikidata, GitHub, Common Crawl index) are used as their owners document them, with a
descriptive User-Agent and slow pacing, at most once every few days. Company websites themselves are only read
where their robots.txt allows (polite.py).

Careers page finder (for companies known only by their website): home page -> careers/jobs link, or a job board
(ATS) link, or /careers, /jobs ... -> sitemap.xml. The result is stored in the companies table."""
import json
import re
import time
from urllib.parse import urljoin, urlparse

import requests

from ..common import COMPANIES, CONFIG, ROOT, env, log, now_ist, strip_html
from ..db import meta_get, meta_set
from . import ats, polite

API_UA = {"User-Agent": "InternSearchBot/1.0 (personal job search; contact via github.com/Arjuncodx/internhunt-ai)"}
CFG = CONFIG.get("careers_crawl") or {}


def domain_of(url):
    u = (url or "").strip()
    if not u:
        return ""
    if "://" not in u:
        u = "https://" + u
    host = urlparse(u).netloc.lower().split(":")[0]
    return host.removeprefix("www.")


def add_company(con, key, name="", website="", origin="", city="", country="", ats_name="", slug="", careers_url=""):
    """Insert a company if its key is new; fill blanks of a known one. Returns True if new."""
    dom = domain_of(website)
    now = now_ist().isoformat()
    cur = con.execute("""INSERT OR IGNORE INTO companies(key,name,domain,website,origin,city,country,ats,ats_slug,careers_url,
                         status,added_at,next_check) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                      (key, name or slug or dom, dom, website, origin, city, country, ats_name, slug,
                       careers_url or (ats.board_url(ats_name, slug) if ats_name else ""),
                       "tracked" if ats_name else "new", now, ""))
    if cur.rowcount:
        return True
    con.execute("""UPDATE companies SET name=CASE WHEN COALESCE(name,'') IN ('', ats_slug) AND ?!='' THEN ? ELSE name END,
                   domain=CASE WHEN COALESCE(domain,'')='' THEN ? ELSE domain END,
                   website=CASE WHEN COALESCE(website,'')='' THEN ? ELSE website END,
                   city=CASE WHEN COALESCE(city,'')='' THEN ? ELSE city END,
                   country=CASE WHEN COALESCE(country,'')='' THEN ? ELSE country END WHERE key=?""",
                (name, name, dom, website, city, country, key))
    return False


def add_board(con, ats_name, slug, name="", website="", origin="", city="", country=""):
    if ats_name not in ats.READERS:
        return False
    return add_company(con, f"{ats_name}:{slug}", name, website, origin, city, country, ats_name, slug)


def add_site(con, website, name="", origin="", city="", country=""):
    dom = domain_of(website)
    if not dom or "." not in dom:
        return False
    a, s = ats.detect(website)  # the "website" is itself a job board link
    if a:
        return add_board(con, a, s, name, "", origin, city, country)
    if con.execute("SELECT 1 FROM companies WHERE domain=? LIMIT 1", (dom,)).fetchone():
        return False
    return add_company(con, f"site:{dom}", name, website if "://" in website else "https://" + website, origin, city, country)


# ---------------------------------------------------------------- sources of companies
def from_own_lists(con):
    n = 0
    for board in ("greenhouse", "lever", "ashby", "workable", "recruitee"):
        for slug in COMPANIES.get(board) or []:
            n += add_board(con, board, str(slug).lower(), origin="companies.yaml")
    for page in CONFIG.get("career_pages") or []:
        dom = domain_of(page)
        if add_site(con, page, dom, "config.yaml"):
            con.execute("UPDATE companies SET careers_url=? WHERE key=?", (page, f"site:{dom}"))
            n += 1
    for site in (CFG.get("extra_sites") or []) + (COMPANIES.get("websites") or []):
        n += add_site(con, site, origin="config.yaml")
    con.commit()
    return n


def from_yc(con):
    """Y Combinator companies with an Indian location (active, or hiring)."""
    r = requests.get("https://yc-oss.github.io/api/companies/all.json", headers=API_UA, timeout=90)
    r.raise_for_status()
    n = 0
    for c in r.json():
        where = f"{c.get('all_locations') or ''} {' '.join(c.get('regions') or [])}"
        if "india" not in where.lower() or c.get("status") not in ("Active", "Public") or not c.get("website"):
            continue
        city = (c.get("all_locations") or "").split(";")[0].split(",")[0].strip()
        n += add_site(con, c["website"], c.get("name"), "yc", city, "India")
    con.commit()
    return n


_WD_QUERY = """SELECT DISTINCT ?c ?cLabel ?web ?cityLabel WHERE {
  ?c wdt:P17 wd:Q668 ; wdt:P856 ?web .
  { ?c wdt:P452 ?ind . VALUES ?ind { wd:Q880371 wd:Q11661 wd:Q1662542 wd:Q484847 wd:Q11016 wd:Q11660 wd:Q21129801
                                     wd:Q638608 wd:Q1066186 wd:Q5276143 wd:Q2414479 wd:Q11024 wd:Q1640628 } }
  UNION { ?c wdt:P31 ?t . VALUES ?t { wd:Q1058914 wd:Q18388277 wd:Q7015130 wd:Q20730955 } }
  FILTER NOT EXISTS { ?c wdt:P576 ?dissolved }
  OPTIONAL { ?c wdt:P159 ?city }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "en". }
}"""


def from_wikidata(con):
    r = requests.get("https://query.wikidata.org/sparql", params={"query": _WD_QUERY},
                     headers={**API_UA, "Accept": "application/sparql-results+json"}, timeout=120)
    r.raise_for_status()
    n = 0
    for b in r.json()["results"]["bindings"]:
        g = lambda k: (b.get(k) or {}).get("value", "")
        n += add_site(con, g("web"), g("cLabel"), "wikidata", g("cityLabel"), "India")
    con.commit()
    return n


# ---------------------------------------------------------------- South India
SOUTH_CITIES = ("Chennai", "Bengaluru", "Bangalore", "Hyderabad", "Kochi", "Coimbatore", "Thiruvananthapuram", "Madurai",
                "Tiruchirappalli", "Mysore", "Mangalore", "Visakhapatnam", "Vijayawada", "Kozhikode", "Puducherry", "Hosur",
                "Salem", "Thrissur", "Tirunelveli", "Vellore", "Hubli", "Warangal", "Tiruppur", "Erode", "Guntur",
                "Tirupati", "Manipal")
# Wikidata types that are not employers of software people: universities, colleges, schools, hospitals, temples,
# newspapers, TV channels, government bodies, sports clubs.
_WD_NOT_EMPLOYER = ("Q3918 Q189004 Q3914 Q16917 Q2385804 Q327333 Q875538 Q1371037 Q902104 Q15343039 Q9826 Q23002054 "
                    "Q163740 Q44613 Q1664720 Q7075 Q11032 Q1110794 Q476028 Q15265344")


def _wd_south_query():
    names = " ".join(f'"{c}"@en' for c in SOUTH_CITIES)
    types = " ".join(f"wd:{q}" for q in _WD_NOT_EMPLOYER.split())
    return f"""SELECT DISTINCT ?c ?cLabel ?web ?cityLabel WHERE {{
  VALUES ?name {{ {names} }}
  ?city rdfs:label ?name ; wdt:P17 wd:Q668 .
  ?c wdt:P159 ?city ; wdt:P856 ?web .
  FILTER NOT EXISTS {{ ?c wdt:P576 ?gone }}
  FILTER NOT EXISTS {{ ?c wdt:P31 ?t . VALUES ?t {{ {types} }} }}
  SERVICE wikibase:label {{ bd:serviceParam wikibase:language "en". }}
}}"""


def from_wikidata_south(con):
    """Organisations headquartered in South Indian cities, with a website (~1,300)."""
    r = requests.get("https://query.wikidata.org/sparql", params={"query": _wd_south_query()},
                     headers={**API_UA, "Accept": "application/sparql-results+json"}, timeout=150)
    r.raise_for_status()
    n = 0
    for b in r.json()["results"]["bindings"]:
        g = lambda k: (b.get(k) or {}).get("value", "")
        n += add_site(con, g("web"), g("cLabel"), "wikidata_south", g("cityLabel"), "India")
    con.commit()
    return n


def from_infopark(con, deadline=None):
    """Infopark Kochi company directory (robots.txt allows all): each page links the companies' websites."""
    n = 0
    for page in range(1, 60):
        if deadline and time.time() > deadline:
            return n
        r = polite.get(f"https://infopark.in/companies?page={page}")
        if r is None or r.status_code != 200:
            break
        links = _directory_links(r.text, "infopark.in")
        if len(links) < 3:
            break  # past the last page
        for name, link in links:
            n += add_site(con, link, name if 2 <= len(name) <= 80 else "", "infopark", "Kochi", "India")
        con.commit()
    meta_set(con, "infopark_complete", "1")
    return n


def from_technopark(con, deadline=None):
    """Technopark Thiruvananthapuram (robots.txt allows all): the directory API lists ~500 companies; each
    company's page has its website. Resumable: companies already read are remembered."""
    done = set(json.loads(meta_get(con, "technopark_done", "[]") or "[]"))
    n, page, last, complete = 0, 1, 1, True
    while page <= last:
        if deadline and time.time() > deadline:
            complete = False
            break
        data = polite.get_json(f"https://technopark.in/api/paginated-companies?page={page}&search=&location="
                               f"&building=&alphabet=")
        if not isinstance(data, dict):
            complete = False
            break
        last = int(data.get("last_page") or 1)
        for c in data.get("data") or []:
            cid = c.get("id")
            if cid in done:
                continue
            if deadline and time.time() > deadline:
                complete = False
                break
            d = polite.get(f"https://technopark.in/company-details/{cid}")
            m = re.search(r'data-page="([^"]*)"', d.text) if d is not None and d.status_code == 200 else None
            if m:
                import html as _html
                try:
                    info = (json.loads(_html.unescape(m.group(1))).get("props") or {}).get("company") or {}
                except ValueError:
                    info = {}
                if info.get("website"):
                    n += add_site(con, info["website"], c.get("company") or "", "technopark", "Thiruvananthapuram", "India")
            done.add(cid)
        con.commit()
        meta_set(con, "technopark_done", json.dumps(sorted(done)))
        if not complete:
            break
        page += 1
    if complete:
        meta_set(con, "technopark_complete", "1")
    return n


def _directory_links(page, own_domain):
    """(name, website) for every outside link on a directory page (social sites and the park's own pages skipped)."""
    out = []
    for h, t in re.findall(r"<a\s[^>]*href=[\"']\s*(https?://[^\"'\s]+)\s*[\"'][^>]*>([\s\S]{0,300}?)</a>", page, re.I):
        h = re.sub(r"^https?://(https?://)", r"\1", h)  # "http://https://acme.com" typos
        if not _not_company(h) and not domain_of(h).endswith(own_domain):
            out.append((strip_html(t), h))
    return out


def from_ulcyberpark(con):
    """UL Cyberpark Kozhikode tenant list (one page, no robots.txt restrictions)."""
    r = polite.get("https://www.ulcyberpark.com/companies")
    if r is None or r.status_code != 200:
        return 0
    n = 0
    for name, link in _directory_links(r.text, "ulcyberpark.com"):
        n += add_site(con, link, name if 2 <= len(name) <= 80 else "", "ulcyberpark", "Kozhikode", "India")
    con.commit()
    return n


def _not_company(link):
    dom = domain_of(link)
    return any(dom == d or dom.endswith("." + d) for d in _NOT_COMPANY_SITES)


_NOT_COMPANY_SITES = (
    "github.com", "githubusercontent.com", "github.io", "wikipedia.org", "twitter.com", "x.com", "linkedin.com",
    "facebook.com", "instagram.com", "youtube.com", "youtu.be", "medium.com", "crunchbase.com", "tracxn.com",
    "angel.co", "wellfound.com", "google.com", "goo.gl", "apple.com", "producthunt.com", "ycombinator.com",
    "shields.io", "imgur.com", "notion.so", "bit.ly", "t.co", "yourstory.com", "inc42.com", "economictimes.com",
    "indiatimes.com", "techcrunch.com", "fliarbi.com", "projectstartups.com", "quora.com", "reddit.com")


def from_github_lists(con):
    """Public lists of Indian startups on GitHub (raw markdown/JSON): every external link that looks like a company
    website. Configure more in careers_crawl.github_lists."""
    n = 0
    def skip(link):  # not a company website: match whole domains ("t.co" must not hit "sharechat.com")
        dom = domain_of(link)
        return any(dom == d or dom.endswith("." + d) for d in _NOT_COMPANY_SITES)
    for entry in CFG.get("github_lists") or []:
        url, city = (entry.get("url", ""), entry.get("city", "")) if isinstance(entry, dict) else (entry, "")
        try:
            r = requests.get(url, headers=API_UA, timeout=60)
            if r.status_code != 200:
                log.info("github list %s -> HTTP %s", url, r.status_code)
                continue
        except requests.RequestException as e:
            log.info("github list %s failed: %s", url, e)
            continue
        pairs = []
        try:  # JSON: {"Name": "https://site"}, or a list of objects (top level or under "companies"/"startups")
            body = re.sub(r"^\s*(?:var|let|const)\s+\w+\s*=\s*", "", r.text).rstrip().rstrip(";")  # a .js data file
            data = json.loads(body)
            if isinstance(data, dict) and all(isinstance(v, str) for v in list(data.values())[:20]):
                pairs = [(k, v, city) for k, v in data.items()]
            else:
                items = (data.get("companies") or data.get("startups") or []) if isinstance(data, dict) else data
                pairs = [p for p in (_row_pair(c, city) for c in items if isinstance(c, dict)) if p]                     if isinstance(items, list) else []
        except ValueError:
            pairs = _csv_pairs(r.text, city) if url.lower().endswith(".csv") else []
            if not pairs:  # markdown [Name](https://site) and HTML <a href="https://site">Name</a>
                pairs = re.findall(r"\[([^\]]{2,60})\]\((https?://[^)\s]+)\)", r.text)
                pairs += [(strip_html(t), h) for h, t in
                          re.findall(r"<a\s[^>]*href=[\"'](https?://[^\"']+)[\"'][^>]*>([\s\S]{2,120}?)</a>", r.text, re.I)]
        for item in pairs:
            name, link, where = (tuple(item) + (city,))[:3]
            if not link or " " in link.strip() or skip(link):
                continue
            n += add_site(con, link, re.sub(r"[*_`]", "", name).strip(), "github_list", where, "India" if where else "")
    con.commit()
    return n


def _row_pair(row, city=""):
    """One list entry (CSV row or JSON object) -> (name, url, city) or None. A careers link that is a readable job
    board is returned instead of the website, so the board is tracked directly."""
    row = {re.sub(r"[^a-z]", "", (k or "").lower()): (v if isinstance(v, str) else "").strip() for k, v in row.items()}
    name = row.get("name") or row.get("company") or row.get("companyname") or ""
    city = row.get("city") or row.get("cityhub") or row.get("area") or city
    board = row.get("careersurl") or row.get("careers") or row.get("careerlink") or row.get("boardurl") or ""
    a, slug = (row.get("ats") or row.get("atsprovider") or "").lower(), row.get("atsslug") or ""
    if a in ats.READERS and slug:
        board = ats.board_url(a, slug.lower())
    if board and ats.detect(board)[0] in ats.READERS:
        return name, board, city
    for col in ("website", "url", "weburl", "domain", "companydomain", "homepage", "careersurl", "careers", "careerlink"):
        site = row.get(col) or ""
        if site and " " not in site:
            return name, site if "://" in site else "https://" + site, city
    return None


def _csv_pairs(text, city=""):
    """CSV with a name column and a website (or careers page) column -> [(name, url, city)]."""
    import csv
    import io
    try:
        return [p for p in (_row_pair(r, city) for r in csv.DictReader(io.StringIO(text))) if p]
    except csv.Error:
        return []


# Common Crawl index: every URL it saw under a job-board host -> the board slugs on it.
CC_TARGETS = {
    "keka": "*.keka.com", "zoho": "*.zohorecruit.in", "zohocom": "*.zohorecruit.com", "freshteam": "*.freshteam.com",
    "lever": "jobs.lever.co/*", "greenhouse": "boards.greenhouse.io/*", "greenhouse2": "job-boards.greenhouse.io/*",
    "ashby": "jobs.ashbyhq.com/*", "workable": "apply.workable.com/*", "recruitee": "*.recruitee.com",
    "breezy": "*.breezy.hr", "teamtailor": "*.teamtailor.com", "rippling": "ats.rippling.com/*", "bamboohr": "*.bamboohr.com",
    "personio": "*.jobs.personio.de",
    "kula": "careers.kula.ai/*",  # Indian ATS: hosted pages listing openings as links
    "workday": "*.myworkdayjobs.com", "eightfold": "*.eightfold.ai",  # multinationals with Indian offices
}
_HOSTED_TARGETS = {"kula"}


def _cc_collections():
    r = requests.get("https://index.commoncrawl.org/collinfo.json", headers=API_UA, timeout=60)
    r.raise_for_status()
    return [c["cdx-api"] for c in r.json()]


def from_commoncrawl(con, targets=None, max_pages=None, deadline=None):
    """Board slugs from the Common Crawl URL index. Slow API: paced, resumable (one target at a time, the
    newest collections first), stops at `deadline` (time.time() value)."""
    max_pages = max_pages or int(CFG.get("commoncrawl_pages_per_target", 3))
    apis = _cc_collections()[: int(CFG.get("commoncrawl_collections", 2))]
    n = 0
    # Each snapshot crawled different subdomains, so older ones add companies. Read newest first; every finished
    # (target, snapshot) pair is remembered, so a later run carries on where this one stopped.
    for api in apis:
        for name in targets or CC_TARGETS:
            if deadline and time.time() > deadline:
                return n
            n += _cc_one(con, name, api, apis[0], max_pages, deadline)
    if not targets and all(_cc_done(con, t, a, apis[0]) for a in apis for t in CC_TARGETS):
        meta_set(con, "cc_complete", apis[0])
    return n


def _cc_done(con, name, api, newest):
    snap = api.rstrip("/").rsplit("/", 1)[-1].replace("-index", "")
    return bool(meta_get(con, f"cc_done:{name}:{snap}")) or (api == newest and meta_get(con, f"cc_done:{name}") == api)


def _cc_one(con, name, api, newest, max_pages, deadline):
    """One board type from one snapshot. Returns how many new companies it added."""
    pattern = CC_TARGETS[name]
    board = re.sub(r"[0-9]+$", "", name)  # greenhouse2 -> greenhouse
    snap = api.rstrip("/").rsplit("/", 1)[-1].replace("-index", "")
    done_key = f"cc_done:{name}:{snap}"
    if _cc_done(con, name, api, newest):
        return 0  # this snapshot was already read for this board
    slugs, answered, finished = set(), False, False
    for page in range(max_pages):
        if deadline and time.time() > deadline:
            break
        r = None
        for attempt in range(3):  # the index is often overloaded (502/504): back off and retry
            try:
                r = requests.get(api, params={"url": pattern, "output": "json", "fl": "url", "page": page},
                                 headers=API_UA, timeout=180)
                if r.status_code in (200, 400, 404):
                    break
            except requests.RequestException as e:
                log.info("commoncrawl %s page %d failed: %s", name, page, e)
            if deadline and time.time() > deadline:
                break
            time.sleep(10 * (attempt + 1))
        if r is not None and r.status_code in (400, 404):
            finished = True  # past the last page
            break
        if r is None or r.status_code != 200:
            break  # the index is down: this snapshot is tried again next time
        answered = True
        for line in r.text.splitlines():
            try:
                u = json.loads(line).get("url", "")
            except ValueError:
                continue
            if board in _HOSTED_TARGETS:
                hp = ats.hosted_page(u)
                if hp:
                    slugs.add(hp)
                continue
            a, s = ats.detect(u, readable=False)
            if a == board:
                slugs.add(s)
        time.sleep(2)  # Common Crawl asks for slow, serial use of the index
    else:
        finished = True  # read every page allowed
    n = 0
    for s in slugs:
        if board in _HOSTED_TARGETS:  # s is the hosted page URL
            slug = s.rstrip("/").rsplit("/", 1)[-1]
            n += add_company(con, f"{board}:{slug}", slug, "", f"commoncrawl:{board}", ats_name="page", careers_url=s)
        elif board in ats.READERS:
            n += add_board(con, board, s, origin=f"commoncrawl:{board}")
        else:  # hosted careers page (Zoho Recruit, Freshteam...): read as a page
            page = ats.hosted_page(ats.board_url(board, s))
            if page:
                n += add_company(con, f"{board}:{s}", s, "", f"commoncrawl:{board}", ats_name="page",
                                 careers_url=page)
    if answered and finished:
        meta_set(con, done_key, "1")
    con.commit()
    log.info("commoncrawl %s %s: %d boards, %d new", name, snap, len(slugs), n)
    return n


# ---------------------------------------------------------------- mid and large Indian companies
FACTS = """CREATE TABLE IF NOT EXISTS company_facts (  -- facts from a public source, shown as the company's size
  key TEXT PRIMARY KEY, employees INTEGER DEFAULT 0, listed INTEGER DEFAULT 0, source TEXT DEFAULT '')"""
_WD_LARGE = {
    # listed on a stock exchange (NSE / BSE / abroad)
    "listed": """SELECT DISTINCT ?c ?cLabel ?web ?cityLabel WHERE { ?c wdt:P414 ?ex ; wdt:P17 wd:Q668 ; wdt:P856 ?web .
      FILTER NOT EXISTS { ?c wdt:P576 ?g } OPTIONAL { ?c wdt:P159 ?city }
      SERVICE wikibase:label { bd:serviceParam wikibase:language "en". } }""",
    # 200+ employees
    "big": """SELECT DISTINCT ?c ?cLabel ?web ?emp ?cityLabel WHERE { ?c wdt:P1128 ?emp ; wdt:P17 wd:Q668 ; wdt:P856 ?web .
      FILTER(?emp >= 200) FILTER NOT EXISTS { ?c wdt:P576 ?g } OPTIONAL { ?c wdt:P159 ?city }
      SERVICE wikibase:label { bd:serviceParam wikibase:language "en". } }""",
}


def from_wikidata_large(con):
    """Indian companies that are listed on a stock exchange or have 200+ employees (Wikidata), with their size."""
    con.execute(FACTS)
    n = 0
    for kind, q in _WD_LARGE.items():
        r = requests.get("https://query.wikidata.org/sparql", params={"query": q},
                         headers={**API_UA, "Accept": "application/sparql-results+json"}, timeout=300)
        r.raise_for_status()
        for b in r.json()["results"]["bindings"]:
            g = lambda k: (b.get(k) or {}).get("value", "")
            web, dom = g("web"), domain_of(g("web"))
            if not dom or dom.count(".") > 2 and not dom.endswith((".co.in", ".bank.in", ".net.in", ".org.in")):
                continue  # language / dealer sub-sites (fr.example.com, dealers.example.com)
            n += add_site(con, web, g("cLabel"), "wikidata_large", g("cityLabel"), "India")
            row = con.execute("SELECT key FROM companies WHERE domain=? LIMIT 1", (dom,)).fetchone()
            if row:
                emp = int(float(g("emp") or 0))
                con.execute("""INSERT INTO company_facts(key, employees, listed, source) VALUES(?,?,?, 'Wikidata')
                               ON CONFLICT(key) DO UPDATE SET employees=MAX(employees, excluded.employees),
                               listed=MAX(listed, excluded.listed)""", (row[0], emp, 1 if kind == "listed" else 0))
    con.commit()
    return n


def from_web_search(con):
    """Job boards found by searching the web for intern / fresher jobs on the board hosts themselves
    ("site:jobs.lever.co intern India"): career-ops' cross-board queries, which find companies no list has yet.
    Needs TAVILY_API_KEY or SERPER_API_KEY; queries in careers_crawl.board_search_queries (one search each, weekly)."""
    from . import posts
    fn = posts._tavily if env("TAVILY_API_KEY") else posts._serper if env("SERPER_API_KEY") else None
    if not fn:
        return 0
    n = 0
    for q in CFG.get("board_search_queries") or []:
        try:
            results = fn(q)
        except Exception as e:
            log.info("board search %r failed: %s", q, e)
            continue
        for r in results:
            boards = [(a, s) for a, s in ats.detect_all(f"{r.get('url') or ''} {r.get('text') or ''}") if a in ats.READERS]
            for a, s in boards:
                n += add_board(con, a, s, origin="websearch")
            if not boards:  # a company's own careers page in the results: watched directly
                n += _careers_page_result(con, r.get("url") or "")
        time.sleep(1)
    con.commit()
    return n


_CAREERS_URL = re.compile(r"/(careers?|jobs|job-openings|current-openings|openings|join-?us|work-?with-?us|hiring)(/|\.html?|\.php|$)", re.I)


def _careers_page_result(con, url):
    """A search result that is a company's own careers page (not a job site, college or course seller) -> tracked."""
    from .cc_table import NOT_EMPLOYER
    from .hiring_now import _NOT_COMPANY
    dom = domain_of(url)
    if not dom or not _CAREERS_URL.search(urlparse(url).path) or _NOT_COMPANY.search(dom) or NOT_EMPLOYER.search(dom):
        return 0
    if con.execute("SELECT 1 FROM companies WHERE domain=? LIMIT 1", (dom,)).fetchone():
        return 0
    return add_company(con, f"site:{dom}", dom.split(".")[0].replace("-", " ").title(), f"https://{dom}", "websearch",
                       country="India" if dom.endswith(".in") else "", ats_name="page", careers_url=_clean(url))


COLLECTORS = {"own_lists": from_own_lists, "yc": from_yc, "wikidata": from_wikidata,
              "wikidata_south": from_wikidata_south, "wikidata_large": from_wikidata_large, "github_lists": from_github_lists, "infopark": from_infopark,
              "ulcyberpark": from_ulcyberpark,
              "technopark": from_technopark, "cc_table": None, "commoncrawl": from_commoncrawl,
              "web_search": from_web_search}
# Sources that take several runs: they get the run's deadline and count as done only when this meta flag is set.
_RESUMABLE = {"commoncrawl": "cc_complete", "infopark": "infopark_complete", "technopark": "technopark_complete",
              "cc_table": "cct_complete"}


def _cc_table(con, deadline=None):
    from .cc_table import from_cc_table  # Indian careers pages + Indian job boards from Common Crawl's parquet index
    return from_cc_table(con, deadline=deadline)


COLLECTORS["cc_table"] = _cc_table


def refresh(con, force=False, minutes=None):
    """Run each company source at most every discovery_every_days (force: now). Never raises."""
    every = float(CFG.get("discovery_every_days", 7)) * 86400
    deadline = time.time() + 60 * (minutes or float(CFG.get("discovery_minutes", 6)))
    added = {}
    skip = set(CFG.get("skip_company_sources") or [])
    for name, fn in COLLECTORS.items():
        if name in skip:
            continue
        last = meta_get(con, f"discovered:{name}")
        if not force and name != "own_lists" and last and time.time() - float(last) < every:
            continue
        if time.time() > deadline:
            break
        try:
            flag = _RESUMABLE.get(name)
            added[name] = fn(con, deadline=deadline) if flag else fn(con)
            if not flag or meta_get(con, flag):
                meta_set(con, f"discovered:{name}", time.time())
                if flag:  # next week: start again (new snapshots, new companies)
                    meta_set(con, flag, "")
                    if name == "technopark":
                        meta_set(con, "technopark_done", "[]")
        except Exception as e:
            log.warning("company source %s failed: %s", name, e)
    if any(added.values()):
        log.info("companies added: %s", added)
    return added


# ---------------------------------------------------------------- careers page finder
_CAREER_TEXT = re.compile(r"\b(careers?|jobs?|join (us|our team)|work (with|at) us|we'?re hiring|hiring|openings|"
                          r"open positions|vacanc(y|ies)|life at|current openings)\b", re.I)
_CAREER_HREF = re.compile(r"career|jobs?\b|/jobs|join-?us|work-?with-?us|hiring|openings|vacanc|opportunit", re.I)
_A = re.compile(r"<a\b[^>]*?href\s*=\s*[\"']([^\"'#]+)[\"'][^>]*>([\s\S]{0,300}?)</a>", re.I)
_GUESS_PATHS = ("/careers", "/jobs", "/career", "/join-us", "/careers.html", "/company/careers", "/about/careers",
                "/work-with-us", "/join", "/hiring", "/opportunities", "/about-us/careers")


_STRONG_TEXT = re.compile(r"^\W*(careers?|jobs|join us|join our team|work with us|we'?re hiring|open (positions|roles)|"
                          r"current openings|openings)\W*$", re.I)


def _career_links(page_html, base):
    host = domain_of(base)
    found = []
    for href, inner in _A.findall(page_html or ""):
        text = re.sub(r"<[^>]+>|\s+", " ", inner).strip()[:80]
        url = urljoin(base, href.strip().replace("&amp;", "&"))
        if not url.startswith("http"):
            continue
        h = domain_of(url)
        path = urlparse(url).path
        same = h == host or h.endswith("." + host) or host.endswith("." + h)
        if ats.detect(url)[0] or ats.hosted_page(url):
            found.append((0, url))
        elif same and path.strip("/") and (_CAREER_HREF.search(path) or _STRONG_TEXT.search(text)):
            score = 1 if re.search(r"career|jobs", url, re.I) else 2
            found.append((score, url))
    found.sort(key=lambda x: x[0])
    return list(dict.fromkeys(u for _, u in found))


def _looks_like_careers(page_html):
    t = (page_html or "")[:400000].lower()
    return bool(re.search(r"career|job opening|open position|current opening|we.re hiring|join our team|vacanc", t))


def _clean(url):
    """Drop tracking parameters from a careers URL."""
    u = urlparse(url.replace("&amp;", "&"))
    q = "&".join(p for p in u.query.split("&") if p and not p.lower().startswith(("utm_", "ref=", "source=")))
    return u._replace(query=q, fragment="").geturl()


def _same_company(row, slug):
    """Does a job-board slug look like this company? ('acme-labs' for acme.in / 'Acme Labs Pvt Ltd')."""
    norm = lambda x: re.sub(r"[^a-z0-9]", "", (x or "").lower())
    s = norm(slug.split("/")[0].split(".")[0])
    name = norm(re.sub(r"\b(pvt|private|ltd|limited|inc|llp|technologies|technology|solutions|labs|india|software|"
                       r"systems|services)\b", "", (row["name"] or "").lower()))
    stem = norm((row["domain"] or domain_of(row["website"] or "")).split(".")[0])
    return any(c and len(c) >= 3 and len(s) >= 3 and (s in c or c in s) for c in (name, stem))


def _board_or_hosted(con, row, text_or_url, strict=True):
    """A readable job board or a hosted careers page in this URL / page -> tracked; returns a result or None.
    A page often links other companies' boards (clients, partners, a blog post): on a page, only a board whose
    name matches this company counts. A careers link that itself points at a board is trusted (rebrands)."""
    is_url = text_or_url.startswith("http") and len(text_or_url) < 500 and "\n" not in text_or_url
    boards = [(a, s) for a, s in ats.detect_all(text_or_url) if a in ats.READERS]
    mine = [(a, s) for a, s in boards if _same_company(row, s)]
    if mine or ((is_url or not strict) and boards):
        a, s = (mine or boards)[0]
        return _link_board(con, row, a, s)
    hosted = ats.hosted_page(text_or_url)
    if hosted:
        _set(con, row["key"], status="tracked", careers=hosted, ats_name="page", result="hosted careers page", days=0)
        return "hosted careers page: " + hosted
    return None


def find_careers(con, row):
    """Find a website's careers page / job board. Updates the row; returns a short result string."""
    key, site = row["key"], row["website"] or ("https://" + row["domain"])
    home = polite.get(site)
    if home is None and site.startswith("https://"):
        home = polite.get(site.replace("https://", "http://", 1))
    dom = domain_of(site)
    if home is None:
        # Home page blocked or broken: the careers page often still works (careers.acme.com, acme.com/careers).
        for url in (f"https://careers.{dom}/", f"https://{dom}/careers", f"https://jobs.{dom}/"):
            r = polite.get(url)
            if r is None or r.status_code != 200 or not _looks_like_careers(r.text):
                continue
            hit = _board_or_hosted(con, row, r.text, strict=False)
            if hit:
                return hit
            _set(con, key, status="tracked", careers=_clean(r.url), ats_name="page", result="careers page found", days=0)
            return "careers page: " + r.url
        _set(con, key, status="no_careers", result="home page not readable (or robots.txt says no)", days=45)
        return "home page not readable"
    base = home.url
    hit = _board_or_hosted(con, row, home.text)
    if hit:
        return hit
    root = f"{urlparse(base).scheme}://{urlparse(base).netloc}"
    home_paths = {urlparse(base).path.rstrip("/"), ""}
    candidates = [u for u in _career_links(home.text, base) if urlparse(u).path.rstrip("/") not in home_paths
                  or domain_of(u) != domain_of(base)]
    candidates += [root + p for p in _GUESS_PATHS if root + p not in candidates]
    candidates += [u for u in (f"https://careers.{domain_of(base)}/", f"https://jobs.{domain_of(base)}/") if u not in candidates]
    tried = 0
    for url in candidates:
        hit = _board_or_hosted(con, row, url)
        if hit:
            return hit
        if tried >= int(CFG.get("max_pages_per_new_site", 4)):
            break
        tried += 1
        r = polite.get(url)
        if r is None or r.status_code != 200 or not _looks_like_careers(r.text):
            continue
        hit = _board_or_hosted(con, row, r.text, strict=False)
        if hit:
            return hit
        _set(con, key, status="tracked", careers=_clean(r.url), ats_name="page", result="careers page found", days=0)
        return "careers page: " + r.url
    # last try: the sitemap lists a careers page
    sm = polite.get(root + "/sitemap.xml")
    if sm is not None and sm.status_code == 200:
        locs = re.findall(r"<loc>\s*([^<]+?)\s*</loc>", sm.text[:2_000_000])
        hit = next((u for u in locs if re.search(r"/(careers?|jobs|join-us|openings)/?$", u, re.I)), None)
        if hit:
            _set(con, key, status="tracked", careers=_clean(hit), ats_name="page", result="careers page from sitemap", days=0)
            return "careers page (sitemap): " + hit
    _set(con, key, status="no_careers", result="no careers page found", days=30)
    return "no careers page"


def _link_board(con, row, a, s):
    """The website uses a job board: track the board (one row per board), fold the website row into it."""
    bkey = f"{a}:{s}"
    add_company(con, bkey, row["name"], row["website"], row["origin"], row["city"], row["country"], a, s)
    if bkey != row["key"]:
        _set(con, row["key"], status="merged", result=f"uses {a} board {s}", days=60, ats_name=a, slug=s,
             careers=ats.board_url(a, s))
    con.commit()
    return f"{a} board: {s}"


def _set(con, key, status=None, careers=None, ats_name=None, slug=None, result="", days=1):
    from datetime import timedelta
    now = now_ist()
    sets, args = ["last_result=?", "next_check=?"], [result, (now + timedelta(days=days)).isoformat()]
    if status:
        sets.append("status=?"); args.append(status)
    if careers is not None:
        sets.append("careers_url=?"); args.append(careers)
    if ats_name is not None:
        sets.append("ats=?"); args.append(ats_name)
    if slug is not None:
        sets.append("ats_slug=?"); args.append(slug)
    con.execute(f"UPDATE companies SET {', '.join(sets)} WHERE key=?", (*args, key))
    con.commit()
