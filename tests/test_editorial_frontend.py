"""T9：卡片显示 AI 评分、中文标题/摘要、分类推荐理由。"""
from __future__ import annotations

from datetime import datetime, timezone


def _item(**kw):
    now = datetime.now(timezone.utc)
    base = {"url": "https://e.com/1", "title": "GPT-5 released", "source_name": "OpenAI",
            "published_at": now, "fetched_at": now, "score": 70, "hot_score": 50,
            "title_zh": "GPT-5 发布", "summary_zh": "OpenAI 今日发布 GPT-5。",
            "attention": 85, "category": "ai-models", "selected": 1, "tags": ["模型发布"]}
    base.update(kw)
    return base


def _tl(client, monkeypatch, items):
    monkeypatch.setattr("app.main.db.get_timeline_days",
                        lambda *a, **k: ([("今天 · 12月10日 · 周四", items)], 1))


def test_card_uses_title_zh_and_summary_zh(client, monkeypatch):
    _tl(client, monkeypatch, [_item()])
    html = client.get("/timeline").text
    assert "GPT-5 发布" in html
    assert "OpenAI 今日发布 GPT-5。" in html


def test_card_shows_attention_in_pill(client, monkeypatch):
    _tl(client, monkeypatch, [_item()])
    html = client.get("/timeline").text
    assert '>85</span>' in html
    assert "AI 评分 85" in html


def test_card_pill_falls_back_to_hot_score_when_unanalyzed(client, monkeypatch):
    _tl(client, monkeypatch, [_item(attention=None, title_zh=None, summary_zh=None, selected=None)])
    html = client.get("/timeline").text
    assert ">50.0</span>" in html          # hot_score 50
    assert "AI 评分" not in html


def test_card_why_row_when_selected(client, monkeypatch):
    _tl(client, monkeypatch, [_item()])
    html = client.get("/timeline").text
    assert 'class="row-why"' in html
    assert "模型" in html and "85" in html    # 分类标签 + 分数


def test_card_no_why_row_when_not_selected(client, monkeypatch):
    _tl(client, monkeypatch, [_item(selected=0)])
    html = client.get("/timeline").text
    assert 'class="row-why"' not in html


def test_card_falls_back_to_title_cn(client, monkeypatch):
    _tl(client, monkeypatch, [_item(title_zh=None, title_cn="旧翻译", summary_zh=None, selected=0)])
    html = client.get("/timeline").text
    assert "旧翻译" in html


def test_card_falls_back_to_description_cn(client, monkeypatch):
    _tl(client, monkeypatch, [_item(summary_zh=None, description_cn="旧描述", selected=0)])
    html = client.get("/timeline").text
    assert "旧描述" in html


def test_card_shows_tags_when_selected(client, monkeypatch):
    _tl(client, monkeypatch, [_item()])
    html = client.get("/timeline").text
    assert "模型发布" in html
