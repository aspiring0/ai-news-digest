"""时间线页面：服务端按日分桶渲染（`.day` / `.day-header` / `.day-body`）与按日分页文案。

页面级断言，不打网络：`db.get_timeline_days` 被 monkeypatch 成固定桶，
验证模板契约（日期头数量、日条数、条目落在 day-body 内）与分页器按「天」而非「条」。
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path


def test_timeline_renders_day_headers_not_client_heads(client, monkeypatch):
    days = [("今天 · 12月8日 · 周二", [{"url": "https://e.com/1", "title": "T", "source_name": "S",
              "published_at": datetime.now(timezone.utc), "fetched_at": datetime.now(timezone.utc),
              "score": 60, "hot_score": 50}]),
            ("昨天 · 12月7日 · 周一", [])]
    monkeypatch.setattr("app.main.db.get_timeline_days", lambda *a, **k: (days, 5))
    html = client.get("/timeline").text
    assert html.count('class="day-header"') == 2
    assert 'class="date-head"' not in html and "日期分组头" not in html   # 客户端脚本已删
    assert "更早 3 天" in html                                            # 按日分页文案


def test_timeline_page2_and_last(client, monkeypatch):
    monkeypatch.setattr("app.main.db.get_timeline_days", lambda *a, **k: ([], 4))
    html = client.get("/timeline?page=2").text
    assert "更近 3 天" in html
    assert "更早 3 天" not in html                                         # 第 2 页已是末页(4天/3=2页)


def test_day_header_count_and_items_inside_body(client, monkeypatch):
    it = {"url": "https://e.com/1", "title": "T", "source_name": "S",
          "published_at": datetime.now(timezone.utc), "fetched_at": datetime.now(timezone.utc),
          "score": 60, "hot_score": 50}
    monkeypatch.setattr("app.main.db.get_timeline_days", lambda *a, **k: ([("12月8日 · 周二", [it])], 1))
    html = client.get("/timeline").text
    assert "12月8日 · 周二 · 1 条" in html
    assert html.index('class="day-body"') < html.index('data-url="https://e.com/1"')


def _day_items(day, scores, hour):
    """某一天的条目：timezone-aware 发布时间（北京日与 UTC 日可能不同，故显式给 hour）。"""
    return [{"url": f"https://e.com/{day}/{s}", "title": f"T{day}-{s}", "source_name": "S",
             "published_at": datetime(2026, 12, day, hour, 0, tzinfo=timezone.utc),
             "fetched_at": datetime(2026, 12, day, hour, 0, tzinfo=timezone.utc),
             "score": 60, "hot_score": s} for s in scores]


def test_heat_tier_is_per_page_not_per_day(client, monkeypatch):
    """分档口径是「整页」而不是「每天」：2 天 × 6 条 = 12 条 > TIER_MIN_ITEMS。

    按页算 → top 10% of 12 = 2 条 hot（heat-hot 必须出现）；
    按天算 → 每天只有 6 条 < 10，全部 warm，页面上一个 heat-hot 都没有。
    """
    days = [("今天 · 12月8日 · 周二", _day_items(8, [90, 88, 86, 84, 82, 80], 3)),
            ("昨天 · 12月7日 · 周一", _day_items(7, [78, 76, 74, 72, 70, 68], 3))]
    monkeypatch.setattr("app.main.db.get_timeline_days", lambda *a, **k: (days, 2))
    html = client.get("/timeline").text
    # 数 class 而不是裸字符串：_base.html 的 CSS 里也有 .score.heat-hot
    assert html.count('class="score heat-hot"') == 2


def test_day_section_key_is_iso_date(client, monkeypatch):
    """折叠状态按 ISO 日期存：显示标签里有「今天/昨天」，不能当 localStorage 键。"""
    its = _day_items(7, [50], 2)          # UTC 12-07 02:00 = 北京 12-07 10:00
    monkeypatch.setattr("app.main.db.get_timeline_days", lambda *a, **k: ([("昨天 · 12月7日 · 周一", its)], 1))
    html = client.get("/timeline").text
    assert 'data-day="2026-12-07"' in html
    assert 'data-day="昨天' not in html


def test_day_section_keeps_human_label_for_sync(client, monkeypatch):
    """syncDayGroups() 重写日期头后仍要显示人话：ISO 给 localStorage，label 给 JS 拼文案。"""
    its = _day_items(8, [50], 2)          # UTC 12-08 02:00 = 北京 12-08 10:00
    label = "今天 · 12月8日 · 周二"
    monkeypatch.setattr("app.main.db.get_timeline_days", lambda *a, **k: ([(label, its)], 1))
    html = client.get("/timeline").text
    assert f'data-day="2026-12-08" data-day-label="{label}"' in html


def test_base_js_reads_day_label_attribute():
    """静态锁：JS 消费者必须读新属性（否则模板加了 label 也没人用，回归会静默复发）。"""
    src = (Path(__file__).resolve().parents[1] / "templates" / "_base.html").read_text(encoding="utf-8")
    assert 'getAttribute("data-day-label") || day.getAttribute("data-day")' in src


def test_page_beyond_last_clamps_to_last_page(client, monkeypatch):
    """?page=99 越界不能渲染成空页：夹到末页（4 天 / 每页 3 天 = 2 页）。"""
    monkeypatch.setattr("app.main.db.get_timeline_days", lambda *a, **k: ([], 4))
    r = client.get("/timeline?page=99")
    assert r.status_code == 200
    assert "第 2 / 2 页" in r.text

def test_day_cap_truncates_and_reports_hidden(client, monkeypatch):
    """v0.6.1：单日超过 TIMELINE_DAY_CAP（60）只渲染 60 条，日期头与尾部提示显示隐藏数。"""
    from app.main import TIMELINE_DAY_CAP
    now = datetime.now(timezone.utc)
    many = [{"url": f"https://e.com/{i}", "title": f"T{i}", "source_name": "S",
             "published_at": now, "fetched_at": now, "score": 60, "hot_score": 50}
            for i in range(TIMELINE_DAY_CAP + 15)]
    monkeypatch.setattr("app.main.db.get_timeline_days",
                        lambda *a, **k: ([("今天 · 12月8日 · 周二", many)], 1))
    html = client.get("/timeline").text
    assert html.count('data-url="https://e.com/') == TIMELINE_DAY_CAP
    assert f"+15 条" in html                      # 日期头：60+15 条
    assert "当天还有 15 条未展示" in html         # 尾部提示
