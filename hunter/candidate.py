"""Your structured candidate profile, used by the match score (matching.py).

Starts from profile/master.yaml. Uploading a resume (PDF or DOCX) rebuilds it: the text is read, skills are found
with the same skill vocabulary the jobs use, and the AI fills in the rest (education, projects, roles...).
Nothing is invented: a skill the AI names is kept only if it appears in the resume text. Every field can be edited
on the website; edits are saved in data/candidate.json and win over the resume until the next upload."""
import io
import json
import re
import zipfile

from . import matching
from .common import DATA, MASTER, now_ist

PATH = DATA / "candidate.json"
SOUTH_CITIES = ["Madurai", "Chennai", "Coimbatore", "Tiruchirappalli", "Bengaluru", "Hyderabad", "Kochi", "Thiruvananthapuram"]
DEFAULT_ROLES = ["AI/ML Engineer", "Machine Learning Intern", "Data Scientist", "GenAI / LLM Engineer", "Python Developer"]


def _from_master():
    m = MASTER
    skills = [i for v in (m.get("skills") or {}).values() for i in v.get("items", [])]
    edu = [{"degree": e.get("degree", ""), "school": e.get("school", ""), "years": str(e.get("years", "")),
            "detail": e.get("detail", "")} for e in m.get("education") or []]
    projects = [{"title": p.get("title", ""), "stack": p.get("stack", ""), "note": p.get("note", "")} for p in m.get("projects") or []]
    exp = [{"role": e.get("role", ""), "company": e.get("company", ""), "dates": e.get("dates", "")} for e in m.get("experience") or []]
    city = (m.get("location") or "").split(",")[0].strip()
    return {"name": m.get("name", ""), "headline": m.get("headline", ""), "skills": skills, "education": edu,
            "projects": projects, "experience": exp, "certifications": [], "domains": [],
            "experience_years": 0, "level": "Fresher / student",
            "roles": DEFAULT_ROLES, "locations": list(dict.fromkeys([c for c in [city] + SOUTH_CITIES if c])),
            "work_modes": ["remote", "onsite", "hybrid"], "job_types": ["internship", "fresher"],
            "source": "profile/master.yaml", "updated_at": ""}


def _finish(p):
    """Derived fields the match score uses."""
    p["skills_canonical"] = sorted(matching.skills_in(" , ".join(p.get("skills") or []) + " " +
                                                   " ".join(x.get("stack", "") for x in p.get("projects") or [])))
    p["role_families"] = sorted({f for r in p.get("roles") or [] for f in matching.families(r)})
    return p


def load():
    if PATH.exists():
        try:
            return _finish(json.loads(PATH.read_text(encoding="utf-8")))
        except ValueError:
            pass
    return _finish(_from_master())


def save(p):
    keep = {k: v for k, v in p.items() if k not in ("skills_canonical", "role_families")}
    keep["updated_at"] = now_ist().isoformat(timespec="minutes")
    DATA.mkdir(exist_ok=True)
    PATH.write_text(json.dumps(keep, ensure_ascii=False, indent=2), encoding="utf-8")
    return _finish(keep)


def version():
    """Changes whenever the profile changes (cached match scores are recomputed)."""
    import hashlib
    p = load()
    blob = json.dumps([matching.RULES_VERSION, p.get("skills_canonical"), p.get("role_families"), p.get("experience_years"),
                       p.get("locations"), p.get("work_modes")], sort_keys=True)
    return hashlib.sha1(blob.encode()).hexdigest()[:10]


# ---------------------------------------------------------------- resume reading
def text_of(data, filename=""):
    """Plain text of a PDF or DOCX resume."""
    if data[:4] == b"%PDF":
        from pypdf import PdfReader
        return "\n".join((pg.extract_text() or "") for pg in PdfReader(io.BytesIO(data)).pages)
    if data[:2] == b"PK" or filename.lower().endswith(".docx"):
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            xml = z.read("word/document.xml").decode("utf-8", "ignore")
        xml = re.sub(r"</w:p>", "\n", xml)
        return re.sub(r"<[^>]+>", "", xml)
    raise ValueError("upload a PDF or a DOCX file")


PROMPT = """TASK: RESUME TO PROFILE
Read this resume and return JSON with ONLY facts written in it (empty list / "" when not stated, never guess):
{{"name": "", "headline": "one line, from the resume's own words",
  "skills": [every technical and non-technical skill, tool, language, framework named],
  "education": [{{"degree": "", "school": "", "years": "", "detail": "grades if written"}}],
  "projects": [{{"title": "", "stack": "tools named for it", "note": "award or result if written"}}],
  "experience": [{{"role": "", "company": "", "dates": ""}}],
  "certifications": [""], "domains": ["fields worked in, e.g. GenAI, GIS, healthcare"],
  "experience_years": number of years of full-time work (internships do not count; 0 for a student),
  "roles": [3-6 job titles this person is aiming for, from the resume's objective/headline/projects]}}

RESUME:
{text}"""


def from_resume(data, filename=""):
    """Rebuild the profile from an uploaded resume; your locations / work modes / job types are kept."""
    from . import llm
    text = text_of(data, filename)
    if len(text.strip()) < 200:
        raise ValueError("couldn't read text from this file (is it a scanned image?)")
    old = load()
    found = sorted(matching.skills_in(text))
    try:
        ai = llm.ask_json(PROMPT.format(text=text[:12000]), 0.0)
    except Exception:
        ai = {}
    ai = ai if isinstance(ai, dict) else {}
    low = text.lower()
    # keep only AI-named skills that are really in the resume text
    ai_skills = [s for s in ai.get("skills") or [] if isinstance(s, str) and s.strip() and s.lower().split("(")[0].strip() in low]
    skills = list(dict.fromkeys(ai_skills + [s for s in found if s not in ai_skills]))
    lst = lambda k: [x for x in ai.get(k) or [] if x]
    p = {"name": ai.get("name") or old.get("name", ""), "headline": ai.get("headline") or old.get("headline", ""),
         "skills": skills, "education": lst("education") or old.get("education", []),
         "projects": lst("projects") or old.get("projects", []), "experience": lst("experience"),
         "certifications": [c for c in lst("certifications") if isinstance(c, str)],
         "domains": [d for d in lst("domains") if isinstance(d, str)],
         "experience_years": float(ai.get("experience_years") or 0) if str(ai.get("experience_years") or "0").replace(".", "").isdigit() else 0,
         "roles": [r for r in lst("roles") if isinstance(r, str)] or old.get("roles", DEFAULT_ROLES),
         "locations": old.get("locations", []), "work_modes": old.get("work_modes", []), "job_types": old.get("job_types", []),
         "source": f"resume upload ({filename or 'file'})"}
    p["level"] = "Fresher / student" if p["experience_years"] < 1 else f"{p['experience_years']:g} years"
    return save(p)
