# AIHOT editorial pipeline 技术参考（分析员原文）

> 本文档是 AIHOT 源码（`KKKKhazix/AIHOT`，MIT）流水线的逆向规格，供 Python 翻译时查阅。
> 行号指 AIHOT 源码 `packages/backend/src/` 下的位置。

## 1. 流水线全景

```
抓取 → extract 正文抽取 → analyze
  ├ prefilter ──BLOCK──► blocked（公开面不出现，analyze.ts:488）
  └ PASS/UNKNOWN
      ├ score ×2 ┐并行（analyze.ts:492）
      └ structure┘
          ↓
      writing: understand（选中或 near）| summarize | verbatim
          ↓
      publish（selected && addsValue 才进精选）
          ↓
      group(batch → confirm → consolidate) → digest → hot
旁路：translate（精选全文，选中后才跑）| report（周月报）
```

| 步骤 | 输入 | prompt | LLM 次/篇 | 输出 | 落库 |
|---|---|---|---|---|---|
| prefilter | renderContext 的 JSON 串 | prefilter.md | 1 | PASS/BLOCK/UNKNOWN | analyses.output.prefilter |
| score | 时间+标题+全文 | selection-score.md | 2（SCORE_CALLS=2） | attentionScore 0–100 | analyses.score/scores |
| structure | buildMaterial（XML 包裹） | structure.md | 1 | category/tags/subjects/scope/fact | analyses.category/tags |
| writing-understand | renderContext(annotateQuoted) | understand.md | 1 | itemType/authorRole/tags/judgment/titleZh/summaryZh | analyses.title_zh/summary_zh/reason_zh |
| writing-summarize | 文章 6000 字/推文 4000 字 | summarize-*.md | 1 | titleZh/summaryZh(/bodyZh) | 同上 |
| verbatim | 中文短推 | — | 0 | 原文 | 同上 |
| group | 代表稿+候选事实 | group-batch/pair/signal | 1 + 0..n | decisions | facts/story_signals |
| digest | 最近 40 篇报道 | story-digest.md | 0–1 | title/digest | stories.digest |
| translate | 分块 HTML | translate-body(-retry) | ⌈3500字/块⌉ | 中文 HTML | translations |

已选中文章典型 5 次调用（1+2+1+1），未选中 4 次。

## 2. 每步详细规格

**prefilter**（analyze.ts:235）
- 输入：`JSON.stringify(renderContext(a))`——JSON 字符串，`\n` 被转义。renderContext 依次给【来源】名/kind/tier、【来源标签】、【作者】、【发布时间】、媒体计数、【原文链接】、【标题】、【引用 @handle】原文、空行、【正文】capBody=60000 字符、空行、【材料质量】（writing.ts:73-113）。
- prompt：`prefilter.md`，变量只有 `{{siteName}}`。
- schema：`label` 先 `String().trim().toUpperCase()` 再 enum([PASS,BLOCK,UNKNOWN])；`reason` max 200 `.catch("")`。
- 调用：temperature 0，maxTokens 512。
- 后处理：`BLOCK` 但 `missingEvidence`（无 body/excerpt/post/quoted 文字）→ 降级 UNKNOWN。
- 失败：抛错 → 整篇失败。

**score**（:272）
- 输入（:94-110）：固定三段——`请按系统规则评估以下单篇材料所代表的事件。只输出 attentionScore。` / `【发布时间（北京时间）】` + `YYYY-MM-DDTHH:MM:SS+08:00` / `【标题】` / `【完整正文】` 前 60000 字符。**故意不给源名、tier**。
- schema：`{ attentionScore: coerce.number().int().min(0).max(100) }`。
- 调用：temperature 0.2 / maxTokens 1024 / timeout 120s。
- **两次串行**（第二次复用 provider prompt cache），`values[]` 长度必须 = 2 才算有效。
- refused（Zhipu 1301 / content_filter）→ `{refused:true}`，不入选，不抛错。

**structure**（:320）
- 输入 buildMaterial（input.ts:94-120）：`<source>名称/类型/分级/一手来源</source>` + `<material>` 内 发布时间/作者/标题/`正文：`或`正文：（无）`/译文 truncate 5000/原文链接/`</material>`；正文超 60000 截断并追加 `【原文超过 60000 字符，后文未提供】`。
- schema：scope enum(single/composite/unknown).catch(unknown)；category enum(6 类).nullable().catch(null)；tags string[] max12 .catch([])；subjects max6；fact 可空。
- `FactSchema`：title ≤80、subject/action ≤80 nullable、object ≤160、occurredAt nullable、evidence ≤600、conditions ≤4 项。
- 后处理 normalizeStructure：quote 必须同时出现在「模型看到的 material」和「原文正文」中，否则丢弃；composite → fact=null；tags 走 normalizeTags（白名单、同义词、去重、最多 6）。
- 调用：temperature 0.2 / maxTokens 1200。

**summarize**（:422）
- 分支：短推（中文字符占比>30% 时 <100 字，否则 <500 字）+ 已是中文 → verbatim 0 调用；非短推且 text<20 字 → none。
- 输入：`summarize-article.md` 变量 publishedDate、today、sourceName、identity、title、body（`clampText(text, 6000)`，无正文时插 `summarize-article-empty.md`）。
- 输出：**非 JSON**，`parseTranslateOutput` 解析 `title_zh:` / `summary_zh:` / `body_zh:` 行（含缺标签兜底、跨行拼接、`stripEcho` 去尾部回显）。
- 调用：temperature 0.2 / maxTokens 2048。

**门槛**（industry/selection.ts）：
- 精选：`score1+score2 ≥ 2 × max(tier 门槛, class 门槛)`；tier T1=60 / T1_5=65 / T2=76。
- 展示分：`floor(sum/2)`。
- 无门槛的 tier 不评分。
- 浏览"全部动态"另有 browseFloor=40。

## 3. 评分算法

7 类内容：model_release / product_launch / tool_or_prompt / research_paper / industry_event / opinion_analysis / tutorial_explainer。

5 轴各 0–10 整数：sig 实质份量、nov 信息增量、cred 证据强度、reson 共振面、act 可用性。

类型权重表（每行和 =10）：

| 类型 | sig | nov | cred | reson | act |
|---|---:|---:|---:|---:|---:|
| model_release | 3 | 2 | 2 | 2 | 1 |
| product_launch | 2 | 2 | 1 | 2 | 3 |
| tool_or_prompt | 1 | 2 | 1 | 2 | 4 |
| research_paper | 5 | 3 | 1 | 0 | 1 |
| industry_event | 3 | 1 | 2 | 4 | 0 |
| opinion_analysis | 1 | 3 | 1 | 4 | 1 |
| tutorial_explainer | 1 | 1 | 1 | 3 | 4 |

合成：`attentionScore = Σ 轴×权重`，天然 0–100。

两次评分：`sum = a+b`，`selected = sum ≥ 2×threshold`；展示 `floor(sum/2)`。任一 refused 或不足 2 值 → 无效。

## 4. 事件归组（第二期）

- 召回池：近 14 天活事实报道。
- 相似度：`标题 + "。" + 摘要前 300 字` 的 embedding 余弦，门槛 0.6，top 10。无 embedding 时退化为字符二元组重合度 `|交集|/min(|A|,|B|)`，门槛 0.25。
- 硬匹配：同 URL、X 的 replyTo/quoted → 直接定身份。
- LLM：1 次 `group-batch.md`（temperature 0）给每个候选四选一（SAME_OCCURRENCE / SAME_STORY / UNRELATED / ROUNDUP）+ `selection.addsValue`。
- `SAME_OCCURRENCE` 且相似度 <0.85 → 再 1 次 `group-pair.md` 复核。

## 5. 热度算法

`heat(story) = Σ_participants 0.5^((at − last_at_p) / 3600 / 24)`（hot.ts:144,163），窗口 48h，半衰 24h，`last_at` 是该参与者在窗口内的最后一次观测时间；`observed_at` 用源发布时间。

参与者 = 独立行为主体（社区源的具体作者 / 运营方媒体矩阵 / 公司自有渠道 / 否则信源本身）。同一参与者在窗口内只算一次。入榜要求 `participants ≥ 2` 且 `editorial_participants ≥ 1`。

与现有 `hot_score = score × 0.5^(h/48)` 差异：不乘评分、半衰 24h、按事件算、同源只算一次。

## 6. Python 翻译易错点

- **zod `.catch(x)` ≠ pydantic 默认值**。`.catch` 是"校验失败就用 x"。要写 `safe_parse(schema, raw, fallback)` 统一兜底。
- `z.coerce.number()` → 需 `BeforeValidator` 抽数字。
- `JSON.stringify(str)` ≠ `json.dumps(s)`：TS 不转义非 ASCII。必须 `ensure_ascii=False`。
- `Intl.DateTimeFormat("sv-SE")` → `dt.astimezone(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m-%dT%H:%M:%S")`。
- `\p{L}` 正则：Python `re` 不支持，改 `[^\W\d_]` 或 `[\u4e00-\u9fff]`。
- `Promise.allSettled([structure, score])`：**任一失败整篇失败**，不要静默忽略。

可简化：receipts / promptVersion 哈希 / 预算熔断 / 图片 vision / mendWording / 周月报 / 英文版 / story digest。