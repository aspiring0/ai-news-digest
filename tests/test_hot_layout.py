"""热榜三档版式回归：Lead（1）/ Runner（2）/ Row（7）+ 爆/新/发酵中徽章。

只测 DOM 契约，不测像素。Runner/Row 卡片仍是 `.item[data-url][data-title][data-ts]`，
内部必须有 `a.title` 与 `.star`——分类徽章 JS 与已读追踪 JS 依赖这两个选择器。
另外锁住聊天 page_context 的选择器：第 1 名是 `<section class="lead" data-url>`
而不是 `.item`，`_chat_widget.html` 的 `getPageContext` 必须两个都选，否则 rank 1
丢失、编号整体错位。
"""
from __future__ import annotations

import re
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

from app.main import PER_PAGE

# 与 _chat_widget.html:getPageContext 的选择器保持同步（静态契约测试会校验）
_CHAT_SELECTOR = ".lead[data-url], .item[data-url]"


def _mk(n):
    now = datetime.now(timezone.utc)
    return [{"url": f"https://e.com/{i}", "title": f"T{i}", "source_name": "S", "published_at": now,
             "fetched_at": now, "score": 70, "hot_score": 90 - i,
             "_story": {"count": 3, "sources": ["A", "B"], "members": []}} for i in range(n)]


class _ChatPageNodes(HTMLParser):
    """复刻 getPageContext：按文档序收集 `.lead[data-url]` 与 `.item[data-url]`。

    不能只扫 `data-url=` 字符串——Lead 只有 `class="lead"`（刻意不带 `.item`，
    否则 `.item` 的卡片 padding/border/hover 会破坏 hero 布局），若聊天选择器漏了
    `.lead`，字符串扫描仍会把 lead 算进第 1 条，从而掩盖 regression。
    """

    def __init__(self):
        super().__init__()
        self.selected = []      # chat 取前 10 条
        self.lead_urls = []
        self.item_urls = []

    def handle_starttag(self, tag, attrs):
        d = dict(attrs)
        url = d.get("data-url")
        if not url:
            return
        classes = (d.get("class") or "").split()
        if "lead" in classes:
            self.lead_urls.append(url)
        elif "item" in classes:
            self.item_urls.append(url)
        else:
            return
        self.selected.append(url)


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
    items = _mk(PER_PAGE)
    monkeypatch.setattr("app.main.db.get_hot_stories", lambda *a, **k: (items, PER_PAGE))
    html = client.get("/hot").text
    assert 'data-title="T4"' in html and 'data-ts=' in html
    assert 'class="star"' in html

    # 1) 紧凑档不得带汇总/讨论按钮：只有 items[10:] 的 PER_PAGE-10 张 _item.html 卡有
    for forbidden in ("sum-btn", "discuss-btn"):
        assert html.count(f'class="{forbidden}"') == PER_PAGE - 10, forbidden
    # v0.6.1：屏蔽按钮覆盖 2–20 名（紧凑卡也带）；Lead 是 section.lead 不在 .item 体系，不带
    assert html.count('class="block-btn"') == PER_PAGE - 1
    # v0.6.1：多源故事的 2–20 名卡都带「各源报道」折叠区（_mk 的 count=3 ≥ 2）
    assert html.count('class="story-members"') == PER_PAGE - 1

    # 2) 聊天契约：按 getPageContext 的选择器取前 10 条，DOM 序必须是名次序 0..9
    parser = _ChatPageNodes()
    parser.feed(html)
    assert parser.lead_urls == ["https://e.com/0"], "rank 1 必须是带 data-url 的 .lead"
    assert parser.selected[:10] == [f"https://e.com/{i}" for i in range(10)]
    # 第 1 名之后紧接的 .item 是 rank 1（0-based index 1），编号由 chat 按文档序发
    assert parser.item_urls[:9] == [f"https://e.com/{i}" for i in range(1, 10)]
    # 兜底：老的“全 data-url 扫描”顺序也仍成立（Lead 在文档最前）
    assert re.findall(r'data-url="https://e.com/(\d+)"', html)[:10] == [str(i) for i in range(10)]


def test_compact_cards_have_rank_and_source(client, monkeypatch):
    """Runner（2–3 名）与 Row（4–10 名）必须带名次；Row 还带「来源 + 描述一行」。

    spec §5.2 版式：Runner `NO.02/NO.03`、Row `NO.04 标题 · 来源 · 描述一行`。
    名次由 hot.html 的循环位置算：runner #1 = 第 2 名，row #1 = 第 4 名。
    """
    now = datetime.now(timezone.utc)
    items = [{"url": f"https://e.com/{i}", "title": f"T{i}", "source_name": f"S{i}",
              "description_cn": f"第{i}条的中文描述，用来验证行内描述列。" * 3,
              "published_at": now, "fetched_at": now, "score": 70, "hot_score": 90 - i,
              "_story": {"count": 3, "sources": ["A", "B"], "members": []}} for i in range(12)]
    monkeypatch.setattr("app.main.db.get_hot_stories", lambda *a, **k: (items, 12))
    html = client.get("/hot").text

    # 名次：runner 2/3 名用 r2/r3（前三名配色），row 4–10 名用 dim
    compact = html.split('<div class="runners">', 1)[1].split('<div class="pager">', 1)[0]
    assert 'class="rank r2" title="第 2 名">2</span>' in compact
    assert 'class="rank r3" title="第 3 名">3</span>' in compact
    # 7 张 Row（4–10 名）+ items[10:] 的 2 张普通卡（11/12 名也是 dim）
    assert compact.count('class="rank dim"') == 9
    for n in range(4, 11):
        assert f'class="rank dim" title="第 {n} 名">{n}</span>' in compact

    # Row 卡片：来源名 + 描述一行（描述带 ellipsis 的 title 原文）
    row = compact.split('data-title="T3"', 1)[1].split('<div class="item', 1)[0]
    assert 'class="rc-src">S3<' in row
    assert 'class="rc-desc"' in row and "第3条的中文描述" in row
    # Runner 仍保留 2 行描述，但不带 rc-src（紧凑双列放不下）
    runner = compact.split('data-title="T1"', 1)[1].split('<div class="item', 1)[0]
    assert 'class="rc-desc"' in runner and 'rc-src' not in runner


def test_lead_row_why_visible(client, monkeypatch):
    """Lead 是 `<section class="lead">` 而不是 `.item`，不在「未读才展开 row-why」的
    JS 循环里（`_base.html` 只遍历 `.item[data-url]`）。所以 `.row-why` 的全局
    `display:none` 必须由 `.lead .row-why` 覆盖回来，否则 hero 的推荐理由行对所有
    用户状态都不可见（元素在 HTML 里，但永远不显示）。"""
    items = _mk(PER_PAGE)
    monkeypatch.setattr("app.main.db.get_hot_stories", lambda *a, **k: (items, PER_PAGE))
    html = client.get("/hot").text
    lead_block = html.split('class="lead"', 1)[1].split("</section>", 1)[0]
    assert 'class="row-why"' in lead_block, "Lead 内应有推荐理由行（why_text 有素材时）"
    assert "3 家报道" in lead_block, "Lead 的理由行要带真实文案"
    assert ".lead .row-why{ display:flex; }" in html, \
        "CSS 必须把 Lead 的理由行显出来——.item 的已读/未读循环管不到 .lead"


def test_chat_page_context_selector_covers_lead():
    """静态契约：getPageContext 必须同时选 .lead[data-url] 与 .item[data-url]，
    标题查找要回退到 .lead-title——否则三档版式下 rank 1 丢失且编号错位。"""
    src = (Path(__file__).resolve().parents[1] / "templates" / "_chat_widget.html").read_text(encoding="utf-8")
    assert _CHAT_SELECTOR in src
    assert ".title, .lead-title" in src
