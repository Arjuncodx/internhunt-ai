"""Sending (SMTP) and reply checking (IMAP) with Gmail app passwords.
SAFETY: nothing is ever sent unless config mode is 'preview' or 'live'.
'live' additionally needs the secret HUNTER_ALLOW_SEND=yes."""
import email
import imaplib
import re
import smtplib
from email.header import decode_header, make_header
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr

from .common import CONFIG, env, log, now_ist, MASTER


class SendingLocked(Exception):
    pass


def sending_mode():
    if env("HUNTER_FAKE") == "1":  # test / demo runs can never send anything
        return "dry_run"
    mode = CONFIG.get("mode", "dry_run")
    if mode == "live" and env("HUNTER_ALLOW_SEND") != "yes":
        log.warning("mode=live but HUNTER_ALLOW_SEND is not 'yes' -> forcing dry_run")
        return "dry_run"
    return mode if mode in ("dry_run", "preview", "live") else "dry_run"


def account(acc_id):
    return next(a for a in CONFIG["accounts"] if a["id"] == acc_id)


def password(acc):
    pw = env(acc["env_password"])
    return pw.replace(" ", "") if pw else None


def send(acc, to_addr, subject, body, attachment=None, reply_to_msgid=None):
    mode = sending_mode()
    if mode == "dry_run":
        raise SendingLocked("dry_run: sending disabled")
    real_to = to_addr
    if mode == "preview":
        to_addr = (env("REVIEW_TO") or "").strip().strip("\"'<>").strip()
        if not to_addr:
            raise SendingLocked("preview mode needs REVIEW_TO secret")
        if not re.fullmatch(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", to_addr):
            raise SendingLocked("REVIEW_TO is not a valid email")
        subject = f"[PREVIEW] {subject}"
        body = f"Real recipient: {real_to}\n\n{body}"
    pw = password(acc)
    if not pw:
        raise SendingLocked(f"no app password for {acc['id']}")
    msg = EmailMessage()
    msg["From"] = f"{MASTER['name']} <{acc['email']}>"
    msg["To"] = to_addr
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=acc["email"].split("@")[1])
    if reply_to_msgid:
        msg["In-Reply-To"] = reply_to_msgid
        msg["References"] = reply_to_msgid
    msg.set_content(body)
    if attachment:
        with open(attachment, "rb") as fh:
            msg.add_attachment(fh.read(), maintype="application", subtype="pdf",
                               filename=f"{MASTER['name'].replace(' ', '_')}_Resume.pdf")
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60) as s:
        s.login(acc["email"], pw)
        s.send_message(msg)
    return msg["Message-ID"]


def send_self(subject, text, html=None):
    """Report email to yourself (report.email_to), from the main account. Works in every mode: it never reaches a company."""
    if env("HUNTER_FAKE") == "1":
        return False
    to = ((CONFIG.get("report") or {}).get("email_to") or "").strip()
    acc = CONFIG["accounts"][0]
    pw = password(acc)
    if not to or not pw:
        log.info("report email skipped (%s)", "no report.email_to" if not to else "no GMAIL_APP_PASSWORD")
        return False
    msg = EmailMessage()
    msg["From"] = f"InternSearch <{acc['email']}>"
    msg["To"] = to
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=acc["email"].split("@")[1])
    msg.set_content(text)
    if html:
        msg.add_alternative(html, subtype="html")
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60) as s:
        s.login(acc["email"], pw)
        s.send_message(msg)
    return True


# ---------------------------------------------------------------- Gmail drafts (cloud mode: you press Send in Gmail)
def _imap(acc):
    pw = password(acc)
    if not pw:
        raise SendingLocked(f"no app password for {acc['id']}")
    m = imaplib.IMAP4_SSL("imap.gmail.com", timeout=60)
    m.login(acc["email"], pw)
    return m


def _folder(m, flag, fallback):
    """Gmail's Drafts / Sent / All Mail folder, whatever language the account uses."""
    _, rows = m.list()
    for r in rows or []:
        line = r.decode(errors="ignore")
        if flag in line:
            name = line.rsplit(' "/" ', 1)[-1].strip()
            return name if name.startswith('"') else f'"{name}"'
    return f'"{fallback}"'


def build_message(acc, to_addr, subject, body, attachment=None):
    msg = EmailMessage()
    msg["From"] = f"{MASTER['name']} <{acc['email']}>"
    msg["To"] = to_addr
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=acc["email"].split("@")[1])
    msg.set_content(body)
    if attachment:
        with open(attachment, "rb") as fh:
            msg.add_attachment(fh.read(), maintype="application", subtype="pdf",
                               filename=f"{MASTER['name'].replace(' ', '_')}_Resume.pdf")
    return msg


def save_draft(acc, to_addr, subject, body, attachment=None):
    """Put the application in Gmail > Drafts (resume attached). Nothing is sent: you open it, check it, press Send."""
    msg = build_message(acc, to_addr, subject, body, attachment)
    if env("HUNTER_FAKE") == "1":
        return msg["Message-ID"]
    m = _imap(acc)
    try:
        typ, _ = m.append(_folder(m, "\\Drafts", "[Gmail]/Drafts"), "(\\Draft)",
                          imaplib.Time2Internaldate(now_ist()), msg.as_bytes())
        if typ != "OK":
            raise RuntimeError("Gmail did not accept the draft")
    finally:
        m.logout()
    return msg["Message-ID"]


def draft_states(acc, drafts):
    """drafts: [(job_id, message_id, to_addr, since_date)]. Returns {job_id: 'sent'|'draft'|'gone'}.
    'sent' = an email to that address is in Sent since the draft was made (you sent it, edited or not),
    'gone' = no longer in Drafts and nothing sent (you deleted it)."""
    out = {}
    if not drafts or env("HUNTER_FAKE") == "1":
        return out
    m = _imap(acc)
    try:
        m.select(_folder(m, "\\Sent", "[Gmail]/Sent Mail"), readonly=True)
        for jid, _mid, to, since in drafts:
            d = since.strftime("%d-%b-%Y")
            _, ids = m.search(None, f'(SINCE "{d}" TO "{to}")')
            if ids and ids[0].split():
                out[jid] = "sent"
        m.select(_folder(m, "\\Drafts", "[Gmail]/Drafts"), readonly=True)
        for jid, mid, _to, _since in drafts:
            if jid in out:
                continue
            _, ids = m.search(None, f'(HEADER Message-ID "{mid}")')
            out[jid] = "draft" if ids and ids[0].split() else "gone"
    finally:
        m.logout()
    return out


def sent_to(acc, items):
    """items: [(job_id, to_addr, since_date)]. Job ids whose address got an email from you (in Sent) since that date."""
    out = set()
    if not items or env("HUNTER_FAKE") == "1" or not password(acc):
        return out
    m = _imap(acc)
    try:
        m.select(_folder(m, "\\Sent", "[Gmail]/Sent Mail"), readonly=True)
        for jid, to, since in items:
            _, ids = m.search(None, f'(SINCE "{since.strftime("%d-%b-%Y")}" TO "{to}")')
            if ids and ids[0].split():
                out.add(jid)
    finally:
        m.logout()
    return out


def emailed_since(acc, targets, since):
    """targets: addresses ("hr@acme.in") or domains ("@acme.in"). The ones Gmail's Sent folder has an email to since
    `since` (a date): applications you wrote yourself count, not only the ones InternSearch sent."""
    out = set()
    if not targets or env("HUNTER_FAKE") == "1" or not password(acc):
        return out
    m = _imap(acc)
    try:
        m.select(_folder(m, "\\Sent", "[Gmail]/Sent Mail"), readonly=True)
        for t in targets:
            clean = re.sub(r'[\s"\\()]', "", t)
            if not clean:
                continue
            _, ids = m.search(None, f'(SINCE "{since.strftime("%d-%b-%Y")}" TO "{clean}")')
            if ids and ids[0].split():
                out.add(t)
    finally:
        m.logout()
    return out


def _plain_text(msg):
    """The readable text of an email (text/plain, else the HTML without tags); attachments are skipped."""
    body, html = "", ""
    for part in msg.walk():
        if part.get_filename():
            continue
        t = part.get_content_type()
        if t in ("text/plain", "text/html"):
            txt = (part.get_payload(decode=True) or b"").decode(part.get_content_charset() or "utf-8", "ignore")
            if t == "text/plain" and not body:
                body = txt
            elif t == "text/html" and not html:
                html = txt
    if not body and html:
        body = re.sub(r"<(script|style)[^>]*>.*?</\1>|<[^>]+>", " ", html, flags=re.S | re.I)
    return re.sub(r"\s+", " ", body).strip()


def sent_messages(acc, days=3, skip=frozenset(), limit=400, wants_body=None):
    """Your sent emails of the last `days` days, newest last: [{"key", "to": [(name, addr)], "subject", "date",
    "text", "files"}]. Headers are read for all; the body (first 2,000 characters) and attachment names only when
    wants_body(subject, addrs) says so, so resumes are not downloaded every hour. Messages whose key is in `skip`
    are left out."""
    from datetime import timedelta
    from email.utils import getaddresses
    if env("HUNTER_FAKE") == "1" or not password(acc):
        return []
    out = []
    m = _imap(acc)
    try:
        m.select(_folder(m, "\\Sent", "[Gmail]/Sent Mail"), readonly=True)
        since = (now_ist().date() - timedelta(days=days)).strftime("%d-%b-%Y")
        _, ids = m.search(None, f'(SINCE "{since}")')
        for num in ids[0].split()[-limit:]:
            _, data = m.fetch(num, "(BODY.PEEK[HEADER.FIELDS (TO CC SUBJECT DATE MESSAGE-ID)])")
            head = email.message_from_bytes(data[0][1])
            key = (head.get("Message-ID") or f"{head.get('Date')}|{head.get('Subject')}").strip()
            if key in skip:
                continue
            subj = str(make_header(decode_header(head.get("Subject", ""))))
            to = [(str(make_header(decode_header(n or ""))), a.lower()) for n, a in
                  getaddresses(head.get_all("To", []) + head.get_all("Cc", [])) if "@" in a]
            item = {"key": key, "to": to, "subject": subj, "date": head.get("Date", ""), "text": "", "files": []}
            if wants_body is None or wants_body(subj, [a for _, a in to]):
                _, data = m.fetch(num, "(BODY.PEEK[])")
                msg = email.message_from_bytes(data[0][1])
                item["text"] = _plain_text(msg)[:2000]
                item["files"] = [str(make_header(decode_header(p.get_filename()))) for p in msg.walk() if p.get_filename()]
            out.append(item)
    finally:
        m.logout()
    return out


def read_commands(acc, days=10):
    """Emails you send yourself with 'InternSearch' in the subject (or replies to its report emails), and the ones
    the people in SYNC_FROM send you (the website's Sync button, pressed on their own Gmail).
    Returns [(key, text)] with the quoted part of replies removed."""
    if env("HUNTER_FAKE") == "1" or not password(acc):
        return []
    out = []
    m = _imap(acc)
    try:
        m.select(_folder(m, "\\All", "[Gmail]/All Mail"), readonly=True)
        since = (now_ist().date().fromordinal(now_ist().date().toordinal() - days)).strftime("%d-%b-%Y")
        # from you, plus anyone listed in SYNC_FROM (a GitHub secret, comma-separated: people who help you apply)
        senders = [acc["email"]] + [x.strip() for x in re.split(r"[,;\s]+", env("SYNC_FROM") or "") if "@" in x]
        found = set()
        for sender in dict.fromkeys(s.lower() for s in senders):
            _, ids = m.search(None, f'(SINCE "{since}" FROM "{sender}" SUBJECT "InternSearch")')
            found.update(ids[0].split())
        for num in sorted(found, key=int)[-100:]:
            _, data = m.fetch(num, "(BODY.PEEK[])")
            msg = email.message_from_bytes(data[0][1])
            if "InternSearch <" in msg.get("From", ""):
                continue  # the reports themselves
            body = ""
            for part in msg.walk():
                if part.get_content_type() == "text/plain" and not part.get_filename():
                    body = part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "ignore")
                    break
            lines = []
            for line in body.splitlines():
                if line.startswith(">") or re.match(r"^On .+ wrote:\s*$", line):
                    break
                lines.append(line)
            out.append((msg.get("Message-ID") or f"{msg.get('Date')}|{msg.get('Subject')}", "\n".join(lines)))
    finally:
        m.logout()
    return out


# "your application was received" emails from job sites and company hiring systems (Internshala, Greenhouse, Lever,
# Workday, Naukri...). Only a first filter: the AI decides whether it really is a confirmation and for which job.
CONFIRM_RE = re.compile(
    r"application (has been |was |is )?(successfully )?(submitted|received|sent|complete)|successfully applied|"
    r"applied successfully|you('ve| have) (successfully )?applied|thank(s| you) for (applying|your application|your interest in)|"
    r"(we|we've|we have) received your application|application (confirmation|acknowledg)|your application (for|to) |"
    # replies after the application: shortlisted, assignment, interview, a decision
    r"(application|profile|you) (has been |have been |were |was )?shortlisted|is interested in your application|"
    r"your candidature|application was sent to|interview application", re.I)
# the same, as a Gmail search: Gmail finds them among all the mail, so a long look-back stays fast
CONFIRM_GMAIL = ('-from:me ("thank you for applying" OR "thanks for applying" OR "received your application" OR '
                 '"application received" OR "application has been received" OR "successfully submitted" OR '
                 '"application was sent to" OR "your application for" OR "your application to" OR shortlisted OR '
                 '"interested in your application" OR "your candidature" OR "thank you for your application" OR '
                 '"thanks for your interest" OR "thank you for your interest" OR "submitted successfully")')


def fetch_confirmations(acc, days=3):
    """Inbox emails of the last `days` days that look like an application confirmation, from any sender.
    Returns [{"from", "subject", "snippet", "key"}]."""
    if env("HUNTER_FAKE") == "1" or not password(acc):
        return []
    out = []
    m = _imap(acc)
    try:
        m.select("INBOX", readonly=True)
        since = (now_ist().date().fromordinal(now_ist().date().toordinal() - days)).strftime("%d-%b-%Y")
        try:  # Gmail's own search (X-GM-RAW) picks the candidates; plain IMAP SINCE is the fallback
            raw = f"newer_than:{days + 1}d {CONFIRM_GMAIL}"
            typ, ids = m.search(None, "X-GM-RAW", '"' + raw.replace("\\", "\\\\").replace('"', '\\"') + '"')
            if typ != "OK":
                raise imaplib.IMAP4.error(typ)
            nums = ids[0].split()[-600:]
        except Exception:
            _, ids = m.search(None, f'(SINCE "{since}")')
            nums = ids[0].split()[-300:]
        for num in nums:
            _, data = m.fetch(num, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT MESSAGE-ID DATE)])")
            head = email.message_from_bytes(data[0][1])
            subj = str(make_header(decode_header(head.get("Subject", ""))))
            frm = parseaddr(head.get("From", ""))[1].lower()
            if frm == acc["email"].lower() or "InternSearch" in subj:
                continue  # your own mails, Sync mails and the reports
            _, data = m.fetch(num, "(BODY.PEEK[])")
            msg = email.message_from_bytes(data[0][1])
            body, html = "", ""
            for part in msg.walk():
                if part.get_filename():
                    continue
                t = part.get_content_type()
                if t in ("text/plain", "text/html"):
                    txt = part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "ignore")
                    if t == "text/plain" and not body:
                        body = txt
                    elif t == "text/html" and not html:
                        html = txt
            if not body and html:  # many job sites send HTML only
                body = re.sub(r"\s+", " ", re.sub(r"<(script|style)[^>]*>.*?</\1>|<[^>]+>", " ", html, flags=re.S | re.I))
            body = re.sub(r"[ \t]+", " ", body)
            if not CONFIRM_RE.search(subj) and not CONFIRM_RE.search(body[:2500]):
                continue
            name = str(make_header(decode_header(parseaddr(head.get("From", ""))[0] or "")))
            out.append({"from": frm, "name": name, "subject": subj, "snippet": body[:2500], "date": msg.get("Date", ""),
                        "key": msg.get("Message-ID") or f"{frm}|{subj}|{msg.get('Date')}"})
    finally:
        try:
            m.logout()
        except Exception:
            pass
    return out


def fetch_replies(acc, known_addrs, known_domains=frozenset(), days=4):
    """Yield (from_addr, subject, snippet, date, key) for mails from people we emailed, plus bounces."""
    pw = password(acc)
    if not pw:
        return []
    out = []
    m = imaplib.IMAP4_SSL("imap.gmail.com")
    try:
        m.login(acc["email"], pw)
        m.select("INBOX")
        since = (now_ist().date().fromordinal(now_ist().date().toordinal() - days)).strftime("%d-%b-%Y")
        _, ids = m.search(None, f'(SINCE "{since}")')
        for num in ids[0].split()[-200:]:
            _, data = m.fetch(num, "(BODY.PEEK[])")
            msg = email.message_from_bytes(data[0][1])
            frm = parseaddr(msg.get("From", ""))[1].lower()
            subj = str(make_header(decode_header(msg.get("Subject", ""))))
            bounce = "mailer-daemon" in frm or "postmaster" in frm
            if frm not in known_addrs and frm.split("@")[-1] not in known_domains and not bounce:
                continue
            body = ""
            for part in msg.walk():
                if part.get_content_type() == "text/plain" and not part.get_filename():
                    body = part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", "ignore")
                    break
            out.append({"from": frm, "subject": subj, "snippet": body[:3000], "date": msg.get("Date", ""),
                        "key": msg.get("Message-ID") or f"{frm}|{subj}|{msg.get('Date')}", "bounce": bounce})
    finally:
        try:
            m.logout()
        except Exception:
            pass
    return out
