"""LinkedIn, Indeed, Naukri and Glassdoor job listings, read with JobSpy (github.com/speedyapply/JobSpy).

No login and no account: JobSpy reads the same public job pages anyone can open without signing in (LinkedIn's
guest job search, Indeed's public listings...). These sites' terms discourage automated reading, so this stays
gentle: a few searches per run, rotated so every search runs every few hours, and a pause between sites.

Every board is tried on its own; one that blocks (Glassdoor and Naukri sometimes do from cloud servers) is logged
and skipped, never stops the run."""
import os
import time

from ..common import CONFIG, env, job_id, log, now_ist, strip_html, to_iso


def _cfg():
    return CONFIG.get("portals") or {}


def _searches():
    """Every (site, search term, location, job_type) combination from config.yaml > portals."""
    c = _cfg()
    out = []
    for q in c.get("queries") or []:  # site changes fastest, so back-to-back searches hit different sites
        for loc in c.get("locations") or ["India"]:
            for site in c.get("sites") or []:
                out.append((site, q, loc))
    return out


def _pick(con_meta, items, per_run):
    """The next `per_run` searches in rotation (position saved between runs)."""
    if not items:
        return []
    get, put = con_meta
    start = int(get("portals_pos") or 0) % len(items)
    chosen = [items[(start + i) % len(items)] for i in range(min(per_run, len(items)))]
    put("portals_pos", (start + len(chosen)) % len(items))
    return chosen


def _meta():
    from ..db import connect, meta_get, meta_set

    def get(k):
        con = connect()
        try:
            return meta_get(con, k)
        finally:
            con.close()

    def put(k, v):
        con = connect()
        try:
            meta_set(con, k, v)
        finally:
            con.close()
    return get, put


def _pay(r):
    lo, hi, cur, per = r.get("min_amount"), r.get("max_amount"), r.get("currency") or "", r.get("interval") or ""
    try:
        if lo is None or lo != lo:  # NaN
            return ""
        lo = int(float(lo))
        hi = int(float(hi)) if hi is not None and hi == hi else None
    except (TypeError, ValueError):
        return ""
    sym = "₹" if cur.upper() == "INR" else (cur + " ")
    per = {"yearly": "/year", "monthly": "/month", "weekly": "/week", "daily": "/day", "hourly": "/hour"}.get(str(per), "")
    return f"{sym}{lo:,}" + (f" - {sym}{hi:,}" if hi and hi != lo else "") + per


def _str(v):
    return "" if v is None or (isinstance(v, float) and v != v) else str(v)


def _ca_cert():
    """On Windows, antivirus HTTPS scanning breaks Naukri / Glassdoor (their client doesn't use the Windows
    certificate store): hand it the Windows root certificates as a file. Cloud runs (Linux) don't need this."""
    if env("JOBSPY_CA_CERT"):
        return env("JOBSPY_CA_CERT")
    if os.name != "nt":
        return None
    import ssl
    from ..common import DATA
    f = DATA / "windows_roots.pem"
    try:
        if not f.exists() or time.time() - f.stat().st_mtime > 7 * 86400:
            ctx = ssl.create_default_context()
            ctx.load_default_certs()
            DATA.mkdir(exist_ok=True)
            f.write_text("".join(ssl.DER_cert_to_PEM_cert(d) for d in ctx.get_ca_certs(binary_form=True)), encoding="ascii")
        return str(f)
    except Exception as e:
        log.info("could not export Windows certificates: %s", e)
        return None


def fetch_all():
    c = _cfg()
    if not c.get("enabled", True) or env("HUNTER_SKIP_PORTALS") == "1":
        return []
    try:
        from jobspy import scrape_jobs
    except ImportError:
        log.info("python-jobspy not installed: LinkedIn / Indeed / Naukri / Glassdoor skipped (pip install python-jobspy)")
        return []
    searches = _pick(_meta(), _searches(), int(c.get("searches_per_run", 6)))
    out, started = [], time.time()
    for site, q, loc in searches:
        if time.time() - started > int(c.get("budget_seconds", 300)):
            log.info("portals: time budget reached")
            break
        kw = {"site_name": [site], "search_term": q, "location": loc, "results_wanted": int(c.get("results_per_search", 20)),
              "hours_old": int(c.get("hours_old", 96)), "verbose": 0, "description_format": "markdown"}
        if site in ("indeed", "glassdoor"):
            kw["country_indeed"] = "India"
        if site == "linkedin":
            kw["linkedin_fetch_description"] = True  # full text: needed for stipend, duration, HR email
        if "intern" in q.lower() and site in ("linkedin", "indeed"):
            kw["job_type"] = "internship"
        if _ca_cert():  # Windows PCs behind antivirus HTTPS scanning
            kw["ca_cert"] = _ca_cert()
        try:
            df = scrape_jobs(**kw)
        except Exception as e:
            log.warning("portals %s '%s' in %s failed: %s", site, q, loc, str(e)[:160])
            continue
        errs = getattr(df, "attrs", {}).get("errors")
        if errs:
            log.info("portals %s: %s", site, str(errs)[:200])
        n = 0
        for r in df.to_dict("records"):
            url = _str(r.get("job_url_direct")) or _str(r.get("job_url"))
            title, company = _str(r.get("title")), _str(r.get("company"))
            if not url or not title:
                continue
            pay = _pay(r)
            emails = r.get("emails")
            emails = [e for e in (emails if isinstance(emails, list) else _str(emails).split(",")) if e and "@" in e]
            desc = strip_html(_str(r.get("description")))
            extra = []
            if pay:
                extra.append(f"Stipend/salary: {pay}")
            if _str(r.get("job_type")):
                extra.append(f"Job type: {_str(r.get('job_type'))}")
            if _str(r.get("experience_range")):
                extra.append(f"Experience: {_str(r.get('experience_range'))}")
            if emails:
                extra.append("Email: " + ", ".join(emails))
            loc_txt = _str(r.get("location"))
            if r.get("is_remote") is True and "remote" not in loc_txt.lower():
                loc_txt = f"{loc_txt} (Remote)" if loc_txt else "Remote"
            dom = _str(r.get("company_url_direct")).split("//")[-1].split("/")[0].removeprefix("www.")
            out.append({"id": job_id(_str(r.get("job_url")) or url, company, title), "source": site, "company": company,
                        "title": title, "location": loc_txt, "url": _str(r.get("job_url")) or url,
                        "description": ("\n".join(extra) + "\n" + desc)[:8000], "posted_at": to_iso(_str(r.get("date_posted"))),
                        "found_at": now_ist().isoformat(), "domain": dom if "." in dom else "",
                        "contact_email": (emails[0].strip().lower() if emails else "")})
            n += 1
        log.info("portals %s '%s' in %s: %d", site, q, loc, n)
        time.sleep(float(c.get("pause_seconds", 4)))
    return out
