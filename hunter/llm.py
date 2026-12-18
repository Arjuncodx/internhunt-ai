"""Gemini wrapper (REST, no SDK). HUNTER_FAKE=1 swaps in a deterministic fake for tests.

Models come from ListModels (Gemini "flash" family). Each call tries up to 3 models: on 503/429/404/timeout the
model is marked bad for this run and the next one is tried at once, so one overloaded model can't stall a run."""
import json
import re
import time

import requests

from .common import CONFIG, env, fake_mode, log, today_str
from .db import connect, meta_get, meta_set

_last = 0.0
_calls = 0
_KEYS = {"free": "GEMINI_API_KEY", "paid": "GEMINI_API_KEY_PAID"}  # free first; paid only after free is used up
PAID_DAILY_CAP = 80       # paid-key calls per day (meta counter paid_calls_<date>)
_key_name = "free"        # key in use for the rest of the run
_db = None                # pipeline's DB connection (for the paid-call counter)
_models = {}              # key name -> ListModels result, cached for the run
_bad = {"free": set(), "paid": set()}  # per key: models that failed (503/429/402/404/timeout) during this run
_announced = set()        # (model, kind) and key names already logged
_fails_in_row = 0         # consecutive calls that failed on every model tried
_TIMEOUT = 45
_EXCLUDE = ("image", "tts", "audio", "live", "embedding", "omni")  # gemini-omni-*: no free quota
_MODELS_PER_CALL = 3


# ---------------------------------------------------------------- Grok (xAI) / Groq: OpenAI-style chat API
_OAI_KEYS = ("GROK_API_KEY", "XAI_API_KEY", "GROQ_API_KEY")
_oai = {}  # base, key, models (cached for the run)


def provider():
    """'gemini' when a Gemini key is set, else 'xai' / 'groq' from the key prefix, else ''."""
    if env(_KEYS["free"]) or env(_KEYS["paid"]):
        return "gemini"
    key = next((env(k) for k in _OAI_KEYS if env(k)), "")
    if not key:
        return ""
    return "groq" if key.startswith("gsk_") else "xai"


def _has_oai():
    return any(env(k) for k in _OAI_KEYS)


_gemini_busy = 0  # Gemini calls this run that ended busy / timed out
_oai_only = False  # set once Gemini's quota is used up: the rest of the run goes to Grok/Groq


def _oai_setup():
    if _oai:
        return _oai
    key = next(env(k) for k in _OAI_KEYS if env(k))
    base = "https://api.groq.com/openai/v1" if key.startswith("gsk_") else "https://api.x.ai/v1"
    r = requests.get(f"{base}/models", headers={"Authorization": f"Bearer {key}"}, timeout=30)
    if r.status_code != 200:
        raise RuntimeError(f"{provider()} model list failed ({r.status_code}): {_safe(r.text[:200], key)}")
    names = [m["id"] for m in r.json().get("data", [])]
    names = [n for n in names if not any(x in n.lower() for x in
                                         ("image", "vision", "whisper", "tts", "embed", "guard", "audio", "imagine", "video", "orpheus", "allam"))]
    fixed = (CONFIG.get("llm") or {}).get("chat_model", "auto")

    def rank(n):  # cheap + fast first: grok "fast"/"mini"; on Groq the big llama / gpt-oss models
        low = n.lower()
        if "groq" in base:
            pref = ["gpt-oss-120b", "llama-3.3-70b", "llama-4", "qwen", "gpt-oss-20b", "llama"]
        else:
            pref = ["fast", "mini", "grok-4", "grok-3", "grok"]
        return (next((i for i, p in enumerate(pref) if p in low), 99), "beta" in low or "preview" in low, -len(low))
    names.sort(key=rank)
    if fixed and fixed != "auto":
        names = [fixed] + [n for n in names if n != fixed]
    if not names:
        raise RuntimeError("no usable chat model for this key")
    _oai.update(base=base, key=key, models=names)
    log.info("AI provider: %s, models: %s", "groq" if "groq" in base else "xai", ", ".join(names[:3]))
    return _oai


def _ask_oai(prompt, temperature):
    global _last, _calls, _fails_in_row
    cfg = CONFIG["llm"]
    if _calls >= cfg["max_calls_per_run"]:
        raise LLMBudgetExceeded()
    o = _oai_setup()
    msgs = [{"role": "system", "content": "Reply with one JSON object only."}, {"role": "user", "content": prompt}]
    for model in o["models"][:_MODELS_PER_CALL]:
        if model in _bad["free"]:
            continue
        for attempt in range(3):
            wait = cfg.get("chat_seconds_between_calls", 1.0) - (time.time() - _last)
            if wait > 0:
                time.sleep(wait)
            _last, _calls = time.time(), _calls + 1
            try:
                r = requests.post(f"{o['base']}/chat/completions", timeout=90,
                                  headers={"Authorization": f"Bearer {o['key']}"},
                                  json={"model": model, "messages": msgs, "temperature": temperature,
                                        "response_format": {"type": "json_object"}})
            except requests.RequestException as e:
                log.warning("LLM %s network error: %s", model, _safe(e, o["key"]))
                time.sleep(3)
                continue
            if r.status_code == 429:
                if re.search(r"credit|quota|billing|exhausted|spending", r.text, re.I) and "rate" not in r.text.lower():
                    raise LLMBudgetExceeded("AI key has no credits left")
                after = _retry_after(r)
                if _daily_limit(r.text) or after > 60:  # used up for today: no point waiting, next model
                    log.info("LLM %s: daily limit reached, not used again this run", model)
                    _bad["free"].add(model)
                    break
                log.info("LLM %s: rate limited, waiting %.0f s", model, min(30, after))
                time.sleep(min(30, after))  # per-minute limit: wait it out
                continue
            if r.status_code == 400 and "json_validate_failed" in r.text and attempt == 0:
                log.info("LLM %s: answer was not valid JSON, asking again", model)
                continue  # a bad generation, not a bad model: one more try
            if r.status_code in (401, 402, 403):
                log.warning("LLM %s %s: %s", model, r.status_code, _safe(r.text[:300], o["key"]))
                raise LLMBudgetExceeded(f"AI key refused ({r.status_code}): check the key / credits")
            if r.status_code != 200:
                log.warning("LLM %s %s: %s", model, r.status_code, _safe(r.text[:300], o["key"]))
                _bad["free"].add(model)
                break
            try:
                text = r.json()["choices"][0]["message"]["content"]
                text = re.sub(r"^```(?:json)?|```$", "", text.strip()).strip()
                res = json.loads(text)
                if isinstance(res, list) and res and isinstance(res[0], dict):
                    res = res[0]
            except (KeyError, IndexError, ValueError) as e:
                log.warning("LLM %s bad output (%s)", model, e)
                continue
            _fails_in_row = 0
            return res
    _fails_in_row += 1
    if all(m in _bad["free"] for m in o["models"][:_MODELS_PER_CALL]):
        raise LLMBudgetExceeded("every AI model is used up for today")
    if _fails_in_row >= 4:
        raise LLMBudgetExceeded("4 LLM calls in a row failed")
    raise RuntimeError("LLM call failed")


def batch_size(default=6):
    """Jobs per scoring call: Gemini takes long prompts and its free plan counts requests per day, so 12;
    Groq's free plan allows 8,000 tokens a minute, so 5. HUNTER_SCORE_BATCH, if set, wins."""
    if env("HUNTER_SCORE_BATCH"):
        return default
    on_groq = provider() in ("xai", "groq") or _oai_only or (_has_oai() and _gemini_pause_until > time.time())
    return 5 if on_groq else 12


def _retry_after(r):
    try:
        return float(r.headers.get("retry-after") or 8)
    except ValueError:
        return 8.0


def _daily_limit(text):
    """429 because the day's allowance is gone (Groq: 'tokens per day (TPD)' / 'requests per day (RPD)')."""
    return bool(re.search(r"per day|\(TPD\)|\(RPD\)|daily", text or "", re.I))


class LLMBudgetExceeded(Exception):
    pass


class LLMBusy(RuntimeError):
    """Every model tried was overloaded (5xx) or timed out: worth retrying on a later run."""


class _KeyExhausted(Exception):
    """Every model tried with the current key returned 429 quota/exceeded or 402."""


class _QualityUnavailable(Exception):
    """Every quality model tried failed with a mix of 503/5xx, timeout, 404 and quota-429: fall back to flash-lite."""


def reset_run():
    """Web app: each search is a fresh run (call budget, failed-model lists, provider switch)."""
    global _calls, _fails_in_row, _oai_only, _key_name
    global _gemini_busy, _gemini_pause_until
    _calls = _fails_in_row = _gemini_busy = 0
    _gemini_pause_until = 0.0
    _busy_only.clear()
    _oai_only, _key_name = False, "free"
    for v in _bad.values():
        v.clear()
    _models.clear()
    _oai.clear()


def use_db(con):
    """Share the pipeline's DB connection, so the paid-call counter doesn't open a second writer."""
    global _db
    _db = con


def _meta_con():
    global _db
    if _db is None:
        _db = connect()
    return _db


def _paid_used():
    return int(meta_get(_meta_con(), f"paid_calls_{today_str()}") or 0)


def _count_paid_call():
    meta_set(_meta_con(), f"paid_calls_{today_str()}", _paid_used() + 1)


def _safe(text, key):
    """Never let the API key reach a log line."""
    text = str(text)
    return text.replace(key, "***") if key else text


def _version(name):
    m = re.search(r"gemini-(\d+(?:\.\d+)*)", name)
    return tuple(int(x) for x in m.group(1).split(".")) if m else ()


def _list_models(key):
    """All Gemini flash models this key can call with generateContent (cached per key for the run)."""
    if _key_name in _models:
        return _models[_key_name]
    r = requests.get("https://generativelanguage.googleapis.com/v1beta/models",
                     params={"key": key, "pageSize": 1000}, timeout=30)
    if r.status_code != 200:
        log.warning("Gemini model list %s: %s", r.status_code, _safe(r.text[:300], key))
        if r.status_code == 402 or (r.status_code == 429 and re.search(r"quota|exceeded", r.text, re.I)):
            raise _KeyExhausted()
        raise RuntimeError(f"Gemini model list failed ({r.status_code})")
    names = []
    for m in r.json().get("models", []):
        name = m.get("name", "").removeprefix("models/")
        low = name.lower()
        if ("generateContent" in (m.get("supportedGenerationMethods") or []) and "flash" in low
                and not any(x in low for x in _EXCLUDE)):
            names.append(name)
    if not names:
        raise RuntimeError("no usable Gemini flash model for this key")
    _models[_key_name] = names
    return names


def _candidates(key, kind):
    """fast: flash-lite first, then other flash. quality: non-lite flash first, lite last. lite: flash-lite only
    (pack fallback when the quality models are busy). Within each group: stable before preview/exp, then the
    highest version number."""
    def order(n):
        low = n.lower()
        lite = "lite" in low
        group = (0 if lite else 1) if kind in ("fast", "lite") else (1 if lite else 0)
        unstable = "preview" in low or "exp" in low
        ver = _version(n)
        return (group, unstable, 0 if ver else 1, tuple(-v for v in ver))
    names = sorted(_list_models(key), key=order)
    if kind == "lite":
        return [n for n in names if "lite" in n.lower() and n not in _bad[_key_name]]
    fixed = CONFIG["llm"].get("model", "auto")
    if fixed and fixed != "auto":
        names = [fixed] + [n for n in names if n != fixed]
    return [n for n in names if n not in _bad[_key_name]]


def _fake(prompt):
    # Minimal believable answers so the pipeline can be tested offline.
    if "TASK: SCORE" in prompt:
        title = re.search(r"TITLE: (.*)", prompt).group(1).lower()
        s = 88 if any(w in title for w in ("data", "machine", " ai", "ai ", "llm", "genai", "python", "ml")) else 40
        return {"score": s, "reason": "fake score", "pay": "not listed", "rounds": "not listed",
                "contact_email": "", "domain": "example.com", "level_ok": True, "company_type": "startup",
                "work_mode": "onsite", "summary": "Fake summary: build and ship AI features.", "applicants": None}
    if "TASK: PACK" in prompt:
        comp = re.search(r"COMPANY: (.*)", prompt).group(1)
        role = re.search(r"ROLE: (.*)", prompt).group(1)
        return {"angle": "Built a multilingual RAG platform that won 1st place in a campus product challenge.",
                "subject_hook": "Built District IQ, 1st Place FarmwiseAI",
                "email_body": (f"Hi Hiring Team,\n\nI'm applying for the {role} role at {comp}. I'm an M.Sc. Data Science "
                               "student at Thiagarajar College of Engineering, Madurai, graduating in 2027.\n\nThe role asks for "
                               "work with LLMs and Python. I built District IQ, a multilingual RAG search platform with a "
                               "FastAPI backend, which won 1st place in the FarmwiseAI Campus Product Challenge. I also built "
                               "an OCR and RAG system during my ML internship at Aparajitha Corporate Services.\n\nMy resume is "
                               "attached. Could we set up a short call?"),
                "cover_note": "I built District IQ, a multilingual RAG platform with React and FastAPI.",
                "interview_prep": [{"q": "How did your RAG search handle Tamil queries?", "a": "Multilingual search over district data."}],
                "gaps": ["Docker"],
                "needs_info": ["expected stipend"] if "stipend expectation" in prompt.lower() else []}
    if "TASK: FOLLOWUP" in prompt:
        return {"body": "Hi,\n\nJust following up on my note from last week. Happy to share more if it helps.\n\nThanks,\nArjun"}
    if "TASK: REPLY" in prompt:
        return {"kind": "positive", "summary": "fake reply summary", "rounds": "not mentioned"}
    if "TASK: POSTS" in prompt:
        n = len(re.findall(r"^POST \d+ ", prompt, re.M))
        return {"posts": [{"post": 1, "opening": True, "jobs": [{
            "company": "Fake AI Labs", "title": "Machine Learning Intern", "location": "Chennai", "kind": "internship",
            "stipend": "Rs 15,000/month", "duration": "3 months", "email": "", "apply_url": "", "experience": "",
            "asks_fee": False, "details": "Build ML models in Python."}]}] if n else []}
    if "TASK: ALERT" in prompt:
        return {"jobs": []}
    if "TASK: APPLIED" in prompt:
        mail = prompt.split("SUBJECT:", 1)[-1].split("JOBS:", 1)[0].lower()
        return {"confirmation": "submitted" in mail, "job": 1, "why": "fake"}
    return {}


def ask_json(prompt, temperature=0.3, kind="fast"):
    """Send a prompt, get parsed JSON back. kind="fast" (scoring, alerts) or "quality" (packs).
    Uses GEMINI_API_KEY (free) first. When every model tried with it returns 429 quota/exceeded or 402, the rest
    of the run uses GEMINI_API_KEY_PAID (if set), capped at PAID_DAILY_CAP calls per day.
    Falls through to the next model on 503/429/402/404/timeout; raises LLMBudgetExceeded when the quota is gone
    on every model tried (and no paid key is left), the paid cap is hit, or after 4 failed calls in a row."""
    global _key_name
    if fake_mode():
        return _fake(prompt)
    global _oai_only
    if provider() in ("xai", "groq") or _oai_only:
        return _ask_oai(prompt, temperature)
    if _has_oai() and _gemini_resting():
        try:
            return _ask_oai(prompt, temperature)
        except LLMBudgetExceeded:  # Groq used up for today: back to Gemini at once
            log.info("Groq used up: back to Gemini")
            globals()["_gemini_pause_until"] = 1.0  # ends the pause on the next check
            _gemini_resting()
    if _has_oai():  # Gemini first; Grok/Groq takes over when Gemini is out of quota or busy
        try:
            return _ask_gemini(prompt, temperature, kind)
        except LLMBudgetExceeded as e:
            log.info("Gemini unavailable (%s): switching to %s for the rest of the run", e, "Groq" if
                     next(env(k) for k in _OAI_KEYS if env(k)).startswith("gsk_") else "Grok")
            _oai_only = True
            return _ask_oai(prompt, temperature)
        except (LLMBusy, RuntimeError) as e:  # Gemini overloaded / model gone: Groq answers for a while
            global _gemini_busy, _gemini_pause_until
            _gemini_busy += 1
            if _gemini_busy >= 2:  # busy twice: don't wait on Gemini's timeouts for every job
                log.info("Gemini busy (%s): using Groq for %d s, then Gemini again", e, GEMINI_PAUSE)
                _gemini_pause_until = time.time() + GEMINI_PAUSE
                _gemini_busy = 0
            return _ask_oai(prompt, temperature)
    return _ask_gemini(prompt, temperature, kind)


GEMINI_PAUSE = 180          # seconds on Groq after Gemini was busy twice
_gemini_pause_until = 0.0
_busy_only = set()          # (key name, model) set aside only because it was overloaded (5xx / timeout)


def _gemini_resting():
    """True while Gemini sits out after being busy. When the pause ends, models set aside only for being
    overloaded get another chance (models that are gone or out of quota stay out)."""
    global _gemini_pause_until
    if not _gemini_pause_until:
        return False
    if time.time() < _gemini_pause_until:
        return True
    _gemini_pause_until = 0.0
    for k, m in list(_busy_only):
        _bad[k].discard(m)
    _busy_only.clear()
    log.info("trying Gemini again")
    return False


def _ask_gemini(prompt, temperature, kind):
    global _key_name
    if _key_name == "free" and not env(_KEYS["free"]) and env(_KEYS["paid"]):
        _key_name = "paid"
    while True:
        if _key_name not in _announced:
            _announced.add(_key_name)
            log.info("key: %s", _key_name)
        try:
            try:
                return _ask(prompt, temperature, kind)
            except _QualityUnavailable:
                log.info("pack model: lite fallback")
                return _ask(prompt, temperature, "lite")
        except _KeyExhausted:
            if _key_name == "free" and env(_KEYS["paid"]):
                log.info("free key quota used up on every model tried, switching to the paid key")
                _key_name = "paid"
                continue
            log.info("Gemini daily quota reached; continuing next run")
            raise LLMBudgetExceeded(f"Gemini quota exceeded on every model tried ({_key_name} key)")


def _ask(prompt, temperature, kind):
    global _last, _calls, _fails_in_row
    cfg = CONFIG["llm"]
    if _calls >= cfg["max_calls_per_run"]:
        raise LLMBudgetExceeded()
    key = env(_KEYS[_key_name])
    if not key:
        raise RuntimeError(f"{_KEYS[_key_name]} secret is missing")
    models = _candidates(key, kind)[:_MODELS_PER_CALL]
    if not models:
        if any(k == _key_name for k, _ in _busy_only):  # only resting, not used up
            raise LLMBusy("every Gemini model is busy right now")
        raise LLMBudgetExceeded("no Gemini model left for this run")
    body = {"contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": temperature, "responseMimeType": "application/json"}}
    tried = quota = busy = missing = 0
    for model in models:
        if (model, kind) not in _announced:
            _announced.add((model, kind))
            log.info("Gemini model: %s (%s)", model, kind)
        tried += 1
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        for attempt in range(2):  # a second try on the same model only for unparseable output
            wait = cfg["min_seconds_between_calls"] - (time.time() - _last)
            if wait > 0:
                time.sleep(wait)
            if _key_name == "paid":
                if _paid_used() >= PAID_DAILY_CAP:
                    log.info("paid key: daily cap of %d calls reached; continuing tomorrow", PAID_DAILY_CAP)
                    raise LLMBudgetExceeded(f"paid key daily cap ({PAID_DAILY_CAP}) reached")
                _count_paid_call()
            _last = time.time()
            _calls += 1
            try:
                r = requests.post(url, params={"key": key}, json=body, timeout=_TIMEOUT)
            except requests.RequestException as e:
                log.warning("LLM %s network error: %s", model, _safe(e, key))
                _bad[_key_name].add(model)
                _busy_only.add((_key_name, model))
                busy += 1
                time.sleep(3)
                break
            if r.status_code != 200:
                log.warning("LLM %s %s: %s", model, r.status_code, _safe(r.text[:300], key))
                if r.status_code in (402, 404, 429, 500, 502, 503, 504):
                    _bad[_key_name].add(model)
                    per_minute = r.status_code == 429 and not re.search(r"PerDay", r.text)
                    if r.status_code >= 500 or per_minute:  # busy / per-minute limit: may answer again soon
                        _busy_only.add((_key_name, model))
                    if r.status_code == 402 or (r.status_code == 429 and not per_minute
                                                and re.search(r"quota|exceeded", r.text, re.I)):
                        quota += 1
                    if r.status_code in (500, 502, 503, 504) or per_minute:
                        busy += 1
                    if r.status_code == 404:
                        missing += 1
                    time.sleep(0 if r.status_code in (402, 404) else 3)
                    break
                _fails_in_row += 1
                raise RuntimeError(f"LLM HTTP {r.status_code}")
            try:
                text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
                res = json.loads(text)
                if isinstance(res, list) and res and isinstance(res[0], dict):
                    res = res[0]  # some models wrap the object in a list
            except (KeyError, IndexError, ValueError) as e:
                log.warning("LLM %s bad output (%s)", model, e)
                continue
            _fails_in_row = 0
            return res
    # every quality model failed with any mix of 503/timeout/404/quota-429 (all-quota on this key still switches keys)
    if kind == "quality" and tried and busy + missing + quota == tried and quota < tried:
        raise _QualityUnavailable()
    _fails_in_row += 1
    if tried and quota == tried:
        raise _KeyExhausted()
    if _fails_in_row >= 4:
        raise LLMBudgetExceeded("4 LLM calls in a row failed")
    if tried and busy == tried:
        raise LLMBusy(f"LLM busy on {', '.join(models)}")
    raise RuntimeError(f"LLM failed on {', '.join(models)}")
