"""FastAPI 入口：热榜 / 时间线 / 收藏 / 日报 / 主题 / 设置；启动时先抓一次，再开定时任务。"""
from __future__ import annotations

import logging
import os
import re
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from math import ceil
from zoneinfo import ZoneInfo

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from . import agent as agent_mod, classifier, db, free_tiers, heat, profile as profile_mod, providers, radar, scheduler, summarizer, updatecheck
from .editorial import taxonomy
from .fetch_all import run_once
from .logutil import setup_logging

setup_logging()
logger = logging.getLogger("ai-news-oss")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
templates = Jinja2Templates(directory=os.path.join(BASE_DIR, "..", "templates"))
# 热度分档/徽章/推荐理由的 Jinja 注册：模板里用 {{ x|source_color }}、why_text(it)、badge(it, now)。
# heat 是纯函数模块（无 IO），注册在 env 上供所有模板共用。
templates.env.filters["source_color"] = heat.source_color
templates.env.globals["why_text"] = heat.why_text
templates.env.globals["badge"] = heat.badge
# v0.7：AIHOT 分类 key → 中文标签（卡片推荐理由行用）
_CATEGORY_LABELS = {c["key"]: c["label"] for c in taxonomy.CATEGORIES}
templates.env.globals["category_label"] = lambda k: _CATEGORY_LABELS.get(k, k)
STATIC_DIR = os.path.join(BASE_DIR, "..", "static")

PER_PAGE = 20
# 时间线分页单位是「北京自然日」而不是条数（一页固定 N 天，条数浮动）
DAYS_PER_PAGE = 3
TIMELINE_DAY_CAP = 60  # 单日最多渲染条数（v0.6.1：一页 3 天无上限曾达 626KB）
LOCAL_TZ = ZoneInfo(os.environ.get("TZ", "Asia/Shanghai"))


def _mark_bookmarks(items: list[dict]) -> list[dict]:
    """给条目打上收藏标记（批量查一次）。"""
    with db._connect() as conn:
        urls = {r[0] for r in conn.execute("SELECT url FROM bookmarks").fetchall()}
    for it in items:
        it["bookmarked"] = it["url"] in urls
    return items


def _day_key(label: str, items: list[dict]) -> str:
    """日期头的折叠状态键：ISO 日期（YYYY-MM-DD），不是显示标签。

    显示标签里有「今天/昨天」，隔天就漂移——用它当 localStorage 键会让折叠状态
    在第二天错位。优先取当天首条的北京时间日期（跨 UTC 日界/跨年都正确），
    条目全无时间时才退回标签里的「X月Y日」+ 当前北京年。
    """
    for it in items:
        ts = it.get("published_at") or it.get("fetched_at")
        if ts is not None:
            return ts.astimezone(LOCAL_TZ).date().isoformat()
    m = re.search(r"(\d{1,2})月(\d{1,2})日", label or "")
    if m:
        return f"{datetime.now(LOCAL_TZ).year:04d}-{int(m.group(1)):02d}-{int(m.group(2)):02d}"
    return label or ""      # 兜底：标签本身就唯一时至少还能记住


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 启动时建表；首抓放后台线程（30 个源顺序抓最坏数分钟，不能阻塞服务就绪——
    # 30 源 × 25s 超时的尾部风险，页面为空提示由 AGENTS.md 既定语义覆盖）
    db.init_db()

    def _first_fetch():
        try:
            summary = run_once()
            logger.info("首次抓取完成：%s", summary.get("_total"))
        except Exception as e:  # noqa: BLE001 - 首次失败不阻塞服务启动
            logger.warning("首次抓取失败，稍后定时任务会重试: %s", e)

    logger.info("启动抓取（首次，后台）…")
    threading.Thread(target=_first_fetch, name="first-fetch", daemon=True).start()
    scheduler.start()
    yield
    scheduler.scheduler.shutdown(wait=False)


app = FastAPI(title="AI 资讯聚合（开源版）", lifespan=lifespan)

# ---- PWA 静态资源（manifest/sw/icons） ----
from fastapi.responses import FileResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402

if os.path.isdir(STATIC_DIR):
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/manifest.json", include_in_schema=False)
def manifest():
    return FileResponse(os.path.join(STATIC_DIR, "manifest.json"), media_type="application/manifest+json")


@app.get("/sw.js", include_in_schema=False)
def service_worker():
    return FileResponse(os.path.join(STATIC_DIR, "sw.js"), media_type="application/javascript")


@app.get("/", include_in_schema=False)
def index():
    return RedirectResponse(url="/hot")


@app.get("/hot")
def hot(request: Request, page: int = 1, personal: int = 0):
    """热榜（故事级）：同一事件多源合并为一席。personal=1 应用兴趣画像（为我精选）。"""
    page = max(1, page)
    prof = profile_mod.load_profile() if personal else None
    items, total = db.get_hot_stories(page=page, per_page=PER_PAGE, profile=prof)
    items = _mark_bookmarks(items)
    # 页内分位分档（hot/warm/cool）写回 items，卡片按 heat_tier 渲染胶囊
    heat.assign_heat_tier(items)
    st = db.stats()
    total_pages = max(1, (total + PER_PAGE - 1) // PER_PAGE)
    # 头条特殊处理（v0.3.7）：top1 有摘要缓存时，lead 区内联中文解释
    lead_summary = None
    if page == 1 and items:
        cached = db.get_summary(items[0]["url"])
        if cached:
            plain = cached.get("plain", "")
            lead_summary = {
                "core": cached.get("core", ""),
                "plain": (plain[:160] + "…") if len(plain) > 160 else plain,
            }
    # 侧栏「当前热点 TOP10」：客观热榜（不随 personal 画像变），复用故事缓存
    top10, _ = db.get_hot_stories(page=1, per_page=10)
    # 徽章（爆/新/发酵中）判定基准：整页只取一次 tz-aware 的 UTC now，保证同页口径一致
    now = datetime.now(timezone.utc)
    return templates.TemplateResponse(
        request,
        "hot.html",
        {
            "items": items, "stats": st, "page": page,
            "total_pages": total_pages, "total": total,
            "per_page": PER_PAGE,
            "lead_summary": lead_summary,
            "personal": bool(personal),
            "has_profile": profile_mod.load_profile() is not None,
            "top10": top10,
            "now": now,
        },
    )


@app.get("/timeline")
def timeline(request: Request, page: int = 1):
    """时间线：服务端按北京日分桶，一页 = DAYS_PER_PAGE 天（日期头即分页边界）。"""
    page = max(1, page)
    days, total_days = db.get_timeline_days(page, DAYS_PER_PAGE)
    total_pages = max(1, ceil(total_days / DAYS_PER_PAGE))
    if page > total_pages:
        # 越界页码夹到末页并重取：只改 page 会让末页渲染成「暂无数据」
        page = total_pages
        days, total_days = db.get_timeline_days(page, DAYS_PER_PAGE)
    # 热度按「整页」分位（spec D4b）：按天分档时 6 条/天的小桶永远进不了 hot
    heat.assign_heat_tier([it for _label, its in days for it in its])
    # 折叠状态键用 ISO 日期，不用带「今天/昨天」的显示标签；每天截到 TIMELINE_DAY_CAP 条，
    # 多出的只计数（hidden）——一页 3 天无上限时曾达 626KB（~293 卡），单日爆发（arXiv dump +
    # release 洪峰）会再翻几倍。截断保证页面体积有界，日期分组结构不变。
    days = [
        (label, _day_key(label, its), its[:TIMELINE_DAY_CAP], max(0, len(its) - TIMELINE_DAY_CAP))
        for label, its in days
    ]
    for _label, _key, its, _hidden in days:
        _mark_bookmarks(its)
    return templates.TemplateResponse(
        request,
        "timeline.html",
        {
            "days": days,
            "page": page,
            "total_pages": total_pages,
            "total_days": total_days,
        },
    )


# ---------------- GitHub 生态独立视图（Trending / Releases / Star 飙升） ----------------

GITHUB_SOURCES = ("GitHub Trending", "GitHub Releases", "Star 飙升")
GITHUB_SOURCE_KEYS = {"trending": "GitHub Trending", "releases": "GitHub Releases", "stars": "Star 飙升"}


def _github_items(
    page: int,
    per_page: int,
    min_stars: int = 0,
    source: str = "",
) -> tuple[list[dict], int]:
    """三源混排按 hot_score 倒序 + 屏蔽过滤 + 收藏标记，分页返回。

    min_stars：star 门槛筛选（仅对带 star 数据的条目生效，releases 等无 star 条目不受限）。
    source：'' 全部 / trending / releases / stars。
    """
    sources = (GITHUB_SOURCE_KEYS[source],) if source in GITHUB_SOURCE_KEYS else GITHUB_SOURCES
    marks = ",".join("?" * len(sources))
    with db._connect() as conn:
        rows = conn.execute(
            f"SELECT * FROM news_items WHERE source_name IN ({marks})", sources
        ).fetchall()
    items = db._filter_blocked([db._row_to_dict(r) for r in rows])
    if min_stars > 0:
        # 有 star 数据的按门槛过滤；无 star 数据的（Releases）在门槛 >0 时视为不满足
        items = [x for x in items if (x.get("stars") or 0) >= min_stars]
    items.sort(key=lambda x: x["hot_score"], reverse=True)
    total = len(items)
    start = (max(1, page) - 1) * per_page
    return _mark_bookmarks(items[start:start + per_page]), total


@app.get("/github")
def github_page(request: Request, page: int = 1, min_stars: int = 0, source: str = ""):
    """GitHub 生态独立页：仓库趋势 / 版本发布 / Star 飙升按热度混排，支持 star 门槛与来源筛选。"""
    page = max(1, page)
    min_stars = min_stars if min_stars in (0, 100, 1000, 10000) else 0
    source = source if source in GITHUB_SOURCE_KEYS else ""
    items, total = _github_items(page, PER_PAGE, min_stars, source)
    heat.assign_heat_tier(items)
    total_pages = max(1, (total + PER_PAGE - 1) // PER_PAGE)
    return templates.TemplateResponse(
        request,
        "github.html",
        {
            "items": items,
            "page": page,
            "total_pages": total_pages,
            "total": total,
            "min_stars": min_stars,
            "source": source,
        },
    )


@app.get("/api/github")
def api_github(page: int = 1, min_stars: int = 0, source: str = ""):
    """GitHub 生态条目（JSON）：与时间线同构 {items, total, page, total_pages}。"""
    page = max(1, page)
    min_stars = min_stars if min_stars in (0, 100, 1000, 10000) else 0
    source = source if source in GITHUB_SOURCE_KEYS else ""
    items, total = _github_items(page, PER_PAGE, min_stars, source)
    total_pages = max(1, (total + PER_PAGE - 1) // PER_PAGE)
    return {"ok": True, "items": items, "total": total, "page": page, "total_pages": total_pages}


@app.get("/bookmarks")
def bookmarks_page(request: Request):
    items = db.get_bookmarks()
    return templates.TemplateResponse(request, "bookmarks.html", {"items": items})


# ---------------- v0.4.9：模型雷达（OpenRouter 数据产品） ----------------

RADAR_SOURCE = "模型雷达"


@app.get("/models")
def models_page(request: Request):
    """模型榜：AA 智能指数排行 + 筛选 chips + 未评测折叠 + 雷达事件流。"""
    f = request.query_params.get("f")
    f = f if f in ("cn", "ow", "free") else "all"
    snap_raw = db.get_model_snapshot()
    # 快照行主键是 model_id，而 radar.leaderboard 的入参契约取 id——必须先重映射，
    # 否则 leaderboard 里 m["id"] 直接 KeyError。
    snap = [{**r, "id": r["model_id"]} for r in snap_raw]
    lb = radar.leaderboard(snap)
    ranked = lb["ranked"]
    # 名次是「全量 AA 排名」，必须在筛选前固定：否则 ?f=cn 的第一行会把第 2 名显示成 1
    for i, m in enumerate(ranked):
        m["rank"] = i + 1
    if f == "cn":
        ranked = [m for m in ranked if m["is_cn"]]
    elif f == "ow":
        ranked = [m for m in ranked if m["open_weights"]]
    elif f == "free":
        # any_free：去重后 :free 变体可能被付费基名顶掉，用 base 级标记筛（v0.6.1）
        ranked = [m for m in ranked if m["any_free"]]

    now = datetime.now(timezone.utc)
    # 「免费可用」与「免费档」chip 同口径：都按去重后的 base 计数（v0.6.1）
    free_count = sum(1 for m in lb["ranked"] + lb["unevaluated"] if m["any_free"])
    fresh_count = 0
    for m in snap:
        dt = db._parse(m["created_at"])
        if dt and (now - dt).days <= 7:
            fresh_count += 1

    with db._connect() as conn:
        rows = conn.execute(
            "SELECT * FROM news_items WHERE source_name = ?"
            " ORDER BY fetched_at DESC LIMIT 30",
            (RADAR_SOURCE,),
        ).fetchall()
    events = [db._row_to_dict(r) for r in rows]
    events = db._filter_blocked(events)
    return templates.TemplateResponse(
        request,
        "models.html",
        {
            "snap_count": len(snap),
            "ev_count": len(lb["ranked"]),
            "free_count": free_count,
            "fresh_count": fresh_count,
            "ranked": ranked,
            "unevaluated": lb["unevaluated"],
            "f": f,
            "events": events,
        },
    )


# ---------------- v0.6：Token 羊毛（免费额度） ----------------


@app.get("/free-tokens")
def free_tokens_page(request: Request):
    """Token 羊毛：OpenRouter 快照里自动筛出的免费模型 + 人工核实过的各平台免费额度。

    人工条目全部写在 DATA_DIR/free_tiers.json（默认 data/；核实不到的条目不写），
    load() 对缺失/损坏文件返回空列表——页面照常 200，只是卡片区为空。
    """
    tiers = free_tiers.load()
    auto_models = free_tiers.from_snapshot(db.get_model_snapshot())
    return templates.TemplateResponse(
        request,
        "free_tokens.html",
        {
            "tiers": tiers,
            "auto_models": auto_models,
            "platform_count": len(tiers),
        },
    )


@app.post("/api/bookmark")
def api_bookmark(payload: dict):
    """收藏/取消收藏。body: {"url": ...}。返回 {"bookmarked": bool}。"""
    url = (payload.get("url") or "").strip()
    if not url:
        return JSONResponse({"ok": False, "message": "url 不能为空"}, status_code=400)
    try:
        state = db.toggle_bookmark(url)
    except KeyError:
        return JSONResponse({"ok": False, "message": "新闻不存在"}, status_code=404)
    if state:
        db.log_interaction("bookmark", url)  # 兴趣画像原料
    return {"ok": True, "bookmarked": state}


@app.get("/daily")
def daily(request: Request):
    """日报：今天（本地时区自然天）按 hot_score 取 top 20，按主题分组。"""
    now_local = datetime.now(LOCAL_TZ)
    day_start_local = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
    start_utc = day_start_local.astimezone(ZoneInfo("UTC")).isoformat()
    end_utc = (day_start_local + timedelta(days=1)).astimezone(ZoneInfo("UTC")).isoformat()
    with db._connect() as conn:
        rows = conn.execute(
            "SELECT * FROM news_items WHERE COALESCE(published_at, fetched_at) >= ?"
            " AND COALESCE(published_at, fetched_at) < ?",
            (start_utc, end_utc),
        ).fetchall()
    items = _mark_bookmarks([db._row_to_dict(r) for r in rows])
    items.sort(key=lambda x: x["hot_score"], reverse=True)
    items = items[:20]
    grouped = classifier.group_by_category(items)
    return templates.TemplateResponse(
        request,
        "daily.html",
        {
            "items": items,
            "grouped": grouped,
            "date_str": day_start_local.strftime("%Y-%m-%d"),
        },
    )


@app.get("/topics")
def topics(request: Request):
    """主题分类：近 3 天条目按关键词规则分组。"""
    cutoff = (datetime.now(ZoneInfo("UTC")) - timedelta(days=3)).isoformat()
    with db._connect() as conn:
        rows = conn.execute(
            "SELECT * FROM news_items WHERE COALESCE(published_at, fetched_at) >= ?",
            (cutoff,),
        ).fetchall()
    items = _mark_bookmarks([db._row_to_dict(r) for r in rows])
    items.sort(key=lambda x: x["hot_score"], reverse=True)
    grouped = classifier.group_by_category(items)
    return templates.TemplateResponse(request, "topics.html", {"grouped": grouped})


@app.get("/api/summary")
def api_summary(request: Request, url: str, regenerate: int = 0):
    """摘要：先查缓存；没有则走"抓正文→调模型→缓存"全链路。regenerate=1 强制重新生成。

    安全：仅支持站内条目（资讯库或收藏中的 URL）——防止把服务端当代理
    抓任意 URL（SSRF，含内网）；regenerate 的缓存删除也只对站内条目生效。
    """
    url = url.strip()
    if not db.is_known_url(url):
        return JSONResponse(
            {"ok": False, "message": "仅支持对站内条目生成摘要（该链接不在资讯库或收藏中）"},
            status_code=400,
        )
    if regenerate:
        db.delete_summary(url)
    # 找标题与 RSS 摘要（正文抓取失败时兜底，v0.3.6）
    with db._connect() as conn:
        row = conn.execute("SELECT title, summary FROM news_items WHERE url = ?", (url,)).fetchone()
    title = row["title"] if row else ""
    rss_summary = (row["summary"] if row else None) or ""
    result = summarizer.summarize(url, title=title, rss_summary=rss_summary, regenerate=bool(regenerate))
    if not result:
        return JSONResponse(
            {"ok": False, "message": "摘要暂不可用（正文抓取失败或未配置模型）"},
            status_code=502,
        )
    db.log_interaction("summary", url, title)  # 兴趣画像原料（v0.3.9 底座）
    return {"ok": True, "summary": result}


@app.get("/api/sources/health")
def api_sources_health():
    """各源状态（v2 结构，清单 B2）：sources 为对象数组。

    state ∈ failed（本轮抓取失败）/ processing（已入库、中文整理中）/
    connected（正常）；meta 里的原始抓取结果结构不变（agent 工具与
    告警逻辑直接读 meta，不受本 API 改版影响）。
    """
    import json as _json

    raw = db.get_meta("source_health")
    health = _json.loads(raw) if raw else {}
    item_counts = {r["source"]: r["count"] for r in db.stats()["by_source"]}
    pending = db.pending_translation_counts()
    sources = []
    for name, info in health.items():
        if not info.get("ok"):
            state = "failed"
            detail = str(info.get("error") or "失败")[:80]
        elif pending.get(name):
            state, detail = "processing", ""
        else:
            state = "connected"
            detail = "0 条" if info.get("fetched", 0) == 0 else ""
        sources.append({"key": name, "name": name, "state": state,
                        "item_count": item_counts.get(name, 0), "detail": detail})
    return {"ok": True, "sources": sources}


# ---------------- v0.3.8：自定义 RSS 源 / 屏蔽 ----------------

@app.get("/api/custom-sources")
def api_custom_sources():
    return {"ok": True, "sources": db.list_custom_sources()}


@app.post("/api/custom-sources")
def api_add_custom_source(payload: dict):
    try:
        db.add_custom_source((payload.get("name") or "").strip(), (payload.get("url") or "").strip())
    except ValueError as e:
        return JSONResponse({"ok": False, "message": str(e)}, status_code=400)
    return {"ok": True}


@app.delete("/api/custom-sources/{sid}")
def api_del_custom_source(sid: int):
    db.delete_custom_source(sid)
    return {"ok": True}


@app.get("/api/blocks")
def api_blocks():
    return {"ok": True, "blocks": db.list_blocks()}


@app.post("/api/blocks")
def api_add_block(payload: dict):
    try:
        kind = (payload.get("kind") or "").strip()
        value = (payload.get("value") or "").strip()
        db.add_block(kind, value)
    except ValueError as e:
        return JSONResponse({"ok": False, "message": str(e)}, status_code=400)
    db.log_interaction("block", value)
    return {"ok": True}


@app.delete("/api/blocks")
def api_delete_block(payload: dict):
    db.delete_block((payload.get("kind") or "").strip(), (payload.get("value") or "").strip())
    return {"ok": True}


# ---------------- v0.3.9：兴趣画像（自我进化） ----------------

@app.get("/api/profile")
def api_get_profile():
    return {"ok": True, "profile": profile_mod.load_profile()}


@app.post("/api/profile")
def api_save_profile(payload: dict):
    try:
        saved = profile_mod.save_profile(payload)
    except ValueError as e:
        return JSONResponse({"ok": False, "message": str(e)}, status_code=400)
    return {"ok": True, "profile": saved}


@app.delete("/api/profile")
def api_clear_profile():
    profile_mod.clear_profile()
    return {"ok": True}


@app.post("/api/profile/distill")
def api_distill_profile():
    result = profile_mod.distill()
    if not result.get("ok"):
        return JSONResponse(result, status_code=400)
    return result


# ---------------- v0.4.2：推送通知 ----------------

@app.get("/api/push")
def api_get_push():
    from . import push as push_mod

    cfg = push_mod.get_config()
    # 凭据打码返回（与 provider key 同级别保密）
    masked = dict(cfg)
    for k in ("telegram_token", "wecom_key"):
        if masked.get(k):
            masked[k] = masked[k][:4] + "****"
    return {"ok": True, "config": masked}


@app.post("/api/push")
def api_save_push(payload: dict):
    from . import push as push_mod

    old = push_mod.get_config()
    data = dict(payload)
    # 打码值不覆盖已存凭据
    for k in ("telegram_token", "wecom_key"):
        if data.get(k) and "****" in str(data[k]):
            data[k] = old.get(k, "")
    try:
        saved = push_mod.save_config(data)
    except ValueError as e:
        return JSONResponse({"ok": False, "message": str(e)}, status_code=400)
    return {"ok": True, "config": {k: v for k, v in saved.items() if k not in ("telegram_token", "wecom_key")}}


@app.post("/api/push/test")
def api_test_push():
    from . import push as push_mod

    cfg = push_mod.get_config()
    if cfg.get("channel") == "off":
        return JSONResponse({"ok": False, "message": "先选择渠道并保存"}, status_code=400)
    return push_mod.send(push_mod.build_digest(cfg), cfg)


# ---------------- 设置页：provider 管理 ----------------

@app.get("/search")
def search_page(request: Request, q: str = ""):
    """全文搜索（标题/来源/RSS 摘要）。"""
    items = db.search_items(q) if (q or "").strip() else []
    items = _mark_bookmarks(items)
    return templates.TemplateResponse(request, "search.html", {"items": items, "q": q})


@app.get("/settings")
def settings_page(request: Request):
    return templates.TemplateResponse(
        request,
        "settings.html",
        {
            "providers": providers.list_providers(),
            "builtin": providers.BUILTIN_PROVIDERS,
        },
    )


@app.post("/api/providers")
def api_save_provider(payload: dict):
    """新增/更新 provider。body: {id, base_url, api_key, model?, builtin?, name?}。

    安全：修改已保存 provider 的 base_url 时，必须重新输入 key（api_key 不能为空且与旧值不同则视为已重输；
    这里强制要求每次保存都必须带 key——前端在 base_url 变更时清空 key 输入框）。
    """
    pid = (payload.get("id") or "").strip()
    base_url = (payload.get("base_url") or "").strip()
    api_key = (payload.get("api_key") or "").strip()
    if not pid or not base_url:
        return JSONResponse({"ok": False, "message": "id 和 base_url 不能为空"}, status_code=400)
    # api_key 允许留空：沿用已保存的 key（save_provider 内部校验：
    # 新增必须给 key；修改 base_url 必须重输 key）
    try:
        providers.save_provider(
            pid,
            base_url,
            api_key,
            model=(payload.get("model") or "").strip() or None,
            builtin=bool(payload.get("builtin", True)),
            name=(payload.get("name") or "").strip() or None,
        )
    except ValueError as e:
        return JSONResponse({"ok": False, "message": str(e)}, status_code=400)
    return {"ok": True}


@app.delete("/api/providers/{provider_id}")
def api_delete_provider(provider_id: str):
    providers.delete_provider(provider_id)
    return {"ok": True}


@app.post("/api/providers/{provider_id}/default")
def api_set_default(provider_id: str):
    try:
        providers.set_default(provider_id)
    except KeyError:
        return JSONResponse({"ok": False, "message": "provider 不存在"}, status_code=404)
    return {"ok": True}


@app.post("/api/providers/test")
def api_test_provider(payload: dict):
    """测试连接（不保存）。body: {id, base_url, api_key, model?}。"""
    result = providers.test_connection(
        (payload.get("base_url") or "").strip(),
        (payload.get("api_key") or "").strip(),
        (payload.get("model") or "").strip() or None,
        provider_id=(payload.get("id") or "custom").strip(),
    )
    return result


@app.post("/api/providers/models")
def api_list_models(payload: dict):
    """一键获取模型列表（后端代理，避免浏览器跨域）。body: {id, base_url, api_key?}。"""
    return providers.list_models(
        (payload.get("base_url") or "").strip(),
        (payload.get("api_key") or "").strip(),
        provider_id=(payload.get("id") or "custom").strip(),
    )


@app.post("/api/refetch")
def api_refetch():
    """手动触发一轮抓取（同步执行，约 10-30s），完成后前端刷新页面。"""
    summary = run_once()
    total = summary.get("_total", {})
    return {"ok": True, "added": total.get("added", 0), "skipped": total.get("skipped", 0)}


@app.post("/api/editorial/tick")
def api_editorial_tick():
    """手动跑一轮编辑流水线（同步，30 条 × ~5 次 LLM，可能几分钟）。部署后冒烟用。"""
    from .editorial import runner as editorial_runner
    return {"ok": True, **editorial_runner.tick()}


@app.get("/api/stats", include_in_schema=False)
def api_stats():
    return db.stats()


@app.get("/api/health")
def api_health():
    """健康检查：部署验证用。返回 ok/版本/库内条数/上次抓取时间。"""
    from . import __version__

    total = db.stats()["total"]
    return {
        "ok": True,
        "version": __version__,
        "news_count": total,
        "last_fetch": db.get_meta("last_fetch_run"),
    }


# ---------------- v0.5：Agent 对话 ----------------

# session_id 是客户端自报的会话标识，会原样入库并被前端渲染；
# 必须限字符集，防止把 HTML/JS 注入到会话列表（存储型 XSS 载体）。
_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _sanitize_session_id(raw) -> str | None:
    """不合法的 session_id 一律当新会话处理（静默降级，兼容旧前端）。"""
    sid = str(raw or "").strip()
    return sid if _SESSION_ID_RE.fullmatch(sid) else None


@app.post("/api/chat")
def api_chat(payload: dict):
    """Agent 对话（非流式，测试兼容）。"""
    message = (payload.get("message") or "").strip()
    if not message:
        return JSONResponse({"ok": False, "message": "消息不能为空"}, status_code=400)
    session_id = _sanitize_session_id(payload.get("session_id"))
    result = agent_mod.run_agent(session_id, message)
    status = 200 if result.get("ok") else (400 if "设置" in result.get("message", "") or "引擎" in result.get("message", "") else 502)
    return JSONResponse(result, status_code=status)


@app.post("/api/chat/stream")
async def api_chat_stream(payload: dict):
    """Agent 对话（SSE 流式）：工具调用过程实时推送。

    安全/可用性：run_agent_stream 是同步生成器（内含阻塞的 requests 调用），
    必须经 iterate_in_threadpool 桥接——每个 next() 在工作线程执行，
    事件循环保持空闲。否则单次 LLM 调用（最坏 ~170s）会让全站停摆。
    """
    import json as _json

    from fastapi.responses import StreamingResponse
    from starlette.concurrency import iterate_in_threadpool

    message = (payload.get("message") or "").strip()
    if not message:
        return JSONResponse({"ok": False, "message": "消息不能为空"}, status_code=400)
    session_id = _sanitize_session_id(payload.get("session_id"))
    page_context = payload.get("page_context") or []

    def event_lines():
        for event in agent_mod.run_agent_stream(session_id, message, page_context):
            yield f"data: {_json.dumps(event, ensure_ascii=False)}\n\n"

    return StreamingResponse(iterate_in_threadpool(event_lines()), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/chat/sessions")
def api_chat_sessions():
    """列出最近活跃的聊天会话。"""
    return {"ok": True, "sessions": db.list_chat_sessions()}


@app.get("/api/chat/history")
def api_chat_history(session_id: str = ""):
    return {"ok": True, "messages": agent_mod.get_history(session_id)}


@app.delete("/api/chat")
def api_chat_clear(session_id: str = ""):
    agent_mod.clear_session(session_id)
    return {"ok": True}


@app.get("/api/logs")
def api_logs(lines: int = 100, level: str = "", module: str = ""):
    """查看最近日志。可按级别（WARNING/ERROR）或模块（agent/ai-news-oss等）过滤。"""
    from .logutil import read_recent_logs

    lines = max(1, min(lines, 500))
    result = read_recent_logs(lines, level)
    if module:
        result = [l for l in result if f"[{module}]" in l or module in l]
    return {"ok": True, "lines": result}


@app.get("/api/update-check")
def api_update_check():
    """半自动更新检查：比对 GitHub Releases 最新版（进程内缓存 1h，失败静默）。"""
    return updatecheck.check()
