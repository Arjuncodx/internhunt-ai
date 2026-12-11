"""Polite HTTP for reading thousands of company sites.

Every request: robots.txt checked first (more.allowed), one request per site at a time with a gap between them,
short timeouts, a clear User-Agent, no cookies kept, no login, responses capped in size. Pages can be fetched
conditionally (ETag / Last-Modified) so an unchanged careers page costs almost nothing."""
import threading
import time
from urllib.parse import urlparse

import requests

from ..common import CONFIG, log
from . import more

UA = "Mozilla/5.0 (compatible; InternSearchBot/1.0; personal job search; respects robots.txt)"
HEADERS = {"User-Agent": UA, "Accept-Language": "en-IN,en;q=0.8"}
TIMEOUT = (6, 15)          # connect, read
MAX_BYTES = 4_000_000

_cfg = CONFIG.get("careers_crawl") or {}
SITE_GAP = float(_cfg.get("seconds_between_requests_per_site", 2.0))
API_GAP = float(_cfg.get("seconds_between_requests_per_api", 0.5))
# Hosts that are documented public job APIs (many companies behind one host): shorter gap, still one at a time.
API_HOSTS = ("boards-api.greenhouse.io", "api.lever.co", "api.ashbyhq.com", "apply.workable.com", "recruitee.com",
             "breezy.hr", "teamtailor.com", "personio.de", "personio.com", "bamboohr.com", "ats.rippling.com",
             "keka.com", "darwinbox.in", "zohorecruit.in", "zohorecruit.com", "freshteam.com", "kekahire.com")

_locks, _last = {}, {}
_glock = threading.Lock()
_local = threading.local()


def _session():
    s = getattr(_local, "s", None)
    if s is None:
        s = _local.s = requests.Session()
        s.headers.update(HEADERS)
        s.max_redirects = 5
    s.cookies.clear()  # never keep cookies between sites
    return s


def _host_key(host):
    """Rate limits are per registrable site, so a.keka.com and b.keka.com share one queue."""
    host = (host or "").lower().removeprefix("www.")
    for api in API_HOSTS:
        if host == api or host.endswith("." + api):
            return api
    return host


def _wait(host):
    key = _host_key(host)
    gap = API_GAP if key in API_HOSTS else SITE_GAP
    with _glock:
        lock = _locks.setdefault(key, threading.Lock())
    with lock:
        wait = _last.get(key, 0) + gap - time.time()
        if wait > 0:
            time.sleep(wait)
        _last[key] = time.time()


def request(method, url, *, check_robots=True, etag="", last_modified="", **kw):
    """One polite request. Returns the Response (200 or 304), or None (robots.txt says no, error, other status)."""
    if check_robots and not more.allowed(url):
        log.debug("robots.txt disallows %s", url)
        return None
    _wait(urlparse(url).netloc)
    headers = dict(kw.pop("headers", {}) or {})
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified
    try:
        r = _session().request(method, url, headers=headers, timeout=kw.pop("timeout", TIMEOUT), stream=True, **kw)
        body = b""
        for chunk in r.iter_content(65536):
            body += chunk
            if len(body) > MAX_BYTES:
                break
        r._content = body
        r._content_consumed = True
    except requests.RequestException as e:
        log.debug("%s %s failed: %s", method, url, e)
        return None
    if r.status_code not in (200, 304):
        log.debug("%s %s -> HTTP %s", method, url, r.status_code)
    return r if r.status_code in (200, 304, 404, 410) else None


def get(url, **kw):
    r = request("GET", url, **kw)
    return r if r is not None and r.status_code in (200, 304) else None


def get_json(url, **kw):
    """Parsed JSON, or None for a missing board (404), robots.txt refusal or an error."""
    r = request("GET", url, **kw)
    if r is None or r.status_code != 200:
        return None
    try:
        return r.json()
    except ValueError:
        return None


def post_json(url, payload, **kw):
    r = request("POST", url, json=payload, **kw)
    if r is None or r.status_code != 200:
        return None
    try:
        return r.json()
    except ValueError:
        return None
