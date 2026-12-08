"""heat 纯函数测试：分位分档、徽章优先级、推荐理由、来源配色。"""
from datetime import datetime, timedelta, timezone
from app.heat import assign_heat_tier, badge, why_text, source_color

def _items(scores):
    return [{"url": f"u{i}", "hot_score": s} for i, s in enumerate(scores)]

def test_tier_top10pct_hot_top30pct_warm():
    items = _items(list(range(100, 0, -1)))  # 100 条，100..1
    out = assign_heat_tier(items)
    assert out[0]["heat_tier"] == "hot" and out[9]["heat_tier"] == "hot"
    assert out[10]["heat_tier"] == "warm" and out[29]["heat_tier"] == "warm"
    assert out[30]["heat_tier"] == "cool" and out[99]["heat_tier"] == "cool"

def test_tier_exactly_ten_items_boundary():
    out = assign_heat_tier(_items([10, 9, 8, 7, 6, 5, 4, 3, 2, 1]))
    assert [x["heat_tier"] for x in out] == ["hot"] + ["warm"] * 9

def test_tier_under_ten_all_warm():
    out = assign_heat_tier(_items([5, 4, 3]))
    assert all(x["heat_tier"] == "warm" for x in out)

def test_tier_skips_items_without_hot_score():
    items = _items([9, 8]) + [{"url": "x"}]
    out = assign_heat_tier(items)
    assert "heat_tier" not in out[2] and out[0]["heat_tier"] == "warm"

def test_badge_priority_and_rules():
    now = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
    hot_multi = {"heat_tier": "hot", "_story": {"count": 3},
                 "published_at": now - timedelta(hours=1)}
    assert badge(hot_multi, now) == "爆"            # 爆优先于新
    fresh = {"heat_tier": "cool", "_story": {"count": 3},
             "published_at": now - timedelta(hours=2)}
    assert badge(fresh, now) == "新"                # 新优先于发酵中
    brewing = {"heat_tier": "warm", "_story": {"count": 2},
               "published_at": now - timedelta(hours=30)}
    assert badge(brewing, now) == "发酵中"
    assert badge({"heat_tier": "hot", "published_at": now - timedelta(days=3)}, now) is None  # hot 但单源

def test_why_text_multi_source_only():
    """v0.6.1：推荐理由仅多源（≥2 家）时给出；单源即使有描述也不重复显示。"""
    assert why_text({"_story": {"count": 5}, "source_name": "IT之家"}) == "5 家报道 · IT之家"
    assert why_text({"_story": {"count": 2}}) == "2 家报道"            # 无来源名也不崩
    assert why_text({"_story": {"count": 1}, "description_cn": "描述首句。"}) is None
    assert why_text({"description_cn": "一句话描述。第二句。" * 3}) is None   # 旧的描述退化分支已删
    assert why_text({"url": "x"}) is None

def test_source_color_stable_and_in_range():
    assert source_color("IT之家") == source_color("IT之家")
    assert source_color("IT之家") != source_color("量子位")
    import re
    for n in ("a", "IT之家", "GitHub Trending"):
        h = int(re.search(r"hsl\((\d+)", source_color(n)).group(1))
        assert 0 <= h <= 359
