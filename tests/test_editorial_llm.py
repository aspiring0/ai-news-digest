"""LLM 客户端：围栏剥离、1301 refused、5xx 重试、无 provider、日调用计数。"""
from unittest import mock

from app.editorial import llm


def test_strip_fence_json_block():
    assert llm.strip_fence('```json\n{"a":1}\n```') == '{"a":1}'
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
    monkeypatch.setattr("app.editorial.llm._post", mock.Mock(side_effect=[bad, good]))
    r = llm.call_text("sys", "user", temperature=0.2, max_tokens=100)
    assert r.text.startswith("title_zh:") and r.error is None


def test_call_text_no_provider(monkeypatch):
    monkeypatch.setattr("app.providers.get_default", lambda: None)
    r = llm.call_text("s", "u", temperature=0, max_tokens=10)
    assert r.text == "" and r.error == "no_provider"


def test_calls_today_reads_meta(clean_db):
    clean_db.set_meta("editorial_calls_today", "5")
    assert llm._calls_today() == 5
