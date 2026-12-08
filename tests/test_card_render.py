"""卡片渲染：Jinja 注册 + 热度胶囊 / 多源头像堆叠 / 推荐理由行（页面级渲染断言）。

断言对象是 /hot /timeline 的真实响应 HTML，不是 mock 调用记录——DOM 契约
（data-url/data-title、.row-main、a.title、.row-sub、.block-btn）一旦被破坏，
_base.html 里的分类 badge / GitHub 快捷操作 / ✕ 屏蔽 / 新内容横幅会静默失效。
"""
from __future__ import annotations

from datetime import datetime, timezone

from app.main import templates


def test_jinja_registrations():
    assert "source_color" in templates.env.filters
    assert "why_text" in templates.env.globals and "badge" in templates.env.globals


def test_card_has_heat_tier_and_why(client, monkeypatch):
    now = datetime.now(timezone.utc)
    items = [
        {"url": "https://e.com/1", "title": "T1", "title_cn": "中一", "source_name": "S",
         "published_at": now, "fetched_at": now, "score": 70, "hot_score": 65,
         "description_cn": "这是描述。", "_story": {"count": 3, "sources": ["A", "B", "C"],
         "members": [{"url": "https://e.com/m", "title": "m", "source_name": "A"}]}},
    ]
    # /hot 走故事级热榜 db.get_hot_stories（v0.5 起，含多源合并与画像排序），
    # 不是 db.get_hot——patched 的函数必须是路由真正调用的那个。
    monkeypatch.setattr("app.main.db.get_hot_stories", lambda *a, **k: (items, 1))
    html = client.get("/hot").text
    assert 'class="score heat-' in html
    assert 'class="faces"' in html
    assert 'class="row-why"' in html and "3 家报道" in html


def test_card_without_story_has_no_faces(client, monkeypatch):
    now = datetime.now(timezone.utc)
    items = [{"url": "https://e.com/2", "title": "T2", "source_name": "S", "published_at": now,
              "fetched_at": now, "score": 60, "hot_score": 50, "description_cn": "描述。"}]
    monkeypatch.setattr("app.main.db.get_timeline", lambda *a, **k: (items, 1))
    html = client.get("/timeline").text
    assert 'class="faces"' not in html
    assert 'class="row-why"' in html          # 无 _story 退化为描述


def test_dom_constraints_preserved(client, monkeypatch):
    now = datetime.now(timezone.utc)
    # 带 description_cn 才有推荐理由行——本用例要断言 row-why 内部不含 time.rel
    items = [{"url": "https://e.com/3", "title": "T3", "source_name": "S", "published_at": now,
              "fetched_at": now, "score": 60, "hot_score": 50, "description_cn": "描述。"}]
    monkeypatch.setattr("app.main.db.get_timeline", lambda *a, **k: (items, 1))
    html = client.get("/timeline").text
    for needle in ('data-url="https://e.com/3"', 'data-title="T3"', 'class="row-main"',
                   '<a class="title"', 'class="row-sub"', 'class="block-btn"'):
        assert needle in html, needle
    assert '<time class="rel"' not in html.split('class="row-why"')[1].split('</div>')[0]  # row-why 内无 time.rel
