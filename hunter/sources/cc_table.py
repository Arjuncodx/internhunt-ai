"""Indian companies from Common Crawl's columnar URL index (the parquet files on data.commoncrawl.org).

Common Crawl's search API (index.commoncrawl.org) is often overloaded (504s) and can't list a whole country. The
same index is also published as parquet files, sorted by reversed host name ("in,acme)/careers"), and served by
a sturdy file server. Only the few files that hold India's addresses are opened, and only the columns needed
(DuckDB reads byte ranges, not whole files: a few hundred MB per snapshot instead of hundreds of GB).

Per snapshot (newest first, one or two per run, remembered so later runs carry on):
  - every .in / .co.in / .net.in / .firm.in website with a careers page (/careers, /jobs, /join-us, /current-openings,
    /work-with-us ...) that answered 200: the careers page is watched directly (no searching for it first).
    Colleges, schools, government, hospitals, coaching and training sites are left out here; the company check
    still blocks any course seller that slips through before a single opening is shown.
  - every job board on Indian job-board systems (Keka, Zoho Recruit, Freshteam, Kula) seen in that snapshot.
Each snapshot holds sites the others missed, so reading older ones keeps adding companies.
Common Crawl's data is free to use (commoncrawl.org/terms-of-use); requests are few and serial."""
import gzip
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor

import requests

from ..common import CONFIG, log
from ..db import meta_get, meta_set
from . import ats
from .discover_companies import API_UA, add_board, add_company, domain_of

CFG = CONFIG.get("careers_crawl") or {}
BASE = "https://data.commoncrawl.org/"

# the careers page itself, also under /en/, /about(-us)/, /company/ ... ("/about-us/careers.html")
CAREERS_PATH = (r"^/((en|en-in|about|about-?us|company|corporate|pages?|info)/)?"
                r"(careers?|jobs|job-openings|current-openings|openings|open-positions|join-?us|join-?our-?team|"
                r"work-?with-?us|hiring|we-?are-?hiring|vacanc(y|ies)|internships?|life-?at-?[a-z0-9-]+)"
                r"(\.html?|\.php|\.aspx?)?/?$")
# not employers for you: colleges, schools, government, hospitals, coaching / training / placement sites
NOT_EMPLOYER = re.compile(r"\.(ac|edu|gov|nic|res|mil|org)\.in$|school|college|academy|academi|institute|university|"
                          r"vidya|vidyalaya|coaching|tutorial|tuition|classes|training|placement|hospital|clinic|"
                          r"montessori|kidz|kids|matrimon|astro|temple|church|ashram|jewel|realty|properties|builders|"
                          r"hotel|resort|travels|tours|cabs|courier|pharma|ayurved|dental|diagnostic|edu|learning|"
                          r"skill|career(s)?(guide|point|path)|jobs?(alert|portal|hub|world|news)|recruit|staffing|"
                          r"manpower|consultancy|hr(solutions|services)", re.I)
# Indian job-board systems: reversed-host prefix -> board name in ats.py (hosted pages for zoho / freshteam / kula)
ATS_PREFIXES = {"com,keka,": "keka", "in,zohorecruit,": "zoho", "com,zohorecruit,": "zohocom",
                "com,freshteam,": "freshteam", "ai,kula,careers)": "kula"}


def _duck():
    import duckdb  # optional: without it this source is skipped
    con = duckdb.connect()
    con.execute("INSTALL httpfs; LOAD httpfs;")
    con.execute("SET http_timeout=120000; SET http_retries=4;")
    return con


def crawls(n):
    r = requests.get("https://index.commoncrawl.org/collinfo.json", headers=API_UA, timeout=60)
    r.raise_for_status()
    return [c["id"] for c in r.json()][:n]


def _ranges(con, crawl):
    """[(file, first key, last key)] for every parquet file of a snapshot (row-group statistics only). Cached.
    Common Crawl's file server throttles bursts (503 "slow down"): few at a time, failed files retried after a
    pause, and what answered is kept (meta cct_part:<crawl>) so a later run asks only for the rest."""
    cached = meta_get(con, f"cct_ranges:{crawl}")
    if cached:
        return json.loads(cached)
    r = requests.get(f"{BASE}crawl-data/{crawl}/cc-index-table.paths.gz", headers=API_UA, timeout=120)
    r.raise_for_status()
    paths = [p for p in gzip.decompress(r.content).decode().split() if "subset=warc" in p]
    got = {x[0]: x for x in json.loads(meta_get(con, f"cct_part:{crawl}") or "[]")}

    def one(p):
        d = _duck()
        try:
            mn, mx = d.execute("SELECT min(stats_min_value), max(stats_max_value) FROM parquet_metadata(?) "
                               "WHERE path_in_schema='url_surtkey'", [BASE + p]).fetchone()
            return [p, mn or "", mx or ""]
        except Exception:
            return None
        finally:
            d.close()
    for attempt in range(int(CFG.get("cc_table_retries", 3))):
        todo = [p for p in paths if p not in got]
        if not todo:
            break
        if attempt:
            time.sleep(20 * attempt)  # let the server cool down
        with ThreadPoolExecutor(max_workers=4) as pool:
            for x in pool.map(one, todo):
                if x:
                    got[x[0]] = x
    out = [got[p] for p in paths if p in got]
    if len(out) < len(paths):
        meta_set(con, f"cct_part:{crawl}", json.dumps(out))
        con.commit()
        raise RuntimeError(f"only {len(out)} of {len(paths)} index files answered (the rest next run)")
    meta_set(con, f"cct_ranges:{crawl}", json.dumps(out))
    meta_set(con, f"cct_part:{crawl}", "")
    con.commit()
    return out


def files_for(ranges, prefix):
    """The files whose key range overlaps keys starting with `prefix`."""
    hi = prefix + "￿"
    return [BASE + p for p, mn, mx in ranges if mn <= hi and mx >= prefix]


def in_careers(d, files):
    """[(registered domain, careers url)] of .in sites with a careers page in these files."""
    if not files:
        return []
    return d.execute(f"""SELECT url_host_registered_domain, min(url) FROM read_parquet(?)
                         WHERE url_host_tld='in' AND fetch_status=200
                           AND regexp_matches(lower(url_path), '{CAREERS_PATH}')
                         GROUP BY 1""", [files]).fetchall()


def board_urls(d, files, prefix):
    if not files:
        return []
    host = prefix.rstrip(",)").split(",")
    reg = ".".join(reversed(host[:2]))  # 'com,keka,' -> keka.com ; 'ai,kula,careers)' -> kula.ai
    return [r[0] for r in d.execute("""SELECT min(url) FROM read_parquet(?) WHERE url_host_registered_domain=?
                                       GROUP BY url_host_name""", [files, reg]).fetchall()]


def _good_domain(dom):
    dom = (dom or "").lower()
    return bool(dom) and "." in dom and not NOT_EMPLOYER.search(dom)


def one_snapshot(con, crawl):
    """Every Indian careers page and Indian job board in one snapshot. Returns how many companies were new."""
    ranges = _ranges(con, crawl)
    d = _duck()
    n = 0
    try:
        rows = in_careers(d, files_for(ranges, "in,"))
        for dom, url in rows:
            dom = domain_of(dom)
            if not _good_domain(dom):
                continue
            a, s = ats.detect(url)
            if a:
                n += add_board(con, a, s, origin="cc:in", country="India")
                continue
            if con.execute("SELECT 1 FROM companies WHERE domain=? LIMIT 1", (dom,)).fetchone():
                continue
            label = dom.split(".")[0]
            n += add_company(con, f"site:{dom}", label.replace("-", " ").title(), f"https://{dom}", "cc:in",
                             country="India", ats_name="page", careers_url=url)
        con.commit()
        boards = 0
        for prefix, board in ATS_PREFIXES.items():
            for u in board_urls(d, files_for(ranges, prefix), prefix):
                if board == "kula":
                    hp = ats.hosted_page(u)
                    if hp:
                        slug = hp.rstrip("/").rsplit("/", 1)[-1]
                        boards += add_company(con, f"kula:{slug}", slug, "", "cc:boards", country="India",
                                              ats_name="page", careers_url=hp)
                    continue
                a, s = ats.detect(u, readable=False)
                if a != board or not s:
                    continue
                if board in ats.READERS:
                    boards += add_board(con, board, s, origin="cc:boards", country="India")
                else:
                    page = ats.hosted_page(ats.board_url(board, s))
                    if page:
                        boards += add_company(con, f"{board}:{s}", s, "", "cc:boards", country="India",
                                              ats_name="page", careers_url=page)
        con.commit()
        log.info("cc table %s: %d .in careers pages, %d new companies, %d new Indian job boards",
                 crawl, len(rows), n, boards)
        return n + boards
    finally:
        d.close()


def from_cc_table(con, deadline=None):
    """Resumable over snapshots (newest first); sets meta cct_complete when every configured snapshot is read."""
    try:
        import duckdb  # noqa: F401
    except ImportError:
        log.info("cc table: duckdb not installed, skipped")
        meta_set(con, "cct_complete", "1")
        return 0
    n = 0
    snaps = crawls(int(CFG.get("cc_table_snapshots", 12)))
    for crawl in snaps:
        if meta_get(con, f"cct_done:{crawl}"):
            continue
        if deadline and time.time() > deadline - 150:  # one snapshot takes ~2-3 minutes: don't start one too late
            return n
        try:
            n += one_snapshot(con, crawl)
            meta_set(con, f"cct_done:{crawl}", "1")
            con.commit()
        except Exception as e:
            log.warning("cc table %s failed: %s", crawl, e)
            return n
    meta_set(con, "cct_complete", "1")
    return n
