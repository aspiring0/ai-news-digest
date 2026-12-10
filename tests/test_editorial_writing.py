"""Task 4 写作层：renderContext、summarize 输出解析、身份守卫、标签归一。

对照 AIHOT ``editorial/writing.ts``（MIT）。纯函数测试，不发网络、不碰数据库。
"""
from datetime import datetime, timezone

from app.editorial import writing


def _item(**kw):
    base = {"url": "https://openai.com/blog/x", "title": "GPT-5 released", "source_name": "OpenAI",
            "published_at": datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc), "summary": "RSS 摘要",
            "title_cn": None}
    base.update(kw)
    return base


def test_render_context_has_all_sections():
    s = writing.render_context(_item())
    for sec in ("【来源】OpenAI", "【原文链接】https://openai.com/blog/x", "【标题】GPT-5 released", "【正文】", "【材料质量】"):
        assert sec in s, sec
    assert "【材料质量】仅摘要" in s   # 只有 RSS summary


def test_render_context_material_quality_full_body():
    s = writing.render_context(_item(body="正文" * 100))
    assert "【材料质量】完整正文（抓自原始网页）" in s


def test_render_context_body_cap():
    s = writing.render_context(_item(body="x" * 70000))
    assert len(s) < 65000 and "【正文】" in s


def test_render_context_no_body_placeholder():
    s = writing.render_context(_item(body=None, summary=None))
    assert "(无正文)" in s
    assert "【材料质量】无有效文本" in s


def test_identity_context_from_domain():
    # brief 原文断言 "--OpenAI-- in s"，但 brief Step 3 / controller ruling 规定输出实体 id：
    # 展示名会让 "OpenAI" 出现，id "openai" 不会。这里按 id 校正（见 task-4-report.md）。
    s = writing.identity_context(_item())
    assert s == "文档发布域主体=openai\n来源账号主体=openai"


def test_identity_context_unknown():
    s = writing.identity_context(_item(url="https://example.xyz/a", source_name="自定义源"))
    assert s == "未识别到明确发布主体"


def test_parse_translate_output_basic():
    t, s = writing.parse_translate_output("title_zh: GPT-5 发布\nsummary_zh: 摘要内容\nbody_zh: 全文")
    assert t == "GPT-5 发布" and s == "摘要内容"


def test_parse_translate_output_missing_summary():
    t, s = writing.parse_translate_output("title_zh: 标题\n")
    assert t == "标题" and s == ""


def test_parse_translate_output_multiline_summary():
    t, s = writing.parse_translate_output("title_zh: 标题\nsummary_zh: 第一行\n第二行继续\n")
    assert "第二行继续" in s


def test_enforce_identity_blocks_unmentioned_company():
    t, s = writing.enforce_identity("Anthropic 发布新模型", "Anthropic 的摘要", "Original", "OpenAI released GPT-5")
    assert t == "Original" and s == ""


def test_enforce_identity_passes_mentioned_company():
    t, s = writing.enforce_identity("OpenAI 发布 GPT-5", "摘要", "Original", "OpenAI released GPT-5")
    assert t == "OpenAI 发布 GPT-5" and s == "摘要"


def test_normalize_tags_synonym_and_category_first():
    # brief 期望 ["其他", "行业动态", "Agent"] 与 reference 矛盾：融资→行业动态 本身就是
    # CATEGORY_TAG，不该再前插「其他」。按 vocabulary.ts:13-25 校正，见 task-4-report.md。
    assert writing.normalize_tags(["融资", "Agent", "Agent"]) == ["行业动态", "Agent"]


def test_normalize_tags_keeps_category_first():
    assert writing.normalize_tags(["模型发布", "Agent"]) == ["模型发布", "Agent"]


def test_normalize_tags_caps_at_six():
    out = writing.normalize_tags(["模型发布"] + list(writing.taxonomy.TOPIC_TAGS))
    assert len(out) == 6


def test_is_chinese_short_post():
    assert writing.is_chinese_short_post("这是一个很短的中文帖子")
    assert not writing.is_chinese_short_post("This is an English post " * 30)


def test_build_material_has_source_and_material():
    s = writing.build_material(_item(body="OpenAI 发布 GPT-5。"))
    assert s.startswith("<source>\n名称：OpenAI")
    assert "类型：" in s and "分级：" in s and "一手来源：" in s
    assert "<material>" in s and "</material>" in s
    assert "正文：\nOpenAI 发布 GPT-5。" in s
    assert s.rstrip().endswith("原文链接：https://openai.com/blog/x\n</material>")


def test_render_context_source_line_without_kind_or_tier():
    s = writing.render_context(_item())
    assert "【来源】OpenAI（未标注，tier=未分级）" in s


def test_render_context_source_line_tier_only():
    s = writing.render_context(_item(tier="T1"))
    assert "【来源】OpenAI（未标注，tier=T1）" in s


def test_identity_context_org_name_source():
    # Google DeepMind 是 google 的 orgName，不是 displayTag/alias：source 行必须能认出来。
    s = writing.identity_context({"source_name": "Google DeepMind", "url": "https://blog.google/x"})
    assert s == "文档发布域主体=google\n来源账号主体=google"


def test_identity_context_source_owner_injection():
    # Task 5/6 的接缝：source_owner_entity_id 命中 ENTITIES 时优先，不再靠 source_name 反查。
    s = writing.identity_context({"source_name": "自定义源", "source_owner_entity_id": "openai"})
    assert s == "来源账号主体=openai"


def test_render_context_publication_time_beijing_suffix():
    s = writing.render_context(_item(publication_time="2026-12-09T10:00:00.000Z"))
    assert "【发布时间】2026-12-09 18:00（北京时间）" in s


def test_render_context_publication_time_date_only():
    s = writing.render_context(_item(publication_time="2026-12-09"))
    assert "【发布时间】2026-12-09（原文仅有日期，时刻未知）" in s


def test_render_context_publication_time_history_suffix():
    s = writing.render_context(_item())   # 无 publication_time：原始精度未知
    assert "【发布时间】2026-12-09 18:00（历史记录，原始精度未知）" in s
