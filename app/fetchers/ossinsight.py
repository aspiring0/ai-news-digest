"""GitHub Star 飙升：用 GitHub 搜索 API 拉取本周新建 + star 增速最快的 AI 项目。

接口：GET https://api.github.com/search/repositories?q=created:>N天前+topic:ai&sort=stars
配了 GITHUB_TOKEN 限额 30 次/分钟（匿名 10 次/分钟），4 小时一轮完全够用。

v0.5.1：接入与 GitHub Trending 相同的三闸垃圾过滤（规则 / Jev / LLM）——
搜索「新建 + topic:ai」正是刷星团伙的主战场（同一批账号批量建仓刷 star），
搜索 API 返回的 items 已含完整仓库元数据，无需二次查询。
"""
import logging
import os
from datetime import datetime, timedelta, timezone

import requests

from .base import HEADERS, FETCH_TIMEOUT, NewsItem

logger = logging.getLogger("ai-news-oss")

SOURCE_NAME = "Star 飙升"
API_URL = "https://api.github.com/search/repositories"
SCORE_CLASS = "ph"  # 与 ProductHunt/GitHub 同级


def fetch(limit: int = 15) -> list[NewsItem]:
    items: list[NewsItem] = []
    # 多拉 4 倍候选：刷星仓库 star 虚高排在搜索结果前列，过滤后才能凑满 limit
    fetch_n = min(limit * 4, 100)
    # 本周新建 + topic 含 AI/LLM/agent 的仓库，按 star 倒序
    cutoff = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%d")
    headers = {**HEADERS, "Accept": "application/vnd.github.v3+json"}
    gh_token = os.environ.get("GITHUB_TOKEN", "")
    if gh_token:
        headers["Authorization"] = f"Bearer {gh_token}"
    try:
        resp = requests.get(
            API_URL,
            params={
                "q": f"created:>{cutoff} topic:ai",
                "sort": "stars",
                "order": "desc",
                "per_page": min(fetch_n, 100),
            },
            headers=headers,
            timeout=FETCH_TIMEOUT,
        )
        resp.raise_for_status()
        repos = resp.json().get("items") or []
    except Exception as e:  # noqa: BLE001
        logger.warning("GitHub Star 飙升拉取失败: %s", e)
        return items

    # 延迟导入：避免与 trending 模块形成环依赖
    from .github_trending import _jev_spam_check, _llm_engine_ready, _llm_spam_check, _rule_spam

    now = datetime.now(timezone.utc)
    candidates: list[dict] = []
    for r in repos[:fetch_n]:
        full_name = r.get("full_name", "")
        if not full_name:
            continue
        desc = (r.get("description") or "").strip()
        # ① 规则闸（必跑，零成本）
        if _rule_spam(full_name, desc, r):
            continue
        candidates.append({"owner_repo": full_name, "desc": desc, "meta": r, "repo": r})

    # ② Jev 闸 → ③ LLM 兜底闸（配了才跑，失败自动降级）
    jev_spam = _jev_spam_check(candidates)
    llm_spam = _llm_spam_check(candidates) if not jev_spam and _llm_engine_ready() else set()
    model_spam = jev_spam | llm_spam

    for c in candidates:
        if c["owner_repo"] in model_spam:
            continue
        r = c["repo"]
        stars = r.get("stargazers_count") or 0
        lang = r.get("language") or ""
        desc = c["desc"][:80]
        title = f"⭐ +{stars:,} {c['owner_repo']}"
        if lang:
            title += f"（{lang}）"
        if desc:
            title += f" —— {desc}"
        items.append(
            NewsItem(
                title=title,
                url=f"https://github.com/{c['owner_repo']}",
                source_name=SOURCE_NAME,
                published_at=now,
                stars=stars,
                forks=r.get("forks_count"),
                language=lang or None,
            )
        )
        if len(items) >= limit:
            break
    blocked = len(repos) - len(items)
    logger.info(
        "[%s] 候选 %d，拦截 %d，入库 %d", SOURCE_NAME, len(repos), blocked, len(items),
    )
    return items
