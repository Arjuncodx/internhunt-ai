"""Reports: update + daily summary emails to report.email_to (plus optional Telegram/WhatsApp), data/log.csv,
and the skill-gap radar (what employers keep asking for that you don't show yet)."""
import csv
import html
import json
from collections import Counter
from urllib.parse import quote

import requests

from .common import CONFIG, DATA, env, log, now_ist, today_str


def sender(acc_id):
    """Sending email address for an account id (shown in reports instead of the id)."""
    return next((a["email"] for a in CONFIG["accounts"] if a["id"] == acc_id), acc_id or "?")


def whatsapp(text):
    phone, key = env("CALLMEBOT_PHONE"), env("CALLMEBOT_APIKEY")
    if not (phone and key):
        log.info("CallMeBot secrets missing, WhatsApp skipped")
        return False
    chunks, cur = [], ""
    for line in text.split("\n"):  # keep messages under ~1500 chars
        if len(cur) + len(line) > 1400:
            chunks.append(cur)
            cur = ""
        cur += line + "\n"
    chunks.append(cur)
    ok = True
    for c in chunks:
        try:
            r = requests.get(f"https://api.callmebot.com/whatsapp.php?phone={quote(phone)}&text={quote(c)}&apikey={quote(key)}",
                             timeout=30)
            ok &= r.status_code == 200
        except requests.RequestException as e:
            log.warning("WhatsApp send failed: %s", e)
            ok = False
    return ok


def telegram(text):
    """Send the report through a Telegram bot (plain text, chunks under 4000 chars). The token is never logged."""
    token, chat = env("TELEGRAM_BOT_TOKEN"), env("TELEGRAM_CHAT_ID")
    if not (token and chat):
        log.info("Telegram secrets missing, Telegram skipped")
        return False
    chunks, cur = [], ""
    for line in text.split("\n"):
        while len(line) > 3900:  # a single very long line
            chunks.append(line[:3900])
            line = line[3900:]
        if len(cur) + len(line) + 1 > 3900:
            chunks.append(cur)
            cur = ""
        cur += line + "\n"
    if cur.strip():
        chunks.append(cur)
    sent = 0
    for c in chunks:
        try:
            r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                              json={"chat_id": chat, "text": c, "disable_web_page_preview": True}, timeout=30)
            if r.status_code == 200 and r.json().get("ok"):
                sent += 1
            else:
                desc = ""
                try:
                    desc = r.json().get("description", "")
                except ValueError:
                    desc = r.text[:200]
                log.warning("Telegram send failed: %s %s", r.status_code, str(desc).replace(token, "***"))
        except requests.RequestException as e:
            log.warning("Telegram send failed: %s", str(e).replace(token, "***"))
    if sent:
        log.info("Telegram report sent (%d of %d messages)", sent, len(chunks))
    return sent == len(chunks)


def skill_radar(con, top=10):
    c = Counter()
    for r in con.execute("SELECT gaps FROM jobs WHERE gaps IS NOT NULL AND gaps != '' "
                         "AND status IN ('ready','approval','needs_info','manual','sent','replied')"):
        for g in json.loads(r["gaps"]):
            c[g.strip().lower()] += 1
    return c.most_common(top)


def _esc(t):
    return html.escape(str(t or ""))


def _table(rows, cols):
    """Simple, email-safe HTML table (inline styles; renders the same in Gmail on phone and desktop)."""
    th = "".join(f'<th style="text-align:left;padding:6px 10px;border-bottom:1px solid #e5e7eb;color:#6b7280;'
                 f'font-weight:600;font-size:12px">{_esc(c)}</th>' for c, _ in cols)
    trs = []
    for r in rows:
        tds = "".join(f'<td style="padding:6px 10px;border-bottom:1px solid #f3f4f6;font-size:13px;vertical-align:top">'
                      f'{fn(r)}</td>' for _, fn in cols)
        trs.append(f"<tr>{tds}</tr>")
    return f'<table style="border-collapse:collapse;width:100%;margin:6px 0 18px">{"<tr>" + th + "</tr>"}{"".join(trs)}</table>'


def _link(url, text="Open"):
    return f'<a href="{_esc(url)}" style="color:#2563eb">{_esc(text)}</a>' if url else ""


def _html(title, sections, footer=""):
    body = "".join(f'<h3 style="font-size:15px;margin:18px 0 4px;color:#111827">{_esc(h)}</h3>{c}' for h, c in sections)
    return (f'<div style="font-family:Segoe UI,Arial,sans-serif;color:#111827;max-width:760px">'
            f'<h2 style="font-size:18px;margin:0 0 4px">{_esc(title)}</h2>{body}'
            f'<p style="color:#6b7280;font-size:12px;margin-top:20px">{footer or _footer()}</p></div>')


def _cloud():
    return env("HUNTER_DELIVERY") == "drafts"


def _site():
    return env("SITE_URL") or "http://127.0.0.1:8000"


def _code(j):
    return (j["id"] or "")[:6].upper()


def _footer():
    if _cloud():
        return (f'Website: <a href="{_esc(_site())}">{_esc(_site())}</a>. To answer or update, reply to this email '
                "(keep InternSearch in the subject) with lines like <b>AB12CD-1: your answer</b>, "
                "<b>APPLIED AB12CD</b> or <b>SKIP AB12CD</b>.")
    return "Open InternSearch (http://127.0.0.1:8000) for details."


def _sections(con, since=None, day=None):
    """Applied / approval / needs-info / apply-yourself / replies, either new since `since` or for `day`."""
    cond_e = "e.sent_at>?" if since else "e.day=?"
    cond_j = "COALESCE(j.packed_at,'')>?" if since else "substr(j.packed_at,1,10)=?"
    arg = since or day
    applied = con.execute(f"""SELECT j.*, e.to_addr, e.subject FROM emails e JOIN jobs j ON j.id=e.job_id
                              WHERE {cond_e} AND e.kind='initial' AND COALESCE(e.preview,0)=0 ORDER BY e.sent_at""", (arg,)).fetchall()
    approval = con.execute(f"SELECT * FROM jobs j WHERE status='approval' AND {cond_j} ORDER BY score DESC", (arg,)).fetchall()
    needs = con.execute(f"SELECT * FROM jobs j WHERE status='needs_info' AND {cond_j} ORDER BY score DESC", (arg,)).fetchall()
    manual = con.execute(f"SELECT * FROM jobs j WHERE status='manual' AND {cond_j} ORDER BY score DESC LIMIT 20", (arg,)).fetchall()
    rq = "r.received_at>?" if since else "substr(r.received_at,1,10)=?"
    replies = con.execute(f"""SELECT r.*, j.company, j.title FROM replies r LEFT JOIN jobs j ON j.id=r.job_id
                              WHERE {rq} ORDER BY r.received_at""", (arg,)).fetchall()
    return applied, approval, needs, manual, replies


def _render(con, applied, approval, needs, manual, replies):
    T, H = [], []
    if replies:
        T.append("REPLIES FROM COMPANIES")
        T += [f"- {r['company'] or r['from_addr']} ({r['title'] or ''}): {r['kind']} - {r['summary']}" for r in replies]
        H.append(("Replies from companies", _table(replies, [("Company", lambda r: _esc(r["company"] or r["from_addr"])),
                                                           ("Role", lambda r: _esc(r["title"])), ("Type", lambda r: _esc(r["kind"])),
                                                           ("Summary", lambda r: _esc(r["summary"]))])))
    if applied:
        T.append("\nAPPLIED (emailed with your resume)")
        T += [f"- {j['company']} | {j['title']} | {j['location'] or '?'} | pay: {j['pay'] or '?'} | sent to {j['to_addr']} | {j['url']}"
              for j in applied]
        H.append((f"Applied ({len(applied)})", _table(applied, [
            ("Company", lambda j: _esc(j["company"])), ("Role", lambda j: _link(j["url"], j["title"])),
            ("Location", lambda j: _esc(j["location"])), ("Pay", lambda j: _esc(j["pay"])),
            ("Sent to", lambda j: _esc(j["to_addr"])), ("Subject", lambda j: _esc(j["subject"]))])))
    if needs:
        qs = lambda j: json.loads(j["needs_info"] or "[]")
        if _cloud():
            T.append("\nNEED INFORMATION FROM YOU (reply to this email with: CODE-NUMBER: your answer)")
            T += [f"- {j['company']} | {j['title']}\n" + "\n".join(f"    {_code(j)}-{i}: {q}" for i, q in enumerate(qs(j), 1))
                  for j in needs]
            H.append(("Needs information from you (reply with CODE-NUMBER: your answer)", _table(needs, [
                ("Company", lambda j: _esc(j["company"])), ("Role", lambda j: _link(j["url"], j["title"])),
                ("Questions", lambda j: "<br>".join(f"<b>{_code(j)}-{i}</b>: {_esc(q)}" for i, q in enumerate(qs(j), 1)))])))
        else:
            T.append("\nNEED INFORMATION FROM YOU (answer in the web app, then it is sent)")
            T += [f"- {j['company']} | {j['title']} | needs: {', '.join(qs(j))}" for j in needs]
            H.append(("Needs information from you", _table(needs, [
                ("Company", lambda j: _esc(j["company"])), ("Role", lambda j: _link(j["url"], j["title"])),
                ("They ask for", lambda j: _esc(", ".join(qs(j))))])))
    if approval:
        T.append("\nREADY IN YOUR GMAIL DRAFTS: open each, check it, press Send" if _cloud()
                 else "\nWAITING FOR YOUR APPROVAL (open the web app > Approvals)")
        T += [f"- [{j['score']}] {j['company']} | {j['title']} | to {j['contact_email']}" for j in approval]
        H.append(("Ready in your Gmail Drafts: check and press Send" if _cloud() else "Waiting for your approval", _table(approval, [
            ("Score", lambda j: _esc(j["score"])), ("Company", lambda j: _esc(j["company"])),
            ("Role", lambda j: _link(j["url"], j["title"])), ("Would email", lambda j: _esc(j["contact_email"])),
            ("Note", lambda j: _esc(j["note"] or ""))])))
    if manual:
        T.append("\nAPPLY YOURSELF (no email published; cover note is ready in the web app)")
        T += [f"- [{j['score']}] {j['company']} | {j['title']} | {j['url']}" + (f" | code {_code(j)}" if _cloud() else "")
              for j in manual]
        H.append(("Apply yourself (no email published)", _table(manual, [
            ("Score", lambda j: _esc(j["score"])), ("Company", lambda j: _esc(j["company"])),
            ("Role", lambda j: _link(j["url"], j["title"])), ("Location", lambda j: _esc(j["location"]))])))
    return T, H


def build_update(con, since):
    """What is new since `since` (ISO time). None when nothing new."""
    applied, approval, needs, manual, replies = _sections(con, since=since)
    if not (applied or approval or needs or replies):
        return None  # 'apply yourself' alone doesn't trigger an email; it is in the daily summary
    T, H = _render(con, applied, approval, needs, manual, replies)
    bits = [f"{len(applied)} applied" if applied else "", f"{len(needs)} need info" if needs else "",
            f"{len(approval)} to approve" if approval else "", f"{len(replies)} replies" if replies else ""]
    subject = f"InternSearch {now_ist():%d %b %H:%M}: " + ", ".join(b for b in bits if b)
    return {"subject": subject, "text": "\n".join([subject, ""] + T), "html": _html(subject, H)}


def build_daily(con, mode, runs=None):
    day = today_str()
    applied, approval, needs, manual, replies = _sections(con, day=day)
    q = lambda sql, a=(): con.execute(sql, a).fetchone()[0]
    found = q("SELECT COUNT(*) FROM jobs WHERE substr(found_at,1,10)=?", (day,))
    passed = q("SELECT COUNT(*) FROM jobs WHERE substr(found_at,1,10)=? AND status NOT IN ('rejected','expired')", (day,))
    fake = q("SELECT COUNT(*) FROM jobs WHERE substr(found_at,1,10)=? AND status='rejected' AND (note LIKE '%pay%' OR "
             "note LIKE '%scam%' OR note LIKE '%course%')", (day,))
    total_sent = q("SELECT COUNT(*) FROM emails WHERE kind='initial' AND preview=0")
    head = [f"InternSearch daily summary - {now_ist():%d %b %Y}",
            f"New listings found today: {found} | relevant after filters: {passed} | fake/paid blocked: {fake}",
            f"Applied today: {len(applied)} | total applications so far: {total_sent} | runs today: {runs or '?'} | mode: {mode}"]
    T, H = _render(con, applied, approval, needs, manual, replies)
    radar = skill_radar(con, 8)
    if radar:
        T.append("\nSkills employers asked for that your profile doesn't show: " + ", ".join(f"{k} ({v})" for k, v in radar))
        H.append(("Skills employers asked for that your profile doesn't show",
                  "<p style='font-size:13px'>" + _esc(", ".join(f"{k} ({v})" for k, v in radar)) + "</p>"))
    stat = "".join(f'<div style="display:inline-block;margin:0 18px 8px 0"><div style="font-size:22px;font-weight:700">{v}</div>'
                   f'<div style="font-size:12px;color:#6b7280">{k}</div></div>' for k, v in
                   (("found today", found), ("relevant", passed), ("fake/paid blocked", fake), ("applied today", len(applied)),
                    ("total applied", total_sent)))
    subject = f"InternSearch daily summary - {now_ist():%d %b}: {len(applied)} applied, {passed} relevant jobs"
    return {"subject": subject, "text": "\n".join(head + [""] + T), "html": _html(head[0], [("Today", stat)] + H)}


def export_csv(con):
    cols = ["found_at", "status", "score", "company", "title", "location", "region", "pay", "rounds",
            "contact_email", "account", "source", "url"]
    with open(DATA / "log.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(cols)
        for r in con.execute(f"SELECT {','.join(cols)} FROM jobs WHERE status!='rejected' AND COALESCE(track,'')!='cold' "
                             "ORDER BY found_at DESC"):
            w.writerow([r[c] for c in cols])
