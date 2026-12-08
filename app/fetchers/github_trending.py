"""GitHub Trending：官方无 API，解析公开 HTML 页面。

页面结构（2026-10-13 实测）：每个 <article> 一块，
仓库链接形如 href="/owner/repo"，描述在正文文本里。
GitHub 页面结构可能变化，解析失败只记日志不抛异常。
"""
import logging
import os
import re
from datetime import datetime, timezone

import requests

from .base import HEADERS, FETCH_TIMEOUT, NewsItem

logger = logging.getLogger("ai-news-oss")

SOURCE_NAME = "GitHub Trending"
TRENDING_URL = "https://github.com/trending?since=daily"
SCORE_CLASS = "ph"  # 70 起按位置递减
# v0.5.2：语言分榜（总榜 25 条上限且 URL 去重后条目偏少）。Jupyter 榜多为
# AI/ML notebook 仓库，与主题高度相关；Rust 榜虽小但 AI 基础设施多。
LANG_BOARDS = ("python", "typescript", "rust", "jupyter-notebook")

# ---- trending 刷星垃圾仓库过滤（issue: 用户反馈假宣传仓库混入）----
# 刷星仓库特征：创建极新 + 短期刷高 star + fork 极少 + 描述关键词堆砌
SPAM_DESC_PAT = re.compile(
    r"(download\s*free|free\s*download|crack|keygen|portable|预激活|破解|免费下载)",
    re.I,
)
# 团伙指纹：同一批账号批量建仓，仓库名共享固定"品牌词"。这类词组合在真实
# AI 项目里几乎不会出现，命中即拦，不依赖 Jev 置信度（低置信度漏放兜底）。
# 实测来源：2026-12 一批 ~30 个账号批量建 "coregold-usdt-vcc-*" 仓库刷 star。
SPAM_GANG_PAT = re.compile(
    r"(coregold|usdt[-_ ]?vcc|vcc[-_ ]?(virtual|guide|ai)|virtual[-_ ]?card[-_ ]?(apple|google))",
    re.I,
)


def _fetch_repo_meta(owner_repo: str) -> dict | None:
    """调 GitHub API 取仓库元信息。失败返回 None（保守放行）。

    配了 GITHUB_TOKEN（systemd 注入）时限额 5000/h，否则匿名 60/h。
    """
    headers = dict(HEADERS)
    gh_token = os.environ.get("GITHUB_TOKEN", "")
    if gh_token:
        headers["Authorization"] = f"Bearer {gh_token}"
    try:
        resp = requests.get(
            f"https://api.github.com/repos/{owner_repo}",
            headers=headers,
            timeout=FETCH_TIMEOUT,
        )
        resp.raise_for_status()
        return resp.json()
    except Exception as e:  # noqa: BLE001
        logger.info("[GitHub] 仓库元信息获取失败，放行 %s: %s", owner_repo, e)
        return None


def _age_days(meta: dict) -> int | None:
    try:
        created = datetime.fromisoformat(meta["created_at"].replace("Z", "+00:00"))
        return (datetime.now(timezone.utc) - created).days
    except (KeyError, ValueError):
        return None


def _is_spam_repo(owner_repo: str, desc: str) -> bool:
    """规则闸：GitHub API 判断是否刷星垃圾仓库。API 失败时保守放行。

    命中任一规则即拦截：
    1. 创建 <30 天 且 star ≥100 且 fork/star < 0.1（短期刷量，无真实使用）
    2. 描述含盗版/下载类关键词 且 创建 <60 天
    """
    meta = _fetch_repo_meta(owner_repo)
    if meta is None:
        return False
    return _rule_spam(owner_repo, desc, meta)


def _rule_spam(owner_repo: str, desc: str, meta: dict) -> bool:
    """纯规则判断（meta 已取得，不重复调 API）。"""
    # 团伙指纹：不看年龄/star，命中即拦（meta 缺失/解析失败时也生效）
    if SPAM_GANG_PAT.search(owner_repo) or SPAM_GANG_PAT.search(desc):
        logger.info("[GitHub] 规则拦截团伙指纹仓库 %s", owner_repo)
        return True

    age = _age_days(meta)
    if age is None:
        return False
    stars = meta.get("stargazers_count") or 0
    forks = meta.get("forks_count") or 0
    api_desc = meta.get("description") or ""

    if age < 30 and stars >= 100 and (forks / max(stars, 1)) < 0.1:
        logger.info("[GitHub] 规则拦截疑似刷星仓库 %s（age=%dd stars=%d forks=%d）",
                    owner_repo, age, stars, forks)
        return True
    if SPAM_DESC_PAT.search(desc) and age < 60:
        logger.info("[GitHub] 规则拦截疑似垃圾描述仓库 %s（age=%dd）", owner_repo, age)
        return True
    if SPAM_DESC_PAT.search(api_desc) and age < 60:
        logger.info("[GitHub] 规则拦截疑似垃圾描述仓库 %s（API desc, age=%dd）", owner_repo, age)
        return True
    return False


# ---- LLM 闸：规则放行后的边缘案例判断（复用用户自配默认引擎）----
SPAM_JUDGE_PROMPT = (
    "你是 GitHub Trending 垃圾仓库审核员。下面是若干个仓库的信息，"
    "判断哪些是刷量/假宣传仓库（SEO 关键词堆砌、名不副实的下载站广告、"
    "账号名和仓库名像随机词组合、描述与内容不符、star 由刷量而来）。\n"
    "注意：新创建但内容真实、爆火的项目不是垃圾；小众但正经的工具也不是垃圾。\n"
    "输出严格 JSON 数组，只包含判定为垃圾的仓库编号，如 [1,3]；"
    "没有垃圾则输出 []。只输出 JSON。"
)


def _llm_engine_ready() -> bool:
    """是否配置了默认聊天引擎（供 LLM 闸兜底）。"""
    try:
        from ..providers import get_default
        return bool(get_default())
    except ImportError:
        return False


def _llm_spam_check(candidates: list[dict]) -> set[str]:
    """LLM 批量判断。candidates 每项含 owner_repo/desc/meta。
    返回判为垃圾的 owner_repo 集合。无引擎或调用失败返回空集（降级为纯规则）。
    """
    if not candidates:
        return set()
    try:
        from ..providers import chat_url, get_default  # 延迟导入避免环依赖
    except ImportError:
        return set()
    provider = get_default()
    if not provider:
        logger.info("[GitHub] 未配置默认引擎，垃圾过滤仅用规则闸")
        return set()

    lines = []
    for i, c in enumerate(candidates, 1):
        meta = c["meta"] or {}
        age = _age_days(meta) if meta else None
        lines.append(
            f"{i}. {c['owner_repo']} | 描述: {meta.get('description') or c['desc'][:100]} "
            f"| 创建天数: {age} | stars: {meta.get('stargazers_count')} "
            f"| forks: {meta.get('forks_count')} | 语言: {meta.get('language')}"
        )
    try:
        resp = requests.post(
            chat_url(provider["id"], provider["base_url"]),
            headers={"Authorization": f"Bearer {provider['api_key']}",
                     "Content-Type": "application/json"},
            json={
                "model": provider.get("model") or "default",
                "messages": [
                    {"role": "system", "content": SPAM_JUDGE_PROMPT},
                    {"role": "user", "content": "\n".join(lines)},
                ],
                "temperature": 0,
                "max_tokens": 500,
            },
            timeout=60,
        )
        resp.raise_for_status()
        content = resp.json()["choices"][0]["message"]["content"].strip()
        if content.startswith("```"):
            content = content.strip("`").strip()
            if content.lower().startswith("json"):
                content = content[4:].strip()
        verdicts = {int(n) for n in re.findall(r"\d+", content)} if content else set()
    except Exception as e:  # noqa: BLE001
        logger.warning("[GitHub] LLM 垃圾判定调用失败（本轮仅用规则闸）: %s", e)
        return set()

    spam = set()
    for i, c in enumerate(candidates, 1):
        if i in verdicts:
            spam.add(c["owner_repo"])
            logger.info("[GitHub] LLM 拦截疑似垃圾仓库 %s", c["owner_repo"])
    return spam


# ---- Jev 闸（TypeSafe AI 分类模型）：用户指定的垃圾判定引擎 ----
JEV_API_URL = "https://api.typesafe.ai/v1/systemone"
JEV_MODEL = "jev-latest"
JEV_CONFIDENCE_MIN = 0.6  # 置信度低于此值不拦截（宁可漏放不误杀）


def _jev_api_key() -> str:
    """Jev key 来源：环境变量 TYPESAFE_API_KEY（systemd unit 注入）。"""
    return os.environ.get("TYPESAFE_API_KEY", "")


def _jev_judge_repo(c: dict, api_key: str) -> bool:
    """单个仓库过 Jev choice 分类。异常/低置信度返回 False（放行）。"""
    meta = c["meta"] or {}
    age = _age_days(meta) if meta else None
    state = (
        f"GitHub trending 仓库：{c['owner_repo']}\n"
        f"描述：{meta.get('description') or c['desc'][:120]}\n"
        f"创建天数：{age}；stars：{meta.get('stargazers_count')}；"
        f"forks：{meta.get('forks_count')}；主语言：{meta.get('language')}"
    )
    body = {
        "model": JEV_MODEL,
        "state": state,
        "questions": {
            "spam": {
                "type": "choice",
                "instructions": "该仓库是否为刷星/假宣传垃圾仓库（SEO 关键词堆砌、下载站广告、名不副实、star 由刷量而来）。新建但内容真实、短期爆火的正经项目不算垃圾。",
                "criteria": {
                    "spam": "刷量或假宣传垃圾仓库",
                    "legit": "正常真实项目",
                },
            }
        },
    }
    try:
        resp = requests.post(
            JEV_API_URL,
            headers={"Authorization": f"Bearer {api_key}",
                     "Content-Type": "application/json"},
            json=body,
            timeout=30,
        )
        resp.raise_for_status()
        answer = resp.json()["answers"]["spam"]
        choice = answer.get("choice")
        confidence = answer.get("confidence") or 0
        if choice == "spam" and confidence >= JEV_CONFIDENCE_MIN:
            logger.info("[GitHub] Jev 拦截垃圾仓库 %s（confidence=%.2f）",
                        c["owner_repo"], confidence)
            return True
        logger.info("[GitHub] Jev 放行 %s（choice=%s confidence=%.2f）",
                    c["owner_repo"], choice, confidence)
    except Exception as e:  # noqa: BLE001
        logger.warning("[GitHub] Jev 判定调用失败（放行）%s: %s", c["owner_repo"], e)
    return False


def _jev_spam_check(candidates: list[dict]) -> set[str]:
    """Jev 闸：逐仓判定，返回垃圾 owner_repo 集合。未配 key 返回空集。"""
    api_key = _jev_api_key()
    if not api_key:
        return set()
    return {c["owner_repo"] for c in candidates if _jev_judge_repo(c, api_key)}



def _parse_board(url: str, limit: int) -> list[dict]:
    """解析单个 trending 榜单页，返回 [{owner_repo, desc, title, repo_path}]（未过滤）。"""
    out: list[dict] = []
    resp = requests.get(url, headers=HEADERS, timeout=FETCH_TIMEOUT)
    resp.raise_for_status()
    articles = re.findall(r"<article[^>]*>(.*?)</article>", resp.text, re.S)
    for art in articles[:limit]:
        # 取第一个"恰好两段路径"的站内链接，排除 login/apps/sponsors 等噪音
        repo_path = None
        for href in re.findall(r'href="(/[^"?#]+)"', art):
            if re.fullmatch(r"/[A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+", href) and not href.startswith(
                ("/login", "/apps/", "/sponsors/")
            ):
                repo_path = href
                break
        if not repo_path:
            continue
        owner_repo = repo_path.strip("/")
        # 描述：去掉标签后的第一段有效文本
        text = re.sub(r"<[^>]+>", " ", art)
        text = re.sub(r"\s+", " ", text).strip()
        # 去掉 "Star owner / repo" 前缀噪音
        desc = ""
        parts = text.split(owner_repo.replace("/", " / "))
        if len(parts) > 1:
            desc = parts[1].strip()
            # 截掉末尾的 "TypeScript 173,836 ... stars today" 统计噪音
            desc = re.split(r"\d[\d,]*\s+stars today", desc)[0].strip()
            desc = re.sub(r"\s{2,}", " ", desc)
        title = owner_repo + (f"：{desc[:80]}" if desc else "")
        out.append({"owner_repo": owner_repo, "desc": desc, "title": title, "repo_path": repo_path})
    return out


def _known_repos() -> set[str]:
    """库里已有的 GitHub 仓库 URL（已过三闸的老朋友，不再重复审查）。"""
    from .. import db

    with db._connect() as conn:
        rows = conn.execute(
            "SELECT url FROM news_items WHERE source_name IN (?, ?)", (SOURCE_NAME, "Star 飙升")
        ).fetchall()
    return {r["url"] for r in rows}


def fetch(limit: int = 15) -> list[NewsItem]:
    """抓总榜 + 各语言榜，合并去重后过三闸过滤。

    v0.5.2：单榜 25 条上限且 URL 去重后条目数偏少（用户反馈只有 2 页），
    改抓总榜 + Python/TypeScript/Rust/Jupyter 四个语言榜，候选 ×3~4。
    """
    items: list[NewsItem] = []
    candidates: list[dict] = []
    seen: set[str] = set()
    try:
        boards = [TRENDING_URL] + [f"{TRENDING_URL.rsplit('?', 1)[0]}/{lang}?since=daily" for lang in LANG_BOARDS]
        raw: list[dict] = []
        for url in boards:
            try:
                board = _parse_board(url, limit)
            except Exception as e:  # noqa: BLE001 - 单榜失败不影响其他榜
                logger.info("[GitHub] 榜单解析失败 %s: %s", url, e)
                continue
            for c in board:
                if c["owner_repo"] not in seen:
                    seen.add(c["owner_repo"])
                    raw.append(c)

        # 已入库的仓库不再审查（省 API/Jev 配额）；只对新仓库取 meta 并过三闸
        known = _known_repos()
        new_repos = [c for c in raw if f"https://github.com{c['repo_path']}" not in known]
        for c in new_repos:
            meta = _fetch_repo_meta(c["owner_repo"])
            if meta is not None and _rule_spam(c["owner_repo"], c["desc"], meta):
                continue
            candidates.append({**c, "meta": meta})

        # 三闸过滤：规则闸（已过）→ Jev 闸（配了 TYPESAFE_API_KEY 优先）
        # → 通用 LLM 闸（配了默认聊天引擎时兜底）。后两者失败均自动降级。
        jev_spam = _jev_spam_check(candidates)
        llm_spam = _llm_spam_check(candidates) if not jev_spam and _llm_engine_ready() else set()
        model_spam = jev_spam or llm_spam
        for c in candidates:
            if c["owner_repo"] in model_spam:
                continue
            meta = c["meta"] or {}
            items.append(
                NewsItem(
                    title=c["title"],
                    url=f"https://github.com{c['repo_path']}",
                    source_name=SOURCE_NAME,
                    published_at=None,  # trending 无发布时间，入库记抓取时间
                    stars=meta.get("stargazers_count"),
                    forks=meta.get("forks_count"),
                    language=meta.get("language"),
                )
            )
        logger.info(
            "[GitHub] %d 榜合并 %d 候选，新仓库 %d，拦截 %d，入库 %d",
            len(boards), len(raw), len(new_repos), len(new_repos) - len(items), len(items),
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("GitHub Trending 解析失败: %s", e)
    return items
