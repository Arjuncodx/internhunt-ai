"""Application pack per job, in ONE LLM call: email + portal cover note + interview prep + skill gaps + missing info.
Every email attaches the fixed resume profile/resumes/resume_main.pdf.
Every piece passes a 'no invention' guard against profile/master.yaml (+ profile/answers.yaml) and the job description,
and a style guard so it reads like a person wrote it (no AI phrases, no em dashes, no labels)."""
import re

import yaml

from .common import HOME, MASTER, log
from .llm import ask_json
from .scoring import profile_text

ANSWERS_FILE = HOME / "profile" / "answers.yaml"

BANNED = ["hope this email finds you", "hope this finds you", "i am writing to", "passionate", "leverage", "delve",
          "thrilled", "excited to apply", "esteemed", "synergy", "dynamic team", "cutting-edge", "revolutionize",
          "game-changer", "testament", "in today's", "fast-paced", "i am confident that", "kindly", "do the needful",
          "—", "–", "extensively", "hands-on experience", "would welcome", "reaching out", "inquire", "real-world",
          "i would appreciate", "furthermore", "moreover", "additionally,", "seamless", "robust", "spearhead",
          "as an ai", "language model", "generated", "chatgpt", "[", "]", "{", "}", "<", ">", "**", "##",
          "dear sir/madam", "to whom it may concern", "unique blend", "invaluable", "eager to contribute"]
TOKEN = re.compile(r"\b[A-Za-z][A-Za-z0-9+#.\-/]*[A-Za-z0-9+#]\b")
NUM = re.compile(r"\d+(?:\.\d+)?")
YEARS = re.compile(r"\b\d+\+?\s*(?:years?|yrs?)\b", re.I)
TECH = ["kubernetes", "docker", "spark", "hadoop", "airflow", "kafka", "snowflake", "databricks", "tableau", "power bi",
        "powerbi", "looker", "tensorflow", "keras", "pytorch", "jax", "llamaindex", "java", "scala", "golang", "rust", "c#",
        "javascript", "typescript", "node.js", "django", "flask", "azure", "gcp", "google cloud", "sagemaker", "bigquery",
        "redshift", "mlflow", "kubeflow", "terraform", "qgis", "arcgis", "gdal", "matlab", "sas", "spss", "dbt",
        "elasticsearch", "redis", "graphql", "flutter", "android", "ios", "selenium", "pyspark", "ros", "opencv",
        "yolo", "sql", "mongodb", "postgresql", "mysql"]
ALLOW = {"hi", "hello", "dear", "thanks", "thank", "regards", "i", "i'm", "i've", "tce", "m.sc", "msc", "linkedin",
         "github", "resume", "cv", "pdf", "india", "tamil", "nadu", "madurai", "ai", "ml", "it"}


def answers():
    """Extra facts you gave in the web app (expected stipend, start date, ...). Used like master.yaml."""
    if ANSWERS_FILE.exists():
        return yaml.safe_load(ANSWERS_FILE.read_text(encoding="utf-8")) or {}
    return {}


def save_answer(key, value):
    a = answers()
    a[key] = value
    ANSWERS_FILE.parent.mkdir(parents=True, exist_ok=True)
    ANSWERS_FILE.write_text(yaml.safe_dump(a, allow_unicode=True, sort_keys=True), encoding="utf-8")


def _master_blob():
    parts = [str(MASTER.get(k, "")) for k in ("name", "headline", "location", "github", "linkedin", "portfolio_link", "email", "phone")]
    parts += [i for v in MASTER["skills"].values() for i in v["items"]] + [v["label"] for v in MASTER["skills"].values()]
    for p in MASTER.get("projects", []):
        parts += [p["title"], p["stack"], p.get("note", ""), p.get("link", ""), p.get("dates", "")] + [b["text"] for b in p["bullets"]]
    for e in MASTER.get("experience", []):
        parts += [e["company"], e["role"], e["location"], e.get("dates", "")] + [b["text"] for b in e["bullets"]]
    parts += [f"{e['school']} {e['degree']} {e['detail']} {e['years']}" for e in MASTER.get("education", [])]
    parts += MASTER.get("certifications", []) + MASTER.get("achievements", [])
    parts += [f"{k} {v}" for k, v in answers().items()]
    return " ".join(str(x) for x in parts)


COMPOUND_WORDS = {"based", "driven", "first", "powered", "enabled", "native", "ready", "centric", "focused", "heavy",
                  "aware", "backed", "assisted", "led", "style", "like", "level", "grade", "scale", "end", "to"}


def _invented(text, jd):
    """Numbers, tools or 'X years' claims that are in neither the profile nor the job description."""
    blob = _master_blob()
    low_blob, jd_l = blob.lower(), (jd or "").lower()
    probs = []
    allowed_nums = set(NUM.findall(blob)) | set(NUM.findall(jd or "")) | {"1", "2", "3", "5", "10", "15", "30"}
    for n in NUM.findall(text):
        if n not in allowed_nums:
            probs.append(f"number '{n}' not in profile")
    low = text.lower()
    for t in TECH:
        if re.search(r"(?<![a-z])" + re.escape(t) + r"(?![a-z])", low) and t not in low_blob:
            probs.append(f"claims '{t}', which is not in the profile")
    if YEARS.search(text) and not YEARS.search(blob):
        probs.append("claims years of experience")
    for tok in TOKEN.findall(text):
        if not any(c.isupper() for c in tok[1:]) and not any(c.isdigit() for c in tok):
            continue  # only tech-looking tokens (PyTorch, YOLOv8, AWS...)
        t = tok.lower()
        if t in ALLOW or t in low_blob or t in jd_l:
            continue
        # 'RAG-based', 'React/FastAPI', 'AI-first': fine when each tool in it is in the profile or the job
        parts = [p for p in re.split(r"[-/]", t) if p and p not in COMPOUND_WORDS]
        if parts and len(parts) < len(re.split(r"[-/]", t)) + 1 and all(
                p in ALLOW or re.search(r"(?<![a-z])" + re.escape(p) + r"(?![a-z])", low_blob) or p in jd_l for p in parts) \
                and re.search(r"[-/]", t):
            continue
        probs.append(f"term '{tok}' not in profile")
    return probs


def _style_problems(text, max_words):
    low = text.lower()
    probs = [f"banned phrase '{b}'" for b in BANNED if b in low]
    if len(text.split()) > max_words:
        probs.append(f"too long ({len(text.split())} words)")
    return probs


def signature():
    edu = (MASTER.get("education") or [{}])[0]
    lines = ["Thanks,", MASTER["name"]]
    if edu.get("degree"):
        lines.append(f"{edu['degree']}, {edu['school']}")
    contact = " | ".join(x for x in (MASTER.get("phone"), MASTER.get("linkedin"), MASTER.get("github")) if x)
    if contact:
        lines.append(contact)
    return "\n".join(lines)


def _strip_signoff(body):
    """The model's own sign-off is replaced by the fixed signature."""
    body = body.rstrip()
    body = re.sub(r"\n\s*(thanks|thank you|regards|best|cheers|sincerely)[^\n]*(\n[^\n]{0,60}){0,4}\s*$", "", body, flags=re.I)
    return body.rstrip()


_WHERE = {"internshala": "Internshala", "unstop": "Unstop", "linkedin": "LinkedIn", "naukri": "Naukri", "indeed": "Indeed",
          "wellfound": "Wellfound", "glassdoor": "Glassdoor", "cutshort": "Cutshort", "instahyre": "Instahyre",
          "hn": "Hacker News", "yc": "Y Combinator's job board"}


def seen_on(job):
    """Where the posting was found, in words ('your careers page', 'Internshala'), so the email never says the
    wrong place."""
    src = (job.get("source") or "").lower()
    url = (job.get("url") or "").lower()
    for k, v in _WHERE.items():
        if k in src or f"{k}." in url:
            return v
    if src.startswith("careers") or src.startswith("ats") or any(b in url for b in ("greenhouse", "lever.co", "ashbyhq",
                                                                                      "keka.com", "zohorecruit", "freshteam")):
        return "your careers page"
    return "your job posting"


def _tidy(text):
    """Plain typed text: ordinary hyphens and spaces, not the look-alike characters models produce."""
    for a, b in (("‑", "-"), ("‐", "-"), (" ", " "), (" ", " "), ("‘", "'"), ("’", "'"),
                 ("“", '"'), ("”", '"'), ("•", "-"), ("…", "...")):
        text = text.replace(a, b)
    return re.sub(r"[ \t]+\n", "\n", text).strip()


def build(job, feedback=""):
    extra = answers()
    extra_txt = "\n".join(f"- {k}: {v}" for k, v in extra.items()) or "(none)"
    lead = MASTER["projects"][0]
    prompt = f"""TASK: PACK
You write a job application email for a real student, the way he would type it himself. NEVER invent facts, numbers,
tools, companies or results. Only use CANDIDATE and EXTRA FACTS. If the job needs something he lacks, do NOT claim it;
list it in "gaps".

CANDIDATE:
{profile_text()}
Education: {"; ".join(f"{e['degree']} {e['detail']} at {e['school']} ({e['years']})" for e in MASTER.get("education", []))}
Achievements: {"; ".join(MASTER.get("achievements", []))}
Certifications: {"; ".join(MASTER.get("certifications", []))}
Location: {MASTER.get("location")}

EXTRA FACTS (given by the candidate):
{extra_txt}

JOB
COMPANY: {job['company']}
ROLE: {job['title']}
LOCATION: {job['location']}
DESCRIPTION:
{(job.get('description') or '')[:6000]}

Return JSON with exactly these keys:
"angle": one line, the single strongest reason he fits this job,
"subject_hook": 2-6 words naming ONE project or award of his that fits this job best, from CANDIDATE only: a noun
   phrase, never a job title, never adjectives (good: "District IQ, 1st Place FarmwiseAI", "RAG Chat Assistant Builder",
   "ML Intern, OCR + RAG"). The subject is built from it.
"email_body": 100-150 words. A recruiter skims 200 of these a day: make this one easy and interesting to read.
   Start "Hi <first name if the posting names the recruiter, else 'Hiring Team'>,". Then, in this order:
   1. HOOK (1-2 sentences, at most 35 words): the role (seen on {seen_on(job)}) and the single most relevant thing he has
      actually built or won, so the reader sees the fit in the first line. Not "I am applying for", not "I am a student",
      not "your need for X aligns with".
   2. YOU NEED / I HAVE (2 or 3 lines, each starting with "- "): every line is two sides joined by a colon: on the
      left, in 2-5 words, a requirement written in THIS posting; on the right, his matching proof: what he built or did,
      with what tool, and the result if CANDIDATE gives one (like "1st place"). Example shape:
      "- Python backend APIs: built the FastAPI backend of District IQ, which won 1st place at the FarmwiseAI challenge"
      Use his own projects / internship ({lead['title'].split(':')[0]}, {lead.get('note','')};
      ML internship at {MASTER['experience'][0]['company']}). Concrete nouns, no adjectives about himself,
      each fact used once.
   3. WHO (1 sentence): M.Sc. Data Science student at Thiagarajar College of Engineering, graduating 2027;
      add his start date only if EXTRA FACTS give it, and expected stipend / salary ONLY if the posting asks for it.
   4. ASK (1 sentence): resume attached, and one easy next step (a 15-minute call, or the assignment / next round).
   Warm, confident, specific to {job['company']}; a person typing, not a template. Short paragraphs, blank line between.
   No sign-off (added automatically). No buzzwords, no em dashes, no flattery, no markdown (* or #), no brackets, no
   placeholders. Never use these words or phrases (the text is rejected if it has any):
   {", ".join(repr(b) for b in BANNED if b.isascii() and len(b) > 2)}.
"cover_note": 60-100 words for a portal's 'why should we hire you' box: the hook and the 2 best proofs as flowing
   sentences (no "- " lines), same rules,
"interview_prep": 5 items [{{"q": likely interview question for THIS job, "a": 2-4 line answer using ONLY candidate facts}}],
"gaps": skills/tools the job asks for that the candidate does not show (short names),
"needs_info": things the posting explicitly asks applicants to include or answer that are NOT in CANDIDATE or EXTRA FACTS
   (e.g. "expected stipend", "earliest start date", "portfolio link", "answer: why this company", "assignment link",
   "notice period", "current location willingness to relocate to Bengaluru"). Short phrases. [] if nothing is missing.
{('PREVIOUS ATTEMPT WAS REJECTED FOR: ' + feedback) if feedback else ''}"""
    return ask_json(prompt, 0.5, kind="quality")


def make(job, kind="posting"):
    """Build a pack and run the guards (one retry). Returns a dict with 'problems' and 'needs_info' lists."""
    jd = " ".join(str(job.get(k) or "") for k in ("company", "title", "location", "domain", "contact_email", "description"))
    feedback, res, problems, email = "", {}, [], ""
    for _ in range(2):
        res = build(job, feedback)
        email = _tidy(_strip_signoff((res.get("email_body") or "").strip()))
        cover = _tidy((res.get("cover_note") or "").strip())
        res["cover_note"] = cover
        problems = [f"email: {p}" for p in _invented(email, jd) + _style_problems(email, 170)]
        problems += [f"cover: {p}" for p in _invented(cover, jd) + _style_problems(cover, 120)]
        if not email:
            problems.append("email: empty")
        if not problems:
            break
        feedback = "; ".join(problems)
        log.info("pack retry for %s: %s", job["company"], feedback)

    interview = []
    for qa in res.get("interview_prep") or []:
        a = qa.get("a", "")
        if _invented(a, jd):
            a += "  (check: may include something not in your profile)"
        interview.append({"q": qa.get("q", ""), "a": a})
    hook = re.sub(r"[\[\]{}*#|.]", "", str(res.get("subject_hook") or "")).strip()
    if not hook or _invented(hook, jd) or _style_problems(hook, 9):
        hook = ""
    subject = f"{job['title']} - {MASTER['name']}" + (f" | {hook}" if hook else "")
    subject = re.sub(r"\s+", " ", subject)[:140]
    needs = [n for n in res.get("needs_info") or [] if isinstance(n, str) and n.strip()][:6]
    return {"subject": subject, "email": f"{email}\n\n{signature()}" if email else "",
            "cover_note": (res.get("cover_note") or "").strip(), "angle": res.get("angle", ""),
            "interview": interview[:5], "gaps": [g for g in res.get("gaps") or [] if isinstance(g, str)][:8],
            "needs_info": needs, "problems": problems}
