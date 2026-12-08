"""热榜统一卡片版式回归（v0.6.2）。

v0.6.0 的 Lead/Runner/Row 三档在长标题下高度差 8 倍，用户反馈杂乱，v0.6.2 回到一种卡：
全部 `_item.html`，第 1 名只是 `.item.lead`（字号略大 + 「今日焦点」标签）。

只测 DOM 契约：每张卡都是 `.item[data-url][data-title][data-ts]` + `a.title` + `.star`，
分类徽标 / 已读 / 聊天 / 屏蔽 JS 全靠这些选择器。第 1 名同样是 `.item`，所以聊天选择器
`.item[data-url]` 天然覆盖，不再需要单独兼容 `.lead[data-url]`。
"""
from __future__ import annotations

from datetime import datetime, timezone

from app.main import PER_PAGE


def _mk(n, with_story=True):
    now = datetime.now(timezone.utc)
    out = []
    for i in range(n):
        it = {"url": f"https://e.com/{i}", "title": f"T{i}", "source_name": "S", "published_at": now,
              "fetched_at": now, "score": 70, "hot_score": 90 - i, "description_cn": f"描述 {i}。"}
        if with_story:
            it["_story"] = {"count": 3, "sources": ["A", "B"], "members": [
                {"url": f"https://e.com/{i}", "title": f"T{i}", "source_name": "S"},
                {"url": f"https://e.com/{i}-a", "title": f"T{i}", "source_name": "A"},
                {"url": f"https://e.com/{i}-b", "title": f"T{i}", "source_name": "B"}]}
        out.append(it)
    return out


def test_first_page_uniform_cards_with_one_lead(client, monkeypatch):
    items = _mk(PER_PAGE)
    monkeypatch.setattr("app.main.db.get_hot_stories", lambda *a, **k: (items, PER_PAGE))
    html = client.get("/hot").text
    assert html.count('class="item lead"') == 1           # 仅第 1 名带 lead
    assert html.count('class="item"') == PER_PAGE - 1     # 其余全是普通卡
    # 三档版式的痕迹必须全部消失
    for gone in ('class="lead"', 'class="runner"', 'hot-row', 'rc-meta', 'rc-src', 'class="runners"', 'lead-title'):
        assert gone not in html, gone
    assert html.count('<a class="title"') == PER_PAGE
    assert '今日焦点' in html and 'lead-tag' in html


def test_rank_1_to_20_all_present(client, monkeypatch):
    items = _mk(PER_PAGE)
    monkeypatch.setattr("app.main.db.get_hot_stories", lambda *a, **k: (items, PER_PAGE))
    html = client.get("/hot").text
    for r in range(1, PER_PAGE + 1):
        assert f'title="第 {r} 名">{r}</span>' in html, f"rank {r} missing"
    # 前三名用配色 class，其余 dim
    assert 'class="rank r1"' in html and 'class="rank r2"' in html and 'class="rank r3"' in html


def test_second_page_no_lead(client, monkeypatch):
    items = _mk(PER_PAGE)
    monkeypatch.setattr("app.main.db.get_hot_stories", lambda *a, **k: (items, PER_PAGE * 2))
    html = client.get("/hot?page=2").text
    assert 'class="item lead"' not in html
    assert '今日焦点' not in html
    assert 'title="第 21 名">21</span>' in html     # 名次跨页连续


def test_badge_rendered_on_card(client, monkeypatch):
    items = _mk(12)
    monkeypatch.setattr("app.main.db.get_hot_stories", lambda *a, **k: (items, 12))
    html = client.get("/hot").text
    assert 'class="badge-hot">爆<' in html       # items[0] tier=hot 且 count≥2


def test_every_card_keeps_dom_contract(client, monkeypatch):
    items = _mk(PER_PAGE)
    monkeypatch.setattr("app.main.db.get_hot_stories", lambda *a, **k: (items, PER_PAGE))
    html = client.get("/hot").text
    for needle in ('data-title="T4"', 'data-ts=', 'class="star"', 'class="sum-btn"',
                   'class="discuss-btn"', 'class="block-btn"', 'class="story-members"'):
        assert needle in html, needle
    # 屏蔽/各源报道覆盖全部 20 张卡（v0.6.1 之后 lead 也带）
    assert html.count('class="block-btn"') == PER_PAGE
    assert html.count('class="story-members"') == PER_PAGE


def test_chat_page_context_order(client, monkeypatch):
    """聊天取前 10 个 `.item[data-url]`：DOM 序 = 名次序，第 1 名也是 .item 不再漏。"""
    items = _mk(PER_PAGE)
    monkeypatch.setattr("app.main.db.get_hot_stories", lambda *a, **k: (items, PER_PAGE))
    html = client.get("/hot").text
    import re
    order = re.findall(r'<div class="item[^"]*"[^>]*data-url="https://e\.com/(\d+)"', html)[:10]
    assert order == [str(i) for i in range(10)]


def test_chat_selector_static_contract():
    """`_chat_widget.html` 的选择器必须含 `.item[data-url]`（lead 已是 .item）。"""
    from pathlib import Path
    src = (Path(__file__).resolve().parents[1] / "templates" / "_chat_widget.html").read_text(encoding="utf-8")
    assert ".item[data-url]" in src
