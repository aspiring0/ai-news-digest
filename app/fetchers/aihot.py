"""AIHOT 精选（24h 窗口）：中文 AI 资讯精选站，公开 RSS。

注意：AIHOT 曾用域名 aihot.virxact.com，已公告 2026-10-31 起停用，
现用 https://aihot.news/feed.xml（已于 2026-10-13 实测可用）。

v0.4.8 修复「点击跳转到 AIHOT」：RSS 的 <link> 是 AIHOT 站内页
（aihot.news/items/...），直接入库会导致用户点击后落到 AIHOT 站内而非
原文出处。真实原文 URL 藏在 <description> 的「🔗 <a href=…>阅读原文</a>」
锚点里——本模块自行解析（不走 parse_rss）：
- 提取「阅读原文」href 作为条目 URL；提取不到时回退站内页（保证不丢条目）
- 摘要去掉「🔗 阅读原文 / via AIHOT · 站内链」尾巴，只留正文
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timezone

import feedparser
import requests

from .base import HEADERS, FETCH_TIMEOUT, NewsItem, _clean_summary, to_utc

logger = logging.getLogger("ai-news-oss")

SOURCE_NAME = "AIHOT"
FEED_URL = "https://aihot.news/feed.xml"
LIMIT = 30
# AIHOT 采用上游分：RSS 未带分数，记 None，由 scorer 按规则补
SCORE_CLASS = "aihot"

# 「<a href="https://real.example/x">阅读原文</a>」→ 取 href（属性顺序不敏感）
_ORIGIN_RE = re.compile(
    r'<a\s+[^>]*?href="(https?://[^"]+)"[^>]*>\s*阅读原文\s*</a>', re.IGNORECASE
)
# 摘要尾部标记：🔗 阅读原文 段之前才是正文（清洗后的纯文本同样适用）
_TAIL_RE = re.compile(r"\s*(🔗|via\s+AIHOT).*$", re.DOTALL)


def _origin_url(desc_html: str) -> str | None:
    """从 RSS 描述 HTML 提取「阅读原文」锚点的原文 URL；自链（aihot.news）不算。"""
    for m in _ORIGIN_RE.finditer(desc_html or ""):
        url = m.group(1)
        if "aihot.news" not in url:
            return url
    return None


def _strip_tail(text: str) -> str:
    """去掉摘要尾部「🔗 阅读原文 / via AIHOT · …」。"""
    return _TAIL_RE.sub("", text or "").strip()


def fetch() -> list[NewsItem]:
    items: list[NewsItem] = []
    try:
        resp = requests.get(FEED_URL, headers=HEADERS, timeout=FETCH_TIMEOUT)
        resp.raise_for_status()
        feed = feedparser.parse(resp.content)
        for entry in feed.entries[:LIMIT]:
            title = (entry.get("title") or "").strip()
            link = (entry.get("link") or "").strip()
            raw_summary = (entry.get("summary") or entry.get("description") or "").strip()
            if not title or not link:
                continue
            published = None
            for key in ("published_parsed", "updated_parsed"):
                parsed = entry.get(key)
                if parsed:
                    published = to_utc(
                        datetime(*parsed[:6], tzinfo=timezone.utc)
                    )
                    break
            summary = _strip_tail(_clean_summary(raw_summary) or "")
            items.append(
                NewsItem(
                    title=title,
                    # 关键修复：原文链接优先，站内页只作兜底
                    url=_origin_url(raw_summary) or link,
                    source_name=SOURCE_NAME,
                    published_at=published,
                    summary=summary or None,
                )
            )
    except Exception as e:  # noqa: BLE001 - 单个源失败只记日志
        logger.warning("RSS 解析失败 [%s] %s: %s", SOURCE_NAME, FEED_URL, e)
    return items
