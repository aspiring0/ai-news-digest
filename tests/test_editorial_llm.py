"""LLM 客户端：围栏剥离、1301 refused、5xx 重试、无 provider、日调用计数。"""
from unittest import mock

from app.editorial import llm


def test_strip_fence_json_block():
    assert llm.strip_fence('```json\n{"a":1}\n```') == '{"a":1}'
    # GLM 偶尔吐大写 JSON（review Minor #3：IGNORECASE）
    assert llm.strip_fence('```JSON\n{"a":1}\n```') == '{"a":1}'
    assert llm.strip_fence('```\n{"a":1}\n```') == '{"a":1}'
    assert llm.strip_fence('{"a":1}') == '{"a":1}'


def test_call_json_parses_fenced_response(monkeypatch):
    monkeypatch.setattr("app.editorial.llm._post", mock.Mock(return_value=mock.Mock(
        status_code=200, json=lambda: {"choices": [{"message": {"content": '```json\n{"attentionScore": 42}\n```'}}]})))
    r = llm.call_json("sys", "user", temperature=0.2, max_tokens=100)
    assert r.data == {"attentionScore": 42} and not r.refused


def test_call_json_refused_on_1301(monkeypatch):
    resp = mock.Mock(status_code=400)
    resp.json.return_value = {"error": {"code": "1301", "message": "content filter"}}
    monkeypatch.setattr("app.editorial.llm._post", mock.Mock(return_value=resp))
    r = llm.call_json("sys", "user", temperature=0.2, max_tokens=100)
    assert r.refused and r.data is None


def test_call_text_retries_once_on_500(monkeypatch):
    bad = mock.Mock(status_code=500); bad.json.return_value = {}
    good = mock.Mock(status_code=200); good.json.return_value = {"choices": [{"message": {"content": "title_zh: 标题\nsummary_zh: 摘要"}}]}
    post = mock.Mock(side_effect=[bad, good])
    monkeypatch.setattr("app.editorial.llm._post", post)
    r = llm.call_text("sys", "user", temperature=0.2, max_tokens=100)
    assert r.text.startswith("title_zh:") and r.error is None
    assert post.call_count == 2  # 恰好重试 1 次（Minor #9）


def test_call_text_no_provider(monkeypatch):
    monkeypatch.setattr("app.providers.get_default", lambda: None)
    r = llm.call_text("s", "u", temperature=0, max_tokens=10)
    assert r.text == "" and r.error == "no_provider"


def test_calls_today_reads_meta(clean_db):
    # 日期必须是「今天」，否则按日切归零（见 test_calls_today_zero_after_date_rollover）
    clean_db.set_meta("editorial_calls_date", llm._today_str())
    clean_db.set_meta("editorial_calls_today", "5")
    assert llm._calls_today() == 5


def test_calls_today_zero_after_date_rollover(clean_db):
    # Important #1：昨天用满 99 次，今天必须读成 0 —— 否则 T7 的 cap 会让流水线永久停摆
    clean_db.set_meta("editorial_calls_date", "1999-01-01")
    clean_db.set_meta("editorial_calls_today", "99")
    assert llm._calls_today() == 0


def test_call_text_5xx_exhausted_makes_exactly_two_attempts(monkeypatch):
    bad = mock.Mock(status_code=503); bad.json.return_value = {}
    post = mock.Mock(return_value=bad)
    monkeypatch.setattr("app.editorial.llm._post", post)
    r = llm.call_text("sys", "user", temperature=0.2, max_tokens=100)
    assert r.text == "" and r.error == "http_503"
    assert post.call_count == 2  # 重试 1 次后放弃


def test_call_text_4xx_does_not_retry(monkeypatch):
    bad = mock.Mock(status_code=401); bad.json.return_value = {"error": "bad key"}
    post = mock.Mock(return_value=bad)
    monkeypatch.setattr("app.editorial.llm._post", post)
    r = llm.call_text("sys", "user", temperature=0.2, max_tokens=100)
    assert r.text == "" and r.error == "http_401" and not r.refused
    assert post.call_count == 1  # 4xx 重试无意义，只调一次


def test_count_call_resets_on_date_rollover(clean_db):
    clean_db.set_meta("editorial_calls_date", "1999-01-01")
    clean_db.set_meta("editorial_calls_today", "99")
    llm._count_call()
    assert llm._calls_today() == 1
    assert clean_db.get_meta("editorial_calls_date") == llm._today_str()
    llm._count_call()
    assert llm._calls_today() == 2
