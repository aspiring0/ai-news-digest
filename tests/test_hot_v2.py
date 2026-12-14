"""T8：事件级热度——按独立参与者数、24h 半衰、48h 窗口（AIHOT hot.ts 翻译）。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app import hot_v2

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)


def _m(source, hours_ago, **kw):
    # rank 入榜要求至少一个 selected=1；默认给 1，需要测"无精选"时显式传 selected=0
    it = {"source_name": source, "published_at": NOW - timedelta(hours=hours_ago), "selected": 1}
    it.update(kw)
    return it


# ---------------- heat ----------------

def test_heat_single_participant_24h_ago_is_half():
    assert abs(hot_v2.heat([_m("A", 24)], NOW) - 0.5) < 1e-6


def test_heat_fresh_participant_is_one():
    assert abs(hot_v2.heat([_m("A", 0)], NOW) - 1.0) < 1e-6


def test_heat_same_source_counted_once_at_latest():
    # 同源两条：只算一次，取最近那条的时间
    assert abs(hot_v2.heat([_m("A", 1), _m("A", 10)], NOW) - hot_v2.heat([_m("A", 1)], NOW)) < 1e-6


def test_heat_sums_participants():
    assert abs(hot_v2.heat([_m("A", 0), _m("B", 0)], NOW) - 2.0) < 1e-6


def test_heat_window_48h_drops_older():
    assert hot_v2.heat([_m("A", 50)], NOW) == 0.0


def test_heat_uses_fetched_at_fallback():
    it = {"source_name": "A", "published_at": None, "fetched_at": NOW - timedelta(hours=24)}
    assert abs(hot_v2.heat([it], NOW) - 0.5) < 1e-6


def test_heat_empty():
    assert hot_v2.heat([], NOW) == 0.0


def test_heat_uses_now_default():
    """不传 now 用当前时间，不抛。"""
    published_at = datetime.now(timezone.utc) - timedelta(hours=1)
    assert hot_v2.heat([_m("A", 1, published_at=published_at)]) > 0


# ---------------- rank ----------------

def test_rank_filters_single_participant():
    stories = [
        {"representative": {"url": "u1"}, "members": [_m("A", 1)]},
        {"representative": {"url": "u2"}, "members": [_m("A", 1), _m("B", 1)]},
    ]
    out = hot_v2.rank(stories, NOW)
    assert len(out) == 1 and out[0]["representative"]["url"] == "u2"


def test_rank_requires_selected_member():
    """入榜还要求至少一个 selected=1（spec §5.6）。"""
    stories = [
        {"representative": {"url": "none"}, "members": [_m("A", 1, selected=0), _m("B", 1, selected=0)]},
        {"representative": {"url": "has"}, "members": [_m("C", 1), _m("D", 1, selected=1)]},
    ]
    out = hot_v2.rank(stories, NOW)
    assert [s["representative"]["url"] for s in out] == ["has"]


def test_rank_orders_by_heat_desc():
    stories = [
        {"representative": {"url": "cold"}, "members": [_m("A", 40), _m("B", 40)]},
        {"representative": {"url": "hot"}, "members": [_m("C", 0), _m("D", 0)]},
    ]
    out = hot_v2.rank(stories, NOW)
    assert [s["representative"]["url"] for s in out] == ["hot", "cold"]


def test_rank_adds_heat_and_participants_keys():
    stories = [{"representative": {"url": "u"}, "members": [_m("A", 0), _m("B", 24)]}]
    out = hot_v2.rank(stories, NOW)
    assert "heat" in out[0] and "participants" in out[0]
    assert out[0]["participants"] == 2
    assert abs(out[0]["heat"] - 1.5) < 1e-6


def test_rank_does_not_mutate_input():
    stories = [{"representative": {"url": "u"}, "members": [_m("A", 0), _m("B", 0)]}]
    hot_v2.rank(stories, NOW)
    assert "heat" not in stories[0]
