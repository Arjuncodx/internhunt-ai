"""A resume per job: the same facts as profile/master.yaml, in the order that fits this job best.

Nothing is reworded, added or dropped: skill rows, projects and bullet points are only re-ordered, so the
skills this job names come first (a recruiter reads the top third). Order comes from counting the job's skills
(matching.py's skill list) in each row / bullet; ties keep the master.yaml order. No AI call.
Idea from career-ops (github.com/career-ops-hq/career-ops, MIT): a CV tailored to each job, never fabricated."""
from . import matching, resume_pdf
from .common import MASTER


def _skills(text):
    return matching.skills_in(text or "")


def plan(job):
    """{skill_rows, project_order, bullet_order, bullets, summary, focus} for one job."""
    want = _skills(f"{job.get('title') or ''}\n{job.get('description') or ''}")

    def hits(text):
        return len(_skills(text) & want)

    rows = list(MASTER["skills"].items())
    row_hits = {rid: hits(f"{r['label']}: {', '.join(r['items'])}") for rid, r in rows}
    skill_rows = [rid for rid, _ in sorted(rows, key=lambda kv: -row_hits[kv[0]])]  # sorted() is stable

    bullets, bullet_order = {}, []
    project_score = {}
    for group in (MASTER.get("projects") or [], MASTER.get("experience") or []):
        for item in group:
            ranked = sorted(item["bullets"], key=lambda b: -hits(b["text"]))
            bullet_order += [b["id"] for b in ranked]
            bullets.update({b["id"]: b["text"] for b in item["bullets"]})
            if group is MASTER.get("projects"):
                project_score[item["id"]] = hits(item.get("stack", "")) + sum(hits(b["text"]) for b in item["bullets"])
    project_order = [p["id"] for p in sorted(MASTER.get("projects") or [], key=lambda p: -project_score[p["id"]])]
    return {"skill_rows": skill_rows, "project_order": project_order, "bullet_order": bullet_order,
            "bullets": bullets, "summary": MASTER.get("headline", ""),
            "focus": sorted(s for s in want if any(s in _skills(", ".join(r["items"])) for _, r in rows))}


def make(job, contact_email, path):
    """Render the tailored resume to path (PDF). Returns the path."""
    return resume_pdf.render(plan(job), contact_email, path)
