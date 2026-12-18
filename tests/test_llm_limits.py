"""AI calls: a model whose daily allowance is used up is skipped at once; a busy Gemini comes back after a pause."""
import json

from hunter import llm


class Resp:
    def __init__(self, code, body, headers=None):
        self.status_code, self._body, self.headers = code, body, headers or {}
        self.text = body if isinstance(body, str) else json.dumps(body)

    def json(self):
        return self._body


def _setup(monkeypatch, keys):
    llm.reset_run()
    monkeypatch.setattr(llm, "fake_mode", lambda: False)
    monkeypatch.setattr(llm, "env", lambda k, d="": keys.get(k, d))
    monkeypatch.setitem(llm.CONFIG["llm"], "chat_seconds_between_calls", 0)
    monkeypatch.setitem(llm.CONFIG["llm"], "min_seconds_between_calls", 0)
    slept = []
    monkeypatch.setattr(llm.time, "sleep", lambda s: slept.append(s))
    return slept


def test_groq_daily_limit_moves_to_next_model_without_waiting(monkeypatch):
    slept = _setup(monkeypatch, {"GROQ_API_KEY": "gsk_x"})
    llm._oai.update(base="https://api.groq.com/openai/v1", key="gsk_x", models=["big", "small"])
    calls = []

    def post(url, **kw):
        calls.append(kw["json"]["model"])
        if kw["json"]["model"] == "big":
            return Resp(429, "Rate limit reached for model `big` on tokens per day (TPD): Limit 200000",
                        {"retry-after": "1548"})
        return Resp(200, {"choices": [{"message": {"content": '{"ok": 1}'}}]})
    monkeypatch.setattr(llm.requests, "post", post)
    assert llm.ask_json("x") == {"ok": 1}
    assert calls == ["big", "small"] and not any(s >= 8 for s in slept)
    assert llm.ask_json("y") == {"ok": 1} and calls[-1] == "small"  # 'big' not asked again this run


def test_groq_all_used_up_is_a_budget_stop(monkeypatch):
    _setup(monkeypatch, {"GROQ_API_KEY": "gsk_x"})
    llm._oai.update(base="https://api.groq.com/openai/v1", key="gsk_x", models=["a", "b"])
    monkeypatch.setattr(llm.requests, "post", lambda url, **kw: Resp(429, "requests per day (RPD)", {"retry-after": "900"}))
    try:
        llm.ask_json("x")
        assert False
    except llm.LLMBudgetExceeded:
        pass


def test_busy_gemini_rests_then_is_tried_again(monkeypatch):
    _setup(monkeypatch, {"GEMINI_API_KEY": "g", "GROQ_API_KEY": "gsk_x"})
    llm._models["free"] = ["gemini-9-flash-lite"]
    llm._oai.update(base="https://api.groq.com/openai/v1", key="gsk_x", models=["q"])
    clock = [1000.0]
    monkeypatch.setattr(llm.time, "time", lambda: clock[0])
    gemini_up = [False]
    who = []

    def post(url, **kw):
        if "groq" in url:
            who.append("groq")
            return Resp(200, {"choices": [{"message": {"content": '{"by": "groq"}'}}]})
        who.append("gemini")
        if not gemini_up[0]:
            return Resp(503, {"error": {"message": "high demand"}})
        return Resp(200, {"candidates": [{"content": {"parts": [{"text": '{"by": "gemini"}'}]}}]})
    monkeypatch.setattr(llm.requests, "post", post)
    assert llm.ask_json("1")["by"] == "groq"
    assert llm.ask_json("2")["by"] == "groq"  # busy twice: Gemini rests
    who.clear()
    assert llm.ask_json("3")["by"] == "groq" and who == ["groq"]  # resting: not even asked
    gemini_up[0] = True
    clock[0] += llm.GEMINI_PAUSE + 1
    assert llm.ask_json("4")["by"] == "gemini"  # back after the pause


def test_gemini_per_minute_limit_is_not_a_used_up_day(monkeypatch):
    _setup(monkeypatch, {"GEMINI_API_KEY": "g"})
    llm._models["free"] = ["gemini-9-flash-lite"]
    monkeypatch.setattr(llm.requests, "post", lambda url, **kw: Resp(
        429, '{"error": {"message": "You exceeded your current quota", "details": [{"quotaId": '
             '"GenerateRequestsPerMinutePerProjectPerModel-FreeTier"}]}}'))
    try:
        llm.ask_json("x")
    except llm.LLMBudgetExceeded:
        assert False, "a per-minute limit must not end the day's AI use"
    except (llm.LLMBusy, RuntimeError):
        pass
    assert ("free", "gemini-9-flash-lite") in llm._busy_only


def test_bigger_batches_on_gemini_than_on_groq(monkeypatch):
    _setup(monkeypatch, {"GEMINI_API_KEY": "g", "GROQ_API_KEY": "gsk_x"})
    assert llm.batch_size(6) == 12
    llm._gemini_pause_until = llm.time.time() + 60
    assert llm.batch_size(6) == 5
    llm.reset_run()
