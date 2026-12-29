"""Running InternSearch on GitHub Actions (free, no server, no card).

Every hour the workflow (.github/workflows/hourly.yml):
  1. downloads the encrypted state from the 'state' branch and decrypts it (job database, saved answers, resume),
  2. runs one cycle (find -> filter -> rank -> write applications -> Gmail drafts -> report email),
  3. encrypts the state again and pushes it back to the 'state' branch,
  4. builds the website and publishes it on GitHub Pages with the data encrypted (data.enc).

The repository is public, so everything private is encrypted with WEB_PASSWORD (AES-256-GCM, key from
PBKDF2-SHA256). The browser decrypts data.enc with the same password; nobody without it can read anything.

Commands:
  python -m hunter cloud-join state.enc     # 'state' branch (already fetched) -> one state.enc
  python -m hunter cloud-split state.enc D  # state.enc -> D/state.enc.000, .001 ... (what the 'state' branch stores)
  python -m hunter cloud-load state.enc     # decrypt into data/, out/, vault/, profile/
  python -m hunter cloud-save state.enc     # encrypt them into one file
  python -m hunter cloud-push               # from your PC: upload your current data + resume to the 'state' branch
  python -m hunter site web/dist            # write web/dist/data.enc for the static website
"""
import base64
import gzip
import io
import json
import os
import sqlite3
import subprocess
import tarfile
import time
import tempfile
from pathlib import Path

from .common import HOME, ROOT, env, log, now_ist

ITERATIONS = 310_000
PART_BYTES = 45_000_000  # GitHub refuses a push with any file over 100 MB (and warns above 50 MB)
# what makes up "the state": relative to HOME (data, out, vault) or ROOT (profile files)
STATE_PATHS = ["data/hunter.db", "data/session_secret", "out/packs", "out/run.log", "vault",
               "profile/resumes", "profile/answers.yaml"]


def _password():
    pw = (env("WEB_PASSWORD") or "").strip()
    if len(pw) < 10:
        raise SystemExit("WEB_PASSWORD is missing or shorter than 10 characters (set it in .env / GitHub Secrets)")
    return pw


def _key(pw, salt, iterations=ITERATIONS):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
    return PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=iterations).derive(pw.encode())


def encrypt(data: bytes, pw=None) -> bytes:
    """JSON envelope the browser can open with WebCrypto (PBKDF2 + AES-GCM)."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    salt, iv = os.urandom(16), os.urandom(12)
    ct = AESGCM(_key(pw or _password(), salt)).encrypt(iv, data, None)
    b = lambda x: base64.b64encode(x).decode()
    return json.dumps({"v": 1, "kdf": "PBKDF2-SHA256", "iter": ITERATIONS, "salt": b(salt), "iv": b(iv),
                       "ct": b(ct)}).encode()


def decrypt(blob: bytes, pw=None) -> bytes:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    d = json.loads(blob)
    u = base64.b64decode
    return AESGCM(_key(pw or _password(), u(d["salt"]), d["iter"])).decrypt(u(d["iv"]), u(d["ct"]), None)


def _base(rel):
    return ROOT if rel.startswith("profile/resumes") else HOME  # answers.yaml lives under HOME (see pack.py)


# ---------------------------------------------------------------- state (database + private files)
def save_state(out_file):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for rel in STATE_PATHS:
            p = _base(rel) / rel
            if not p.exists():
                continue
            if rel == "data/hunter.db":  # consistent copy even if a connection is open
                with tempfile.TemporaryDirectory() as td:
                    tmp = Path(td) / "hunter.db"
                    src, dst = sqlite3.connect(p), sqlite3.connect(tmp)
                    src.backup(dst)
                    src.close()
                    # keep the download small (its size no longer blocks the push: see split_state)
                    dst.row_factory = sqlite3.Row
                    from . import openings
                    log.info("state trimmed: %s", openings.prune(dst))
                    dst.execute("VACUUM")
                    dst.close()
                    tar.add(tmp, arcname=rel)
            else:
                tar.add(p, arcname=rel)
    Path(out_file).write_bytes(encrypt(buf.getvalue()))
    log.info("state saved: %s (%.1f MB)", out_file, Path(out_file).stat().st_size / 1e6)


def load_state(in_file):
    f = Path(in_file)
    if not f.exists() or not f.stat().st_size:
        log.info("no saved state yet: starting fresh")
        return False
    raw = decrypt(f.read_bytes())
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tar:
        for m in tar.getmembers():
            if m.name.startswith("/") or ".." in Path(m.name).parts or not (m.isfile() or m.isdir()):
                continue
            target = _base(m.name) / m.name
            if m.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(tar.extractfile(m).read())
    log.info("state loaded from %s", in_file)
    return True


def split_state(in_file, out_dir):
    """state.enc -> out_dir/state.enc.000, .001, ...: the 'state' branch stores parts, because GitHub refuses any
    file over 100 MB and the job database outgrows that."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("state.enc*"):
        old.unlink()
    blob = Path(in_file).read_bytes()
    if not blob:
        raise SystemExit(f"{in_file} is empty: not saving it over the good copy")
    for n, i in enumerate(range(0, len(blob), PART_BYTES)):
        (out / f"state.enc.{n:03d}").write_bytes(blob[i:i + PART_BYTES])


def join_parts(ref="origin/state", cwd=ROOT) -> bytes:
    """The whole state.enc from a fetched 'state' branch: its parts in order, or the single file older versions saved."""
    git = lambda *a: subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True).stdout
    names = sorted(n for n in git("ls-tree", "--name-only", ref).decode().split() if n.startswith("state.enc"))
    if not names:
        raise SystemExit(f"no saved state found on {ref}")
    return b"".join(git("show", f"{ref}:{n}") for n in names)


def push_state():
    """From your PC: encrypt your current data + resume and upload it as the 'state' branch (one commit, replaced
    each time). The hourly GitHub run continues from it."""
    with tempfile.TemporaryDirectory() as td:
        with tempfile.TemporaryDirectory() as tf:
            save_state(Path(tf) / "state.enc")
            split_state(Path(tf) / "state.enc", td)
        run = lambda *a: subprocess.run(["git", *a], cwd=td, check=True, capture_output=True, text=True)
        url = subprocess.run(["git", "remote", "get-url", "origin"], cwd=ROOT, check=True, capture_output=True,
                             text=True).stdout.strip()
        run("init", "-q", "-b", "state")
        run("add", ".")
        run("-c", "user.name=internsearch", "-c", "user.email=internsearch@users.noreply.github.com",
            "commit", "-q", "-m", f"state {now_ist():%Y-%m-%d %H:%M}")
        run("push", "-f", url, "state")
    print("Uploaded your data and resume (encrypted) to the 'state' branch.")


# ---------------------------------------------------------------- online website (start.bat)
def online_url():
    """The website GitHub Pages serves for this repo: https://<owner>.github.io/<repo>/"""
    import re
    url = subprocess.run(["git", "remote", "get-url", "origin"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    m = re.search(r"github\.com[/:]([^/]+)/(.+?)(?:\.git)?$", url)
    return f"https://{m.group(1).lower()}.github.io/{m.group(2)}/" if m else ""


def open_online():
    """start.bat: open the online website. It always has the newest hourly results, and Applied / Not interested
    are shared with everyone at once (the local copy, cloud-view, can't share them)."""
    import webbrowser
    url = online_url()
    if not url:
        print("Could not work out the website address from the git remote. Run: start.bat local")
        return
    print(f"Opening InternSearch: {url}")
    webbrowser.open(url)


# ---------------------------------------------------------------- local viewer (start.bat)
def view(port=8001):
    """Open the latest cloud results on this PC at http://127.0.0.1:<port>: download state.enc from the 'state'
    branch, decrypt it into cloud_view/ (git-ignored), build the same password-locked website and serve it locally.
    Searching keeps running on GitHub; this only shows it."""
    import http.server
    import re
    import socketserver
    import sys
    import webbrowser
    from functools import partial

    vdir = ROOT / "cloud_view"
    vdir.mkdir(exist_ok=True)
    genv = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    git = lambda *a: subprocess.run(["git", *a], cwd=ROOT, check=True, capture_output=True, env=genv)
    print("Downloading the latest results from GitHub (100 MB or more, the first time takes longest)...")
    err = None
    for attempt in range(3):
        try:
            # the state branch is one force-pushed commit: depth 1 fetches only the latest state
            git("fetch", "-q", "--depth=1", "origin", "+state:refs/remotes/origin/state")
            (vdir / "state.enc").write_bytes(join_parts())
            err = None
            break
        except subprocess.CalledProcessError as e:
            err = (e.stderr or b"").decode(errors="replace").strip() or str(e)
            print(f"  download failed (try {attempt + 1} of 3): {err.splitlines()[-1]}")
    if err:
        if (vdir / "state.enc").exists() and (vdir / "state.enc").stat().st_size:
            when = time.strftime("%d %b %H:%M", time.localtime((vdir / "state.enc").stat().st_mtime))
            print(f"Could not reach GitHub, showing the last downloaded results (from {when}) instead.")
        else:
            sys.exit("Could not download results from GitHub. Check your internet connection and try again.")
    url = git("remote", "get-url", "origin").stdout.decode().strip()
    repo = re.sub(r"^.*github\.com[/:]|\.git$", "", url)
    env_ = {**os.environ, "HUNTER_HOME": str(vdir), "HUNTER_DELIVERY": "drafts", "GITHUB_REPOSITORY": repo,
            "HUNTER_NO_SCHEDULE": "1"}
    dist = ROOT / "web" / "dist-static"
    def step(what, cmd, **kw):
        r = subprocess.run(cmd, capture_output=True, **kw)
        if r.returncode:
            tail = (r.stderr or r.stdout or b"").decode(errors="replace").strip().splitlines()[-15:]
            sys.exit(f"Could not {what}:\n  " + "\n  ".join(tail))

    # rebuild the website only when its code changed since the last build (saves ~15 s on every start)
    web = ROOT / "web"
    built = dist / "index.html"
    sources = [web / "index.html", web / "package.json", web / "package-lock.json", web / "vite.config.js",
               *(f for f in (web / "src").rglob("*") if f.is_file())]
    if not built.exists() or max(f.stat().st_mtime for f in sources if f.exists()) > built.stat().st_mtime:
        print("Building the website (only after an update)...")
        step("build the website", "npm run build --silent", cwd=web, shell=True,
             env={**os.environ, "VITE_STATIC": "1"})
    py = [sys.executable, "-m", "hunter"]
    step("unpack the downloaded results", py + ["cloud-load", str(vdir / "state.enc")], cwd=ROOT, env=env_)
    step("prepare the results pages", py + ["site", str(dist)], cwd=ROOT, env=env_)
    handler = partial(http.server.SimpleHTTPRequestHandler, directory=str(dist))
    handler.log_message = lambda *a: None
    with socketserver.TCPServer(("127.0.0.1", port), handler) as srv:
        print(f"InternSearch: http://127.0.0.1:{port}  (latest results from GitHub; close this window to stop)")
        webbrowser.open(f"http://127.0.0.1:{port}/")
        srv.serve_forever()


# ---------------------------------------------------------------- static website data
def extension_zip():
    """The Autofill browser extension (extension/ folder) as a zip, for 'Load unpacked' after unzipping."""
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted((ROOT / "extension").iterdir()):
            if f.is_file():
                z.write(f, f"internsearch-autofill/{f.name}")
    return buf.getvalue()


def _site_urls(client):
    urls = ["/api/overview", "/api/jobs", "/api/applications", "/api/queue/approval", "/api/queue/needs_info",
            "/api/queue/manual", "/api/answers", "/api/sources", "/api/companies", "/api/stats", "/api/blocked?limit=60", "/api/profile",
            "/api/documents", "/api/search/status", "/api/autofill", "/api/directory", "/api/candidate", "/api/notifications", "/api/startups", "/api/applied/all"]
    out = {}
    for u in urls:
        r = client.get(u)
        if r.status_code == 200:
            out[u] = r.json()
    for d in (out.get("/api/overview") or {}).get("days", [])[1:21]:
        r = client.get(f"/api/overview?day={d}")
        if r.status_code == 200:
            out[f"/api/overview?day={d}"] = r.json()
    ids = []
    for key in ("/api/jobs", "/api/applications", "/api/queue/approval", "/api/queue/needs_info", "/api/queue/manual"):
        ids += [j["id"] for j in out.get(key) or []]
    ids += [j["id"] for j in (out.get("/api/overview") or {}).get("top", [])]
    # the ~1000 detail pages call the endpoint functions directly: same JSON, but the test client spends ~25 ms
    # per request starting an event loop, which made this the slowest part of start.bat
    from fastapi import HTTPException
    from fastapi.encoders import jsonable_encoder
    from . import web

    def detail(path, fn, arg):
        try:
            out[path] = jsonable_encoder(fn(arg))
        except HTTPException:
            pass  # 404: left out, as before

    # match details for the Companies page (the roles worth opening)
    for o in sorted((out.get("/api/directory") or {}).get("openings", []), key=lambda o: -o["score"])[:400]:
        if o["score"] >= 60:
            detail(f"/api/openings/{o['id']}", web.opening_api, o["id"])
    for i in list(dict.fromkeys(ids))[:900]:
        detail(f"/api/jobs/{i}", web.job, i)
    return out


def build_site(dist):
    """web/dist/data.enc: every page of the web app as JSON, gzipped and encrypted with WEB_PASSWORD."""
    pw = _password()
    os.environ["WEB_PASSWORD"] = ""  # read the API directly (no login) while exporting
    try:
        from fastapi.testclient import TestClient
        from . import web
        data = _site_urls(TestClient(web.app))
    finally:
        os.environ["WEB_PASSWORD"] = pw
    from . import sync
    data["_meta"] = {"generated_at": now_ist().isoformat(), "repo": sync.repo(),
                     "every_minutes": 60, "report_to": web.CONFIG.get("report", {}).get("email_to", ""),
                     # shared marks (see sync.py): inside the encrypted file, so only password holders get them
                     "sync": {"repo": sync.repo(), "issue": sync.issue(), "key": sync.key(pw).hex(),
                              "token": env("SYNC_TOKEN") or "",
                              # the website posts "Apshana applied to ..." to the Telegram group at once
                              "tg_token": env("TELEGRAM_BOT_TOKEN") or "", "tg_chat": env("TELEGRAM_CHAT_ID") or ""}}
    blob = encrypt(gzip.compress(json.dumps(data, default=str).encode()), pw)
    Path(dist).mkdir(parents=True, exist_ok=True)
    (Path(dist) / "data.enc").write_bytes(blob)
    (Path(dist) / "internsearch-autofill.zip").write_bytes(extension_zip())  # no personal data inside
    log.info("website data: %d pages, %.1f MB encrypted", len(data), len(blob) / 1e6)
