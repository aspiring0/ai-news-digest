r"""流水线编排：一条新闻 → 预筛 → 评分×2 → 结构化 → 摘要，产出 :class:`Analysis`。

对应 AIHOT ``editorial/analyze.ts`` 第一期子集（understand / mendWording / 事件归组
不在本期，见 ``task-6-brief.md``）。四个阶段都通过**模块属性**调 LLM
（``llm.call_json`` / ``llm.call_text``）：测试用
``monkeypatch.setattr("app.editorial.llm.call_json", ...)`` 换掉真实请求，
``from .llm import call_json`` 会让这层替换失效（controller ruling 1）。

调用顺序与次数（brief 的 mock 按调用序分发，改顺序会读错分支）：
1. 有 tier 的源：prefilter（1 json）→ score ×2（2 json，串行）→ structure（1 json）
   → summarize（1 text）；BLOCK 在 prefilter 后立即返回。
2. 无 tier 的源：``prefilter="SKIP"``，只跑 structure + summarize（1 json + 1 text）。

口径（括号里是 TS 对应位置）：
- prefilter 的 user 是 renderContext 的 JSON 字符串（writing.ts:116，提示词按该形态调过）。
- score 不给源名/tier（提示词禁止猜），只有北京时间、原文标题、正文（analyze.ts:94-110）。
- structure 的 system 由 taxonomy 的六类/标签/实体拼出（analyze.ts:159），user 是 buildMaterial。
- summarize 是一整段 user 提示、system 为空（writing.ts:280 / llm.ts:186 的注释：
  「标题/摘要提示词没有 system 消息」）。
- 四个阶段全部显式传 ``max_tokens``：``llm.call_*`` 默认 1200，summarize 需要 2048
  （spec §5.11 / reference §2）。temperature：prefilter 0，其余 0.2。

与 TS 的有意差异（本期数据形态所致）：
- 没有 ``x_post`` / ``quoted`` / ``bodyStatus``：缺证据判定只看 body 与 RSS summary。
- 没有 understand 分支：选中与未选中都走 summarize（spec §5.4 第 5 步）。
- 单条条目失败不抛异常：TS 抛错让整篇重试，这里把原因记进 ``Analysis.error``
  （spec §5.4「失败 → analysis_error 记录，继续下一步」），由 T7 落库。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from app.editorial import llm, policy, prompts, schemas, taxonomy, writing

_BEIJING = ZoneInfo("Asia/Shanghai")

# 中文短帖判定（writing.ts:51-66 的 chineseDensity / stripNoise / englishRuns）。
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_NOISE_RE = re.compile(r"https?://\S+|@[A-Za-z0-9_]+|#[A-Za-z0-9_]+")
_ENGLISH_RUN_RE = re.compile(r"[A-Za-z][A-Za-z0-9+.#/-]*(?:\s+[A-Za-z][A-Za-z0-9+.#/-]*)+")

# 各阶段调用参数（reference §2 / spec §5.11）。显式传，不吃 llm.call_* 的默认值。
_CALLS: dict[str, dict[str, float | int]] = {
    "prefilter": {"temperature": 0.0, "max_tokens": 512},
    "score": {"temperature": 0.2, "max_tokens": 1024},
    "structure": {"temperature": 0.2, "max_tokens": 1200},
    "summarize": {"temperature": 0.2, "max_tokens": 2048},
}

# structure 提示词里的「{{categoryCount}}选一」（analyze.ts:156 的 ZH_COUNT）。
_ZH_COUNT = ("零", "一", "二", "三", "四", "五", "六", "七", "八", "九", "十")


@dataclass
class Analysis:
    """一条新闻跑完流水线后的结果；字段顺序即 T7 的落库顺序，不要重排。"""

    prefilter: str                 # PASS / BLOCK / UNKNOWN / SKIP
    score_a: int | None
    score_b: int | None
    attention: int | None
    selected: int                  # 0 / 1
    category: str | None
    tags: list[str]
    title_zh: str
    summary_zh: str
    error: str | None


# ── 小工具 ────────────────────────────────────────────────────────────────────────────────


def _text(value: object) -> str:
    """None → ""，其余转 str 并去首尾空白。"""
    return "" if value is None else str(value).strip()


def _moment(value: object) -> datetime | None:
    """datetime 或 ISO 字符串 → 带时区的 datetime；无时区按 UTC（DB 里存的就是 UTC）。"""
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        parsed = datetime.fromisoformat(_text(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _beijing(value: object) -> datetime | None:
    moment = _moment(value)
    return moment.astimezone(_BEIJING) if moment else None


def _prepared(item: dict) -> dict:
    """补上 renderContext / buildMaterial / identityContext 需要的派生字段。

    不改调用方的 dict（T7 会复用同一行），返回浅拷贝：
    - ``tier``：renderContext 的 ``tier=`` 与 buildMaterial 的「分级」都要它；
    - ``source_owner_entity_id``：``policy.SOURCE_ENTITY`` 的注入接缝，writing.py 的注释
      明确留给 T5/T6 用（``Azure AI Blog`` 这类源靠它才能有「来源账号主体」）；
    - ``publication_time``：``published_at.isoformat()``。不给的话 renderContext 会把每一条
      都写成「历史记录，原始精度未知」（controller ruling 3）。
    """
    prepared = dict(item)
    source = _text(item.get("source_name"))
    tier = policy.SOURCE_TIER.get(source)
    if tier:
        prepared.setdefault("tier", tier)
    owner = policy.SOURCE_ENTITY.get(source)
    if owner:
        prepared.setdefault("source_owner_entity_id", owner)
    moment = _moment(item.get("published_at"))
    if moment and not prepared.get("publication_time"):
        prepared["publication_time"] = moment.isoformat()
    return prepared


def _body(item: dict) -> str:
    """可读正文：抓到的正文优先，退到 RSS 摘要（TS 的 ``bodyText ?? excerpt``）。"""
    return _text(item.get("body")) or _text(item.get("summary"))


def _missing_evidence(item: dict) -> bool:
    """除标题外没有任何文字（analyze.ts:119）。本期没有 x_post/quoted，只看正文与摘要。"""
    return not (_text(item.get("body")) or _text(item.get("summary")))


def _score_input(item: dict) -> str:
    """评分输入：固定的三段（发布时间 / 标题 / 完整正文），故意不含源名与 tier。

    时间一定是北京时间带 ``+08:00`` 的 ISO 串（analyze.ts:80-88）；没有发布时间就退到
    抓取时间，两者都没有时明说「收录时间不代表发布时间」，不让模型把抓取时间当发布时刻。
    """
    at = _beijing(item.get("published_at")) or _beijing(item.get("fetched_at"))
    when = at.strftime("%Y-%m-%dT%H:%M:%S+08:00") if at else "未知（收录时间不代表发布时间）"
    body = _body(item) or _text(item.get("title"))
    return "\n\n".join(
        [
            "请按系统规则评估以下单篇材料所代表的事件。只输出 attentionScore。",
            f"【发布时间（北京时间）】\n{when}",
            f"【标题】\n{_text(item.get('title'))}",
            f"【完整正文】\n{body[: writing.BODY_CAP]}",
        ]
    )


def _structure_system() -> str:
    """structure 的 system：六类边界、三份标签白名单、实体 id → 别名（analyze.ts:159-166）。"""
    categories = taxonomy.CATEGORIES
    count = _ZH_COUNT[len(categories)] if len(categories) < len(_ZH_COUNT) else str(len(categories))
    entities = "，".join(
        f"{entity_id}（{'/'.join(entry.get('aliases', [])[:3])}）" for entity_id, entry in taxonomy.ENTITIES.items()
    )
    return prompts.render(
        "structure",
        {
            "categoryCount": count,
            # vocabulary.ts:28：每条 `- key（label）：guide`。
            "categoryGuide": "\n".join(f"- {c['key']}（{c['label']}）：{c['guide']}" for c in categories),
            "categoryTags": "、".join(taxonomy.CATEGORY_TAGS),
            "topicTags": "、".join(taxonomy.TOPIC_TAGS),
            "entityTags": "、".join(taxonomy.ENTITY_TAGS),
            "entities": entities,
        },
    )


def _is_verbatim(text: str) -> bool:
    """已是中文的短帖：原文就是成稿，不必再花钱写一遍（writing.ts:60-66 / 429）。

    ``writing.is_chinese_short_post`` 只判「短」（英文短句同样 <500 字也算短），
    所以这里补上 ``needsShortTweetTranslation`` 的两个条件：汉字占比 ≥65%，且没有
    10 字以上的英文长串。测试里 27 字的英文正文因此走 summarize，不会被当成中文短帖。
    """
    if not writing.is_chinese_short_post(text):
        return False
    cleaned = _NOISE_RE.sub(" ", text)
    compact = re.sub(r"\s+", "", cleaned)
    if not compact:
        return False
    chinese = len(_CJK_RE.findall(compact))
    if chinese == 0 or chinese / len(compact) < 0.65:
        return False
    return not any(len(run.replace(" ", "")) >= 10 for run in _ENGLISH_RUN_RE.findall(cleaned))


def _identity_input(item: dict) -> str:
    """身份守卫的输入文本：原标题 + 正文 + 已核验主体。

    末尾的 identity_context 是 TS 的 ``allowed`` 扩展（writing.ts:185-195）：域名/来源账号
    确认的主体算「原文提到过」，否则 ``enforce_identity`` 比 TS 更严，会把正确的公司名误判成
    张冠李戴（controller ruling 5）。
    """
    return "\n".join([_text(item.get("title")), _body(item), writing.identity_context(item)])


# ── 四个阶段 ──────────────────────────────────────────────────────────────────────────────


def prefilter(item: dict) -> schemas.PrefilterResult | None:
    """预筛：材料是否属于本行业。``None`` 表示这一步没拿到可用结论（拒绝/失败）。"""
    prepared = _prepared(item)
    result = llm.call_json(
        prompts.render("prefilter"),
        json.dumps(writing.render_context(prepared), ensure_ascii=False),
        **_CALLS["prefilter"],
    )
    if result.refused or result.data is None:
        return None
    parsed = schemas.safe_parse(schemas.PrefilterResult, result.data, None)
    if parsed is None:
        return None
    # 没有正文也没有摘要时的 BLOCK 没有正面依据，降级 UNKNOWN 继续走（analyze.ts:251）。
    if parsed.label == "BLOCK" and _missing_evidence(prepared):
        return schemas.PrefilterResult(label="UNKNOWN", reason=parsed.reason)
    return parsed


def score(item: dict) -> tuple[int | None, int | None, bool]:
    """评分两次（串行），返回 ``(a, b, refused)``。

    每次调用独立成败：被审核拒绝的那一次留 ``None``，已拿到的另一分照常保留
    （brief 的 ``scores=[80, None]`` 用例要求 ``score_a == 80``）；``refused`` 只用于
    记录原因，任一缺失都意味着 ``attention``/``selected`` 不成立。
    """
    system = prompts.render("selection-score")
    user = _score_input(_prepared(item))
    values: list[int | None] = []
    refused = False
    for _ in range(policy.SCORE_CALLS):
        # 串行：第二次复用 provider 的 prompt cache（analyze.ts:285）。
        result = llm.call_json(system, user, **_CALLS["score"])
        if result.refused:
            refused = True
            break
        parsed = schemas.safe_parse(schemas.ScoreResult, result.data, None)
        values.append(parsed.attentionScore if parsed is not None else None)
    first = values[0] if len(values) > 0 else None
    second = values[1] if len(values) > 1 else None
    return first, second, refused


def structure(item: dict) -> schemas.StructureResult | None:
    """结构化：category / tags / subjects / scope / fact。``None`` 表示这一步失败。"""
    result = llm.call_json(
        _structure_system(),
        writing.build_material(_prepared(item)),
        **_CALLS["structure"],
    )
    if result.refused or result.data is None:
        return None
    return schemas.safe_parse(schemas.StructureResult, result.data, None)


def summarize(item: dict) -> tuple[str, str]:
    """中文标题 + 摘要；失败返回 ``("", "")``。

    分支（analyze.ts:429）：已是中文的短帖原文就是成稿，0 次调用、摘要留空；
    其余一律 ``summarize-article``（system 为空，整段提示作为 user），解析
    ``title_zh:`` / ``summary_zh:`` 后再过身份守卫。
    """
    prepared = _prepared(item)
    if _is_verbatim(_body(prepared) or _text(prepared.get("title"))):
        # 原文即成稿：标题原样保留；摘要留空而不是复制标题（brief Step 3 的 (original, "")）。
        return _identity_guard(prepared, _text(prepared.get("title")), "")

    result = llm.call_text("", _summarize_input(prepared), **_CALLS["summarize"])
    if result.refused or result.error or not result.text:
        return "", ""
    title_zh, summary_zh = writing.parse_translate_output(result.text)
    return _identity_guard(prepared, title_zh, summary_zh)


def _identity_guard(item: dict, title_zh: str, summary_zh: str) -> tuple[str, str]:
    """模型只能改写：出现原文没提过的公司 → 标题退回原标题、摘要丢弃（writing.ts:215）。"""
    return writing.enforce_identity(title_zh, summary_zh, _text(item.get("title")), _identity_input(item))


def _summarize_input(item: dict) -> str:
    """summarize-article 的变量（summarize-article.md 的 {{...}}）。"""
    published = _beijing(item.get("published_at"))
    publication_time = _text(item.get("publication_time"))
    # 原文只有日期时用原日期，否则用发布时刻的北京日期（analyze.ts:282 的 anchorDate）。
    if len(publication_time) == 10:
        published_date = publication_time
    elif published:
        published_date = published.strftime("%Y-%m-%d")
    else:
        published_date = "未注明"
    body = _body(item)
    return prompts.render(
        "summarize-article",
        {
            "publishedDate": published_date,
            "today": datetime.now(_BEIJING).strftime("%Y-%m-%d"),
            "sourceName": _text(item.get("source_name")) or "（未注明）",
            "identity": writing.identity_context(item),
            "title": _text(item.get("title")),
            # 没有正文也没有摘要时明说「原文为空」，不让模型按标题脑补（analyze.ts:287）。
            "body": body[: writing.SUMMARIZE_BODY_CAP] if body else prompts.render("summarize-article-empty"),
        },
    )


# ── 编排 ──────────────────────────────────────────────────────────────────────────────────


def run(item: dict) -> Analysis:
    """一条新闻跑完整条流水线；任何单步失败都只记进 ``error``，不抛异常。"""
    source = _text(item.get("source_name"))
    # threshold_for 对「本就没有 tier」和「源名拼错」都返回 None，是否评分必须看
    # SOURCE_TIER 的成员关系（controller ruling 2）。
    tiered = source in policy.SOURCE_TIER
    threshold = policy.threshold_for(source) if tiered else None
    errors: list[str] = []

    if tiered:
        verdict = prefilter(item)
        if verdict is None:
            # 没拿到结论不等于无关：记原因、按 UNKNOWN 继续，别让一次网络抖动丢掉整条。
            errors.append("prefilter")
            label = "UNKNOWN"
        else:
            label = verdict.label
    else:
        label = "SKIP"

    if label == "BLOCK":
        return Analysis(
            prefilter=label,
            score_a=None,
            score_b=None,
            attention=None,
            selected=0,
            category=None,
            tags=[],
            title_zh="",
            summary_zh="",
            error="; ".join(errors) or None,
        )

    score_a: int | None = None
    score_b: int | None = None
    if tiered:
        score_a, score_b, refused = score(item)
        if refused:
            errors.append("score_refused")
        elif score_a is None or score_b is None:
            errors.append("score")

    # 两次分都拿到才算有效：求和判门槛，均值（向下取整）是展示分（reference §2 门槛）。
    total = score_a + score_b if score_a is not None and score_b is not None else None
    selected = 1 if total is not None and threshold is not None and total >= 2 * threshold else 0
    attention = total // 2 if total is not None else None

    parsed_structure = structure(item)
    if parsed_structure is None:
        errors.append("structure")
        category: str | None = None
        tags: list[str] = []
    else:
        category = parsed_structure.category
        tags = writing.normalize_tags(parsed_structure.tags)

    title_zh, summary_zh = summarize(item)
    if not title_zh and not summary_zh:
        errors.append("summarize")

    return Analysis(
        prefilter=label,
        score_a=score_a,
        score_b=score_b,
        attention=attention,
        selected=selected,
        category=category,
        tags=tags,
        title_zh=title_zh,
        summary_zh=summary_zh,
        error="; ".join(errors) or None,
    )
