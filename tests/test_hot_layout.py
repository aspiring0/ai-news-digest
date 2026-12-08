"""热榜三档版式回归：Lead（1）/ Runner（2）/ Row（7）+ 爆/新/发酵中徽章。

只测 DOM 契约，不测像素。Runner/Row 卡片仍是 `.item[data-url][data-title][data-ts]`，
内部必须有 `a.title` 与 `.star`——分类徽章 JS 与已读追踪 JS 依赖这两个选择器。
"""
from __future__ import annotations

import re
from datetime import datetime, timezone

from app.main import PER_PAGE


def _mk(n):
    now = datetime.now(timezone.utc)
    return [{"url": f"https://e.com/{i}", "title": f"T{i}", "source_name": "S", "published_at": now,
             "fetched_at": now, "score": 70, "hot_score": 90 - i,
             "_story": {"count": 3, "sources": ["A", "B"], "members": []}} for i in range(n)]


def test_first_page_three_tiers(client, monkeypatch):
    items = _mk(PER_PAGE)
    monkeypatch.setattr("app.main.db.get_hot_stories", lambda *a, **k: (items, PER_PAGE))
    html = client.get("/hot").text
    assert html.count('class="lead"') == 1
    # 外层必须是 .item（JS 依赖 .item[data-title]/[data-url]），故 class 为 "item runner"
    assert html.count('class="item runner"') == 2
    assert html.count('class="item hot-row"') == 7
    # 第 1 名 URL 在 lead 出现后，不再以 .item 出现第二次
    assert html.count('data-url="https://e.com/0"') == 1


def test_second_page_no_lead(client, monkeypatch):
    items = _mk(PER_PAGE)
    monkeypatch.setattr("app.main.db.get_hot_stories", lambda *a, **k: (items, PER_PAGE * 2))
    html = client.get("/hot?page=2").text
    assert 'class="lead"' not in html and 'class="runner"' not in html
    assert html.count('<a class="title"') == PER_PAGE


def test_badge_rendered(client, monkeypatch):
    items = _mk(12)
    monkeypatch.setattr("app.main.db.get_hot_stories", lambda *a, **k: (items, 12))
    html = client.get("/hot").text
    assert 'class="badge-hot">爆<' in html          # items[0] tier=hot 且 count≥2


def test_compact_rows_keep_dom_contract(client, monkeypatch):
    items = _mk(12)
    monkeypatch.setattr("app.main.db.get_hot_stories", lambda *a, **k: (items, 12))
    html = client.get("/hot").text
    assert 'data-title="T4"' in html and 'data-ts=' in html
    assert 'class="star"' in html
    # 聊天取前 10 个 .item .title，DOM 序必须是名次序
    order = re.findall(r'data-url="https://e.com/(\d+)"', html)[:10]
    assert order == [str(i) for i in range(10)]
