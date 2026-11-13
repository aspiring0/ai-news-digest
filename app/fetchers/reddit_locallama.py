"""r/LocalLLaMA 热帖：开源社区一手实践流（Reddit 官方 Atom RSS，无需 key）。

定位差异化（v0.4.9）：新闻源报道"发生了什么"，社区流呈现"大家在做什么/吵什么"
（新模型本地实测、矿卡改装、推理内核优化、权重存档讨论）。与 Hacker News AI 互补。

注意：Reddit 对匿名 UA 敏感，使用带产品标识的描述性 UA。
"""
from .base import NewsItem, parse_rss

SOURCE_NAME = "r/LocalLLaMA"
FEED_URL = "https://www.reddit.com/r/LocalLLaMA/hot/.rss"
SCORE_CLASS = "rss"
HEADERS = {"User-Agent": "ai-news-oss/0.4.9 (+self-hosted AI news aggregator)"}


def fetch() -> list[NewsItem]:
    return parse_rss(FEED_URL, SOURCE_NAME, limit=15, headers=HEADERS)
