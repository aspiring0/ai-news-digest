"""时间线页面：服务端按日分桶渲染（`.day` / `.day-header` / `.day-body`）与按日分页文案。

页面级断言，不打网络：`db.get_timeline_days` 被 monkeypatch 成固定桶，
验证模板契约（日期头数量、日条数、条目落在 day-body 内）与分页器按「天」而非「条」。
"""
from __future__ import annotations

from datetime import datetime, timezone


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
