"""卡片渲染：Jinja 注册 + 热度胶囊 / 多源头像堆叠 / 推荐理由行（页面级渲染断言）。

断言对象是 /hot /timeline 的真实响应 HTML，不是 mock 调用记录——DOM 契约
（data-url/data-title、.row-main、a.title、.row-sub、.block-btn）一旦被破坏，
_base.html 里的分类 badge / GitHub 快捷操作 / ✕ 屏蔽 / 新内容横幅会静默失效。
"""
from __future__ import annotations

from datetime import datetime, timezone

from app.heat import source_color
from app.main import templates


def test_jinja_registrations():
    assert "source_color" in templates.env.filters
    assert "why_text" in templates.env.globals and "badge" in templates.env.globals


def _story(source_names):
    """按生产形状造 `_story`：count = len(members)，sources 与 members 一一对应
    （`app/db.py:431-436` 就是这么写的，测试夹具不能造现实中不存在的形状）。"""
    return {
        "count": len(source_names),
        "sources": list(source_names),
        "members": [
            {"url": f"https://e.com/m{i}", "title": f"m{i}", "source_name": name}
            for i, name in enumerate(source_names)
        ],
    }


def test_card_has_heat_tier_and_why(client, monkeypatch):
    now = datetime.now(timezone.utc)
    items = [
        {"url": "https://e.com/1", "title": "T1", "title_cn": "中一", "source_name": "S",
         "published_at": now, "fetched_at": now, "score": 70, "hot_score": 65,
         "description_cn": "这是描述。", "_story": _story(["A", "B", "C"])},
    ]
    # /hot 走故事级热榜 db.get_hot_stories（v0.5 起，含多源合并与画像排序），
    # 不是 db.get_hot——patched 的函数必须是路由真正调用的那个。
    monkeypatch.setattr("app.main.db.get_hot_stories", lambda *a, **k: (items, 1))
    html = client.get("/hot").text
    assert 'class="score heat-warm"' in html   # 页内仅 1 条（< TIER_MIN_ITEMS）→ 全 warm
    assert 'class="faces"' in html
    assert 'class="row-why"' in html and "3 家报道" in html


def test_faces_cap_at_five_and_overflow_marker(client, monkeypatch):
    """7 源故事：头像最多 5 个（第 6 个起折叠为 +N），颜色走 source_color 滤镜。"""
    now = datetime.now(timezone.utc)
    items = [{"url": "https://e.com/7", "title": "T7", "source_name": "S",
              "published_at": now, "fetched_at": now, "score": 60, "hot_score": 50,
              "_story": _story([f"S{i}" for i in range(7)])}]
    # /timeline 自 v0.6 起按北京日分桶（一页 3 天）：单桶包住这些条目即可
    monkeypatch.setattr("app.main.db.get_timeline_days",
                        lambda *a, **k: ([("今天 · 12月8日 · 周二", items)], 1))
    html = client.get("/timeline").text
    assert 'class="faces"' in html
    assert html.count('<span style="background:hsl(') == 5, "头像数应封顶 5"
    assert '<i>+2</i>' in html, "7 源应折叠出 +2"
    # source_color 滤镜真的参与了渲染（不是仅注册）：首个头像色 = S0 的确定性色标
    assert f'<span style="background:{source_color("S0")}"' in html
    assert f'<span style="background:{source_color("S4")}"' in html
    assert f'<span style="background:{source_color("S5")}"' not in html, "第 6 个起不渲染头像"


def test_score_falls_back_to_cool_without_heat_tier(client, monkeypatch):
    """收藏页（不调 assign_heat_tier）：有 hot_score 但无 heat_tier → heat-cool 回退。"""
    now = datetime.now(timezone.utc)
    items = [{"url": "https://e.com/8", "title": "T8", "source_name": "S",
              "published_at": now, "fetched_at": now, "score": 60, "hot_score": 50,
              "bookmarked": True}]
    monkeypatch.setattr("app.main.db.get_bookmarks", lambda *a, **k: items)
    html = client.get("/bookmarks").text
    assert 'class="score heat-cool"' in html


def test_card_without_story_has_no_faces_and_no_why(client, monkeypatch):
    """v0.6.1：单源卡不再有推荐理由行（旧行为是把描述首句复制一遍）。"""
    now = datetime.now(timezone.utc)
    items = [{"url": "https://e.com/2", "title": "T2", "source_name": "S", "published_at": now,
              "fetched_at": now, "score": 60, "hot_score": 50, "description_cn": "描述。"}]
    monkeypatch.setattr("app.main.db.get_timeline_days",
                        lambda *a, **k: ([("今天 · 12月8日 · 周二", items)], 1))
    html = client.get("/timeline").text
    assert 'class="faces"' not in html
    assert 'class="row-why"' not in html     # 单源：有描述也不重复显示


def _story_item(url, title):
    now = datetime.now(timezone.utc)
    return {"url": url, "title": title, "source_name": "S", "published_at": now,
            "fetched_at": now, "score": 60, "hot_score": 50, "description_cn": "描述。",
            "_story": {"count": 3, "sources": ["S", "A", "B"],
                       "members": [{"url": url, "title": title, "source_name": "S"},
                                   {"url": url + "/a", "title": title, "source_name": "A"},
                                   {"url": url + "/b", "title": title, "source_name": "B"}]}}


def test_dom_constraints_preserved(client, monkeypatch):
    # 多源 fixture 才会渲染 row-why——本用例要断言 row-why 内部不含 time.rel
    items = [_story_item("https://e.com/3", "T3")]
    monkeypatch.setattr("app.main.db.get_timeline_days",
                        lambda *a, **k: ([("今天 · 12月8日 · 周二", items)], 1))
    html = client.get("/timeline").text
    for needle in ('data-url="https://e.com/3"', 'data-title="T3"', 'data-ts="',
                   'class="row-main"', '<a class="title"', 'class="row-sub"',
                   'class="star"', 'class="sum-btn"', 'class="discuss-btn"', 'class="block-btn"',
                   'class="row-why"'):
        assert needle in html, needle
    assert '<time class="rel"' not in html.split('class="row-why"')[1].split('</div>')[0]  # row-why 内无 time.rel
