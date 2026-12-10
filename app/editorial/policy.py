"""编辑流水线的策略常量：tier 门槛、源 → tier/主体映射、日调用上限开关。

这里是**纯数据**：没有网络、没有数据库、没有 LLM 调用。流水线（``analyze`` / ``runner``）只从这里
读阈值与上限，改策略就改这一个文件。

tier 的含义：tier 决定一个源要不要走评分环节，以及多少分算“值得进日报”。
- ``T1`` / ``T1_5`` / ``T2``：有 tier 的源走完整流水线，``attention >= TIER_THRESHOLD[tier]`` 才入选。
- 没 tier 的源（GitHub 榜单、arXiv、社区流、聚合号等）在 ``analyze`` 里 ``prefilter="SKIP"``，
  只跑结构化 + 摘要，不进竞争性评分——它们量大、噪声高，评分的性价比不划算。

``SOURCE_TIER`` 的 key 必须和 ``app/fetchers/*.py`` 里的 ``SOURCE_NAME`` 逐字一致（含大小写、空格、
中文）。``tests/test_editorial_policy.py`` 会枚举全部抓取器校验这一点：新加一个抓取器却没在这里
分级，测试会失败。
"""

from __future__ import annotations

import logging
import os

logger = logging.getLogger("ai-news-oss")

# 每个 tier 的入选门槛（attention 分）。
TIER_THRESHOLD: dict[str, int] = {"T1": 60, "T1_5": 65, "T2": 76}

# 源名 → tier。key 是 fetcher 的 SOURCE_NAME 原文，不要改写。
SOURCE_TIER: dict[str, str] = {
    # T1：一线厂商与头部实验室，漏一条的代价比误收一条大。
    "OpenAI": "T1",
    "Anthropic": "T1",
    "Google DeepMind": "T1",
    "Google Research": "T1",
    "Meta AI": "T1",
    "Mistral AI": "T1",
    "NVIDIA Blog": "T1",
    "HuggingFace": "T1",
    "Microsoft Research": "T1",
    "xAI": "T1",
    "Cohere": "T1",
    # T1_5：厂商自己的云/产品博客，权威但偏产品公告，比 T1 稍收一点。
    "Azure AI Blog": "T1_5",
    # T2：行业媒体与中文科技媒体，量大，门槛抬高以压住噪声。
    "TechCrunch AI": "T2",
    "Ars Technica AI": "T2",
    "VentureBeat AI": "T2",
    "MIT News AI": "T2",
    "The Batch": "T2",
    "MarkTechPost": "T2",
    "AIHOT": "T2",
    "IT之家": "T2",
    "量子位": "T2",
}

# 源名 → ``taxonomy.ENTITIES`` 的实体 id：T1 源的 ``来源账号主体`` 靠这张表填。
# 只收 ENTITIES 里真实存在的公司；``Mistral AI`` / ``Cohere`` 暂无对应主体，故意不给
# （tests 里断言每个值都在 ENTITIES 内，免得以后加错）。
# DeepMind 挂在 ``google`` 名下，``Azure AI Blog`` 与 ``Microsoft Research`` 都归 ``microsoft``。
SOURCE_ENTITY: dict[str, str] = {
    "OpenAI": "openai",
    "Anthropic": "anthropic",
    "Google DeepMind": "google",
    "Google Research": "google",
    "Meta AI": "meta",
    "NVIDIA Blog": "nvidia",
    "HuggingFace": "hugging-face",
    "Microsoft Research": "microsoft",
    "xAI": "xai",
    "Azure AI Blog": "microsoft",
}

# 评分要对同一个条目独立打两次（取平均，任一缺失则不算分）：单次采样抖动太大，
# 两次都过关才说明这条真的够格。
SCORE_CALLS = 2

# 只用来“浏览”的源（无 tier）的门槛与理解门槛：见 TIER_THRESHOLD 的说明。
BROWSE_FLOOR = 40
UNDERSTAND_FLOOR = 50

# 每轮最多处理多少条；只看最近 24 小时抓到的条目。
TICK_LIMIT = 30
WINDOW_HOURS = 24

# 日调用上限的环境变量名；0 = 不限。
_DAILY_CAP_ENV = "EDITORIAL_DAILY_CAP"


def daily_cap() -> int:
    """当日 LLM 调用上限；``0``（或未设置）= 不限。

    每次调用都重新读环境变量：测试和运维都靠 monkeypatch/setenv 在运行期改这个开关。
    取值非法（非整数、负数）时**大声退回 0**：写错了就当没设，但日志里必须留下痕迹——
    静默把上限变成"不限"会让这个开关形同虚设，而它存在的意义就是防跑飞。
    """
    raw = os.environ.get(_DAILY_CAP_ENV, "0").strip()
    try:
        n = int(raw)
    except ValueError:
        logger.warning("EDITORIAL_DAILY_CAP=%r 不是整数，按 0（不限）处理", raw)
        return 0
    if n < 0:
        logger.warning("EDITORIAL_DAILY_CAP=%d 为负，按 0 处理", n)
        return 0
    return n


def threshold_for(source_name: str) -> int | None:
    """源名 → 入选门槛；没有 tier 的源返回 ``None``（调用方据此跳过评分）。"""
    tier = SOURCE_TIER.get(source_name)
    if tier is None:
        return None
    return TIER_THRESHOLD[tier]
