"""定时调度：每 N 小时抓取一次（默认 4 小时）；v0.7 加编辑流水线每 10 分钟一轮。"""
from __future__ import annotations

import logging
import os

from apscheduler.schedulers.background import BackgroundScheduler

from .fetch_all import run_once

logger = logging.getLogger("ai-news-oss")

INTERVAL_HOURS = int(os.environ.get("FETCH_INTERVAL_HOURS", "4"))
EDITORIAL_INTERVAL_MINUTES = int(os.environ.get("EDITORIAL_INTERVAL_MINUTES", "10"))

scheduler = BackgroundScheduler(timezone="Asia/Shanghai")


def start() -> None:
    """启动定时任务（调用前建议先手动跑一次 run_once）。"""
    scheduler.add_job(
        run_once,
        "interval",
        hours=INTERVAL_HOURS,
        id="fetch_news",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    scheduler.start()
    logger.info("定时抓取已启动：每 %d 小时一次", INTERVAL_HOURS)
    # v0.7：编辑流水线独立 job，不挂 run_once（抓取一轮 ~30s，流水线 30 条 × 5 次 LLM 要几分钟，
    # 挤同一个线程会让 max_instances=1 的抓取 tick 被跳过）
    from .editorial import runner as editorial_runner
    scheduler.add_job(
        editorial_runner.tick,
        "interval",
        minutes=EDITORIAL_INTERVAL_MINUTES,
        id="editorial_tick",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )
    logger.info("编辑流水线已启动：每 %d 分钟一轮", EDITORIAL_INTERVAL_MINUTES)
