"""模型榜 leaderboard 纯函数：变体拆分/去重、AA 排序、国产判定。"""
from datetime import datetime, timezone

from app.radar import leaderboard, CN_VENDORS


def _m(i, aa=None, created="2026-12-01T00:00:00+00:00", ow=False, free=0):
    return {"id": i, "name": i.split("/")[-1], "vendor": i.split("/")[0], "page": f"https://openrouter.ai/{i}",
            "in_per_m": 0.0 if free else 1.0, "out_per_m": 0.0 if free else 2.0, "ctx_k": 128, "is_free": free,
            "open_weights": ow, "aa_index": aa, "created_at": created, "first_seen": None}


def test_cn_vendors_exact():
    assert CN_VENDORS == {"qwen", "z-ai", "deepseek", "moonshotai", "minimax", "tencent", "inclusionai", "xiaomi"}


def test_ranked_sorts_by_aa_and_dedups_variants():
    out = leaderboard([
        _m("a/x:batch", 60), _m("a/x:free", 60), _m("a/x", 60), _m("b/y", 65), _m("c/z", 55),
    ])
    ids = [m["id"] for m in out["ranked"]]
    # batch 剔除；同 base 留无后缀（:free 虽先出现，优先级更高者胜，不是首见胜）
    assert ids == ["b/y", "a/x", "c/z"]


def test_dedup_before_split_drops_scored_variant():
    out = leaderboard([_m("a/x", None), _m("a/x:free", 60)])
    assert out["ranked"] == []
    assert [m["id"] for m in out["unevaluated"]] == ["a/x"]


def test_dedup_prefers_free_over_tee():
    out = leaderboard([_m("a/x:tee", 50), _m("a/x:free", 50)])
    assert [m["id"] for m in out["ranked"]] == ["a/x:free"]


def test_unevaluated_sorted_by_created_desc_none_last():
    out = leaderboard([
        _m("a/old", None, "2026-01-01T00:00:00+00:00"),
        _m("b/new", None, "2026-12-01T00:00:00+00:00"),
        _m("c/nd", None, None),
    ])
    ids = [m["id"] for m in out["unevaluated"]]
    assert ids == ["b/new", "a/old", "c/nd"]
    assert out["unevaluated"][0]["created_dt"].tzinfo is not None


def test_is_cn_rules():
    out = leaderboard([_m("qwen/q", 60), _m("~qwen/q", 60), _m("openai/o", 60)])
    by = {m["id"]: m["is_cn"] for m in out["ranked"]}
    assert by["qwen/q"] is True and by["~qwen/q"] is False and by["openai/o"] is False


def test_unknown_suffix_is_not_treated_as_variant():
    out = leaderboard([_m("weird/model:something", 60)])
    assert out["ranked"][0]["variant"] == "" and out["ranked"][0]["base_id"] == "weird/model:something"

def test_any_free_survives_dedup():
    """v0.6.1：付费基名顶掉 :free 变体后，保留项仍带 any_free=True，
    否则 /models?f=free 和「免费可用」统计都找不到它。"""
    out = leaderboard([_m("a/x", 60), _m("a/x:free", 55, free=1), _m("b/y", 50)])
    by = {m["id"]: m["any_free"] for m in out["ranked"]}
    assert by == {"a/x": True, "b/y": False}
