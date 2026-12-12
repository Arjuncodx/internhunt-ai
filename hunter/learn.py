"""What to learn next: the skills that keep coming up in jobs that fit you but aren't on your profile.

Counted over jobs that matched (score 60+) in the last 45 days and weren't thrown out: the skills each job
names (matching.py's skill list, so the counts can be checked) plus the gaps the application writer noted.
A skill counts once per job. Idea from career-ops (github.com/career-ops-hq/career-ops, MIT): "after a run of
noes, it names the gap"."""
from collections import Counter, defaultdict
import json

from . import candidate, matching

FIT = ("scored", "queued", "ready", "approval", "needs_info", "manual", "sent", "replied")


def what_to_learn(con, top=8, days=45, min_score=60):
    """[{skill, jobs, required, examples:[{id, title, company}]}], most asked first, and how many jobs were read."""
    mine = set(candidate.load().get("skills_canonical") or [])
    count, required, examples = Counter(), Counter(), defaultdict(list)
    rows = con.execute(
        f"""SELECT id, title, company, description, gaps FROM jobs
            WHERE status IN ({','.join('?' * len(FIT))}) AND COALESCE(score, 0) >= ?
              AND julianday('now') - julianday(substr(found_at, 1, 19)) <= ?
            ORDER BY score DESC""", (*FIT, min_score, days)).fetchall()
    for r in rows:
        req, pref = matching.job_skills(r["title"], r["description"])
        noted = set()
        try:
            for g in json.loads(r["gaps"] or "[]"):
                noted |= matching.skills_in(str(g))
        except (ValueError, TypeError):
            pass
        for s in (req | pref | noted) - mine:
            count[s] += 1
            if s in req:
                required[s] += 1
            if len(examples[s]) < 3:
                examples[s].append({"id": r["id"], "title": r["title"], "company": r["company"]})
    return {"jobs_read": len(rows),
            "skills": [{"skill": s, "jobs": n, "required": required[s], "examples": examples[s]}
                       for s, n in count.most_common(top)]}
