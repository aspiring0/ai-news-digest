"""时间线按北京日分桶与按日分页（`db.get_timeline_days`）。

日期选择说明：固定期望字符串的用例一律用**安全过去日**（2026-11 上旬）。
标签对「今天/昨天」有前缀，若写死的日期恰好落在今天或昨天，期望字符串就会
随运行日期漂移（同一份用例在不同日子得到不同结果）。「今天/昨天」前缀本身
由 `test_today_yesterday_labels` 用相对时间覆盖，不依赖运行日历。
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app import db


def _utc(y, m, d, h, mi=0):
    return datetime(y, m, d, h, mi, tzinfo=timezone.utc)


def _ts(y, m, d, h, mi=0):
    return _utc(y, m, d, h, mi).isoformat()


def _row(url, fetched_iso, **kw):
    row = {
        "url": url,
        "title": "t",
        "source_name": "S",
        "published_at": None,
        "fetched_at": datetime.fromisoformat(fetched_iso),
        "score": 60,
    }
    row.update(kw)
    return row


def test_utc_evening_goes_to_next_beijing_day(clean_db):
    """UTC 16:30 = 北京次日 00:30，必须归到北京次日而非 UTC 当日。"""
    db.insert_items([
        _row("a", _ts(2026, 11, 10, 16, 30), title="甲"),
        _row("b", _ts(2026, 11, 10, 10, 0), title="乙"),
    ])
    days, total = db.get_timeline_days(1, 3)
    assert total == 2                                   # 北京 11/11 和 11/10 两天
    assert [d[0] for d in days] == ["11月11日 · 周三", "11月10日 · 周二"]
    assert days[0][1][0]["url"] == "a" and days[1][1][0]["url"] == "b"


def test_today_yesterday_labels(clean_db):
    """今天/昨天用相对时间：前缀 + 「N月N日 · 周X」三段结构。"""
    now = datetime.now(timezone.utc)
    db.insert_items([
        _row("today", now.isoformat(), title="甲"),
        _row("yesterday", (now - timedelta(days=1)).isoformat(), title="乙"),
    ])
    days, total = db.get_timeline_days(1, 3)
    assert total == 2
    assert days[0][1][0]["url"] == "today" and days[1][1][0]["url"] == "yesterday"
    assert days[0][0].startswith("今天 · ")
    assert days[1][0].startswith("昨天 · ")
    today_parts = days[0][0].split(" · ")               # ["今天", "12月8日", "周二"]
    assert len(today_parts) == 3
    assert today_parts[1].endswith("日") and "月" in today_parts[1]
    assert today_parts[2].startswith("周") and len(today_parts[2]) == 2


def test_paging_by_days_and_total_days(clean_db):
    """按「天」分页：一页只含 days_per_page 天，条目数由各天实际条数决定。"""
    rows = []
    for d in range(1, 8):                              # 北京日 11/1..11/7（UTC 04:00 = 北京 12:00）
        for k in range(5 if d == 3 else 1):
            rows.append(_row(f"u{d}-{k}", _ts(2026, 11, d, 4, 0)))
    db.insert_items(rows)
    p1, total = db.get_timeline_days(1, 3)
    p2, _ = db.get_timeline_days(2, 3)
    p3, _ = db.get_timeline_days(3, 3)
    assert total == 7 and len(p1) == 3 and len(p2) == 3 and len(p3) == 1
    assert [d[0] for d in p1] == ["11月7日 · 周六", "11月6日 · 周五", "11月5日 · 周四"]
    assert sum(len(x[1]) for x in p1) == 3              # 11/7,11/6,11/5 各 1 条
    assert sum(len(x[1]) for x in p2) == 7              # 11/4,11/3(5 条),11/2
    assert sum(len(x[1]) for x in p3) == 1              # 11/1
    assert db.get_timeline_days(4, 3) == ([], 7)        # 无更多天：空 list + total 不变


def test_day_with_only_blocked_items_is_skipped(clean_db):
    """整天被屏蔽后该天不占一个桶，total_days 也不计它。"""
    db.insert_items([
        _row("keep", _ts(2026, 11, 7, 4), title="甲"),
        _row("gone", _ts(2026, 11, 6, 4), title="乙", source_name="BlockedSrc"),
    ])
    db.add_block("source", "BlockedSrc")
    days, total = db.get_timeline_days(1, 3)
    assert total == 1 and len(days) == 1 and days[0][1][0]["url"] == "keep"


def test_original_get_timeline_untouched(clean_db):
    """回归护栏：旧接口行为不变（新函数不改变其分页语义）。"""
    items, total = db.get_timeline(1, 20)
    assert items == [] and total == 0
