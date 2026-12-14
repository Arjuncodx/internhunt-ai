"""Transparent resume-to-job match score (rules, not an AI guess).

score = skills 50 + role 25 + experience 15 + location 5 + education 5  (each part 0..1 times its weight)
  skills      share of the job's REQUIRED skills (found with the vocabulary below) that are on your profile;
              preferred / nice-to-have skills count half; a listing naming few skills is pulled towards 0.5
              ((have + 1) / (asked + 2)), so "1 of 1" is not a perfect score. No skills found: 0.5 (unknown).
              Under 30% of the asked skills caps the score at 59 (Low), whatever else fits.
  role        the job title's role family vs the roles you want (same family 1, related 0.6, other 0.15).
  experience  years asked for vs yours (fresher-friendly 1, "1 year" 0.5 for internships / 0.4 for jobs, 2+ years 0).
  location    remote 1; one of your cities 1; your state / South India 0.8; elsewhere in India 0.5; abroad 0.
  education   PhD required 0.2; master's required 0.8 (integrated M.Sc. counts); otherwise 1.
Bands: 90-100 Excellent, 75-89 Strong, 60-74 Potential, below 60 Low.
Every number shown on the website comes with the parts and the skills behind it, so it can be checked."""
import re

from . import filtering
from .common import CONFIG

RULES_VERSION = 7  # bump when the scoring rules change: cached scores are recomputed

# canonical skill -> aliases (lower case). Only skills listed here are recognised, in jobs and on your profile.
SKILLS = {
    "Python": ["python"], "C++": ["c++", "cpp"], "C": ["c programming", "c language"], "Java": ["java"],
    "JavaScript": ["javascript", "js", "ecmascript"], "TypeScript": ["typescript"], "Go": ["golang"], "Rust": ["rust"],
    "Kotlin": ["kotlin"], "Swift": ["swift"], "R": ["r programming", "r language"], "Scala": ["scala"], "SQL": ["sql"],
    "Bash": ["bash", "shell scripting"], "MATLAB": ["matlab"],
    "Machine Learning": ["machine learning", "ml"], "Deep Learning": ["deep learning"],
    "NLP": ["nlp", "natural language processing"], "Computer Vision": ["computer vision", "cv models", "image processing"],
    "LLMs": ["llm", "llms", "large language model", "large language models", "generative ai", "genai", "gen ai"],
    "RAG": ["rag", "retrieval augmented generation", "retrieval-augmented generation"],
    "Prompt Engineering": ["prompt engineering", "prompting"], "AI Agents": ["ai agents", "agentic", "agents", "langgraph", "crewai", "autogen"],
    "LangChain": ["langchain"], "LlamaIndex": ["llamaindex", "llama index"], "Hugging Face": ["hugging face", "huggingface", "transformers"],
    "OpenAI API": ["openai", "gpt-4", "chatgpt api"], "Gemini API": ["gemini"], "Fine-tuning": ["fine-tuning", "fine tuning", "finetuning", "lora", "peft"],
    "Embeddings": ["embeddings", "embedding", "sentence transformers"], "Vector Databases": ["vector database", "vector databases", "vector db", "pinecone", "faiss", "chroma", "chromadb", "weaviate", "qdrant", "milvus", "pgvector"],
    "Semantic Search": ["semantic search"], "OCR": ["ocr", "optical character recognition", "tesseract"],
    "PyTorch": ["pytorch", "torch"], "TensorFlow": ["tensorflow", "keras"], "scikit-learn": ["scikit-learn", "sklearn", "scikit learn"],
    "XGBoost": ["xgboost", "lightgbm"], "Pandas": ["pandas"], "NumPy": ["numpy"], "OpenCV": ["opencv"], "spaCy": ["spacy"],
    "MLOps": ["mlops", "mlflow", "kubeflow", "model deployment"], "Statistics": ["statistics", "statistical"],
    "Data Analysis": ["data analysis", "data analytics", "analytics"], "Data Visualization": ["data visualization", "data visualisation", "matplotlib", "seaborn", "plotly"],
    "Power BI": ["power bi", "powerbi"], "Tableau": ["tableau"], "Excel": ["excel", "spreadsheets"],
    "Spark": ["spark", "pyspark"], "Airflow": ["airflow"], "ETL": ["etl", "data pipelines", "data pipeline"], "Kafka": ["kafka"],
    "FastAPI": ["fastapi"], "Flask": ["flask"], "Django": ["django"], "Node.js": ["node.js", "nodejs", "node"], "Express": ["express.js", "expressjs"],
    "REST APIs": ["rest api", "rest apis", "restful", "api integration", "apis"], "GraphQL": ["graphql"],
    "React": ["react", "react.js", "reactjs"], "Next.js": ["next.js", "nextjs"], "Vue": ["vue", "vue.js"], "Angular": ["angular"],
    "HTML/CSS": ["html", "css", "tailwind"], "Streamlit": ["streamlit"], "Gradio": ["gradio"],
    "PostgreSQL": ["postgresql", "postgres"], "MySQL": ["mysql"], "MongoDB": ["mongodb", "mongo"], "Redis": ["redis"],
    "AWS": ["aws", "amazon web services", "sagemaker", "lambda", "ec2", "s3"], "GCP": ["gcp", "google cloud", "vertex ai", "bigquery"],
    "Azure": ["azure"], "Docker": ["docker", "containers"], "Kubernetes": ["kubernetes", "k8s"], "CI/CD": ["ci/cd", "github actions", "jenkins"],
    "Git": ["git", "github", "gitlab"], "Linux": ["linux", "unix"], "GIS": ["gis", "geospatial", "qgis", "arcgis"],
    "Automation": ["automation", "workflow automation", "rpa"], "Web Scraping": ["web scraping", "scraping", "beautifulsoup", "scrapy", "selenium", "playwright"],
    "Testing": ["unit testing", "pytest", "test automation", "qa testing"], "DSA": ["data structures", "algorithms", "dsa"],
    "Android": ["android"], "iOS": ["ios"], "Flutter": ["flutter"], "React Native": ["react native"],
    "Figma": ["figma"],
}
_ALIAS = {a: k for k, al in SKILLS.items() for a in al + [k.lower()]}
_SKILL_RX = re.compile(r"(?<![\w+#.])(" + "|".join(sorted(map(re.escape, _ALIAS), key=len, reverse=True)) + r")(?![\w+#])", re.I)
# words that are skills only in a tech context: don't count "go to", "rust" in a mechanical job, "r" alone, "node" alone
_WEAK = {"go", "node", "rust", "agents", "analytics", "apis", "statistical", "containers", "automation", "git", "lambda", "s3", "torch", "spreadsheets"}

PREFERRED = re.compile(r"\b(nice[- ]to[- ]have|good[- ]to[- ]have|preferred|bonus|plus points?|added advantage|desirable|optional)\b", re.I)


def skills_in(text):
    """Canonical skills mentioned in a text."""
    found = {}
    for m in _SKILL_RX.finditer(text or ""):
        a = m.group(1).lower()
        if a in _WEAK and not re.search(r"\b(python|developer|engineer|software|code|data|ml|ai)\b", text or "", re.I):
            continue
        found[_ALIAS[a]] = found.get(_ALIAS[a], 0) + 1
    return set(found)


def job_skills(title, desc):
    """(required, preferred) skill sets. Skills only after a 'nice to have / preferred' heading count as preferred."""
    desc = desc or ""
    m = PREFERRED.search(desc)
    head, tail = (desc[:m.start()], desc[m.start():]) if m else (desc, "")
    req = skills_in(f"{title} {head}")
    pref = skills_in(tail) - req
    return req, pref


# role families: title words -> family; which families are related
# Role families, most specific first: "DevSecOps Engineer, Software Supply Chain" is DevOps, not software.
FAMILIES = [
    ("devops", r"\b(devops|devsecops|sre|site reliability|cloud engineer|infrastructure|platform engineer)\b"),
    ("qa", r"\b(qa|tester|testing|sdet|quality)\b"),
    ("mobile", r"\b(android|ios|mobile|flutter)\b"),
    ("design", r"\b(designer|ux|ui/ux|product design)\b"),
    ("business", r"\b(sales|marketing|business development|hr|recruit\w*|operations|finance|accountant|account executive|account manager|customer success|customer|content writer|support)\b"),
    # "AI Video Creator", "AI Content Strategist", "AI Role Play": creative / content work that uses AI tools
    ("creative", r"\b(video|editor|editing|content|creator|writer|writing|copywrit\w*|role[- ]?play|voice|graphic|animat\w*|"
                 r"strategist|influencer|social media|illustrat\w*|tutor|trainer|annotat\w*)\b"),
    ("ai_ml", r"\b(ai|ml|machine learning|deep learning|llm|genai|gen ai|generative|nlp|computer vision|mlops|applied scientist|research engineer|data scientist|data science|prompt)\b"),
    ("data", r"\b(data analyst|analytics|business analyst|bi developer|power bi|data engineer|etl|data)\b"),
    ("frontend", r"\b(frontend|front-end|ui developer|web developer)\b"),
    ("software", r"\b(software|backend|back-end|full[- ]?stack|developer|sde|swe|programmer|engineer(?:ing)? intern|systems engineer|api|"
                 r"(?:graduate |trainee )?engineer(?:ing)? trainee|trainee (?:software |graduate )?engineer|technical intern|"
                 r"tech intern|technology intern|it intern|research intern|r&d intern|engineering graduate|associate engineer)\b"),
]
RELATED = {"ai_ml": {"data", "software"}, "data": {"ai_ml", "software"}, "software": {"ai_ml", "frontend", "devops", "data"},
           "frontend": {"software"}, "devops": {"software"}, "qa": {"software"}, "mobile": {"software"}}


def families(text):
    return [f for f, rx in FAMILIES if re.search(rx, text or "", re.I)]


EXP_RX = re.compile(r"(\d+)\s*(?:\+|plus)?\s*(?:-|–|to)?\s*(\d+)?\s*\+?\s*(?:years?|yrs?)", re.I)
FRESHER_RX = re.compile(r"\bfreshers?\b|\bnew grad|\b(?:recent|fresh)\s+graduates?\b|\bentry[- ]level\b|\b0\s*(?:-|–|to)\s*\d+\s*(?:years?|yrs?)|\bno (?:prior )?experience", re.I)


JUNIOR_TITLE = re.compile(r"\b(?:intern(?:ship)?s?|trainee|apprentice(?:ship)?|freshers?|graduates?|grad|entry[- ]level|junior|jr\.?|"
                          r"campus|students?|early[- ]career|new[- ]grad|associate|(?:sde|swe|engineer|developer|analyst)[- ]?(?:i|1))\b", re.I)
MAX_AGE_DAYS = int((CONFIG.get("freshness") or {}).get("max_age_days", 30))  # older roles (posted, else first seen) never show


def fresher_level(job):
    """(True, why) when a role is for a fresher / intern: the title says so (intern, trainee, graduate, junior,
    associate, SDE 1...), or the text says freshers / 0-1 years / no experience. Senior titles and roles asking
    1+ years (2+ for an internship-titled role) are not. A plain title with no such words is not either."""
    title = job.get("title") or ""
    text = f"{title}\n{job.get('description') or ''}"
    if SENIOR_RX.search(title) or not filtering.level_ok(title)[0]:
        return False, "senior title"
    n = years_asked(text)
    if JUNIOR_TITLE.search(title):
        if n is not None and n >= 2 and not re.search(r"\bintern", title, re.I):
            return False, f"asks {n}+ years"
        return True, "fresher / intern title"
    if n is not None and n >= 1:
        return False, f"asks {n}+ years"
    if FRESHER_RX.search(text):
        return True, "open to freshers"
    return False, "doesn't say it takes freshers"


def recent(job, days=MAX_AGE_DAYS):
    """Posted (else first seen) within `days`."""
    from datetime import datetime
    w = (job.get("posted_at") or job.get("first_seen") or "")[:10]
    try:
        return (datetime.now() - datetime.fromisoformat(w)).days <= days
    except ValueError:
        return False


def years_asked(text):
    """Smallest 'N years' asked for (company history like '40 years' ignored); None if not stated."""
    ns = []
    for m in EXP_RX.finditer(text or ""):
        ctx = (text[max(0, m.start() - 60):m.end() + 40]).lower()
        if "experience" not in ctx and "exp" not in ctx:
            continue
        n = int(m.group(1))
        if n <= 15:
            ns.append(n)
    return min(ns) if ns else None


SOUTH = re.compile(r"tamil nadu|chennai|coimbatore|madurai|trichy|tiruchirappalli|salem|hosur|bengaluru|bangalore|karnataka|mysore|mysuru|"
                   r"mangalore|kerala|kochi|cochin|trivandrum|thiruvananthapuram|kozhikode|hyderabad|telangana|andhra|visakhapatnam|"
                   r"vijayawada|puducherry|pondicherry", re.I)
INDIA = re.compile(r"(?<![a-z])(?:india(?!na)|bharat|mumbai|pune|delhi|gurgaon|gurugram|noida|kolkata|ahmedabad|jaipur|indore|chandigarh|bhubaneswar|"
                   r"lucknow|nagpur|surat|vadodara|kochi|kolkata|bhopal|patna|ranchi|guwahati|dehradun|goa|mohali)(?![a-z])", re.I)


SENIOR_RX = re.compile(r"\b(senior|sr\.?|lead|staff|principal|manager|director|head of|vp|vice president|architect|"
                       r"chief|founding engineer|co-?founder|ceo|cto|coo|cfo|cmo|cxo)\b", re.I)


# a place outside India in a location line (country names, US state codes, big foreign cities)
FOREIGN = re.compile(r"(?i:\b(?:usa?|united states|u\.s\.|canada|uk|united kingdom|england|ireland|germany|france|spain|italy|"
                     r"netherlands|poland|portugal|sweden|switzerland|austria|belgium|denmark|norway|finland|europe|emea|"
                     r"latam|mexico|brazil|argentina|colombia|chile|australia|new zealand|singapore|japan|korea|china|"
                     r"hong kong|taiwan|philippines|vietnam|indonesia|malaysia|thailand|uae|dubai|saudi|qatar|israel|"
                     r"egypt|nigeria|kenya|south africa|turkey|ukraine|romania|serbia|seoul|tokyo|london|berlin|paris|"
                     r"amsterdam|toronto|vancouver|sydney|melbourne|new york|san francisco|seattle|austin|boston|"
                     r"alabama|alaska|arizona|arkansas|california|colorado|connecticut|delaware|florida|georgia|hawaii|idaho|"
                     r"illinois|indiana|iowa|kansas|kentucky|louisiana|maine|maryland|massachusetts|michigan|minnesota|"
                     r"mississippi|missouri|montana|nebraska|nevada|new hampshire|new jersey|new mexico|north carolina|"
                     r"north dakota|ohio|oklahoma|oregon|pennsylvania|rhode island|south carolina|south dakota|tennessee|"
                     r"texas|utah|vermont|virginia|wisconsin|wyoming)\b)|"
                     r"\b[A-Z][a-z]+,\s*(?:AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|"
                     r"NH|NJ|NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY)\b")


def band(score):
    return "Excellent" if score >= 90 else "Strong" if score >= 75 else "Potential" if score >= 60 else "Low"


def match(job, profile):
    """job: dict with title, description, location, work_mode, kind. profile: candidate profile dict (candidate.py).
    Returns {score, band, parts{name: (points, max, note)}, matched, missing, preferred_matched, exp, advice, apply}."""
    title, desc = job.get("title") or "", job.get("description") or ""
    text = f"{title}\n{desc}"
    mine = {s for s in profile.get("skills_canonical") or []}
    req, pref = job_skills(title, desc)
    parts = {}

    # skills
    if req or pref:
        got_req, got_pref = req & mine, pref & mine
        denom = len(req) + 0.5 * len(pref)
        have_ = len(got_req) + 0.5 * len(got_pref)
        cover = have_ / denom if denom else 0.5
        val = (have_ + 1) / (denom + 2)
        note = f"{len(got_req)} of {len(req)} required skills" + (f", {len(got_pref)} of {len(pref)} nice-to-have" if pref else "")
    else:
        got_req, got_pref, val, cover, note = set(), set(), 0.35, 0.5, "the listing names no skills we recognise"
    parts["skills"] = (round(50 * val), 50, note)

    # role
    want = set(profile.get("role_families") or [])
    title_fam = families(title)
    fam = title_fam or families(desc[:400])  # most specific first (see FAMILIES order)
    if not fam:
        rv, rnote = 0.4, "role type unclear from the title"
    elif fam[0] in want:  # the most specific family decides ("DevSecOps ... Software" is DevOps)
        rv, rnote = 1.0, f"{_a(_fam_name(fam[0]))} role, which you want"
    elif want & RELATED.get(fam[0], set()):
        rv, rnote = 0.6, f"{_a(_fam_name(fam[0]))} role, related to what you want"
    else:
        rv, rnote = 0.15, f"{_a(_fam_name(fam[0]))} role, not what you're looking for"
    parts["role"] = (round(25 * rv), 25, rnote)

    # experience
    have = float(profile.get("experience_years") or 0)
    n = years_asked(text)
    intern = (job.get("kind") or "") == "internship" or re.search(r"\bintern(ship)?\b", title, re.I)
    fresher = bool(FRESHER_RX.search(text))
    senior = SENIOR_RX.search(title) if have < 3 else None
    if senior or not filtering.level_ok(title)[0]:
        ev, enote, exp_ok = 0.0, f"a senior title ('{senior.group(0) if senior else filtering.level_ok(title)[1]}')", False
    elif n is None or n <= have or fresher and n <= 1:
        ev, enote, exp_ok = 1.0, ("open to freshers" if fresher else "no experience asked for" if n is None else f"asks {n}+ years, you have it"), True
    elif n == 1:
        ev, enote, exp_ok = (0.5 if intern else 0.4), "asks for about 1 year", True
    else:
        ev, enote, exp_ok = 0.0, f"asks for {n}+ years of experience", False
    parts["experience"] = (round(15 * ev), 15, enote)

    # location / work mode
    loc = job.get("location") or ""
    remote = (job.get("work_mode") == "remote") or bool(re.search(r"remote|work from home|anywhere", loc, re.I))
    cities = [c.lower() for c in profile.get("locations") or []]
    abroad = bool(FOREIGN.search(loc)) and not INDIA.search(loc) and not SOUTH.search(loc)
    if remote and abroad:  # "Seoul (Remote)", "Austin, TX (Remote)": remote inside another country
        lv, lnote = 0.0, "remote, but tied to another country"
    elif remote:
        lv, lnote = (1.0 if "remote" in (profile.get("work_modes") or ["remote"]) else 0.6), "remote"
    elif any(c and c in loc.lower() for c in cities):
        lv, lnote = 1.0, "in one of your cities"
    elif SOUTH.search(loc):
        lv, lnote = 0.8, "in South India"
    elif INDIA.search(loc) or not loc:
        lv, lnote = 0.5, "elsewhere in India" if loc else "location not given"
    else:
        lv, lnote = 0.0, "outside India"
    parts["location"] = (round(5 * lv), 5, lnote)

    # education
    if re.search(r"\b(ph\.?d|doctorate)\b[^.]{0,40}\b(required|must)\b", text, re.I):
        dv, dnote = 0.2, "asks for a PhD"
    elif re.search(r"\b(master'?s|m\.?tech|m\.?s\.?)\b[^.]{0,40}\b(required|must)\b", text, re.I):
        dv, dnote = 0.8, "asks for a master's degree"
    else:
        dv, dnote = 1.0, "no special degree asked for"
    parts["education"] = (round(5 * dv), 5, dnote)

    score = sum(p[0] for p in parts.values())
    # the title itself must say it's your kind of role: "Team Leader" or "Talent Acquisition Intern" at a tech
    # company is not, whatever the company's description says
    if not title_fam:
        score = min(score, 55)
    elif title_fam[0] not in want and not (want & RELATED.get(title_fam[0], set())):
        score = min(score, 40)
    if cover < 0.3:
        score = min(score, 59)  # you have few of the skills it asks for
    if lv == 0:
        score = min(score, 50)  # on-site outside India: not somewhere you can work
    if not exp_ok:
        score = min(score, 45)  # needing 2+ years is a hard stop for a fresher, whatever else fits
    missing = sorted(req - mine)
    advice = []
    if missing:
        advice.append("Learn or show " + ", ".join(missing[:3]) + (" (asked for in this listing)" if len(missing) <= 3 else " and others"))
    if not exp_ok:
        advice.append("Needs more experience than you have: skip, or apply only if they also hire freshers")
    verdict = ("Apply now" if score >= 75 and exp_ok else "Worth applying" if score >= 60 and exp_ok
               else "Apply if the role really interests you" if score >= 45 and exp_ok else "Probably skip")
    return {"score": score, "band": band(score), "parts": {k: list(v) for k, v in parts.items()},
            "matched": sorted(got_req), "missing": missing, "preferred_matched": sorted(got_pref),
            "preferred_missing": sorted(pref - mine), "exp_ok": exp_ok, "advice": advice, "verdict": verdict}


def _a(word):
    return ("an " if word[:1].upper() in "AEIOU" else "a ") + word


def _fam_name(f):
    return {"ai_ml": "AI / ML", "data": "data", "software": "software", "frontend": "frontend", "devops": "DevOps / cloud",
            "qa": "testing / QA", "mobile": "mobile", "design": "design", "business": "business / non-tech", "creative": "content / creative"}.get(f, f)
