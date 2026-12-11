"""Adzuna India API (free key at developer.adzuna.com)."""
import requests

from ..common import CONFIG, env, job_id, log, now_ist, strip_html


def fetch_all():
    app_id, app_key = env("ADZUNA_APP_ID"), env("ADZUNA_APP_KEY")
    if not (app_id and app_key):
        log.info("Adzuna keys missing, skipping")
        return []
    cfg = CONFIG["adzuna"]
    if now_ist().hour not in cfg.get("run_hours", range(24)) and not env("HUNTER_FORCE_ALL"):
        return []
    out = []
    for q in cfg["queries"]:
        for page in range(1, cfg["pages"] + 1):
            try:
                r = requests.get(f"https://api.adzuna.com/v1/api/jobs/in/search/{page}",
                                 params={"app_id": app_id, "app_key": app_key, "what": q,
                                         "results_per_page": 50, "max_days_old": cfg["max_days_old"],
                                         "content-type": "application/json"}, timeout=30)
                r.raise_for_status()
            except Exception as e:
                log.warning("Adzuna '%s' failed: %s", q, e)
                break
            for j in r.json().get("results", []):
                pay = ""
                if j.get("salary_min"):
                    pay = f"\nSalary (Adzuna): {int(j['salary_min'])}-{int(j.get('salary_max') or j['salary_min'])} INR/yr"
                    if j.get("salary_is_predicted") == "1":
                        pay += " (estimated by Adzuna)"
                url = j.get("redirect_url")
                out.append({"id": job_id(url), "source": "adzuna",
                            "company": (j.get("company") or {}).get("display_name", ""),
                            "title": j.get("title", ""),
                            "location": (j.get("location") or {}).get("display_name", ""),
                            "url": url, "description": strip_html(j.get("description", "")) + pay,
                            "posted_at": j.get("created", ""), "found_at": now_ist().isoformat()})
    return out
