"""页内热度分档、徽章、推荐理由、来源配色（纯函数，无 IO、无全局状态）。

分档用**页内相对分位**，不用绝对阈值：hot_score 是绝对分（原始分上限 72 叠加
48h 半衰），单源条目永远到不了 80，固定阈值 60/30 会让胶囊长期全灰、徽章几乎
不触发。分位由服务端在渲染一页 items 前算一次，写回 `it.heat_tier`，前端只认
hot / warm / cool 三个语义名。
"""
from __future__ import annotations

import hashlib
import math
from datetime import datetime, timezone

# 分位阈值：top 10% 为 hot，top 30% 为 warm，其余 cool
TIER_HOT_RATIO = 0.1
TIER_WARM_RATIO = 0.3
# 页内条数低于此值不分档（小页全 warm），且前 10 名至少 warm（见 assign_heat_tier）
TIER_MIN_ITEMS = 10
# 「新」的时效窗口（小时）
FRESH_HOURS = 12.0
# 推荐理由（首句）硬截断字数
WHY_MAX_CHARS = 40

_SENTENCE_ENDS = "。！？"


def assign_heat_tier(items: list[dict]) -> list[dict]:
    """原地给每个 dict 写 `heat_tier`，返回同一 list。

    按 hot_score 降序排名后：rank < ceil(n×10%) → hot，rank < warm_cut → warm，其余
    cool，其中 warm_cut = max(ceil(n×30%), min(n, 10))。边界规则：**前 10 名至少 warm，
    cool 仅在 n > 10 时出现**——小页（<10 条）全 warm，正好 10 条时 1 hot + 9 warm 不出
    冷灰。没有 hot_score 的条目不写键（timeline / 收藏等不展示热度的页面原样跳过）。
    """
    scored = [it for it in items if it.get("hot_score") is not None]
    n = len(scored)
    if n == 0:
        return items
    if n < TIER_MIN_ITEMS:
        for it in scored:
            it["heat_tier"] = "warm"
        return items

    ranked = sorted(scored, key=lambda it: it["hot_score"], reverse=True)
    hot_cut = math.ceil(n * TIER_HOT_RATIO)
    warm_cut = max(math.ceil(n * TIER_WARM_RATIO), min(n, TIER_MIN_ITEMS))
    for rank, it in enumerate(ranked):
        if rank < hot_cut:
            it["heat_tier"] = "hot"
        elif rank < warm_cut:
            it["heat_tier"] = "warm"
        else:
            it["heat_tier"] = "cool"
    return items


def badge(it: dict, now: datetime) -> str | None:
    """徽章文案，优先级 爆 > 新 > 发酵中；都不满足返回 None。

    - 爆：`heat_tier == "hot"` 且多源（`_story.count ≥ 2`）
    - 新：published_at 距今 ≤ 12h（published_at 缺失时跳过这一档）
    - 发酵中：多源但还不热、也不算新
    """
    story = it.get("_story") or {}
    multi = (story.get("count") or 1) >= 2
    if it.get("heat_tier") == "hot" and multi:
        return "爆"

    published = it.get("published_at")
    if published is not None:
        if published.tzinfo is None:  # SQLite 里的裸时间按 UTC 解释（与 scorer 一致）
            published = published.replace(tzinfo=timezone.utc)
        if (now - published).total_seconds() <= FRESH_HOURS * 3600:
            return "新"

    if multi:
        return "发酵中"
    return None


def why_text(it: dict) -> str | None:
    """推荐理由：多源计数 > 中文描述首句 > None（无素材就不编）。"""
    story = it.get("_story") or {}
    count = story.get("count") or 0
    if count >= 2:
        name = (it.get("source_name") or "").strip()
        return f"{count} 家报道 · {name}" if name else f"{count} 家报道"

    desc = (it.get("description_cn") or "").strip()
    if not desc:
        return None
    for i, ch in enumerate(desc):
        if ch in _SENTENCE_ENDS:
            desc = desc[: i + 1]
            break
    return desc[:WHY_MAX_CHARS]


def source_color(name: str) -> str:
    """来源色标 `hsl(H 40% 50%)`：md5 首字节映射到 0–359。

    刻意不用内置 hash()——它按 PYTHONHASHSEED 逐进程随机，同一来源两次启动会
    变成两种颜色。
    """
    h = hashlib.md5((name or "").encode("utf-8")).digest()[0] * 360 // 256
    return f"hsl({h} 40% 50%)"
