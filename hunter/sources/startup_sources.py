"""More startup directories for the Startups page (all public, robots.txt allows them, no login):

  ksum        Kerala Startup Mission directory, startups.startupmission.in (sitemap -> one page per startup:
              name, district, website, sector, technology, founded). ~5,400 startups. Email on that page is
              hidden by the site, so it is left alone (emails come from each startup's own website).
  antler      Antler portfolio, the cards marked India (website on each card).
  awesome_ai  GitHub rshetye/AwesomeIndiaStartups (AI / deep-tech, with head-office city).
  ai_india    GitHub rushout09/ai-startups-india (GenAI startups).
  blr_json    GitHub hemanth/bangalore-startups (Bengaluru, name -> website; old, many are gone).
  blr_list    GitHub harshamv/Bangalore-startups-companies-list (Bengaluru; old).
  kerala_mdx  GitHub lemokami/startupsofkerala (curated Kerala tech startups).
Each startup becomes a companies row with origin "startup:<source>" (the careers crawler and the Startups page
read it); what the directory says about it (sector, technology, founded) is kept in startup_meta.
Also: load_pincodes() downloads the India Post PIN code -> district file once (for the district filter)."""
import collections
import csv
import html
import io
import json
import re
import time

from ..common import DATA, log, now_ist
from ..db import meta_get, meta_set
from . import polite
from .discover_companies import add_site, domain_of

META = """CREATE TABLE IF NOT EXISTS startup_meta (domain TEXT PRIMARY KEY, source TEXT, sector TEXT DEFAULT '',
  tech TEXT DEFAULT '', founded TEXT DEFAULT '', district TEXT DEFAULT '', state TEXT DEFAULT '', directory_url TEXT DEFAULT '')"""


def _meta(con, site, source, **kw):
    dom = re.sub(r"^www\.", "", domain_of(site))
    if not dom:
        return
    con.execute("INSERT OR IGNORE INTO startup_meta (domain, source) VALUES (?,?)", (dom, source))
    for k, v in kw.items():
        if v:
            con.execute(f"UPDATE startup_meta SET {k}=? WHERE domain=?", (str(v)[:200], dom))


def _nice(name):
    """'QKOPY ONLINE SERVICES PRIVATE LIMITED' -> 'Qkopy Online Services'."""
    n = re.sub(r"\b(private limited|pvt\.? ?ltd\.?|limited|ltd\.?|llp|opc|\(opc\))\b", "", html.unescape(name or ""), flags=re.I).strip(" ,.-")
    return n.title() if n.isupper() else n


def _add(con, site, name, source, city="", **meta):
    if not site or not site.startswith("http") or len(site) > 200:
        return 0
    n = add_site(con, site, _nice(name)[:80], "startup:" + source, city, "India")
    _meta(con, site, source, **meta)
    return n


_TXT = lambda h: re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " | ", re.sub(r"<(script|style)[\s\S]*?</\1>", "", h or "")))


def _field(text, label):
    m = re.search(r"\|\s*" + label + r"\s*\|((?:\s*[^|]{1,60}\s*\|){1,6})", text)
    if not m:
        return ""
    stop = {"Sector", "Industry", "Business model", "Technology", "Location", "Founded", "Registry details", "Team"}
    vals = []
    for v in (x.strip() for x in m.group(1).split("|")):
        if not v or v in stop:
            break
        vals.append(v)
    return ", ".join(vals)


def from_ksum(con, deadline=None):
    """Kerala Startup Mission: every startup page in the sitemap (resumable: meta ksum_done)."""
    con.execute(META)
    sm = polite.get("https://startups.startupmission.in/sitemap.xml")
    if sm is None or sm.status_code != 200:
        return 0
    urls = [u for u in re.findall(r"<loc>\s*([^<]+?)\s*</loc>", sm.text) if "/startups/" in u]
    done = set(json.loads(meta_get(con, "ksum_done") or "[]"))
    n = seen = 0
    for u in urls:
        sid = u.rstrip("/").rsplit("/", 1)[-1]
        if sid in done:
            continue
        if deadline and time.time() > deadline:
            break
        r = polite.get(u)
        done.add(sid)
        seen += 1
        if r is not None and r.status_code == 200:
            h = r.text
            name = re.search(r"<h1[^>]*>([^<]{2,160})</h1>", h)
            site = re.search(r'<a href="(https?://[^"]+)"[^>]*>\s*<i[^>]*ti-world[^>]*></i>\s*Visit website', h)
            t = _TXT(h)
            loc = _field(t, "Location")
            district = loc.split(",")[0].strip() if loc else ""
            if name and site and "startupmission" not in site.group(1):
                n += _add(con, site.group(1).strip(), name.group(1).strip(), "ksum", district,
                          sector=_field(t, "Sector"), tech=_field(t, "Technology"), founded=_field(t, "Founded"),
                          district=district, state="Kerala", directory_url=u)
        con.commit()  # never hold the database while the next page downloads
        if seen % 50 == 0:
            meta_set(con, "ksum_done", json.dumps(sorted(done)))
            con.commit()
    meta_set(con, "ksum_done", json.dumps(sorted(done)))
    con.commit()
    log.info("KSUM: %d pages read this run, %d new startups, %d of %d done", seen, n, len(done), len(urls))
    return n


def from_antler(con):
    con.execute(META)
    r = polite.get("https://www.antler.co/portfolio")
    if r is None or r.status_code != 200:
        return 0
    n = 0
    for card in re.findall(r"<a[^>]+data-filter-country=\"India\"[\s\S]{0,1500}?</a>|<div[^>]+data-filter-country=\"India\"[\s\S]{0,3000}?</div>\s*</div>", r.text):
        href = re.search(r'href="(https?://[^"]+)"', card)
        name = re.search(r'(?:alt|title|aria-label)="([^"]{2,60})"', card) or re.search(r">\s*([A-Z][^<]{1,50})\s*<", card)
        if href and "antler.co" not in href.group(1):
            n += _add(con, href.group(1), name.group(1) if name else domain_of(href.group(1)), "antler")
    con.commit()
    return n


def _raw(url):
    r = polite.get(url)
    return r.text if r is not None and r.status_code == 200 else ""


def from_awesome_ai(con):
    con.execute(META)
    text = _raw("https://raw.githubusercontent.com/rshetye/AwesomeIndiaStartups/HEAD/README.md")
    n, head = 0, []
    for line in text.splitlines():
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if not head:
            head = [c.lower() for c in cells]
            continue
        if set(line) <= set("|-: "):
            continue
        row = dict(zip(head, cells))
        site = next((re.search(r"https?://[^\s)\]]+", v).group(0) for v in cells if re.search(r"https?://[^\s)\]]+", v)), "")
        name = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", row.get("name") or row.get("startup") or cells[0])
        city = next((v for k, v in row.items() if "city" in k), "")
        n += _add(con, site, name, "awesome_ai", city, tech="AI / ML")
    con.commit()
    return n


def from_ai_india(con):
    con.execute(META)
    text = _raw("https://raw.githubusercontent.com/rushout09/ai-startups-india/HEAD/README.md")
    n = 0
    for name, site in re.findall(r"\[([^\]]{2,60})\]\((https?://[^)\s]+)\)", text):
        if "github.com" in site:
            continue
        n += _add(con, site, name, "ai_india", tech="AI / ML")
    con.commit()
    return n


def from_blr_json(con):
    con.execute(META)
    try:
        data = json.loads(_raw("https://raw.githubusercontent.com/hemanth/bangalore-startups/master/startups.json") or "{}")
    except ValueError:
        return 0
    n = 0
    for name, site in data.items():
        if isinstance(site, str) and re.match(r"https?://[\w-]+\.[\w.-]+", site) and len(name) > 1:
            n += _add(con, site, name, "blr_json", "Bengaluru")
    con.commit()
    return n


def from_blr_list(con):
    con.execute(META)
    text = _raw("https://raw.githubusercontent.com/harshamv/Bangalore-startups-companies-list/master/README.md")
    n = 0
    for site, name in re.findall(r'<a href="(https?://[^"]+)"[^>]*>([^<]{2,60})</a>', text):
        n += _add(con, site, name, "blr_list", "Bengaluru")
    con.commit()
    return n


def from_kerala_mdx(con):
    con.execute(META)
    listing = polite.get_json("https://api.github.com/repos/lemokami/startupsofkerala/contents/data")
    n = 0
    for f in listing or []:
        if not str(f.get("name", "")).endswith(".mdx") or not f.get("download_url"):
            continue
        t = _raw(f["download_url"])
        g = lambda k: (re.search(r"^" + k + r":\s*['\"]?([^'\"\n]+)", t, re.M) or [None, ""])[1].strip()
        n += _add(con, g("website"), g("name"), "kerala_mdx", g("location"), tech=g("technologies"))
    con.commit()
    return n


COLLECTORS = {"antler": from_antler, "awesome_ai": from_awesome_ai, "ai_india": from_ai_india, "kerala_mdx": from_kerala_mdx,
              "blr_json": from_blr_json, "blr_list": from_blr_list}


def run_quick(con):
    """Every small source (seconds each). KSUM is separate (thousands of pages): from_ksum(con, deadline)."""
    out = {}
    for name, fn in COLLECTORS.items():
        try:
            out[name] = fn(con)
        except Exception as e:
            log.warning("startup source %s failed: %s", name, e)
            out[name] = f"failed: {e}"
    return out


# ---------------------------------------------------------------- PIN code -> district
PIN_URL = "https://raw.githubusercontent.com/bilal-webdev/india-postal-pincode-dataset/main/csv/india-postal-lgd-mapping.csv"


def load_pincodes():
    """Download the India Post PIN -> district, state file once (MIT licensed mirror) to data/pincodes.json.
    A PIN with rows in several districts takes the most common one (the file has a few stray rows)."""
    path = DATA / "pincodes.json"
    if path.exists():
        return 0
    text = _raw(PIN_URL)
    if not text:
        return 0
    votes = collections.defaultdict(collections.Counter)
    for row in csv.DictReader(io.StringIO(text)):
        pin = (row.get("pincode") or "").strip()
        if re.fullmatch(r"\d{6}", pin):
            votes[pin][((row.get("district") or "").strip().title(), (row.get("state") or "").strip().title())] += 1
    out = {p: list(c.most_common(1)[0][0]) for p, c in votes.items()}
    DATA.mkdir(exist_ok=True)
    path.write_text(json.dumps(out), encoding="utf-8")
    return len(out)


# ---------------------------------------------------------------- beststartup.in city / state lists
# "<N>-<place>-based-<sector>-companies-..." posts: name, location, industries, website per entry.
BS_PLACES = ["tamil-nadu", "chennai", "coimbatore", "madurai", "erode", "tiruchirappalli", "trichy", "salem", "tirunelveli",
             "vellore", "hosur", "puducherry", "pondicherry", "kerala", "kochi", "trivandrum", "thiruvananthapuram",
             "kozhikode", "karnataka", "bangalore", "bengaluru", "mysore", "mangalore", "telangana", "hyderabad",
             "andhra-pradesh", "visakhapatnam", "vijayawada",
             "india", "mumbai", "pune", "delhi", "new-delhi", "gurgaon", "gurugram", "noida", "ahmedabad", "jaipur",
             "kolkata", "chandigarh", "indore", "maharashtra", "gujarat"]
_BS_RX = re.compile(r"/\d+-(" + "|".join(map(re.escape, sorted(BS_PLACES, key=len, reverse=True))) + r")-based-[a-z0-9-]+/?$")


def beststartup_urls():
    """Every list page for an Indian place, South India first (Tamil Nadu first of all)."""
    idx = _raw("https://beststartup.in/sitemap_index.xml")
    maps = [u for u in re.findall(r"<loc>\s*(?:<!\[CDATA\[)?([^<\]]+?)(?:\]\]>)?\s*</loc>", idx) if "post-sitemap" in u]
    urls = []
    for m in maps:
        urls += [u for u in re.findall(r"<loc>\s*(?:<!\[CDATA\[)?([^<\]]+?)(?:\]\]>)?\s*</loc>", _raw(m)) if _BS_RX.search(u)]
    rank = {p: i for i, p in enumerate(BS_PLACES)}
    return sorted(dict.fromkeys(urls), key=lambda u: rank.get(_BS_RX.search(u).group(1), 99))


def from_beststartup(con, deadline=None):
    """Read every beststartup.in list page for an Indian place (resumable: meta beststartup_done)."""
    con.execute(META)
    done = set(json.loads(meta_get(con, "beststartup_done") or "[]"))
    n = pages = 0
    for u in beststartup_urls():
        if u in done:
            continue
        if deadline and time.time() > deadline:
            break
        h = _raw(u)
        done.add(u)
        pages += 1
        sector = re.sub(r"-companies.*", "", u.split("-based-", 1)[-1]).replace("-", " ")
        for block in h.split('<div class="wp-block-columns')[1:]:
            name = re.search(r"<h3[^>]*>\s*(?:<strong>)?([^<]{1,80})", block)
            site = re.search(r'<a href="(https?://[^"]+)"[^>]*>\s*Website\s*</a>', block)
            loc = re.search(r"<strong>Location</strong>\s*:?\s*([^<]{2,120})", block)
            inds = re.search(r"<strong>Industries:?</strong>\s*:?\s*([^<]{2,300})", block)
            if not (name and site):
                continue
            where = (loc.group(1) if loc else "").strip()
            if where and not re.search(r"india", where, re.I):
                continue  # a foreign entry in an Indian list
            city = where.split(",")[0].strip()
            state = where.split(",")[1].strip() if where.count(",") >= 2 else ""
            n += _add(con, site.group(1).strip(), name.group(1).strip(), "beststartup", city,
                      sector=sector, tech=(inds.group(1).strip() if inds else ""), state=state, directory_url=u)
        con.commit()  # never hold the database while the next page downloads
        if pages % 10 == 0:
            meta_set(con, "beststartup_done", json.dumps(sorted(done)))
            con.commit()
    meta_set(con, "beststartup_done", json.dumps(sorted(done)))
    con.commit()
    log.info("beststartup: %d list pages read, %d new startups", pages, n)
    return n


# ---------------------------------------------------------------- IIT Madras Research Park
def from_iitm_respark(con):
    """IITM Research Park client directory (JSON behind its own 'load more'; no robots.txt). Cards carry the website."""
    con.execute(META)
    n, off = 0, 0
    while off < 400:
        r = polite.get(f"https://respark.iitm.ac.in/client-directory?ajax=1&offset={off}",
                       headers={"X-Requested-With": "XMLHttpRequest"})
        if r is None or r.status_code != 200:
            break
        try:
            data = r.json()
        except ValueError:
            break
        html = data.get("html") or ""
        for card in re.split(r"(?=<div[^>]+class=\"[^\"]*card)", html):
            site = re.search(r'href="(https?://(?!respark)[^"]+)"', card)
            name = re.search(r"<h\d[^>]*>\s*([^<]{2,80})\s*</h\d>", card)
            kind = re.search(r"Incubated Startup|Startup", card)
            if site and name and kind:  # startups only, not the corporate R&D centres
                n += _add(con, site.group(1), name.group(1), "iitm_respark", "Chennai", state="Tamil Nadu")
        if not data.get("hasMore"):
            break
        off = int(data.get("nextOffset") or off + 10)
    con.commit()
    return n


# ---------------------------------------------------------------- Failory city lists
def from_failory(con):
    con.execute(META)
    n = 0
    for place, city in (("chennai", "Chennai"), ("tamil-nadu", ""), ("kerala", ""), ("bangalore", "Bengaluru"),
                        ("hyderabad", "Hyderabad"), ("coimbatore", "Coimbatore"), ("kochi", "Kochi")):
        h = _raw(f"https://www.failory.com/startups/{place}")
        for name, site in re.findall(r"<h3[^>]*>\s*(?:\d+\.\s*)?([^<]{2,60})</h3>[\s\S]{0,3000}?href=\"(https?://(?!www\.failory)[^\"]+)\"", h):
            n += _add(con, site.split("?ref=")[0].split("#")[0], name, "failory", city)
    con.commit()
    return n


# ---------------------------------------------------------------- VC / incubator portfolio pages
# Funded startups hire for real and pay their interns (no course sellers). Only pages whose HTML carries the
# company links work (many fund sites draw theirs with JavaScript): config.yaml startup_portfolio_pages.
_NOT_STARTUP = re.compile(r"(?:^|\.)(?:linkedin|twitter|x|facebook|instagram|youtube|youtu|medium|github|google|apple|"
                          r"wikipedia|crunchbase|tracxn|angel|wellfound|t|wa|whatsapp|bit|calendly|typeform|notion|substack|"
                          r"webflow|wix|wordpress|squarespace|vimeo|spotify|amazonaws|cloudfront|gstatic|typekit|docsend|"
                          r"jsdelivr|unpkg|onetrust|hubspot|lnkd|tinyurl|rzp|gmpg|crisp|supabase|schema|w3|goo|linktr|"
                          r"economictimes|yourstory|inc42|techcrunch|livemint|forbes|bloomberg|reuters|vccircle|entrackr|"
                          r"moneycontrol|business-standard|thehindu|ndtv|indiatimes)\.[a-z.]+$", re.I)


def from_portfolios(con):
    from ..common import CONFIG
    con.execute(META)
    n = 0
    for page in CONFIG.get("startup_portfolio_pages") or []:
        url, label = (page.get("url"), page.get("name", "")) if isinstance(page, dict) else (page, "")
        r = polite.get(url)
        if r is None or r.status_code != 200:
            log.info("portfolio page %s: not readable", url)
            continue
        own = re.sub(r"^www\.", "", domain_of(r.url))
        seen = set()
        for link in re.findall(r'href\s*=\s*["\'](https?://[^"\'#?\s]+)', r.text):
            host = re.sub(r"^www\.", "", domain_of(link))
            if not host or host in seen or own.split(".")[0] in host or _NOT_STARTUP.search(host) or host.count(".") > 2:
                continue
            seen.add(host)
            name = host.split(".")[0].replace("-", " ").title()
            n += _add(con, f"https://{host}", name, "portfolio", sector=f"portfolio: {label or own}", directory_url=url)
        con.commit()
    return n


COLLECTORS.update({"iitm_respark": from_iitm_respark,  # Failory: its page markup gave no entries; left out
                   "portfolio": from_portfolios})

# ---------------------------------------------------------------- incubators and funds (checked 17 Dec 2026)
def from_iitm_incubation(con):
    """IIT Madras Incubation Cell portfolio: its own JSON API (the one its portfolio page loads), ~425 startups."""
    con.execute(META)
    r = polite.get("https://incubation.iitm.ac.in/api/portfolios/active?page=1&limit=1000")
    if r is None or r.status_code != 200:
        return 0
    try:
        items = r.json().get("data") or []
    except ValueError:
        return 0
    n = 0
    for c in items:
        site = (c.get("website_url") or "").strip()
        if site and "://" not in site:
            site = "https://" + site
        n += _add(con, site, c.get("company_name") or "", "iitm_incubation", "Chennai", state="Tamil Nadu",
                  sector=c.get("industry") or "", directory_url="https://incubation.iitm.ac.in/portfolio")
    con.commit()
    return n


def from_elevation(con):
    """Elevation Capital portfolio: company links in the page's embedded data."""
    con.execute(META)
    h = _raw("https://elevationcapital.com/portfolio")
    n = 0
    for link in set(re.findall(r'"_type":"externalLink","reference":null,"text":"[^"]*","url":"(https?://[^"]+)"', h)):
        host = re.sub(r"^www\.", "", domain_of(link))
        if host and not _NOT_STARTUP.search(host) and "elevationcapital" not in host:
            n += _add(con, f"https://{host}", host.split(".")[0].title(), "portfolio", sector="portfolio: Elevation Capital",
                      directory_url="https://elevationcapital.com/portfolio")
    con.commit()
    return n


# fund sites with one page per company: list page -> detail pages -> the company's website link
_TWO_STEP = [
    ("Kalaari Capital", "https://www.kalaari.com/portfolio", r'href="(/portfolio/[a-z0-9-]+)"',
     r'<a aria-label="visit our website" href="(https?://[^"]+)"'),
    ("Stellaris", "https://www.stellarisvp.com/portfolio", r'href="(/portfolio/[a-z0-9-]+)"',
     r'aria-label="company website" href="(https?://[^"]+)"'),
    ("3one4 Capital", "https://www.3one4capital.com/portfolio", r'href="(/portfolio-companies/[a-z0-9-]+)"',
     r'href="(https?://[^"]+)"[^>]*class="pc-social-link'),
    ("Inflexor", "https://www.inflexor.com/portfolio", r'href="(/portfolio/[a-z0-9-]+)"',
     r'href="(https?://[^"]+)" class="social-link-portfolio'),
    ("Blume Ventures", "https://blume.vc/startups", r'href="https://blume\.vc/([a-z0-9-]+)"',
     r'"mainEntityOfPage":\{"@type":"WebPage","url":"(https?://[^"]+)"'),
]
_NEWS = re.compile(r"(?:^|\.)(?:economictimes|yourstory|inc42|techcrunch|livemint|business-standard|moneycontrol|prnewswire|"
                   r"businesswire|reuters|vccircle|entrackr|thehindu|financialexpress|blume|kalaari|stellarisvp|3one4capital|"
                   r"inflexor)\.", re.I)


def from_fund_pages(con, deadline=None):
    """Resumable (meta fund_pages_done): every detail page read once."""
    import time as _t
    from urllib.parse import urljoin
    con.execute(META)
    done = set(json.loads(meta_get(con, "fund_pages_done") or "[]"))
    n = 0
    for label, page, list_rx, site_rx in _TWO_STEP:
        h = _raw(page)
        for slug in dict.fromkeys(re.findall(list_rx, h)):
            url = urljoin(page, slug) if slug.startswith("/") else f"https://blume.vc/{slug}"
            if url in done or slug in ("startups", "portfolio", "team", "about", "news", "contact", "blog"):
                continue
            if deadline and _t.time() > deadline:
                break
            done.add(url)
            for link in re.findall(site_rx, _raw(url)):
                host = re.sub(r"^www\.", "", domain_of(link))
                if host and not _NOT_STARTUP.search(host) and not _NEWS.search(host):
                    n += _add(con, f"https://{host}", slug.rsplit("/", 1)[-1].replace("-", " ").title(), "portfolio",
                              sector=f"portfolio: {label}", directory_url=url)
                    break
            con.commit()
    meta_set(con, "fund_pages_done", json.dumps(sorted(done)))
    con.commit()
    return n


COLLECTORS.update({"iitm_incubation": from_iitm_incubation, "elevation": from_elevation})
