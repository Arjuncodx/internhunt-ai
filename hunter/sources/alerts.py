"""Reads job-alert emails (Internshala, Wellfound, Cutshort, Instahyre, Indeed, Hirist...)
from the alerts inbox over IMAP and lets the LLM pull out the listed jobs."""
import email
import imaplib
from email.header import decode_header, make_header

from ..common import CONFIG, env, job_id, log, now_ist, strip_html, to_iso
from ..llm import ask_json
from datetime import timedelta


def _done(key):
    from ..db import connect, meta_get
    con = connect()
    try:
        return meta_get(con, key) is not None
    finally:
        con.close()


def _mark(key):
    from ..db import connect, meta_set
    con = connect()
    try:
        meta_set(con, key, now_ist().isoformat())
    finally:
        con.close()

PORTALS = ["linkedin", "naukri", "internshala", "wellfound", "angel.co", "cutshort", "instahyre", "indeed", "hirist",
           "foundit", "glassdoor", "unstop", "apna", "iimjobs", "workindia", "timesjobs", "shine", "monster",
           "simplyhired", "jooble", "ziprecruiter", "google", "superset", "dare2compete", "letsintern", "freshersworld"]
JOB_SUBJECT = ("job", "intern", "hiring", "opening", "role", "position", "vacanc", "apply", "opportunit")


def _account(acc_id):
    for a in CONFIG["accounts"]:
        if a["id"] == acc_id:
            return a
    raise KeyError(acc_id)


def _imap_login(acc):
    pw = env(acc["env_password"])
    if not pw:
        return None
    m = imaplib.IMAP4_SSL("imap.gmail.com")
    m.login(acc["email"], pw.replace(" ", ""))
    return m


def _body(msg):
    parts = []
    for part in msg.walk():
        ctype = part.get_content_type()
        if ctype in ("text/plain", "text/html") and not part.get_filename():
            try:
                parts.append(part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "ignore"))
            except Exception:
                pass
    raw = "\n".join(parts)
    # keep hrefs visible for the LLM
    raw = raw.replace('href="', ' LINK: ').replace("href='", " LINK: ")
    return strip_html(raw)[:12000]


def fetch_all():
    acc = _account(CONFIG["alerts_inbox"])
    m = _imap_login(acc)
    if m is None:
        log.info("No app password for alerts inbox, skipping alerts")
        return []
    out = []
    try:
        m.select("INBOX")
        since = (now_ist() - timedelta(days=2)).strftime("%d-%b-%Y")
        _, ids = m.search(None, f'(SINCE "{since}")')  # read or unread: you opening an alert doesn't hide it
        for num in ids[0].split()[-80:]:
            _, data = m.fetch(num, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT MESSAGE-ID)])")
            head = email.message_from_bytes(data[0][1])
            sender = str(make_header(decode_header(head.get("From", "")))).lower()
            subject = str(make_header(decode_header(head.get("Subject", ""))))
            if not any(p in sender for p in PORTALS) or not any(w in subject.lower() for w in JOB_SUBJECT):
                continue
            key = "alert:" + (head.get("Message-ID") or f"{sender}|{subject}").strip()
            if _done(key):
                continue
            _, data = m.fetch(num, "(BODY.PEEK[])")
            msg = email.message_from_bytes(data[0][1])
            prompt = f"""TASK: ALERT
This is a job-alert email from a job portal. Extract every individual job listed.
Return JSON: {{"jobs":[{{"company":"","title":"","location":"","url":"(the job's link, exactly as given)","pay":"stipend/salary if stated else ''"}}]}}
Ignore ads, courses, and anything that is not a job/internship.
SENDER: {sender}
SUBJECT: {subject}
EMAIL:
{_body(msg)}"""
            try:
                res = ask_json(prompt, 0.0)
            except Exception as e:
                log.warning("alert parse failed: %s", e)
                continue
            _mark(key)
            portal = next((p for p in PORTALS if p in sender), "alert")
            for j in res.get("jobs", []):
                if not j.get("title"):
                    continue
                desc = f"From {portal} job alert. Pay: {j.get('pay') or 'not listed'}"
                out.append({"id": job_id(j.get("url"), j.get("company"), j.get("title")),
                            "source": f"alert:{portal}", "company": j.get("company", ""), "title": j["title"],
                            "location": j.get("location", ""), "url": j.get("url", ""),
                            "description": desc, "posted_at": to_iso(msg.get("Date")), "found_at": now_ist().isoformat()})
    finally:
        try:
            m.logout()
        except Exception:
            pass
    return out
