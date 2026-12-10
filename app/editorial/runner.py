"""编辑流水线调度：把待分析条目喂给 analyze.run，结果写回 news_items。

独立于抓取（run_once）：T10 会把它挂成单独的 APScheduler job，每 10 分钟一轮。
抓取一轮入库 ~293 条，流水线一条 ~5 次 LLM 调用，两者不能挤在同一个线程里。

日上限（policy.daily_cap，默认 0 = 不限）是两级检查：
- tick 开始时看 llm._calls_today()：今天的预算已经用完就整轮跳过；
- tick 循环里看本轮已处理数：避免一轮之内把预算吃光（mock 场景下 _calls_today
  不会增长，只能靠本地计数）。
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone

from . import analyze, llm, policy
from .. import db

logger = logging.getLogger("ai-news-oss")

# 与 db._EDITORIAL_COLUMNS 同步（除了 analyzed_at 由 write_back 自己填）
_WRITE_BACK_SQL = (
    "UPDATE news_items SET prefilter = ?, score_a = ?, score_b = ?, attention = ?,"
    " selected = ?, category = ?, tags = ?, title_zh = ?, summary_zh = ?,"
    " analyzed_at = ?, analysis_error = ? WHERE url = ?"
)


def pending(limit: int) -> list[dict]:
    """待分析条目：24h 内入库、未分析；有门槛源优先，再按入库时间倒序。"""
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=policy.WINDOW_HOURS)).isoformat()
    tiered = list(policy.SOURCE_TIER)
    marks = ",".join("?" * len(tiered))
    with db._connect() as conn:
        rows = conn.execute(
            "SELECT * FROM news_items"
            " WHERE analyzed_at IS NULL AND fetched_at >= ?"
            f" ORDER BY (source_name IN ({marks})) DESC, fetched_at DESC LIMIT ?",
            (cutoff, *tiered, limit),
        ).fetchall()
    return [db._row_to_dict(r) for r in rows]


def write_back(url: str, result: analyze.Analysis) -> None:
    """把一条分析结果写回。tags 落 JSON 字符串（读回时 _row_to_dict 解码）。"""
    with db._connect() as conn:
        conn.execute(
            _WRITE_BACK_SQL,
            (
                result.prefilter,
                result.score_a,
                result.score_b,
                result.attention,
                result.selected,
                result.category,
                json.dumps(result.tags, ensure_ascii=False),
                result.title_zh,
                result.summary_zh,
                datetime.now(timezone.utc).isoformat(),
                result.error,
                url,
            ),
        )


def _mark_over_window() -> int:
    """超过 24h 窗口还没分析的条目标 SKIP（不是 NULL，否则每轮重挑）。返回行数。"""
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=policy.WINDOW_HOURS)).isoformat()
    with db._connect() as conn:
        cur = conn.execute(
            "UPDATE news_items SET prefilter = 'SKIP', analyzed_at = ?"
            " WHERE analyzed_at IS NULL AND fetched_at < ?",
            (datetime.now(timezone.utc).isoformat(), cutoff),
        )
        return cur.rowcount


def tick(limit: int | None = None) -> dict:
    """跑一轮：先把超窗的标 SKIP，再逐条分析到上限或预算耗尽。"""
    limit = limit or policy.TICK_LIMIT
    skipped_window = _mark_over_window()
    budget = policy.daily_cap()
    processed = errors = 0

    # 第一级：今天的预算已经用完 → 整轮跳过
    if budget and llm._calls_today() >= budget:
        logger.info("[editorial] 日上限 %d 已达（今日 %d 次），本轮跳过", budget, llm._calls_today())
        return {"processed": 0, "skipped_window": skipped_window, "errors": 0, "calls": llm._calls_today()}

    for it in pending(limit):
        # 第二级：本轮内预算（mock 场景 _calls_today 不增长，靠本地计数）
        if budget and processed >= budget:
            break
        try:
            result = analyze.run(it)
        except Exception as e:  # noqa: BLE001 — 单条崩不能拖死整轮
            logger.warning("[editorial] 分析异常 url=%s: %s", it["url"], e)
            result = analyze.Analysis(
                prefilter="UNKNOWN", score_a=None, score_b=None, attention=None, selected=0,
                category=None, tags=[], title_zh="", summary_zh="", error=f"exception: {e}",
            )
        write_back(it["url"], result)
        processed += 1
        if result.error:
            errors += 1

    logger.info(
        "[editorial] 本轮处理 %d（异常 %d），超窗跳过 %d，今日调用 %d",
        processed, errors, skipped_window, llm._calls_today(),
    )
    # 写回了就让热榜缓存失效：BLOCK 条目要立刻从公开面消失，精选/评分要立刻反映到排序。
    # 一轮只 bump 一次（不是每条），避免缓存抖动。
    if processed or skipped_window:
        db.bump_data_version()
    return {"processed": processed, "skipped_window": skipped_window, "errors": errors, "calls": llm._calls_today()}
