# AIHOT 编辑流水线移植 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把 AIHOT 的 LLM 编辑流水线（预筛→评分→结构化→摘要）翻译成 Python 接入 ai-news，让每条新闻有 0–100 分、中文标题/摘要、分类标签，并按事件级热度排热榜。

**Architecture:** 新增 `app/editorial/` 包（8 个模块）+ `app/hot_v2.py`，提示词和 taxonomy 从 AIHOT 原样复制到 `industry/`。流水线独立 APScheduler job（10 分钟一轮），不碰 `run_once`。`news_items` 加 10 列，`_row_to_dict` 合并 `title_zh`→`title_cn`。

**Tech Stack:** Python 3.11+ / FastAPI / SQLite / pydantic 2.14（已装）/ requests / APScheduler / pytest

**Spec:** `docs/superpowers/specs/2026-12-09-aihot-pipeline-port-design.md`
**Reference:** `docs/superpowers/specs/2026-12-09-aihot-pipeline-reference.md`
**AIHOT source (read-only):** `C:\Users\admin\AppData\Local\Temp\aihot_src`

## Global Constraints

- 不引入新依赖；pydantic 2.14.1 已装，用 v2 API（`BeforeValidator` / `model_validator`）
- LLM 调用照 `app/summarizer.py:114-156` 模式：不传 `response_format`，手动剥 ``` 围栏，`json.loads` 失败走 `safe_parse` fallback
- 所有 `json.dumps(..., ensure_ascii=False)`
- 日上限 `EDITORIAL_DAILY_CAP` 环境变量，默认 `0` = 不限
- 无门槛源（`SOURCE_TIER` 未命中）走 structure + summarize，`prefilter='SKIP'`，`selected=0`，不评分
- 流水线全程串行：prefilter → score×2 → structure → summarize
- `run_once` 不感知流水线；editorial 是独立 job
- 提示词文件 `industry/prompts/*.md` 原样复制，不改内容；`{{siteName}}` 由 `prompts.py` 运行时填充
- `SOURCE_TIER` 用 `app/fetchers/*.py` 的 `SOURCE_NAME` 精确串（见 Task 5）
- 不碰 `_chat_widget.html`、`_nav.html`、`models.html`、`hot.html` 的 Lead 逻辑

## Review Focus

1. **GLM 返回带 ```json 围栏的 JSON**：`llm.call_json` 必须剥围栏后解析；不能因围栏而落 fallback — Task 3 测试
2. **GLM 返回 HTTP 400 错误码 1301（内容安全拒绝）**：视为 refused，不重试、不抛错、条目标记不入选 — Task 3 测试
3. **源名不在 `SOURCE_TIER` 里**（如用户新加的自定义 RSS 源）：`prefilter='SKIP'`，照跑 summarize，不崩 — Task 6 测试
4. **模型输出标题含输入没提到的公司名**（张冠李戴）：`enforce_identity` 把标题退回原标题、摘要清空 — Task 4 测试
5. **`fetched_at` 超过 24h 的条目**：`tick()` 标 `prefilter='SKIP'`，不调 LLM — Task 7 测试

---

### Task 1: 复制提示词与 taxonomy 数据

**Files:**
- Create: `industry/prompts/*.md`（32 个，从 AIHOT 复制）
- Create: `industry/__init__.py`（空）
- Create: `app/editorial/__init__.py`（空）
- Create: `app/editorial/taxonomy.py`
- Test: `tests/test_editorial_taxonomy.py`

**Interfaces:**
- Produces: `taxonomy.CATEGORIES: list[dict]`（每项 `{key, label, guide, ...}`）、`taxonomy.CATEGORY_TAGS: tuple[str, ...]`、`TOPIC_TAGS`、`ENTITY_TAGS`、`TAG_SYNONYMS: dict[str,str]`、`ENTITIES: dict[str, dict]`（`{name, displayTag, aliases, ...}`）、`IDENTITY_LEXICON: list[dict]`（每项 `{id, name, aliases}`）、`PUBLISHER_DOMAINS: list[dict]`（`{entityId, domains}`）、`ALLOWED_TAGS: frozenset[str]`

- [ ] **Step 1: 复制文件**

```bash
# 在仓库根目录
mkdir -p industry/prompts app/editorial
cp "$LOCALAPPDATA/Temp/aihot_src/industry/prompts/"*.md industry/prompts/
ls industry/prompts | wc -l   # 期望 32
```

- [ ] **Step 2: 写失败测试**

```python
# tests/test_editorial_taxonomy.py
from app.editorial import taxonomy

def test_prompts_dir_has_32_files():
    from pathlib import Path
    d = Path(__file__).resolve().parents[1] / "industry" / "prompts"
    assert len(list(d.glob("*.md"))) == 32

def test_allowed_tags_is_union():
    assert "模型发布" in taxonomy.ALLOWED_TAGS      # CATEGORY_TAGS
    assert "Agent" in taxonomy.ALLOWED_TAGS         # TOPIC_TAGS
    assert "OpenAI" in taxonomy.ALLOWED_TAGS        # ENTITY_TAGS
    assert taxonomy.ALLOWED_TAGS == frozenset(taxonomy.CATEGORY_TAGS) | frozenset(taxonomy.TOPIC_TAGS) | frozenset(taxonomy.ENTITY_TAGS)

def test_category_keys_stable():
    keys = [c["key"] for c in taxonomy.CATEGORIES]
    assert keys == ["ai-models", "ai-products", "industry", "paper", "tip", "opinion"]

def test_identity_lexicon_has_openai():
    ids = {e["id"] for e in taxonomy.IDENTITY_LEXICON}
    assert "openai" in ids
    openai = next(e for e in taxonomy.IDENTITY_LEXICON if e["id"] == "openai")
    assert "OpenAI" in openai["aliases"] or openai["name"] == "OpenAI"
```

- [ ] **Step 3: 跑测试确认失败**

Run: `pytest tests/test_editorial_taxonomy.py -q`
Expected: FAIL `ModuleNotFoundError: No module named 'app.editorial'`

- [ ] **Step 4: 写 `app/editorial/taxonomy.py`**

从 `C:\Users\admin\AppData\Local\Temp\aihot_src\industry\taxonomy.ts` 逐项翻译为 Python 字面量（TS `as const` 数组 → tuple，`Record` → dict）。保留原文注释。`ALLOWED_TAGS = frozenset(CATEGORY_TAGS) | frozenset(TOPIC_TAGS) | frozenset(ENTITY_TAGS)`。不要翻译 `TAG_DISPLAY`（飞书用）和 `IDENTITY_CONTEXT_ALIASES`（第一期不用）。

- [ ] **Step 5: 跑测试确认通过**

Run: `pytest tests/test_editorial_taxonomy.py -q`
Expected: 4 passed

- [ ] **Step 6: Commit**

```bash
git add industry/ app/editorial/__init__.py app/editorial/taxonomy.py tests/test_editorial_taxonomy.py
git commit -m "feat(editorial): 复制 AIHOT 提示词与 taxonomy（MIT）"
```

---

### Task 2: 提示词加载与模板展开

**Files:**
- Create: `app/editorial/prompts.py`
- Test: `tests/test_editorial_prompts.py`

**Interfaces:**
- Produces:
  - `prompts.render(name: str, values: dict[str, str] | None = None) -> str`：读 `industry/prompts/{name}.md`，递归展开 `{{> file}}`，填充 `{{var}}`（`siteName` 自动注入，值 `"AI 资讯"`），缺值抛 `KeyError`，循环抛 `ValueError`
  - `prompts.PROMPTS_DIR: Path`

- [ ] **Step 1: 写失败测试**

```python
# tests/test_editorial_prompts.py
import pytest
from app.editorial import prompts

def test_render_fills_site_name():
    out = prompts.render("prefilter")
    assert "{{siteName}}" not in out
    assert "AI 资讯" in out

def test_render_expands_include():
    # understand.md 用 {{> content-understanding}} 等
    out = prompts.render("understand")
    assert "{{>" not in out
    assert len(out) > 1000   # 展开后应该是几个文件的总和

def test_render_missing_value_raises():
    with pytest.raises(KeyError):
        prompts.render("summarize-article")   # 需要 title/body 等变量

def test_render_with_values():
    out = prompts.render("summarize-article", {"publishedDate": "2026-12-09", "today": "2026-12-09",
        "sourceName": "OpenAI", "identity": "未识别到明确发布主体", "title": "T", "body": "B"})
    assert "T" in out and "B" in out and "{{" not in out

def test_include_cycle_detected(tmp_path, monkeypatch):
    (tmp_path / "a.md").write_text("{{> b}}", encoding="utf-8")
    (tmp_path / "b.md").write_text("{{> a}}", encoding="utf-8")
    monkeypatch.setattr(prompts, "PROMPTS_DIR", tmp_path)
    prompts._cache.clear()
    with pytest.raises(ValueError, match="cycle"):
        prompts.render("a")

def test_all_32_prompts_renderable():
    from pathlib import Path
    names = [p.stem for p in prompts.PROMPTS_DIR.glob("*.md")]
    for n in names:
        try:
            prompts.render(n, {k: "x" for k in _needed_vars(n)})
        except KeyError as e:
            pytest.fail(f"{n} missing var {e}")
```

（`_needed_vars` 是测试里的辅助：正则抓 `{{(\w+)}}` 排除 `siteName`，全部填 `"x"`。）

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/test_editorial_prompts.py -q`
Expected: FAIL `ModuleNotFoundError: No module named 'app.editorial.prompts'`

- [ ] **Step 3: 实现 `app/editorial/prompts.py`**

逻辑照 AIHOT `prompts.ts`（见 reference）：`TOKEN = re.compile(r"\{\{(>\s*)?([A-Za-z][\w.-]*)\s*\}\}")`；`_raw(name)` 读文件并缓存到 `_cache: dict[str,str]`；`_expand(name, seen: list)` 递归，`name in seen` 时 `raise ValueError(f"prompt include cycle: {' → '.join(seen+[name])}")`；`render(name, values)` 先 expand 再 fill，`all = {"siteName": SITE_NAME, **(values or {})}`，缺键 `raise KeyError(key)`。`SITE_NAME = "AI 资讯"`。

- [ ] **Step 4: 跑测试确认通过**

Run: `pytest tests/test_editorial_prompts.py -q`
Expected: 6 passed

- [ ] **Step 5: Commit**

```bash
git add app/editorial/prompts.py tests/test_editorial_prompts.py
git commit -m "feat(editorial): 提示词加载与 {{> file}} 递归展开"
```

---

### Task 3: LLM 客户端与 schema 兜底

**Files:**
- Create: `app/editorial/llm.py`
- Create: `app/editorial/schemas.py`
- Test: `tests/test_editorial_llm.py`, `tests/test_editorial_schemas.py`

**Interfaces:**
- Consumes: `app.providers.get_default() -> dict | None`、`app.providers.chat_url(provider_id, base_url) -> str`（已存在）
- Produces:
  - `schemas.safe_parse(model_cls: type[BaseModel], raw: dict | str | None, fallback: T) -> T`：解析失败返回 fallback，不抛
  - `schemas.PrefilterResult(label: str, reason: str)`、`ScoreResult(attentionScore: int)`、`StructureResult(scope, category, tags, subjects, fact)`、`SummarizeResult(titleZh, summaryZh)`
  - `llm.call_text(system: str, user: str, *, temperature: float, max_tokens: int, timeout: int = 120) -> LLMResult`：`LLMResult(text: str, refused: bool, error: str | None)`；网络/5xx 重试 1 次；1301/content_filter → `refused=True`
  - `llm.call_json(system, user, **kw) -> JResult`：`JResult(data: dict | None, refused, error)`；剥 ``` 围栏；`json.loads` 失败 `data=None`
  - `llm.strip_fence(text: str) -> str`
  - `llm._count_call()`：每次真实调用 `meta.editorial_calls_today` +1（日期变更归零）

- [ ] **Step 1: 写失败测试**

```python
# tests/test_editorial_schemas.py
from app.editorial import schemas

def test_safe_parse_returns_fallback_on_garbage():
    assert schemas.safe_parse(schemas.ScoreResult, "not a dict", None) is None

def test_safe_parse_coerces_numeric_string():
    r = schemas.safe_parse(schemas.ScoreResult, {"attentionScore": "87"}, None)
    assert r is not None and r.attentionScore == 87

def test_safe_parse_rejects_out_of_range():
    assert schemas.safe_parse(schemas.ScoreResult, {"attentionScore": 150}, None) is None

def test_prefilter_label_uppercased():
    r = schemas.safe_parse(schemas.PrefilterResult, {"label": " pass ", "reason": "ok"}, None)
    assert r is not None and r.label == "PASS"

def test_prefilter_label_catch_default():
    # label 非法 → 整个 schema 失败（label 是 enum 无 catch），safe_parse 返回 fallback
    assert schemas.safe_parse(schemas.PrefilterResult, {"label": "MAYBE"}, None) is None

def test_structure_tags_catch_empty():
    r = schemas.safe_parse(schemas.StructureResult, {"scope": "single", "category": "ai-models",
        "tags": "not-a-list", "subjects": [], "fact": None}, None)
    assert r is not None and r.tags == []
```

```python
# tests/test_editorial_llm.py
from unittest import mock
from app.editorial import llm

def test_strip_fence_json_block():
    assert llm.strip_fence('```json\n{"a":1}\n```') == '{"a":1}'
    assert llm.strip_fence('```\n{"a":1}\n```') == '{"a":1}'
    assert llm.strip_fence('{"a":1}') == '{"a":1}'

def test_call_json_parses_fenced_response(monkeypatch):
    monkeypatch.setattr("app.editorial.llm._post", mock.Mock(return_value=mock.Mock(
        status_code=200, json=lambda: {"choices": [{"message": {"content": '```json\n{"attentionScore": 42}\n```'}}]})))
    r = llm.call_json("sys", "user", temperature=0.2, max_tokens=100)
    assert r.data == {"attentionScore": 42} and not r.refused

def test_call_json_refused_on_1301(monkeypatch):
    resp = mock.Mock(status_code=400)
    resp.json.return_value = {"error": {"code": "1301", "message": "content filter"}}
    monkeypatch.setattr("app.editorial.llm._post", mock.Mock(return_value=resp))
    r = llm.call_json("sys", "user", temperature=0.2, max_tokens=100)
    assert r.refused and r.data is None

def test_call_text_retries_once_on_500(monkeypatch):
    bad = mock.Mock(status_code=500); bad.json.return_value = {}
    good = mock.Mock(status_code=200); good.json.return_value = {"choices": [{"message": {"content": "title_zh: 标题\nsummary_zh: 摘要"}}]}
    monkeypatch.setattr("app.editorial.llm._post", mock.Mock(side_effect=[bad, good]))
    r = llm.call_text("sys", "user", temperature=0.2, max_tokens=100)
    assert r.text.startswith("title_zh:") and r.error is None

def test_call_text_no_provider(monkeypatch):
    monkeypatch.setattr("app.providers.get_default", lambda: None)
    r = llm.call_text("s", "u", temperature=0, max_tokens=10)
    assert r.text == "" and r.error == "no_provider"
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/test_editorial_schemas.py tests/test_editorial_llm.py -q`
Expected: FAIL `ModuleNotFoundError`

- [ ] **Step 3: 实现 `schemas.py`**

pydantic v2 模型。`ScoreResult.attentionScore: Annotated[int, BeforeValidator(_coerce_int), Field(ge=0, le=100)]`，`_coerce_int` 用正则 `r"-?\d+"` 抽数字转 int，抽不到抛 ValueError。`PrefilterResult.label: Literal["PASS","BLOCK","UNKNOWN"]`，`BeforeValidator` 做 `.strip().upper()`；`reason: str = ""`（`max_length=200` 失败截断不抛——用 `BeforeValidator` 截）。`StructureResult.scope: Literal["single","composite","unknown"] = "unknown"`，`category: str | None = None`，`tags: list[str] = []`（BeforeValidator：非 list → []，截 12），`subjects: list[str] = []`（截 6），`fact: dict | None = None`。`SummarizeResult.titleZh: str`、`summaryZh: str`。`safe_parse(model_cls, raw, fallback)`：`try: return model_cls.model_validate(raw) except ValidationError: return fallback`。

- [ ] **Step 4: 实现 `llm.py``

`_post(system, user, temperature, max_tokens, timeout) -> requests.Response`：取 `get_default()`，为 None 返回 `None`；照 `summarizer.py:118-135` 构造 payload，`requests.post(chat_url(...), headers=..., json=payload, timeout=timeout)`。`call_text`：无 provider → `LLMResult("", False, "no_provider")`；`_post` 返回 400 且 body 含 `"1301"` 或 `"content_filter"` → `refused=True`；5xx/网络异常重试 1 次，仍失败 → `error=str(e)`；成功 → `choices[0].message.content`。`call_json`：调 `call_text`，`strip_fence` 后 `json.loads`，失败 `data=None`。`strip_fence`：`re.sub(r"^```(?:json)?\s*\n?|```\s*$", "", s.strip())`。`_count_call()`：`db.set_meta`/`db.get_meta` 维护 `editorial_calls_today` + `editorial_calls_date`，日期变了归零。

- [ ] **Step 5: 跑测试确认通过**

Run: `pytest tests/test_editorial_schemas.py tests/test_editorial_llm.py -q`
Expected: 11 passed

- [ ] **Step 6: Commit**

```bash
git add app/editorial/llm.py app/editorial/schemas.py tests/test_editorial_llm.py tests/test_editorial_schemas.py
git commit -m "feat(editorial): LLM 客户端（围栏剥离/1301 refused/重试）与 safe_parse 兜底"
```

---

### Task 4: 写作层——renderContext / summarize 解析 / 身份守卫

**Files:**
- Create: `app/editorial/writing.py`
- Test: `tests/test_editorial_writing.py`

**Interfaces:**
- Consumes: Task 1 `taxonomy.*`、Task 3 `schemas.SummarizeResult`
- Produces:
  - `writing.render_context(item: dict, *, annotate_quoted: bool = False) -> str`：spec §5.9 格式
  - `writing.build_material(item: dict) -> str`：structure 的 `<source>` + `<material>` XML（reference §2 structure）
  - `writing.identity_context(item: dict) -> str`：`文档发布域主体=X` / `来源账号主体=Y` / `未识别到明确发布主体`，用换行连接
  - `writing.parse_translate_output(text: str) -> tuple[str, str]`：解析 `title_zh:` / `summary_zh:` 行，返回 `(title_zh, summary_zh)`；缺标签则对应返回 `""`
  - `writing.enforce_identity(title_zh: str, summary_zh: str, original_title: str, input_text: str) -> tuple[str, str]`：标题/摘要含 `IDENTITY_LEXICON` 命中但 `input_text` 未出现的公司 → `(original_title, "")`
  - `writing.normalize_tags(tags: list[str]) -> list[str]`：同义词映射 → 去重保序 → 首标签必须是 CATEGORY_TAGS（缺则前插「其他」）→ 截 6
  - `writing.is_chinese_short_post(text: str) -> bool`：CJK 占比 >30% 且 <100 字，或 <500 字（reference §2 summarize）
  - `writing.BODY_CAP = 60000`、`SUMMARIZE_BODY_CAP = 6000`

- [ ] **Step 1: 写失败测试**

```python
# tests/test_editorial_writing.py
from datetime import datetime, timezone
from app.editorial import writing

def _item(**kw):
    base = {"url": "https://openai.com/blog/x", "title": "GPT-5 released", "source_name": "OpenAI",
            "published_at": datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc), "summary": "RSS 摘要",
            "title_cn": None}
    base.update(kw); return base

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

def test_identity_context_from_domain():
    s = writing.identity_context(_item())
    assert "文档发布域主体=" in s and "OpenAI" in s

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
    assert writing.normalize_tags(["融资", "Agent", "Agent"]) == ["其他", "行业动态", "Agent"]

def test_normalize_tags_keeps_category_first():
    assert writing.normalize_tags(["模型发布", "Agent"]) == ["模型发布", "Agent"]

def test_normalize_tags_caps_at_six():
    out = writing.normalize_tags(["模型发布"] + list(writing.taxonomy.TOPIC_TAGS))
    assert len(out) == 6

def test_is_chinese_short_post():
    assert writing.is_chinese_short_post("这是一个很短的中文帖子")
    assert not writing.is_chinese_short_post("This is an English post " * 30)
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/test_editorial_writing.py -q`
Expected: FAIL `ModuleNotFoundError`

- [ ] **Step 3: 实现 `app/editorial/writing.py`**

`render_context` 照 spec §5.9 逐行拼，`\n` join；正文来源 `item.get("body")`（无则 `(无正文)`）；材料质量：`body` 有 → 完整正文；`summary` 有 → 仅摘要；否则 无有效文本。`identity_context`：URL 域名匹配 `PUBLISHER_DOMAINS` → `文档发布域主体={entityId}`；`source_name` 匹配 `policy.SOURCE_ENTITY`（Task 5 提供；本 Task 先从 `taxonomy.ENTITIES` 的 `displayTag`/`aliases` 反查）→ `来源账号主体={id}`；都没有 → 固定文案；多条用 `\n` 连。`parse_translate_output`：按行扫，`^(title_zh|summary_zh|body_zh)\s*[:：]\s*(.*)$` 开新段，后续无标签行追加到当前段（`\n` 连）；返回前 `.strip()`。`enforce_identity`：对 `IDENTITY_LEXICON` 每项，`name` 或任一 `alias` 出现在 title_zh 或 summary_zh 但不在 `input_text`（原 title + body）→ 退回。`normalize_tags` 照 reference。`is_chinese_short_post`：CJK 字符数 / 总字符 > 0.3 且 len < 100，或 len < 500。

- [ ] **Step 4: 跑测试确认通过**

Run: `pytest tests/test_editorial_writing.py -q`
Expected: 15 passed

- [ ] **Step 5: Commit**

```bash
git add app/editorial/writing.py tests/test_editorial_writing.py
git commit -m "feat(editorial): renderContext、summarize 输出解析、身份守卫、标签归一"
```

---

### Task 5: 策略常量与 tier 映射

**Files:**
- Create: `app/editorial/policy.py`
- Test: `tests/test_editorial_policy.py`

**Interfaces:**
- Produces:
  - `policy.TIER_THRESHOLD: dict[str, int] = {"T1": 60, "T1_5": 65, "T2": 76}`
  - `policy.SOURCE_TIER: dict[str, str]`（下方精确串）
  - `policy.SOURCE_ENTITY: dict[str, str]`（源名 → taxonomy ENTITIES 的 id）
  - `policy.SCORE_CALLS = 2`、`BROWSE_FLOOR = 40`、`UNDERSTAND_FLOOR = 50`
  - `policy.TICK_LIMIT = 30`、`WINDOW_HOURS = 24`
  - `policy.daily_cap() -> int`：`int(os.environ.get("EDITORIAL_DAILY_CAP", "0"))`，0 = 不限
  - `policy.threshold_for(source_name: str) -> int | None`：`SOURCE_TIER` 未命中 → None

- [ ] **Step 1: 写失败测试**

```python
# tests/test_editorial_policy.py
from app.editorial import policy

def test_threshold_t1_t2():
    assert policy.threshold_for("OpenAI") == 60
    assert policy.threshold_for("TechCrunch AI") == 76
    assert policy.threshold_for("Azure AI Blog") == 65

def test_threshold_none_for_untiered():
    assert policy.threshold_for("GitHub Trending") is None
    assert policy.threshold_for("arXiv") is None
    assert policy.threshold_for("模型雷达") is None
    assert policy.threshold_for("自定义源") is None

def test_every_fetcher_source_name_is_classified():
    """所有 app/fetchers/*.py 的 SOURCE_NAME 必须在 SOURCE_TIER 里（有 tier）或明确列为无 tier。"""
    import importlib, pkgutil
    from app import fetchers
    untiered_ok = {"GitHub Trending", "GitHub Releases", "Star 飙升", "arXiv", "模型雷达",
                   "r/LocalLLaMA", "Product Hunt", "Hacker News AI", "TLDR AI", "The Rundown",
                   "Superhuman", "Tessl", "MIT News AI"}
    for m in pkgutil.iter_modules(fetchers.__path__):
        mod = importlib.import_module(f"app.fetchers.{m.name}")
        name = getattr(mod, "SOURCE_NAME", None)
        if not name: continue
        assert name in policy.SOURCE_TIER or name in untiered_ok, f"{name} 未分类"

def test_daily_cap_default_unlimited(monkeypatch):
    monkeypatch.delenv("EDITORIAL_DAILY_CAP", raising=False)
    assert policy.daily_cap() == 0
    monkeypatch.setenv("EDITORIAL_DAILY_CAP", "1500")
    assert policy.daily_cap() == 1500
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/test_editorial_policy.py -q`
Expected: FAIL `ModuleNotFoundError`

- [ ] **Step 3: 实现 `app/editorial/policy.py`**

`SOURCE_TIER` 精确串（已从 `app/fetchers/*.py` 核对）：
- T1：`OpenAI`、`Anthropic`、`Google DeepMind`、`Google Research`、`Meta AI`、`Mistral AI`、`NVIDIA Blog`、`HuggingFace`、`Microsoft Research`、`xAI`、`Cohere`
- T1_5：`Azure AI Blog`
- T2：`TechCrunch AI`、`The Verge`（确认 fetcher 名，若无则略）、`Ars Technica AI`、`VentureBeat AI`、`MIT News AI`、`The Batch`、`MarkTechPost`、`AIHOT`、`IT之家`、`量子位`

`SOURCE_ENTITY`：`OpenAI→openai`、`Anthropic→anthropic`、`Google DeepMind→deepmind`、`Google Research→google`、`Meta AI→meta`、`Mistral AI→mistral`、`NVIDIA Blog→nvidia`、`HuggingFace→hugging-face`、`Microsoft Research→microsoft`、`xAI→xai`、`Cohere→cohere`——id 必须是 `taxonomy.ENTITIES` 里存在的键，实现时核对。

- [ ] **Step 4: 跑测试确认通过**

Run: `pytest tests/test_editorial_policy.py -q`
Expected: 4 passed

- [ ] **Step 5: Commit**

```bash
git add app/editorial/policy.py tests/test_editorial_policy.py
git commit -m "feat(editorial): tier 门槛、源映射、日上限开关"
```

---

### Task 6: 流水线编排 analyze

**Files:**
- Create: `app/editorial/analyze.py`
- Test: `tests/test_editorial_analyze.py`

**Interfaces:**
- Consumes: Task 2 `prompts.render`、Task 3 `llm.call_json/call_text` + `schemas.*`、Task 4 `writing.*`、Task 5 `policy.*`
- Produces:
  - `analyze.run(item: dict) -> Analysis`（dataclass）：字段 `prefilter: str`（PASS/BLOCK/UNKNOWN/SKIP）、`score_a: int | None`、`score_b: int | None`、`attention: int | None`、`selected: int`、`category: str | None`、`tags: list[str]`、`title_zh: str`、`summary_zh: str`、`error: str | None`
  - `analyze.prefilter(item) -> PrefilterResult | None`
  - `analyze.score(item) -> tuple[int | None, int | None, bool]`（a, b, refused）
  - `analyze.structure(item) -> StructureResult | None`
  - `analyze.summarize(item) -> tuple[str, str]`（title_zh, summary_zh）

- [ ] **Step 1: 写失败测试**

```python
# tests/test_editorial_analyze.py
from unittest import mock
from datetime import datetime, timezone
from app.editorial import analyze

def _item(source="OpenAI", body="OpenAI released GPT-5 today.", title="GPT-5 released"):
    return {"url": "https://openai.com/x", "title": title, "source_name": source, "body": body,
            "summary": body[:100], "published_at": datetime.now(timezone.utc),
            "title_cn": None, "description_cn": None}

def _mock_llm(monkeypatch, *, prefilter=None, scores=None, structure=None, summarize=None):
    """按调用顺序返回：prefilter → score×2 → structure → summarize。"""
    calls = []
    def fake_json(system, user, **kw):
        calls.append(("json", system[:20]))
        if "PASS" in system or "BLOCK" in system or len(calls) == 1:
            if prefilter: return mock.Mock(data=prefilter, refused=False, error=None)
        if scores is not None and len([c for c in calls if c[0]=="json"]) <= 3:
            i = len([c for c in calls if c[0]=="json"]) - 2
            if 0 <= i < 2:
                v = scores[i]
                return mock.Mock(data=None if v is None else {"attentionScore": v}, refused=v is None, error=None)
        if structure is not None:
            return mock.Mock(data=structure, refused=False, error=None)
        return mock.Mock(data=None, refused=False, error="unmapped")
    def fake_text(system, user, **kw):
        calls.append(("text", system[:20]))
        return mock.Mock(text=summarize or "", refused=False, error=None)
    monkeypatch.setattr("app.editorial.llm.call_json", fake_json)
    monkeypatch.setattr("app.editorial.llm.call_text", fake_text)
    return calls

def test_run_tiered_source_full_pipeline(monkeypatch):
    _mock_llm(monkeypatch, prefilter={"label": "PASS", "reason": ""},
              scores=[80, 78], structure={"scope": "single", "category": "ai-models", "tags": ["模型发布"], "subjects": [], "fact": None},
              summarize="title_zh: GPT-5 发布\nsummary_zh: OpenAI 今日发布 GPT-5。")
    r = analyze.run(_item())
    assert r.prefilter == "PASS"
    assert (r.score_a, r.score_b, r.attention) == (80, 78, 79)
    assert r.selected == 1          # 158 ≥ 2×60
    assert r.category == "ai-models" and r.tags == ["模型发布"]
    assert r.title_zh == "GPT-5 发布" and r.summary_zh.startswith("OpenAI")
    assert r.error is None

def test_run_untiered_source_skips_scoring(monkeypatch):
    _mock_llm(monkeypatch, structure={"scope": "single", "category": "tip", "tags": ["教程/实践"], "subjects": [], "fact": None},
              summarize="title_zh: 某仓库\nsummary_zh: 一个工具。")
    r = analyze.run(_item(source="GitHub Trending"))
    assert r.prefilter == "SKIP"
    assert r.score_a is None and r.attention is None and r.selected == 0
    assert r.title_zh == "某仓库"        # 照跑 summarize

def test_run_prefilter_block_stops(monkeypatch):
    calls = _mock_llm(monkeypatch, prefilter={"label": "BLOCK", "reason": "广告"})
    r = analyze.run(_item())
    assert r.prefilter == "BLOCK" and r.selected == 0
    assert len([c for c in calls if c[0]=="json"]) == 1   # 只调了 prefilter

def test_run_block_without_evidence_downgrades(monkeypatch):
    _mock_llm(monkeypatch, prefilter={"label": "BLOCK", "reason": ""})
    r = analyze.run(_item(body="", summary=""))   # 无正文无摘要
    assert r.prefilter == "UNKNOWN"

def test_run_score_refused_not_selected(monkeypatch):
    _mock_llm(monkeypatch, prefilter={"label": "PASS", "reason": ""}, scores=[80, None],
              structure={"scope": "single", "category": "ai-models", "tags": [], "subjects": [], "fact": None},
              summarize="title_zh: T\nsummary_zh: S")
    r = analyze.run(_item())
    assert r.score_a == 80 and r.score_b is None and r.selected == 0 and r.attention is None

def test_run_score_below_threshold_not_selected(monkeypatch):
    _mock_llm(monkeypatch, prefilter={"label": "PASS", "reason": ""}, scores=[55, 58],
              structure={"scope": "single", "category": "ai-models", "tags": [], "subjects": [], "fact": None},
              summarize="title_zh: T\nsummary_zh: S")
    r = analyze.run(_item())
    assert r.attention == 56 and r.selected == 0   # 113 < 120

def test_run_identity_guard_reverts_title(monkeypatch):
    _mock_llm(monkeypatch, prefilter={"label": "PASS", "reason": ""}, scores=[80, 80],
              structure={"scope": "single", "category": "ai-models", "tags": [], "subjects": [], "fact": None},
              summarize="title_zh: Anthropic 发布 GPT-5\nsummary_zh: Anthropic 的摘要")
    r = analyze.run(_item())   # 原文只提 OpenAI
    assert r.title_zh == "GPT-5 released" and r.summary_zh == ""

def test_run_structure_failure_does_not_block(monkeypatch):
    _mock_llm(monkeypatch, prefilter={"label": "PASS", "reason": ""}, scores=[80, 80], structure=None,
              summarize="title_zh: T\nsummary_zh: S")
    r = analyze.run(_item())
    assert r.category is None and r.title_zh == "T" and r.error is not None
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/test_editorial_analyze.py -q`
Expected: FAIL `ModuleNotFoundError`

- [ ] **Step 3: 实现 `app/editorial/analyze.py`**

`run(item)` 顺序：tier = `policy.SOURCE_TIER.get(source)`；若 None → `prefilter="SKIP"`，跳到 structure；否则 prefilter → BLOCK 且无 body/summary → UNKNOWN；BLOCK → 返回（不调后续）；score：循环 `SCORE_CALLS` 次 `call_json(render("selection-score"), user=prompt)`，user 照 reference §2 score 三段格式（发布时间用 `Asia/Shanghai` `%Y-%m-%dT%H:%M:%S+08:00`）；任一 refused/None → 对应分 None；structure：user = `render("structure", {categoryCount: "六", categoryGuide, categoryTags, topicTags, entityTags, entities})` + `build_material(item)`，`categoryGuide` 由 `CATEGORIES` 拼成 `key：label：guide` 行，`entities` 格式 `id（alias1/alias2）`；结果 `normalize_tags`；失败 `error += "structure;"`；summarize：已中文短帖 → `(original, "")` 0 调用；否则 `call_text(render("summarize-article", {...}), ...)`，`parse_translate_output`，再 `enforce_identity`；失败 `error += "summarize;"`。`selected = 1 if (a and b and a+b >= 2*threshold) else 0`；`attention = (a+b)//2 if a and b else None`。

- [ ] **Step 4: 跑测试确认通过**

Run: `pytest tests/test_editorial_analyze.py -q`
Expected: 8 passed

- [ ] **Step 5: Commit**

```bash
git add app/editorial/analyze.py tests/test_editorial_analyze.py
git commit -m "feat(editorial): 预筛→评分×2→结构化→摘要 编排"
```

---

### Task 7: 数据库迁移与 runner

**Files:**
- Modify: `app/db.py`（`init_db` 加列；`_row_to_dict` 合并 title_zh；`_filter_blocked` 加 BLOCK；`pending_translation_counts` 加 analyzed_at 条件）
- Create: `app/editorial/runner.py`
- Modify: `app/translator.py:99`（WHERE 加 `analyzed_at IS NULL`）
- Test: `tests/test_editorial_runner.py`

**Interfaces:**
- Consumes: Task 6 `analyze.run`
- Produces:
  - `runner.tick(limit: int | None = None) -> dict`：返回 `{"processed": int, "skipped_window": int, "errors": int, "calls": int}`
  - `runner.pending(limit: int) -> list[dict]`：`analyzed_at IS NULL AND fetched_at >= now-24h`，有 tier 的优先，按 fetched_at DESC
  - `runner.write_back(url: str, result: Analysis) -> None`
  - `db.init_db` 新增 10 列：`prefilter, score_a, score_b, attention, selected, category, tags, title_zh, summary_zh, analyzed_at, analysis_error`（共 11，spec §5.2）
  - `_row_to_dict` 输出新增同名键；`title_cn` 合并逻辑：`row["title_zh"] or row["title_cn"]`

- [ ] **Step 1: 写失败测试**

```python
# tests/test_editorial_runner.py
from datetime import datetime, timedelta, timezone
from unittest import mock
from app import db
from app.editorial import runner, analyze

def _row(url, source, **kw):
    now = datetime.now(timezone.utc)
    r = {"url": url, "title": f"T {url}", "source_name": source, "published_at": now, "fetched_at": now, "score": 60}
    r.update(kw); return r

def test_init_db_adds_editorial_columns(clean_db):
    with db._connect() as c:
        cols = {r[1] for r in c.execute("PRAGMA table_info(news_items)")}
    for col in ("prefilter", "score_a", "score_b", "attention", "selected", "category", "tags",
                "title_zh", "summary_zh", "analyzed_at", "analysis_error"):
        assert col in cols, col

def test_pending_prefers_tiered_and_recent(clean_db):
    db.insert_items([_row("https://e.com/gh", "GitHub Trending"), _row("https://e.com/oa", "OpenAI")])
    urls = [it["url"] for it in runner.pending(10)]
    assert urls[0] == "https://e.com/oa"

def test_pending_excludes_over_24h(clean_db):
    old = datetime.now(timezone.utc) - timedelta(hours=30)
    db.insert_items([_row("https://e.com/old", "OpenAI", fetched_at=old)])
    assert runner.pending(10) == []

def test_tick_marks_over_window_as_skip(clean_db):
    old = datetime.now(timezone.utc) - timedelta(hours=30)
    db.insert_items([_row("https://e.com/old", "OpenAI", fetched_at=old)])
    r = runner.tick()
    assert r["skipped_window"] == 1
    it = db._row_to_dict(next(iter(db._connect().execute("SELECT * FROM news_items"))))
    assert it["prefilter"] == "SKIP"

def test_tick_processes_and_writes_back(clean_db, monkeypatch):
    db.insert_items([_row("https://e.com/1", "OpenAI")])
    fake = analyze.Analysis(prefilter="PASS", score_a=80, score_b=78, attention=79, selected=1,
                            category="ai-models", tags=["模型发布"], title_zh="标题", summary_zh="摘要", error=None)
    monkeypatch.setattr(analyze, "run", lambda it: fake)
    r = runner.tick()
    assert r["processed"] == 1
    with db._connect() as c:
        row = c.execute("SELECT * FROM news_items WHERE url='https://e.com/1'").fetchone()
    assert row["selected"] == 1 and row["attention"] == 79 and row["title_zh"] == "标题"
    assert row["tags"] == '["模型发布"]' and row["analyzed_at"] is not None

def test_row_to_dict_merges_title_zh(clean_db):
    db.insert_items([_row("https://e.com/1", "OpenAI")])
    with db._connect() as c:
        c.execute("UPDATE news_items SET title_zh='中文标题' WHERE url='https://e.com/1'")
    it = db._row_to_dict(next(iter(db._connect().execute("SELECT * FROM news_items"))))
    assert it["title_cn"] == "中文标题" and it["title_zh"] == "中文标题"

def test_blocked_items_filtered(clean_db):
    db.insert_items([_row("https://e.com/1", "OpenAI"), _row("https://e.com/2", "OpenAI")])
    with db._connect() as c:
        c.execute("UPDATE news_items SET prefilter='BLOCK' WHERE url='https://e.com/1'")
        rows = c.execute("SELECT * FROM news_items").fetchall()
    items = db._filter_blocked([db._row_to_dict(r) for r in rows])
    assert {it["url"] for it in items} == {"https://e.com/2"}

def test_tick_respects_daily_cap(clean_db, monkeypatch):
    monkeypatch.setenv("EDITORIAL_DAILY_CAP", "1")
    db.insert_items([_row("https://e.com/1", "OpenAI"), _row("https://e.com/2", "OpenAI")])
    calls = {"n": 0}
    def fake_run(it):
        calls["n"] += 1; return analyze.Analysis(prefilter="PASS", score_a=1, score_b=1, attention=1, selected=0, category=None, tags=[], title_zh="", summary_zh="", error=None)
    monkeypatch.setattr(analyze, "run", fake_run)
    r = runner.tick()
    assert r["processed"] == 1 and calls["n"] == 1   # cap=1 后第二条跳过

def test_translator_skips_analyzed(clean_db):
    db.insert_items([_row("https://e.com/1", "OpenAI", title="English title here")])
    with db._connect() as c:
        c.execute("UPDATE news_items SET analyzed_at='2026-12-09T00:00:00+00:00' WHERE url='https://e.com/1'")
    from app import translator
    monkey = mock.patch("app.translator._call_llm_translate")
    with monkey as m:
        translator.translate_untranslated()
        m.assert_not_called()
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/test_editorial_runner.py -q`
Expected: FAIL `AttributeError: module 'app.editorial' has no attribute 'runner'`

- [ ] **Step 3: 改 `db.py`**

`init_db`：在现有 `if "description_cn" not in cols:` 之后，用同一个 `cols` 快照，为 11 列各加一个 `if X not in cols: ALTER TABLE ADD COLUMN X TYPE`（`score_a/score_b/attention/selected INTEGER`，其余 TEXT）。`_row_to_dict`：`out` 加 11 个键（`keys = row.keys()` 判断存在），`title_cn = (row["title_zh"] if "title_zh" in keys and row["title_zh"] else None) or (row["title_cn"] if "title_cn" in keys else None)`。`_filter_blocked`：加 `and it.get("prefilter") != "BLOCK"`。`pending_translation_counts`（`db.py:462` 附近）：WHERE 加 `AND analyzed_at IS NULL`。

- [ ] **Step 4: 改 `translator.py:99`**

WHERE 加 `AND analyzed_at IS NULL`。

- [ ] **Step 5: 实现 `runner.py`**

`pending(limit)`：一条 SQL，`ORDER BY (source_name IN (有 tier 的源列表)) DESC, fetched_at DESC LIMIT ?`。`tick(limit=None)`：`limit = limit or policy.TICK_LIMIT`；先 `UPDATE ... SET prefilter='SKIP', analyzed_at=now WHERE analyzed_at IS NULL AND fetched_at < now-24h` 返回 rowcount 为 `skipped_window`；然后 for it in pending：检查 `policy.daily_cap()` 非 0 且 `llm._calls_today() >= cap` → break；`analyze.run(it)` → `write_back`；`errors += 1 if result.error`。`write_back`：UPDATE 11 列，`tags` 用 `json.dumps(ensure_ascii=False)`。

- [ ] **Step 6: 跑测试确认通过 + 全量回归**

Run: `pytest tests/test_editorial_runner.py -q && pytest tests/ -q`
Expected: 9 passed；全量无 fail

- [ ] **Step 7: Commit**

```bash
git add app/db.py app/translator.py app/editorial/runner.py tests/test_editorial_runner.py
git commit -m "feat(editorial): 11 列迁移、tick 调度、title_zh 合并、BLOCK 过滤"
```

---

### Task 8: 事件级热度与热榜切换

**Files:**
- Create: `app/hot_v2.py`
- Modify: `app/db.py`（`get_hot_stories` 用 `hot_v2.heat` 排序，只取 `selected=1`）
- Test: `tests/test_hot_v2.py`

**Interfaces:**
- Consumes: Task 7 的 `selected` 列；现有 `app.stories.group_stories(items, window_hours=48) -> list[dict]`（每项 `{representative, members, sources, ...}`）
- Produces:
  - `hot_v2.heat(members: list[dict], now: datetime | None = None) -> float`：`Σ 0.5^((now - last_published_at_p)/24h)`，participant = `source_name`，窗口 48h
  - `hot_v2.rank(stories: list[dict], now=None) -> list[dict]`：每 story 加 `heat` 键，按 heat 降序，过滤 `participants < 2`
  - `db.get_hot_stories` 返回的 story 加 `heat` 键；只含 `selected=1` 的成员

- [ ] **Step 1: 写失败测试**

```python
# tests/test_hot_v2.py
from datetime import datetime, timedelta, timezone
from app import hot_v2

NOW = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)

def _m(source, hours_ago):
    return {"source_name": source, "published_at": NOW - timedelta(hours=hours_ago)}

def test_heat_single_participant_24h_ago_is_half():
    assert abs(hot_v2.heat([_m("A", 24)], NOW) - 0.5) < 1e-6

def test_heat_same_source_counted_once():
    assert abs(hot_v2.heat([_m("A", 1), _m("A", 10)], NOW) - hot_v2.heat([_m("A", 1)], NOW)) < 1e-6

def test_heat_sums_participants():
    h = hot_v2.heat([_m("A", 0), _m("B", 0)], NOW)
    assert abs(h - 2.0) < 1e-6

def test_heat_window_48h_drops_older():
    assert hot_v2.heat([_m("A", 50)], NOW) == 0.0

def test_heat_uses_published_at_fallback_fetched():
    it = {"source_name": "A", "published_at": None, "fetched_at": NOW - timedelta(hours=24)}
    assert abs(hot_v2.heat([it], NOW) - 0.5) < 1e-6

def test_rank_filters_single_participant():
    stories = [{"representative": {"url": "u1"}, "members": [_m("A", 1)]},
               {"representative": {"url": "u2"}, "members": [_m("A", 1), _m("B", 1)]}]
    out = hot_v2.rank(stories, NOW)
    assert len(out) == 1 and out[0]["representative"]["url"] == "u2" and out[0]["heat"] > 0

def test_rank_orders_by_heat():
    stories = [{"representative": {"url": "cold"}, "members": [_m("A", 40), _m("B", 40)]},
               {"representative": {"url": "hot"}, "members": [_m("C", 0), _m("D", 0)]}]
    out = hot_v2.rank(stories, NOW)
    assert [s["representative"]["url"] for s in out] == ["hot", "cold"]
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/test_hot_v2.py -q`
Expected: FAIL `ModuleNotFoundError: No module named 'app.hot_v2'`

- [ ] **Step 3: 实现 `hot_v2.py`**

`heat(members, now)`：`now = now or datetime.now(timezone.utc)`；按 `source_name` 分组取最大时间（`published_at or fetched_at`）；对每组 `dt`：`if (now - dt) > 48h: continue`；`heat += 0.5 ** ((now - dt).total_seconds() / 3600 / 24)`。`rank(stories, now)`：每 story `heat = heat(story["members"], now)`，`heat["participants"] = len(distinct sources)`；过滤 `participants < 2`；按 heat 降序。

- [ ] **Step 4: 改 `db.get_hot_stories`**

找到 `get_hot_stories`（在 `db.py`，用 `stories.group_stories`），成员查询加 `AND selected = 1`；对返回的 stories 调 `hot_v2.rank` 后返回。保留原有 `story_score` 不删（GitHub 页可能用）。

- [ ] **Step 5: 跑测试 + 回归**

Run: `pytest tests/test_hot_v2.py -q && pytest tests/ -q`
Expected: 7 passed；全量无 fail（`test_batch_ab.py` 若断言 `get_hot_stories` 行为，按需调整 fixture 加 `selected=1`）

- [ ] **Step 6: Commit**

```bash
git add app/hot_v2.py app/db.py tests/test_hot_v2.py
git commit -m "feat(hot): 事件级热度（24h 半衰、参与者去重、48h 窗口）"
```

---

### Task 9: 前端卡片与页面

**Files:**
- Modify: `templates/_item.html`（标题用 `title_zh or title_cn or title`；`row-desc` 用 `summary_zh`；胶囊显示 `attention`；推荐理由行）
- Modify: `app/main.py`（`/hot` context 加 `now`；卡片胶囊 title 文案）
- Modify: `templates/_base.html`（`.row-why` 文案样式微调，如需要）
- Test: `tests/test_editorial_frontend.py`

**Interfaces:**
- Consumes: Task 7 `_row_to_dict` 输出的 `title_zh / summary_zh / attention / category / selected`
- Produces: 卡片 DOM 新增 `.attention` 胶囊（class `score heat-{tier}` 不变，显示 attention）；`.row-why` 内容 `{category_label} · {attention} 分` 仅 `selected=1`

- [ ] **Step 1: 写失败测试**

```python
# tests/test_editorial_frontend.py
from datetime import datetime, timezone

def _item(**kw):
    now = datetime.now(timezone.utc)
    base = {"url": "https://e.com/1", "title": "GPT-5 released", "source_name": "OpenAI",
            "published_at": now, "fetched_at": now, "score": 70, "hot_score": 50,
            "title_zh": "GPT-5 发布", "summary_zh": "OpenAI 今日发布 GPT-5。", "attention": 85,
            "category": "ai-models", "selected": 1, "tags": ["模型发布"]}
    base.update(kw); return base

def test_card_uses_title_zh_and_summary_zh(client, monkeypatch):
    monkeypatch.setattr("app.main.db.get_timeline_days", lambda *a, **k: ([("今天 · 12月9日 · 周一", [_item()])], 1))
    html = client.get("/timeline").text
    assert "GPT-5 发布" in html and "OpenAI 今日发布 GPT-5。" in html

def test_card_shows_attention_in_pill(client, monkeypatch):
    monkeypatch.setattr("app.main.db.get_timeline_days", lambda *a, **k: ([("今天 · 12月9日 · 周一", [_item()])], 1))
    html = client.get("/timeline").text
    assert '>85</span>' in html and "attention" in html

def test_card_why_row_only_when_selected(client, monkeypatch):
    monkeypatch.setattr("app.main.db.get_timeline_days", lambda *a, **k: ([("x", [_item(selected=0)])], 1))
    html = client.get("/timeline").text
    assert 'class="row-why"' not in html

def test_card_falls_back_to_title_cn(client, monkeypatch):
    monkeypatch.setattr("app.main.db.get_timeline_days", lambda *a, **k: ([("x", [_item(title_zh=None, title_cn="旧翻译")])], 1))
    html = client.get("/timeline").text
    assert "旧翻译" in html
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/test_editorial_frontend.py -q`
Expected: FAIL `"GPT-5 发布" not in html`（当前模板用 title_cn）

- [ ] **Step 3: 改 `_item.html`**

- `a.title` 文本：`{{ it.title_zh or it.title_cn or it.title }}`
- `row-desc`：`{% if it.summary_zh %}<div class="row-desc">{{ it.summary_zh }}</div>{% elif it.description_cn %}...{% endif %}`
- `.score` 胶囊：显示值 `{{ it.attention if it.attention is not none else '%.1f'|format(it.hot_score) }}`，加 class `attention` 当 `it.attention is not none`；`title` 属性：有 attention 时 `AI 评分 {{ it.attention }}`，否则沿用热度文案
- `row-why`：现有逻辑前加 `{% if it.selected %}<div class="row-why"><span>AI 评分</span>{{ category_label }} · {{ it.attention }} 分</div>{% elif _why %}...{% endif %}`；`category_label` 用 Jinja 字典映射 `{'ai-models':'模型','ai-products':'产品','industry':'行业','paper':'论文','tip':'教程','opinion':'观点'}`，取不到用 `it.category`

- [ ] **Step 4: 跑测试 + 回归**

Run: `pytest tests/test_editorial_frontend.py tests/test_card_render.py tests/test_hot_layout.py -q && pytest tests/ -q`
Expected: 4 passed；现有卡片测试若有因 DOM 变化失败的，按新结构调整断言（不改生产代码）

- [ ] **Step 5: Commit**

```bash
git add templates/_item.html templates/_base.html tests/test_editorial_frontend.py
git commit -m "feat(ui): 卡片显示 AI 评分、中文标题/摘要、分类推荐理由"
```

---

### Task 10: 调度接入与部署

**Files:**
- Modify: `app/scheduler.py`（加 editorial job）
- Modify: `app/main.py`（如需 `/api/editorial/tick` 手动触发端点）
- Modify: `DEPLOY.md`（`EDITORIAL_DAILY_CAP` 说明）
- Test: `tests/test_editorial_scheduler.py`

**Interfaces:**
- Consumes: Task 7 `runner.tick`
- Produces: scheduler 每 10 分钟调 `runner.tick`；`POST /api/editorial/tick` 手动触发（返回 tick 结果）

- [ ] **Step 1: 写失败测试**

```python
# tests/test_editorial_scheduler.py
from unittest import mock

def test_scheduler_registers_editorial_job():
    from app import scheduler as sched
    jobs = [j for j in sched.scheduler.get_jobs()]
    assert any(j.id == "editorial_tick" for j in jobs)

def test_manual_tick_endpoint(client, monkeypatch):
    m = mock.Mock(return_value={"processed": 3, "skipped_window": 0, "errors": 0, "calls": 15})
    monkeypatch.setattr("app.main.editorial_runner.tick", m)
    r = client.post("/api/editorial/tick")
    assert r.status_code == 200 and r.json()["processed"] == 3
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/test_editorial_scheduler.py -q`
Expected: FAIL（job 不存在 / 404）

- [ ] **Step 3: 改 `scheduler.py`**

在现有 `start()` 里加：`scheduler.add_job(editorial_runner.tick, "interval", minutes=10, id="editorial_tick", max_instances=1, coalesce=True)`。注意 `tests/conftest.py:31` 有 `_SchedulerModuleStub`，不影响。

- [ ] **Step 4: 改 `main.py`**

加 `from .editorial import runner as editorial_runner`；`@app.post("/api/editorial/tick")` → `return editorial_runner.tick()`。

- [ ] **Step 5: 改 `DEPLOY.md`**

加一节「AI 编辑评分」：说明 `EDITORIAL_DAILY_CAP`（默认 0 不限）、每条新闻约 5 次调用、`industry/prompts/` 可改。

- [ ] **Step 6: 跑全量 + 部署**

Run: `pytest tests/ -q`
Expected: 全部 passed

部署：scp `app/editorial/`、`app/hot_v2.py`、`app/db.py`、`app/main.py`、`app/scheduler.py`、`app/translator.py`、`templates/_item.html`、`industry/` 到 `/opt/ai-news/`；`systemctl restart ai-news`；`curl -X POST .../api/editorial/tick` 看返回；刷新 `/hot` 看精选卡片有分数。

- [ ] **Step 7: Commit + 版本号**

```bash
git add app/scheduler.py app/main.py DEPLOY.md tests/test_editorial_scheduler.py
git commit -m "feat(editorial): 10 分钟调度 job、手动触发端点、部署文档"
```
