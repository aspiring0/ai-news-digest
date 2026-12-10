r"""写作层：喂给模型的材料文本、模型输出的解析、身份守卫与标签归一。

对应 AIHOT ``editorial/writing.ts``（MIT）的 Python 翻译。这里全是纯函数：不调模型、
不碰数据库；Task 6 的 ``analyze`` 负责把 news dict 组装成入参。

入参约定（dict，缺键即视为没有该字段）：
  url / title / source_name / body / summary / published_at / author
  可选扩展：source_kind（或 kind）、tier、source_tags、media、quoted、first_party、
           translation_zh、publication_time、source_owner_entity_id

与 TS 的差异（有意为之，见 task-4-report.md）：
- 本期数据没有 ``x_post``，推文/引用只做最小支持（``quoted`` 是 ``{text, handle}`` 或字符串）。
- ``identity_context`` 输出实体 id（``openai``），不是 TS 的展示名（``OpenAI``）——
  brief §Step 3 与 controller ruling 都指定 id。
- ``\b`` 在 Python 里对 CJK 的语义与 JS 相反（CJK 是 ``\w``，``\bqwen`` 匹配不到
  ``使用qwen``），所以 ``_mentions`` 先把 CJK↔拉丁边界补空格再跑 patterns，另外
  直接用 aliases 做大小写不敏感的包含判断，两侧（输入/输出）用同一套规则。
"""
from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timezone
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

from app.editorial import taxonomy

# 正文上限：预筛/理解送整篇正文（少数超长会顶到上下文），摘要另有一档更小的预算。
BODY_CAP = 60_000
SUMMARIZE_BODY_CAP = 6_000

# 来源类型 → 中文（input.ts:89-91 的 KIND_LABEL）。
_KIND_LABEL = {
    "rss": "RSS",
    "web_list": "网页",
    "json_list": "网页接口",
    "x_search": "X 帖子",
    "mp_account": "微信公众号",
    "external": "外部上报",
}

# JS 的 [一-鿿] 就是 U+4E00–U+9FFF；两边用同一区间，日期/正文判定才一致。
_CJK_RANGE = "\u4e00-\u9fff"
_CJK_RE = re.compile(f"[{_CJK_RANGE}]")
# CJK 与拉丁字母/数字的交界，用于给 ``\b`` 补出 JS 语义里的词边界。
_CJK_LATIN_BOUNDARY = re.compile(
    rf"(?<=[{_CJK_RANGE}])(?=[A-Za-z0-9])|(?<=[A-Za-z0-9])(?=[{_CJK_RANGE}])"
)

_BEIJING = ZoneInfo("Asia/Shanghai")

_LABEL_RE = re.compile(r"^(title_zh|summary_zh|body_zh)\s*[:：]\s*(.*)$")
_LABEL_PREFIX_RE = re.compile(r"^(?:title_zh|summary_zh|body_zh)\s*[:：]")
# 模型有时把提示词里的行原样回显在答案尾部（writing.ts:308）。
_ECHO_RE = re.compile(r"^(来源[:：]|【已核验身份上下文】|这些事实只用于防止|原始标题[:：]|【时间锚点】)")


# ── 小工具 ────────────────────────────────────────────────────────────────────────────────


def _text(value: object) -> str:
    """None → ""，其余转 str 并去首尾空白。"""
    return "" if value is None else str(value).strip()


def _cap(text: str, limit: int) -> str:
    """按字符（code point）截断，不加省略号——与 TS 的 slice 一致。"""
    return text if len(text) <= limit else text[:limit]


def _as_datetime(value: object) -> datetime | None:
    """datetime 或 ISO 字符串 → 带时区的 datetime；无时区按 UTC（DB 里存的是 UTC）。"""
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    try:
        moment = datetime.fromisoformat(_text(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _describe_publication_time(value: object, source: object = None) -> str:
    """发布时间 + 精度说明（dates.ts:136-141 / 契约 time.ts 的北京时间口径）。

    ``publication_time`` 是 ``YYYY-MM-DD``（原文只有日期）或 ISO 时刻（原文有时刻）；
    缺失说明是丢了原始精度的历史记录——三种后缀必须写清，模型才知道这个时刻有多可信。
    """
    if not value:
        return "未知"
    moment = _as_datetime(value)
    if moment is None:
        return _text(value)  # 解析不了就原样给模型，不编造
    printed = _text(source)
    if not printed:
        return f"{moment.astimezone(_BEIJING):%Y-%m-%d %H:%M}（历史记录，原始精度未知）"
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", printed):
        return f"{printed}（原文仅有日期，时刻未知）"
    return f"{moment.astimezone(_BEIJING):%Y-%m-%d %H:%M}（北京时间）"


def _kind_label(kind: str) -> str:
    return _KIND_LABEL.get(kind) or _KIND_LABEL.get(kind.lower()) or kind


def _entity_key(value: str) -> str:
    """实体名归一：NFKC、去空白、小写（vocabulary.ts:36 的同款 key）。"""
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value).strip().lower())


def _build_source_to_entity() -> dict[str, str]:
    """source_name → 实体 id 反查表（Task 5 的 policy.SOURCE_ENTITY 建成前的等价物）。

    索引 ``name`` / ``aliases`` / ``orgNames`` / ``otherNames`` / ``displayTag``（vocabulary.ts:34
    的 entityNames 口径）：``OpenAI``→``openai``、``Google DeepMind``/``Microsoft Research``→
    对应公司，否则 T1 源的 ``来源账号主体`` 会整片缺失。
    """
    mapping: dict[str, str] = {}
    for entity_id, entity in taxonomy.ENTITIES.items():
        names = (
            entity.get("displayTag"),
            entity.get("name"),
            *entity.get("aliases", ()),
            *entity.get("orgNames", ()),
            *entity.get("otherNames", ()),
        )
        for name in names:
            if name:
                mapping.setdefault(_entity_key(str(name)), entity_id)
    return mapping


_SOURCE_TO_ENTITY: dict[str, str] = _build_source_to_entity()


def _publisher_entity_id(url: object) -> str | None:
    """URL 域名命中 PUBLISHER_DOMAINS → 实体 id；子域名也算（writing.ts:142-150）。"""
    raw = _text(url)
    if not raw:
        return None
    try:
        host = (urlparse(raw).hostname or "").lower()
    except ValueError:  # 畸形 URL（如非法端口）不该让整条流水线崩掉
        return None
    if not host:
        return None
    for entry in taxonomy.PUBLISHER_DOMAINS:
        if any(host == domain.lower() or host.endswith("." + domain.lower()) for domain in entry["domains"]):
            return str(entry["entityId"])
    return None


# ── 身份上下文（写进 summarize 提示词的事实） ──────────────────────────────────────────────


def identity_context(item: dict) -> str:
    """已核验的发布主体事实：域名行在前、来源账号行在后，都没有给固定文案。"""
    facts: list[str] = []
    publisher = _publisher_entity_id(item.get("url"))
    if publisher:
        facts.append(f"文档发布域主体={publisher}")
    # Task 5/6 可以直接注入实体 id（SOURCE_ENTITY 的接缝，避免为了一个映射反向依赖他们）。
    owner = _text(item.get("source_owner_entity_id"))
    if owner not in taxonomy.ENTITIES:
        owner = _SOURCE_TO_ENTITY.get(_entity_key(_text(item.get("source_name"))))
    if owner:
        facts.append(f"来源账号主体={owner}")
    return "\n".join(facts) if facts else "未识别到明确发布主体"


# ── 材料渲染（预筛 / 理解读的文本，spec §5.9） ─────────────────────────────────────────────


def _media_parts(item: dict) -> list[str]:
    media = item.get("media") or []
    if not isinstance(media, (list, tuple)):
        return []
    images = sum(1 for m in media if isinstance(m, dict) and m.get("kind") == "image")
    videos = sum(1 for m in media if isinstance(m, dict) and m.get("kind") == "video")
    parts = []
    if images:
        parts.append(f"{images} 张图")
    if videos:
        parts.append(f"{videos} 个视频")
    return parts


def _quoted(item: dict) -> dict | None:
    """引用内容的最小支持：``{"text": ..., "handle": ...}`` 或纯字符串。"""
    value = item.get("quoted")
    if isinstance(value, str):
        return {"text": value} if value.strip() else None
    if isinstance(value, dict):
        return value if _text(value.get("text")) else None
    return None


def render_context(item: dict, *, annotate_quoted: bool = False) -> str:
    """把一篇新闻渲染成模型读的材料文本（顺序照 spec §5.9 / writing.ts:82-113）。"""
    name = _text(item.get("source_name")) or "（未知来源）"
    # §5.9 的形状是固定的：没有 kind/tier 也要占位，不能退化成「【来源】名字」——T6 只传 tier
    # 时（policy.SOURCE_TIER）这个括号必须还在。
    kind = _text(item.get("source_kind")) or _text(item.get("kind")) or "未标注"
    tier = _text(item.get("tier")) or "未分级"
    lines: list[str] = [f"【来源】{name}（{kind}，tier={tier}）"]

    tags = item.get("source_tags") or []
    if isinstance(tags, (list, tuple)) and tags:
        lines.append(f"【来源标签】{', '.join(str(t) for t in tags)}")

    author = _text(item.get("author"))
    handle = _text(item.get("author_handle"))
    if author or handle:
        lines.append("【作者】" + " · ".join(p for p in (author, f"@{handle}" if handle else "") if p))

    if item.get("published_at"):
        lines.append(
            f"【发布时间】{_describe_publication_time(item['published_at'], item.get('publication_time'))}"
        )

    media = _media_parts(item)
    if media:
        lines.append(f"【媒体】{' · '.join(media)}")

    lines.append(f"【原文链接】{_text(item.get('url'))}")
    lines.append(f"【标题】{_text(item.get('title'))}")

    quoted = _quoted(item)
    if quoted:
        label = f"@{_text(quoted.get('handle'))}" if _text(quoted.get("handle")) else "原推"
        if annotate_quoted:
            lines.append(f"【引用 {label}】（以下是作者转发/引用的**他人**内容，不是作者本人的产出）")
            lines.append(_text(quoted.get("text")))
        else:
            lines.append(f"【引用 {label}】{_text(quoted.get('text'))}")

    lines.append("")
    lines.append("【正文（作者自己的内容）】" if annotate_quoted and quoted else "【正文】")
    # TS 用 bodyText ?? excerpt：只有 RSS 摘要时也把摘要当材料，预筛才有东西可读。
    body = _text(item.get("body")) or _text(item.get("summary")) or "(无正文)"
    lines.append(_cap(body, BODY_CAP))
    lines.append("")
    lines.append(f"【材料质量】{_material_quality(item)}")
    return "\n".join(lines)


def _material_quality(item: dict) -> str:
    if _text(item.get("body")):
        return "完整正文（抓自原始网页）"
    if _text(item.get("summary")):
        return "仅摘要（feed 未提供完整正文）"
    return "无有效文本"


# ── structure 读的材料（input.ts:94-120） ────────────────────────────────────────────────


def _body_with_tail(text: str) -> str:
    """超长正文截断后必须明说「后文未提供」，否则模型会把残文当完整证据。"""
    if len(text) <= BODY_CAP:
        return text
    return f"{text[:BODY_CAP]}\n【原文超过 {BODY_CAP} 字符，后文未提供】"


def build_material(item: dict) -> str:
    """structure 的 ``<source>`` + ``<material>`` XML（本期无 x_post 分支）。"""
    body = _text(item.get("body")) or _text(item.get("summary"))
    kind = _text(item.get("source_kind")) or _text(item.get("kind")) or "未标注"
    tier = _text(item.get("tier")) or "未分级"
    lines = [
        "<source>",
        f"名称：{_text(item.get('source_name')) or '（未注明）'}",
        f"类型：{_kind_label(kind)}；分级：{tier}；一手来源：{'是' if item.get('first_party') else '否'}",
        "</source>",
        "<material>",
    ]
    if item.get("published_at"):
        lines.append(
            f"发布时间：{_describe_publication_time(item['published_at'], item.get('publication_time'))}"
        )
    if _text(item.get("author")):
        lines.append(f"作者：{_text(item.get('author'))}")
    lines.append(f"标题：{_text(item.get('title'))}")
    lines.append(f"正文：\n{_body_with_tail(body)}" if body else "正文：（无）")
    translation = _text(item.get("translation_zh"))
    if translation and not _text(item.get("body")):
        lines.append(f"正文中文译文：\n{_cap(translation, 5000)}")
    lines.append(f"原文链接：{_text(item.get('url'))}")
    lines.append("</material>")
    return "\n".join(lines)


# ── summarize 输出解析（writing.ts:318-373） ──────────────────────────────────────────────


def _strip_echo(text: str) -> str:
    """去掉答案尾部回显的提示词行（来源：…、【已核验身份上下文】…、原始标题：…）。"""
    lines = text.split("\n")
    while lines and (not lines[-1].strip() or _ECHO_RE.match(lines[-1].strip())):
        lines.pop()
    return "\n".join(lines).strip()


def parse_translate_output(text: str) -> tuple[str, str]:
    """解析非 JSON 的 ``title_zh:`` / ``summary_zh:`` 行，返回 ``(title_zh, summary_zh)``。

    兜底：只有 title 标签时，后面的无标签行当摘要；摘要跨行时续到下一个标签行之前；
    完全没有标签时两行以上按「首行标题、其余摘要」理解；缺标签返回 ``""``。
    """
    title = ""
    summary = ""
    body = ""
    title_line = summary_line = body_line = -1
    lines = text.split("\n") if text else []

    for index, raw in enumerate(lines):
        line = raw.strip()
        match = _LABEL_RE.match(line)
        if not match:
            continue
        label, value = match.group(1), match.group(2).strip()
        if label == "title_zh":
            title, title_line = value, index
        elif label == "summary_zh":
            summary, summary_line = value, index
        else:
            body, body_line = value, index

    # 只有标题标签、没有摘要标签：标题之后的行是摘要（TS 的 fallback；TS 只看 summaryZh 是否为空，
    # 于是 "summary_zh:"（空值）后的正文会被拼两遍——这里改看有没有摘要标签，不复刻这个瑕疵）。
    if title and summary_line < 0 and body_line < 0 and title_line >= 0:
        rest = [line.strip() for line in lines[title_line + 1:] if line.strip()]
        if rest:
            summary = "\n".join(rest)

    # 摘要被模型拆成多行：接着收，直到下一个标签。
    if summary_line >= 0:
        more: list[str] = []
        for raw in lines[summary_line + 1:]:
            line = raw.strip()
            if not line:
                continue
            if _LABEL_PREFIX_RE.match(line):
                break
            more.append(line)
        if more:
            summary = "\n".join(part for part in (summary, *more) if part)

    # 一个标签都没有：首行当标题，其余当摘要。
    if not title and not summary and not body:
        rest = [line.strip() for line in lines if line.strip()]
        if len(rest) >= 2:
            title, summary = rest[0], "\n".join(rest[1:])
        elif rest:
            title = rest[0]

    return title.strip(), _strip_echo(summary)


# ── 身份守卫（writing.ts:215-228） ───────────────────────────────────────────────────────


def _mentions(text: str, entry: dict) -> bool:
    """text 是否提到某个主体：patterns（CJK 边界归一后）或 aliases 子串，任一命中。"""
    if not text:
        return False
    spaced = _CJK_LATIN_BOUNDARY.sub(" ", text)
    if any(pattern.search(spaced) for pattern in entry.get("patterns", ())):
        return True
    lowered = text.lower()
    return any(str(alias).lower() in lowered for alias in entry.get("aliases", ()))


def enforce_identity(title_zh: str, summary_zh: str, original_title: str, input_text: str) -> tuple[str, str]:
    """模型只能改写，不能引入原文没提过的公司。

    标题里出现输入没有的主体 → 退回原标题；摘要里出现 → 丢掉摘要。两者独立判断，
    与 TS 一致（一次可以只修一个）。``input_text`` 约定是原标题 + 正文。
    """
    source = input_text or ""
    bad_title = bad_summary = False
    for entry in taxonomy.IDENTITY_LEXICON:
        in_title = _mentions(title_zh, entry)
        in_summary = _mentions(summary_zh, entry)
        if not (in_title or in_summary):
            continue
        if _mentions(source, entry):
            continue
        bad_title = bad_title or in_title
        bad_summary = bad_summary or in_summary
    return (original_title if bad_title else title_zh, "" if bad_summary else summary_zh)


# ── 标签归一（vocabulary.ts:13-25） ──────────────────────────────────────────────────────


def normalize_tags(tags: list[str] | str) -> list[str]:
    """白名单过滤 + 同义词映射 + 去重保序 + 分类标签置首 + 最多 6 个。"""
    raw: list | tuple
    if isinstance(tags, str):
        raw = re.split(r"[,，]", tags)
    elif isinstance(tags, (list, tuple)):
        raw = tags
    else:
        raw = []

    cleaned: list[str] = []
    for value in raw:
        tag = str("" if value is None else value).strip()
        if tag.startswith("#"):
            tag = tag[1:]
        tag = taxonomy.TAG_SYNONYMS.get(tag) or taxonomy.TAG_SYNONYMS.get(tag.lower()) or tag
        if tag and tag in taxonomy.ALLOWED_TAGS and tag not in cleaned:
            cleaned.append(tag)

    # 分类标签（CATEGORY_TAGS）必须在首位；一个都没有就用词表最后一项「其他」。
    category = next((tag for tag in cleaned if tag in taxonomy.CATEGORY_TAGS), taxonomy.CATEGORY_TAGS[-1])
    return ([category] + [tag for tag in cleaned if tag != category])[:6]


# ── 短帖判定（writing.ts:28-32） ─────────────────────────────────────────────────────────


def is_chinese_short_post(text: str) -> bool:
    """中文短帖：CJK 占比 >30% 时门槛 100 字，否则 500 字。"""
    if not text:
        return False
    cjk = len(_CJK_RE.findall(text))
    threshold = 100 if cjk > len(text) * 0.3 else 500
    return len(text) < threshold
