# AIHOT 编辑流水线移植 — 设计稿

**日期**：2026-12-09
**状态**：设计稿 v2（经实现者视角审核修正），待用户批准
**范围**：把 AIHOT（MIT）的 LLM 编辑流水线翻译成 Python，接入现有 ai-news 栈

## 1. 意图

用户的站和 AIHOT 抓的是同一批源（32 个里 15 个重合），差距不在数据在**处理**：同样一条新闻，AIHOT 经过预筛→评分→结构化→写推荐理由→事件归组，呈现出来是「85 分 · 5 家报道 · 推荐理由」；我们只做标题翻译，呈现出来是原始标题。

用户原话：「我主要想要的是信息。他的信息呈现很好」。用户明确：不升配服务器（1 核 1.9G）、不替换现有站、用 GLM 做模型、要 GitHub 榜单保留。

AIHOT 的"品味"全部在 `industry/prompts/*.md`（32 个 Markdown，MIT），**原样复制**。流水线逻辑在 `analyze.ts`/`writing.ts` 等（~1000 行 TS），**翻译成 Python**。标签白名单在 `taxonomy.ts`，**复制为纯数据**。

## 2. 目标 / 非目标 / 反目标

**目标**
1. 每条新闻有 AIHOT 同款 `attentionScore`（0–100，两次评分求和判门槛）和中文标题/摘要
2. 精选/全部动态的分层：精选 = `sum ≥ 2×threshold`，全部动态 = `attention ≥ 40`
3. 热度按 AIHOT 算法：事件级、按独立参与者数、24h 半衰、48h 窗口
4. 现有功能全部保留：32 源、GitHub 榜单、收藏、聊天、屏蔽；**无门槛源（GitHub/arXiv/雷达）照跑 structure+summarize，只是不评分，不出热榜但在时间线正常显示**

**非目标**
- 不做全文翻译（`translate.ts` 540 行）
- 不做事件归组的 LLM 部分（`group-*.md`）——**第二期**
- 不做 understand（深度理解写法）——**第二期**；第一期用 summarize
- 不做图片 vision、mend-wording、周月报、英文版、prompt version hash、付费回执
- 不部署 AIHOT 本体

**反目标**
- 评分结果不可信：zod `.catch()` 语义翻译错导致静默吞错
- 中文乱码：`json.dumps` 默认 `ensure_ascii=True`
- GLM 账单失控：无每日调用上限，或上限算错导致永远追不上积压
- 拖慢抓取：流水线跑在 `run_once` 里占住调度线程

## 3. 约束

- 服务器 1 核 1.9G，Python 栈，不能引入 Postgres/Node
- LLM 是 GLM（OpenAI 兼容），现有 `providers.get_default()` 已配好
- `run_once` 由 APScheduler `BackgroundScheduler` 线程池跑（`scheduler.py:7`），`max_instances=1, coalesce=True`
- 单轮 `run_once` 入库约 293 条（本机实测，27 源）
- 提示词 `{{siteName}}` 替换为我们的站名

## 4. 方案选择

| 方案 | 做法 | 代价 |
|---|---|---|
| A. 整体部署 AIHOT | 服务器跑它的引擎 | 升配 ¥100/月 + GitHub 写模块 5 天 + 收藏丢失 |
| B. 换皮不换引擎 | 只搬 CSS 和页面结构 | 不解决"信息呈现"的核心差距 |
| **C. 移植流水线** | 提示词+taxonomy 原样复制 + TS 翻译成 Python | 翻译工作量 1 周 |

**选 C**。

## 5. 设计

### 5.0 分期

**第一期（本 spec）**：prefilter + score×2（有门槛源）+ structure + summarize + 热度改造 + 前端呈现 + 独立调度
**第二期（后续 spec）**：understand + group（LLM 事件归组）+ 热度徽章/趋势

### 5.1 模块结构

```
app/editorial/
  prompts.py     # 读 industry/prompts/*.md；{{var}} 与 {{> file}} 替换；循环检测；缓存
  taxonomy.py    # 从 AIHOT taxonomy.ts 复制的纯数据：CATEGORIES / CATEGORY_TAGS / TOPIC_TAGS / ENTITY_TAGS / TAG_SYNONYMS / ENTITIES / IDENTITY_LEXICON / PUBLISHER_DOMAINS
  schemas.py     # pydantic 模型；safe_parse() 实现 zod .catch() 语义
  llm.py         # OpenAI 兼容客户端：text 模式 + fence-strip + json.loads；超时；重试；refused 识别
  analyze.py     # prefilter / score×2 / structure 编排
  writing.py     # renderContext、summarize 输入构造、parseTranslateOutput、enforceIdentity
  policy.py      # TIER_THRESHOLD / SOURCE_TIER / SOURCE_ENTITY / SCORE_CALLS / BROWSE_FLOOR
  runner.py      # process_batch()：取待分析 → 流水线 → 落库
industry/prompts/*.md   # 32 个，从 AIHOT 复制（只换 siteName 变量值，文件不改）
app/hot_v2.py    # 新热度算法
```

### 5.2 数据模型

`news_items` 新增列（`init_db` 用现有 `cols` 快照模式，一次性判断）：

| 列 | 类型 | 说明 |
|---|---|---|
| `prefilter` | TEXT | PASS / BLOCK / UNKNOWN / SKIP（无门槛源）/ NULL（未处理） |
| `score_a` | INTEGER | 第一次评分 0–100，无门槛源为 NULL |
| `score_b` | INTEGER | 第二次评分 0–100 |
| `attention` | INTEGER | `floor((a+b)/2)`；无门槛源为 NULL |
| `selected` | INTEGER | 1 = 精选（`a+b ≥ 2×threshold`）；无门槛源为 0 |
| `category` | TEXT | structure 的 6 类之一 |
| `tags` | TEXT | JSON 数组，≤6，白名单内 |
| `title_zh` | TEXT | summarize 输出 |
| `summary_zh` | TEXT | summarize 输出 |
| `analyzed_at` | TEXT | ISO，NULL = 未处理 |
| `analysis_error` | TEXT | 失败原因，不阻塞 |

不建 `story_participants` 表（见 §5.5）。

### 5.3 tier 映射（policy.py，硬编码）

AIHOT 的 tier 是后台每源设置的字段，没有现成映射，我们自己列。用各抓取器的 `SOURCE_NAME` 精确串：

```python
TIER_THRESHOLD = {"T1": 60, "T1_5": 65, "T2": 76}   # selection.ts:13
SOURCE_TIER = {
    # T1 官方一手（60）
    "OpenAI": "T1", "Anthropic": "T1", "Google DeepMind": "T1", "Google Research": "T1",
    "Meta AI": "T1", "Mistral AI": "T1", "NVIDIA Blog": "T1", "HuggingFace": "T1",
    "Microsoft Research": "T1", "xAI": "T1", "Cohere": "T1",
    # T1_5 生态（65）
    "Azure AI Blog": "T1_5",
    # T2 媒体（76）
    "TechCrunch": "T2", "The Verge": "T2", "Ars Technica": "T2", "VentureBeat": "T2",
    "MIT Technology Review": "T2", "The Batch": "T2", "MarkTechPost": "T2",
    "AIHOT": "T2", "IT之家": "T2", "量子位": "T2",
    # 其余（GitHub Trending / GitHub Releases / Star 飙升 / arXiv* / 模型雷达 / Reddit / Product Hunt / TLDR / Rundown / SuperHuman / Tessl）
    # → 无 tier → 不评分，prefilter='SKIP'，selected=0
}
```
实现时用 `app/fetchers/*.py` 的 `SOURCE_NAME` 核对精确串，不匹配的记日志。

### 5.4 流水线（第一期，全程串行）

```
对每条待分析条目（analyzed_at IS NULL，按 fetched_at DESC）：
  tier = SOURCE_TIER.get(source_name)
  0. 若 tier 为 None：
       prefilter='SKIP' → 跳到 step 4（structure）→ step 5（summarize）→ 落库（score/attention NULL, selected=0）
  1. prefilter（1 次调用）
       BLOCK 且 missingEvidence → 降级 UNKNOWN（analyze.ts:251）
       BLOCK → prefilter='BLOCK'，落库，公开面过滤（_filter_blocked 加一条），停止
       PASS/UNKNOWN → 继续
  2. score ×2 串行（2 次调用，同输入，temperature 0.2）
       任一 refused 或任一解析失败 → score_a/b NULL，analysis_error 记录，继续 step 3
  3. structure（1 次调用）
       失败 → analysis_error 记录，category/tags 为空，继续 step 5
  4. （无门槛源从此步开始）structure（同 3）
  5. summarize（1 次调用）→ title_zh / summary_zh
       失败 → title_zh/summary_zh NULL，analysis_error 记录
  6. selected = (score_a+b ≥ 2×TIER_THRESHOLD[tier]) if tier else 0
     attention = floor((a+b)/2) if both else NULL
     analyzed_at = now；落库
```

**不跳过任何源**：无门槛源走 structure + summarize（AIHOT 同款行为，`analyze.ts:492/:516`），保证 GitHub/arXiv 条目有中文标题和分类，在时间线正常显示；它们只是 `selected=0` 不进热榜——热榜是 `/hot`，GitHub 有自己的 `/github` 页，不冲突。

**调用数**：有门槛源 5 次/条，无门槛源 2 次/条。

### 5.5 调度与上限（独立 job，不挂 run_once）

```python
# scheduler.py 新增
scheduler.add_job(editorial_runner.tick, "interval", minutes=10, max_instances=1, coalesce=True)
```

`tick()`：
- 每轮 `limit=20` 条（有门槛源优先，按 fetched_at DESC）
- 日上限 `EDITORIAL_DAILY_CAP`：存 `meta.editorial_calls_today` + `editorial_calls_date`，每次 LLM 调用 +1，超限本轮跳过。**初值 1500**（见下账）
- 24h 窗口：只处理 `fetched_at ≥ now-24h`，超窗标 `prefilter='SKIP'`（不是 NULL，否则每轮重挑）

**账**：单轮 293 条，其中无门槛源（GitHub/arXiv/雷达）约 100 条 × 2 次 = 200；有门槛源约 190 条 × 5 次 = 950。一轮 ≈ 1150 次。日 cap 1500 够一轮半，4 小时一轮抓取 → 日均 ~6000 条新量远超 cap。

**所以 cap 是硬约束，不是保险**。决定：**有门槛源按 fetched_at DESC 处理，处理不完的标 SKIP，永不回头**（AIHOT 的 24h 窗口同理）。用户可在 `.env` 调 `EDITORIAL_DAILY_CAP`。第一期先跑一周看实际消耗，再定是否提 cap 或砍源。

### 5.6 热度（app/hot_v2.py）

```
heat(story) = Σ_participants 0.5^((now − last_published_at_p) / 24h)
窗口 48h；observed_at = published_at（无则 fetched_at）
participant_key = source_name（简化；GitHub 源用 owner）
入榜门槛：participants ≥ 2 且至少 1 个 selected=1
```

`story` 直接用现有 `stories.group_stories()` 的聚类结果（每轮内存计算，成员 = 14 天内新闻），不建额外表——新闻本身保留 14 天，48h 窗口内等价。

**与现有 `hot_score` 并存**：`hot_score` 保留给时间线/GitHub 页排序；`heat` 用于 `/hot`。

### 5.7 前端呈现（第一期）

- 卡片标题：`it.title_zh or it.title_cn or it.title`（title_zh 优先）
- `row-desc`：`summary_zh`（有则替代 description_cn）
- 热度胶囊：显示 `attention`（有则替代 hot_score），**染色仍用页内分位**（`heat.py` 现有逻辑不变）
- 「推荐理由」行：第一期用 `category · attention 分`（如「模型发布 · 85 分」），仅 selected=1 的卡显示
- `/hot`：只显示 `selected=1`，按 `heat` 排
- `/timeline`：全部动态（含无门槛源），按时间排
- BLOCK 条目：`_filter_blocked` 加 `prefilter != 'BLOCK'`

### 5.8 title_zh 与 title_cn 的归属

**title_zh 是展示唯一真源**，title_cn 降级为读时别名：
- `db._row_to_dict:344`：`title_cn = row["title_zh"] or row["title_cn"]`（一处覆盖 3 个模板）
- `translator.py:99` 的 WHERE 加 `AND analyzed_at IS NULL`（避免重复翻译）
- `db.py:462` 的 `pending_translation_counts` 同样加条件（避免健康面板长期 pending）
- `processing_status="pending"` 判断（`db.py:361`）用合并后的 title_cn

### 5.9 renderContext 格式（writing.py，从 writing.ts:82-113 抄）

```
【来源】{name}（{kind}，tier={tier or "未分级"}）
【来源标签】{tags 逗号连接}              # 有则输出
【作者】{name} · @{handle}               # 有则输出，空值过滤
【发布时间】{describePublicationTime}    # 有则输出
【媒体】{n} 张图 · {m} 个视频             # 有则输出
【原文链接】{url}
【标题】{title}
【引用 @handle】{text}                   # 有则输出
                                          # 空行
【正文】
{body 前 60000 字符，缺正文填 "(无正文)"}
                                          # 空行
【材料质量】{完整正文（抓自原始网页）/ 仅摘要（feed 未提供完整正文）/ 无有效文本}
```
prefilter 的 user message = `json.dumps(整个字符串, ensure_ascii=False)`。

我们没 `kind/fetchesBody`：材料质量映射——有正文→「完整正文（抓自原始网页）」、只有 RSS summary→「仅摘要」、都无→「无有效文本」。

### 5.10 identity 与 taxonomy（writing.py + taxonomy.py）

`identity-context.md` 的 `{{facts}}`（writing.ts:197-203）：最多两条
- `文档发布域主体=X`：URL 域名命中 `PUBLISHER_DOMAINS`
- `来源账号主体=Y`：source_name 命中 `SOURCE_ENTITY`
- 都无 → `未识别到明确发布主体`

**必须同时移植 `IDENTITY_LEXICON`**（taxonomy.ts:116-149）：`enforceIdentity`（writing.ts:215-228）检查模型输出的标题/摘要里是否出现了输入没提到的公司名——出现则标题退回原标题、摘要丢弃。这是防张冠李戴的关键，不能省。

`taxonomy.py` 从 `taxonomy.ts` 复制：CATEGORIES / CATEGORY_TAGS / TOPIC_TAGS / ENTITY_TAGS / TAG_SYNONYMS / ENTITIES（id + aliases）/ IDENTITY_LEXICON / PUBLISHER_DOMAINS。`normalizeTags`（vocabulary.ts:13-25）：同义词映射 → 去重 → 首标签必须是 CATEGORY_TAGS（缺则补「其他」）→ 截 6。`topics.json` 第一期不需要。

### 5.11 LLM 调用（llm.py）

- 照 `summarizer.py:114-156` 模式：**不传 `response_format`**，system prompt 要求严格 JSON（提示词里已写），手动剥 ``` 围栏，`json.loads` 失败走 `safe_parse` fallback
- `response_format=json_object` 作为环境变量开关 `EDITORIAL_JSON_MODE`，默认关
- 超时 120s，重试 1 次（仅网络/5xx），refused（智谱 1301 / content_filter）不重试
- temperature：prefilter 0 / score 0.2 / structure 0.2 / summarize 0.2
- max_tokens：prefilter 512 / score 1024 / structure 1200 / summarize 2048

### 5.12 zod → pydantic 翻译规则（schemas.py 文档）

- `.catch(x)` = 校验失败用 x → `safe_parse(model, raw, fallback)`
- `z.coerce.number()` → `BeforeValidator` 抽数字
- `JSON.stringify` → `json.dumps(ensure_ascii=False)`
- `.refine()` → `model_validator` 抛错
- `\p{L}` → `[^\W\d_]`

## 6. 文件改动清单

| 文件 | 改动 |
|---|---|
| `industry/prompts/*.md` | 新建 32 个，从 AIHOT 复制 |
| `app/editorial/*.py` | 新建 8 个模块 |
| `app/hot_v2.py` | 新建 |
| `app/db.py` | `init_db` 加 10 列；`_row_to_dict` 带新字段 + title_cn 合并；`_filter_blocked` 加 BLOCK；`get_hot_stories` 改用 heat；pending 计数加 analyzed_at 条件 |
| `app/scheduler.py` | 加 editorial tick job |
| `app/main.py` | `/hot` 用 hot_v2 + selected 过滤 |
| `app/translator.py` | WHERE 加 `analyzed_at IS NULL` |
| `templates/_item.html` | title_zh / summary_zh / attention / 推荐理由行 |
| `tests/test_editorial_*.py` | prompts / taxonomy / schemas / analyze / writing / hot_v2 |
| `tests/test_editorial_e2e.py` | mock LLM 跑通 tick |

## 7. 测试

- **单元**：prompts 展开+循环检测；safe_parse 坏输入；normalizeTags；enforceIdentity；hot_v2 半衰/窗口/去重；policy tier 映射覆盖所有 SOURCE_NAME
- **集成**：mock LLM 返回固定 JSON/文本，跑 `tick()` 一轮，断言 10 列落库正确；BLOCK 条目不出现在页面；无门槛源 prefilter=SKIP 且有 title_zh
- **回归**：现有 348 测试全过；GitHub/收藏/聊天不受影响
- **线上冒烟**：部署后手动触发 `tick()`，看 5 条真实条目的分数和摘要

## 8. 留给实现者的

- pydantic v2
- requests（不引新依赖）
- `_row_to_dict` 的 title_cn 合并要在 `_needs_cn_translation` 判断之前

## 9. 实施顺序（5 个 PR）

1. **PR1 基础**：prompts.py + taxonomy.py + schemas.py + llm.py + policy.py
2. **PR2 流水线**：analyze.py + writing.py + runner.py + db 迁移
3. **PR3 热度**：hot_v2.py + /hot 切换
4. **PR4 前端**：卡片改用新字段 + title_cn 归属 + translator 条件
5. **PR5 接入**：scheduler tick + 日上限 + 部署

## 附录

`docs/superpowers/specs/2026-12-09-aihot-pipeline-reference.md`——AIHOT 流水线逆向规格
