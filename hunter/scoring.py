import re

from .common import CONFIG, MASTER
from .llm import ask_json

SCORING_VERSION = 6  # bump when scoring rules change: older scores are redone by pipeline.score()
COMPANY_TYPES = ("ai_company", "startup", "product_midsize", "big_it_services", "big_tech", "conglomerate", "other")


def _is_big_it(company):
    """Whole-word match against company_preference.big_it_names (so 'ey' doesn't hit 'Moneyview')."""
    name = (company or "").lower()
    for n in (CONFIG.get("company_preference") or {}).get("big_it_names") or []:
        if re.search(r"(?<![a-z0-9])" + re.escape(str(n).lower()) + r"(?![a-z0-9])", name):
            return True
    return False


def _company_adjust(ctype):
    pref = CONFIG.get("company_preference") or {}
    return {**(pref.get("boost") or {}), **(pref.get("penalty") or {})}.get(ctype, 0)


def profile_text():
    lines = [MASTER["headline"], "Skills: " + "; ".join(
        f"{v['label']}: {', '.join(v['items'])}" for v in MASTER["skills"].values())]
    for p in MASTER["projects"]:
        lines.append(f"Project: {p['title']} ({p['stack']}) - " + " ".join(b["text"] for b in p["bullets"]))
    for e in MASTER["experience"]:
        lines.append(f"Experience: {e['role']} at {e['company']} - " + " ".join(b["text"] for b in e["bullets"]))
    return "\n".join(lines)


FIELDS = """{{"score": 0-100 (how well the candidate fits AND has a real chance; internships/fresher roles that match skills = high; roles needing 3+ years or a skill the candidate clearly lacks = low),
 "reason": "one short line",
 "level_ok": true if open to students/freshers/0-2 years,
 "min_years": the minimum years of WORK experience the posting requires as a number (0 if it is an internship, says fresher/new grad/0 years, or states none),
 "fresher_ok": true only if a fresh graduate with no full-time work experience could realistically be hired (internship, trainee, fresher, new grad, entry level, 0-1 years, or a junior role that asks for no experience); false for roles that ask for professional experience or are clearly above entry level (SDE 2, owns systems end to end, leads others),
 "pay": "stipend or salary ONLY if the description states it (e.g. 'Rs 20,000/month' or '6-8 LPA'), else 'not listed'",
 "rounds": "interview rounds/process ONLY if stated, else 'not listed'",
 "contact_email": "an email address for applications ONLY if written in the description, else ''",
 "domain": "the company's own website domain if stated or certain (e.g. 'zoho.com'), else ''",
 "onsite_abroad": true if the job requires working on-site outside India,
 "sponsorship": true if it mentions visa sponsorship, relocation support, or that international candidates can apply,
 "unpaid": true if the posting says unpaid / no stipend / volunteer,
 "middleman": true if the "company" looks like a job board, staffing/recruitment agency, or reseller rather than the actual employer (e.g. names like "The Elite Job", "Jobs Hub", a vague company with no product),
 "suspicious": true for scam signs (pay far too high for an intern, asks for fees, no real company info, Telegram/WhatsApp-only contact),
 "company_type": one of "ai_company" | "startup" | "product_midsize" | "big_it_services" | "big_tech" | "conglomerate" | "other" (ai_company = AI/ML/data is the core product; startup = roughly under 500 people / funded young company),
 "not_a_job": true for courses, trainings, bootcamps, paid programs, or any listing that charges the candidate,
 "fee_required": true if the candidate must pay ANY money (registration/training/kit/certificate/deposit) at any stage,
 "training_company": true if the employer is a training institute, ed-tech/course seller, coaching centre, placement agency or "virtual internship"/certificate provider (CodSoft, Oasis Infobyte, Corizo style), OR the listing is really a learning program (curriculum, cohort, mentorship-as-the-product, certificate as the main reward, open to "freshers and experienced", generic AI-written posting from a company with no real product) rather than paid work on the company's own product, even if no fee is written,
 "cgpa_cutoff": the minimum CGPA out of 10 stated in the posting as a number, else null (convert a % cutoff by dividing by 10),
 "applicants": number of applicants if the text states it, else null,
 "work_mode": "remote" | "hybrid" | "onsite",
 "summary": "2 short lines: what you'd actually do + the main tech, plain English"}}"""

HEAD = """You screen jobs for a candidate. Candidate is a student seeking an internship (first choice) or fresher/entry role.
CANDIDATE:
{profile}
"""


def score(job):
    prompt = f"""TASK: SCORE
{HEAD.format(profile=profile_text())}
JOB
COMPANY: {job['company']}
TITLE: {job['title']}
LOCATION: {job['location']}
DESCRIPTION:
{job['description'][:6000]}

Return JSON:
{FIELDS.format()}"""
    return _post(job, ask_json(prompt, 0.1))


def score_batch(jobs):
    """Several jobs in ONE AI call (about 3x fewer tokens per job than one call each). Returns {job id: result};
    jobs missing from the answer are left out (the caller scores them one by one)."""
    if len(jobs) == 1:
        return {jobs[0]["id"]: score(jobs[0])}
    blocks = "\n\n".join(f"JOB {i}\nCOMPANY: {j['company']}\nTITLE: {j['title']}\nLOCATION: {j['location']}\n"
                         f"DESCRIPTION:\n{(j['description'] or '')[:1800]}" for i, j in enumerate(jobs, 1))
    prompt = f"""TASK: SCORE
{HEAD.format(profile=profile_text())}
Score each of the {len(jobs)} jobs below on its own.

{blocks}

Return JSON: {{"results": [one object per job, in order, each with "job": its number and these keys:
{FIELDS.format()}]}}"""
    res = ask_json(prompt, 0.1)
    items = res.get("results", [res] if "job" in res else []) if isinstance(res, dict) else res
    out = {}
    for k, item in enumerate(items or [], 1):
        if not isinstance(item, dict):
            continue
        try:
            i = int(item.get("job") or k)
        except (TypeError, ValueError):
            i = k
        if 1 <= i <= len(jobs) and jobs[i - 1]["id"] not in out:
            out[jobs[i - 1]["id"]] = _post(jobs[i - 1], item)
    return out


def _post(job, res):
    s = max(0, min(100, int(res.get("score") or 0)))
    reason = (res.get("reason") or "")[:200]
    ctype = str(res.get("company_type") or "other").strip().lower()
    if ctype not in COMPANY_TYPES:
        ctype = "other"
    if _is_big_it(job["company"]):
        ctype = "big_it_services"
    cap = 100  # ceiling after boosts: the pipeline adds boosts, then applies this
    if not res.get("level_ok", True):
        cap = min(cap, 40)
    if res.get("onsite_abroad") and not res.get("sponsorship"):
        cap = min(cap, 55)
        reason += " (onsite abroad, no sponsorship)"
    if res.get("unpaid"):  # allowed: only listings that ask the candidate to pay are blocked
        reason += " (unpaid)"
    if res.get("middleman"):
        cap = min(cap, 60)
        reason += " (agency/job board)"
    if res.get("suspicious"):
        cap = min(cap, 20)
        reason += " (possible scam)"
    reject = ""
    if res.get("not_a_job"):
        cap, reason, reject = 0, "course/paid program, not a job", "course/paid program (AI check)"
    try:
        min_years = float(res.get("min_years") or 0)
    except (TypeError, ValueError):
        min_years = 0
    from .filtering import job_kind
    intern = (job.get("kind") or job_kind(job.get("title"), job.get("description"))) == "internship"
    if not intern and (res.get("fresher_ok") is False or min_years >= 1):
        cap, reject = 0, reject or (f"needs {min_years:g}+ years of experience (AI check)" if min_years >= 1
                                    else "not open to freshers (AI check)")
    elif intern and min_years >= 2:
        cap, reject = 0, reject or f"internship asks for {min_years:g}+ years (AI check)"
    if res.get("training_company"):
        cap, reject = 0, reject or "course/training company or certificate internship (AI check)"
    if res.get("fee_required"):
        cap, reject = 0, "asks candidate to pay (AI check)"
    if res.get("suspicious"):
        reject = reject or "possible scam (AI check)"
    try:
        cg = float(res.get("cgpa_cutoff")) if res.get("cgpa_cutoff") not in (None, "", "null") else None
    except (TypeError, ValueError):
        cg = None
    mine = float((MASTER.get("academics") or {}).get("cgpa") or 10)
    if cg is not None and 5 <= cg <= 10 and cg > mine + 0.05:
        reject = reject or f"needs CGPA {cg:g}+ (AI check)"
    try:
        applicants = int(res.get("applicants")) if res.get("applicants") not in (None, "", "null") else None
    except (TypeError, ValueError):
        applicants = None
    reason += f" [{ctype}]"
    return {"score": min(s, cap), "cap": cap, "company_adjust": _company_adjust(ctype), "reason": reason,
            "pay": res.get("pay") or "not listed",
            "rounds": res.get("rounds") or "not listed",
            "contact_email": (res.get("contact_email") or "").strip().lower(),
            "domain": (res.get("domain") or "").strip().lower().removeprefix("www."),
            "reject": reject, "company_type": ctype, "applicants": applicants,
            "work_mode": str(res.get("work_mode") or "").lower(),
            "summary": (res.get("summary") or "")[:400],
            "middleman": bool(res.get("middleman"))}


# ---------------------------------------------------------------- instant estimate (no AI)
# Every job that passes the filters gets this right away, so it shows on the website before the AI has ranked it.
# The AI score replaces it later. Internships rank above jobs.
_CORE = {"genai": 9, "generative ai": 9, "gen ai": 9, "llm": 9, "large language": 9, "rag": 9, "retrieval": 6,
         "langchain": 8, "nlp": 8, "natural language": 8, "prompt": 5, "chatbot": 6, "machine learning": 8,
         "deep learning": 6, "ai/ml": 8, "ai ml": 8, "artificial intelligence": 7, " ai ": 5, "data scien": 7,
         "ocr": 8, "computer vision": 5, "vector": 6, "embedding": 6, "pinecone": 6, "hugging face": 6,
         "python": 6, "fastapi": 6, "streamlit": 5, "react": 3, "rest api": 3, "aws": 3, "data analy": 4,
         "automation": 3, "gis": 4, "geospatial": 4, "analytics": 3, "backend": 2, "full stack": 2}
_WEAK = ("java ", "spring", ".net", "php", "salesforce", "sap ", "android", "ios ", "flutter", "golang", "angular",
         "embedded c", "plc", "autocad", "solidworks", "mechanical", "civil")


def quick_score(job):
    """0-100 keyword estimate of fit (title counts double)."""
    from .filtering import job_kind, location_boost
    title = f" {(job.get('title') or '').lower()} "
    text = f" {title} {(job.get('description') or '')[:4000].lower()} "
    pts = sum(w * (2 if k in title else 1) for k, w in _CORE.items() if k in text)
    pts -= sum(4 for k in _WEAK if k in title)
    kind = job.get("kind") or job_kind(job.get("title"), job.get("description"))
    est = 38 + min(pts, 40) + (8 if kind == "internship" else 3 if kind == "fresher" else 0)
    try:
        est += min(5, location_boost(job.get("location")))
    except Exception:
        pass
    return max(20, min(85, est))
