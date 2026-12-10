"""事件级热度（AIHOT events/hot.ts 翻译）。

与现有 scorer.hot_score 的区别：
- 按**事件**（story）算，不按单条；
- 不乘评分——热度与质量解耦，纯「多少独立主体在报」；
- 参与者 = 独立行为主体（本期简化为 source_name；GitHub 源用 owner），同一参与者
  在窗口内只算一次，取其**最后一次**观测时间；
- 半衰 24h、窗口 48h：超过 48h 的观测直接不计，不是衰减到很小。

    heat(story) = Σ_p 0.5 ^ ((now − last_observed_at_p) / 24h)

observed_at 用源发布时间（无则收录时间）。
"""
from __future__ import annotations

from datetime import datetime, timezone

WINDOW_HOURS = 48.0
HALF_LIFE_HOURS = 24.0


def _observed_at(it: dict) -> datetime | None:
    """源发布时间优先，退到收录时间；都不是 aware datetime 就当没有。"""
    for key in ("published_at", "fetched_at"):
        v = it.get(key)
        if isinstance(v, datetime):
            return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    return None


def _participant_key(it: dict) -> str | None:
    """独立行为主体。GitHub trending 条目的 source_name 都是 "GitHub Trending"，
    按 url 里的 owner 区分，否则整个榜单只算一个参与者。"""
    src = (it.get("source_name") or "").strip()
    if not src:
        return None
    if src in ("GitHub Trending", "Star 飙升", "GitHub Releases"):
        url = it.get("url") or ""
        # https://github.com/owner/repo → owner
        parts = url.rstrip("/").split("/")
        if len(parts) >= 5 and parts[2].endswith("github.com"):
            return f"github:{parts[3]}"
    return src


def heat(members: list[dict], now: datetime | None = None) -> float:
    """一个事件的参与者热度。"""
    now = now or datetime.now(timezone.utc)
    last_seen: dict[str, datetime] = {}
    for it in members or []:
        key = _participant_key(it)
        at = _observed_at(it)
        if not key or at is None:
            continue
        if key not in last_seen or at > last_seen[key]:
            last_seen[key] = at

    total = 0.0
    for at in last_seen.values():
        age_h = (now - at).total_seconds() / 3600
        if age_h > WINDOW_HOURS or age_h < 0:
            continue
        total += 0.5 ** (age_h / HALF_LIFE_HOURS)
    return total


def rank(stories: list[dict], now: datetime | None = None) -> list[dict]:
    """给每个 story 加 heat / participants，过滤后按 heat 降序。返回新 list，不改输入。

    入榜门槛（spec §5.6）：participants ≥ 2 且至少一个成员 selected=1。
    """
    ranked = []
    for st in stories or []:
        members = st.get("members") or []
        keys = {_participant_key(m) for m in members} - {None}
        h = heat(members, now)
        has_selected = any(m.get("selected") == 1 for m in members)
        if len(keys) < 2 or not has_selected:
            continue
        out = dict(st)
        out["heat"] = h
        out["participants"] = len(keys)
        ranked.append(out)
    ranked.sort(key=lambda s: s["heat"], reverse=True)
    return ranked
