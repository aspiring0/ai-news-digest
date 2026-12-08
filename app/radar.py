"""模型雷达：OpenRouter 公开数据 → 自动生成内容（数据产品，非新闻抓取）。

为什么单独成模块（不走 FETCHERS）：
- 事件基于「快照 diff」而非 RSS 条目——需要读旧态、比价格、记首见时间
- fetch_all 在各源抓取后调用 run()，事件写入 news_items（源=模型雷达）

数据源（免费无 key）：GET https://openrouter.ai/api/v1/models
一个 JSON 同时含：价格（$/token，乘 1e6 换算）、上下文长度、created 上线
时间戳、hugging_face_id 开源权重、:free 免费档标记、AA/Design Arena 评测分。

产出三类事件（写入 news_items，score_class=radar）：
- 新模型上线：首见且 created 距今 ≤ NEW_MODEL_DAYS 天（首跑防灌水：老模型不回溯）
- 价格变动：输入/输出每百万 token 价格变化幅度 ≥ PRICE_CHANGE_PCT
- 免费模型：新增免费档 / 免费档下线（自己的自动化"Token 羊毛"）
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

import requests

from . import db
from .scorer import static_score

logger = logging.getLogger("ai-news-oss")

SOURCE_NAME = "模型雷达"
API_URL = "https://openrouter.ai/api/v1/models"
SCORE_CLASS = "radar"

# 模型榜：国产厂商（vendor 取 model id 的 "/" 前段；带 "~" 前缀的是聚合/镜像条目，不算国产）
CN_VENDORS = frozenset(
    {"qwen", "z-ai", "deepseek", "moonshotai", "minimax", "tencent", "inclusionai", "xiaomi"}
)
# 变体后缀 → 去重优先级（值越小越优先）。白名单就是 OpenRouter 实测的这三种；
# :batch 虽在表内但永不参与优先级比较——它在入榜前就被整条丢弃（见 leaderboard）。
_VARIANT_PRIORITY = {"": 0, ":free": 1, ":tee": 2, ":batch": 3}
# 可拆分后缀由上面这张表派生（长后缀优先匹配），避免两份白名单各自维护走样
_VARIANT_SUFFIXES = tuple(sorted((s for s in _VARIANT_PRIORITY if s), key=len, reverse=True))

NEW_MODEL_DAYS = 3          # 首跑回溯窗口 & 首见判定的"新模型"上限
PRICE_CHANGE_PCT = 20.0     # 价格变化 ≥20% 才值得一条事件
MAX_EVENTS_PER_RUN = 25     # 单轮事件上限（防 API 结构变化导致刷屏）
FETCH_TIMEOUT = 25


def _now() -> datetime:
    """当前 UTC（独立函数便于测试冻结时间）。"""
    return datetime.now(timezone.utc)


def _per_m(per_token: str | None) -> float | None:
    """$/token 字符串 → $/百万 token（保留 2 位）。"""
    try:
        v = float(per_token) * 1_000_000
    except (TypeError, ValueError):
        return None
    return round(v, 2)


def _parse_model(e: dict) -> dict | None:
    """OpenRouter 条目 → 归一化模型 dict（None 表示不可用条目）。"""
    mid = (e.get("id") or "").strip()
    name = (e.get("name") or "").strip()
    if not mid or not name or "/" not in mid:
        return None
    pricing = e.get("pricing") or {}
    in_per_m = _per_m(pricing.get("prompt"))
    out_per_m = _per_m(pricing.get("completion"))
    try:
        aa = ((e.get("benchmarks") or {}).get("artificial_analysis") or {}).get(
            "intelligence_index"
        )
        aa = round(float(aa), 1) if aa is not None else None
    except (TypeError, ValueError):
        aa = None
    created = None
    if e.get("created"):
        try:
            created = datetime.fromtimestamp(int(e["created"]), tz=timezone.utc)
        except (TypeError, ValueError, OSError):
            created = None
    ctx_k = e.get("context_length") or 0
    return {
        "id": mid,
        "name": name,
        "vendor": mid.split("/", 1)[0],
        "page": f"https://openrouter.ai/{mid}",
        "in_per_m": in_per_m,
        "out_per_m": out_per_m,
        "ctx_k": int(ctx_k) // 1024 if ctx_k else 0,
        "is_free": mid.endswith(":free") or (in_per_m == 0 and out_per_m == 0),
        "open_weights": bool(e.get("hugging_face_id")),
        "aa_index": aa,
        "created_at": created,
        "first_seen": None,  # run() 里与旧快照合并
    }


def fetch_models() -> list[dict]:
    """拉取并归一化 OpenRouter 全量模型列表。"""
    resp = requests.get(API_URL, timeout=FETCH_TIMEOUT)
    resp.raise_for_status()
    data = resp.json()
    out: list[dict] = []
    for e in data.get("data", []):
        m = _parse_model(e)
        if m:
            out.append(m)
    if not out:
        raise RuntimeError("OpenRouter 返回 0 个模型，接口结构可能已变更")
    return out


# ---------------- 事件构造 ----------------


def _price_str(m: dict) -> str:
    if m["in_per_m"] is None or m["out_per_m"] is None:
        return "价格未知"
    return f"${m['in_per_m']}/${m['out_per_m']} 每百万 token"


def _row(kind: str, title: str, summary: str, url: str) -> dict:
    return {
        "url": url,
        "title": title,
        "source_name": SOURCE_NAME,
        "summary": summary,
        "_kind": kind,  # 调试/打分参考（入库前剔除）
    }


def diff_events(current: list[dict], prev_by_id: dict[str, dict], now: datetime) -> list[dict]:
    """快照 diff → 事件行（不含 score/fetched_at，run() 补齐）。

    首跑保护：prev 为空时只报 created ≤ NEW_MODEL_DAYS 的模型，避免一次
    灌入几百条"新模型"。
    """
    events: list[dict] = []
    cur_ids = {m["id"] for m in current}

    for m in current:
        old = prev_by_id.get(m["id"])
        # 免费变体（x:free）是独立 id：找其基础模型的旧态判断"付费→免费"
        base_id = m["id"].rsplit(":free", 1)[0] if m["id"].endswith(":free") else None
        base_old = prev_by_id.get(base_id) if base_id else None

        if old is None:
            if m["id"].endswith(":batch"):
                # batch 变体与基础模型同价同规格，只入快照不产事件（避免同模型双报）
                continue
            if m["is_free"] and base_old is not None:
                if not base_old.get("is_free"):
                    summary = (
                        f"{m['name']} 现可免费使用（OpenRouter :free 档），"
                        f"{m['ctx_k'] or '?'}K 上下文。免费档限速、供给不稳，白嫖趁早。"
                    )
                    events.append(_row("free-add", f"免费上新：{m['name']}（{m['vendor']}）可免费用了", summary, f"{m['page']}#free"))
                continue  # 基础模型已免费时，变体出现不另算事件
            age_days = (now - m["created_at"]).days if m["created_at"] else None
            if age_days is not None and 0 <= age_days <= NEW_MODEL_DAYS:
                extra = []
                if m["aa_index"] is not None:
                    extra.append(f"AA 智能指数 {m['aa_index']}")
                if m["open_weights"]:
                    extra.append("开源权重")
                summary = (
                    f"{m['vendor']} 新模型 {m['name']} 上线 OpenRouter："
                    f"{m['ctx_k'] or '?'}K 上下文 · {_price_str(m)}"
                    + ("（" + "，".join(extra) + "）" if extra else "")
                    + "。数据来自 OpenRouter 公开接口，自动发现。"
                )
                events.append(
                    _row("new", f"新模型上线：{m['name']}（{m['vendor']}）· {m['ctx_k'] or '?'}K 上下文", summary, m["page"])
                )
            continue

        # 价格变动（输出价优先报告；双方均有价且旧价>0）
        for key, label in (("out_per_m", "输出"), ("in_per_m", "输入")):
            new_v, old_v = m[key], old.get(key)
            if new_v is None or old_v in (None, 0) or new_v == old_v:
                continue
            pct = (new_v - old_v) / old_v * 100
            if abs(pct) >= PRICE_CHANGE_PCT:
                arrow = "降价" if pct < 0 else "涨价"
                summary = (
                    f"{m['name']} 的{label}价格从 ${old_v} 调整为 ${new_v} 每百万 token"
                    f"（{pct:+.0f}%，{arrow}）。当前 {_price_str(m)}。"
                    "数据来自 OpenRouter 公开接口快照对比，自动发现。"
                )
                events.append(
                    _row(
                        "price",
                        f"模型{arrow}：{m['name']} {label}价 ${old_v} → ${new_v}（{pct:+.0f}%）",
                        summary,
                        f"{m['page']}#price-{now:%Y%m%d}",
                    )
                )
                break  # 每模型每轮最多一条价格事件

        # 免费档新增（同一 id 由付费转 $0）
        if m["is_free"] and not old.get("is_free"):
            summary = (
                f"{m['name']} 现可免费使用（$0 定价），"
                f"{m['ctx_k'] or '?'}K 上下文。免费档限速、供给不稳，白嫖趁早。"
            )
            events.append(_row("free-add", f"免费上新：{m['name']}（{m['vendor']}）可免费用了", summary, f"{m['page']}#free"))

    # 免费档下线（旧快照里免费，本轮已消失）
    for mid, old in prev_by_id.items():
        if old.get("is_free") and mid not in cur_ids:
            summary = (
                f"{old['name']} 的免费档已从 OpenRouter 下线（模型条目消失）。"
                "依赖免费额度的注意切换。"
            )
            events.append(
                _row("free-off", f"免费下线：{old['name']}（{old['vendor']}）免费档消失", summary, f"{old['page']}#free-off-{now:%Y%m%d}")
            )

    return events[:MAX_EVENTS_PER_RUN]


# ---------------- 一轮雷达（fetch_all 调用） ----------------


def run() -> dict:
    """拉取 OpenRouter → diff 快照 → 事件入库 → 快照落盘。返回源健康摘要。"""
    now = _now()
    try:
        current = fetch_models()
    except Exception as e:  # noqa: BLE001 - 雷达失败不影响整轮抓取
        logger.warning("[模型雷达] 拉取失败: %s", e)
        return {"ok": False, "fetched": 0, "error": str(e), "at": now.isoformat()}

    prev = {r["model_id"]: r for r in db.get_model_snapshot()}
    events = diff_events(current, prev, now)
    if events:
        rows = []
        for pos, ev in enumerate(events):
            rows.append(
                {
                    "url": ev["url"],
                    "title": ev["title"],
                    "source_name": SOURCE_NAME,
                    "published_at": now,
                    "fetched_at": now,
                    "score": static_score(SCORE_CLASS, pos),
                    "summary": ev["summary"],
                }
            )
        added, _ = db.insert_items(rows)
        logger.info("[模型雷达] %d 个事件入库（新增 %d）", len(events), added)

    # 合并首见时间后落盘快照
    for m in current:
        old = prev.get(m["id"])
        m["first_seen"] = old["first_seen"] if old else now.isoformat()
        m["created_at"] = m["created_at"].isoformat() if m["created_at"] else None
    db.save_model_snapshot(current, now)

    detail = f"{len(events)} 个新事件" if events else "观测中，无新事件"
    return {"ok": True, "fetched": len(current), "detail": detail, "at": now.isoformat()}


# ---------------- 模型榜（/models 页面用的纯函数） ----------------


def _split_variant(mid: str) -> tuple[str, str]:
    """模型 id → (base_id, variant)；variant 为白名单后缀之一，否则为空串。"""
    for suffix in _VARIANT_SUFFIXES:
        if mid.endswith(suffix):
            return mid[: -len(suffix)], suffix
    return mid, ""


def leaderboard(models: list[dict]) -> dict:
    """模型榜数据：已评测的按 AA 分降序，未评测的按上线时间倒序。

    返回 {"ranked": [...], "unevaluated": [...]}，每项是模型 dict 的副本，
    追加 base_id / variant / is_cn / created_dt 四个字段（不改入参）。
    同一 base_id 的多个变体只留一个（优先无后缀 > :free > :tee），
    :batch 变体与基础模型同价同规格，直接丢弃。纯函数：无 IO、无副作用。

    去重是全局的，发生在 ranked / unevaluated 分组之前：同一 base_id 只留优先级
    最高的那一个变体，被丢弃变体的 aa_index **不会**回填到保留项上。因此"基名
    无分、:free 变体有分"的模型会整体落到 unevaluated（刻意的取舍：宁可少一条
    排行，也不能让同一个模型在两栏里各出现一次）。

    入参契约：每项须为 _parse_model() 的形状，至少含 id / name / vendor /
    aa_index（float 或 None）/ created_at（ISO 字符串或 None）。注意
    db.get_model_snapshot() 的行用 model_id 作主键，调用前需重映射为 id。
    """
    by_base: dict[str, dict] = {}
    # 去重时顺带记录「该 base_id 是否存在任一免费变体」——否则 :free 被付费
    # 基名顶掉后，/models?f=free 和「免费可用 N」统计就找不到它（v0.6.1 修复）
    free_bases: set[str] = set()
    for m in models or []:
        base_id, variant = _split_variant(m["id"])
        if variant == ":batch":
            continue
        if m.get("is_free"):
            free_bases.add(base_id)
        vendor = m.get("vendor") or ""
        item = {
            **m,
            "base_id": base_id,
            "variant": variant,
            "is_cn": not vendor.startswith("~") and vendor.lstrip("~") in CN_VENDORS,
            "created_dt": db._parse(m.get("created_at")),
        }
        kept = by_base.get(base_id)
        if kept is None or _VARIANT_PRIORITY[variant] < _VARIANT_PRIORITY[kept["variant"]]:
            by_base[base_id] = item

    items = list(by_base.values())
    for m in items:
        m["any_free"] = m["base_id"] in free_bases
    ranked = [m for m in items if m["aa_index"] is not None]
    unevaluated = [m for m in items if m["aa_index"] is None]
    ranked.sort(key=lambda m: (-m["aa_index"], m["name"]))
    # created_dt 为 None 的排最后（无上线时间的排在有效时间之后）
    unevaluated.sort(
        key=lambda m: (m["created_dt"] is None, -(m["created_dt"].timestamp() if m["created_dt"] else 0))
    )
    return {"ranked": ranked, "unevaluated": unevaluated}
