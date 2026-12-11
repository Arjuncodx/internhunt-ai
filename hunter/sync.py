"""Shared marks: what you and your helpers do on the website (Applied / Not interested / answers to questions) is
saved at once as a comment on one locked GitHub issue of this repo (config.yaml: sync_issue), so every browser
shows the same thing without any email. Each comment is encrypted with a key made from WEB_PASSWORD
(the repo is public; only people with the website password can read them).

The website writes with SYNC_TOKEN (a GitHub token that can only write issues of this repo, shipped inside the
encrypted data.enc). The hourly run reads the comments with its own GitHub token and stores the marks in the
database, so they stay even if the issue is ever cleared."""
import base64
import json
import logging
import os
import re
import urllib.request

from .common import CONFIG, env

log = logging.getLogger("hunter.sync")
SALT = b"internsearch-sync-v1"
PREFIX = "IS1 "


def key(pw=None):
    """32-byte AES key the website uses for the comments (same for everyone with the password, stable across runs)."""
    from . import cloud
    return cloud._key(pw or cloud._password(), SALT)


def repo():
    return env("GITHUB_REPOSITORY") or CONFIG.get("github_repo") or ""


def issue():
    return int(CONFIG.get("sync_issue") or 0)


def seal(obj, k) -> str:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    iv = os.urandom(12)
    ct = AESGCM(k).encrypt(iv, json.dumps(obj).encode(), None)
    return PREFIX + base64.b64encode(iv).decode() + "." + base64.b64encode(ct).decode()


def unseal(body, k):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    m = re.match(r"^IS1 ([A-Za-z0-9+/=]+)\.([A-Za-z0-9+/=]+)\s*$", body or "")
    if not m:
        return None
    try:
        return json.loads(AESGCM(k).decrypt(base64.b64decode(m.group(1)), base64.b64decode(m.group(2)), None))
    except Exception:
        return None


def comments(token=None):
    """All comments of the sync issue, oldest first: [{id, body, author_association}]."""
    r, n = repo(), issue()
    if not (r and n):
        return []
    token = token or env("GITHUB_TOKEN") or env("SYNC_TOKEN")
    out = []
    for page in range(1, 51):
        req = urllib.request.Request(f"https://api.github.com/repos/{r}/issues/{n}/comments?per_page=100&page={page}",
                                     headers={"Accept": "application/vnd.github+json", "User-Agent": "internsearch",
                                              **({"Authorization": f"Bearer {token}"} if token else {})})
        with urllib.request.urlopen(req, timeout=30) as f:
            batch = json.load(f)
        out += [{"id": c["id"], "body": c.get("body") or "", "assoc": c.get("author_association")} for c in batch]
        if len(batch) < 100:
            break
    return out


_PLAIN = re.compile(r"^\s*(APPLIED|SKIP)\s+([A-Fa-f0-9]{6})\b", re.I)


def records(cs, k):
    """Decrypted marks, oldest first: {what: applied|skipped|answered, id?, code, answers?, at}.
    Plain lines 'APPLIED AB12CD' are accepted only from the repo's owner / collaborators."""
    out = []
    for c in cs:
        rec = unseal(c["body"], k)
        if isinstance(rec, dict) and rec.get("what"):
            out.append({**rec, "_cid": c["id"]})
        elif c["assoc"] in ("OWNER", "COLLABORATOR", "MEMBER"):
            for line in c["body"].splitlines():
                m = _PLAIN.match(line)
                if m:
                    out.append({"what": "applied" if m.group(1).upper() == "APPLIED" else "skipped",
                                "code": m.group(2).upper(), "at": 0, "_cid": c["id"]})
    return out
