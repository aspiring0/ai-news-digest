# AI 资讯聚合 v0.6 — AIHOT 式信息架构升级

**日期**：2026-12-08
**状态**：设计稿，待审核
**范围**：UI 第一批改版 + 模型榜 + Token 羊毛页

## 1. 意图

用户对标 [aihot.news](https://aihot.news)，要求把它的「信息呈现质量」搬到本站。用户原话：「最主要的还是 UI 设计和呈现，以及质量」。

AIHOT 的核心价值不在花哨，而在**每条资讯不点进去就能判断值不值得看**：标题 → 摘要 → 推荐理由 → 多源报道数 → AI 评分，五层信息在一屏内给完。本站已有同样的数据（title_cn / description_cn / hot_score / _story），缺的是**层级组织和版式**。

用户明确：
- 不要签到/打卡功能，Token 羊毛定位为「免费额度信息页」，重点是**信息和内容覆盖**
- 模型榜、Token 羊毛都要有
- 设计决定权交给实现方，优先级：UI 呈现 > 功能 > 内容覆盖

## 2. 目标 / 非目标 / 反目标

**目标**
1. 列表页每张卡片在 3 秒内传达：这是什么、为什么重要、有多热、几家在报
2. 热榜有明确的「势」：排名、涨幅、爆/新徽章
3. 时间线按日分组，可折叠，不再是无尽平铺
4. 模型榜成为真正可用的「选模型」工具：按 AA 评测分排序、可按价格/免费/开源筛选
5. Token 羊毛页：免费 API 额度一站式查阅（自动区 + 人工区）

**非目标**
- 不做 AIHOT 的账号体系（我们已有 localStorage 方案）
- 不做日报「报纸隐喻」重排版（第二批）
- 不做事件 AI 综述生成（第三批）
- 不搬 AIHOT 的暖色配色（见 §4 决策 D1）

**反目标（做成了也算失败）**
- 页面变慢：首屏 JS 不增加超过 8KB，不引入任何框架
- 信息过载：单屏卡片数不能比现在少 30% 以上
- 假数据：模型榜不展示任何我们自己算的「综合评分」，只用第三方实测分
- 破坏现有功能：收藏/屏蔽/摘要/聊天/个性化必须原样可用

## 3. 现状（已读源码确认，经实现者审核修正）

| 组件 | 现状 | 文件 |
|---|---|---|
| 设计系统 | Linear 风：紫 `#5E6AD2`、冷灰、-0.02em 标题、圆角 6/12/16 | `_base.html:24-58` |
| 侧栏导航 | 三组「阅读 / 数据 / 我」+ 搜索；无 Tailwind，JS 全内联（无 app.js） | `_nav.html:4-14` |
| 卡片 | row-top(源+热度分 .score) / row-main(标题+收藏) / row-sub(时间+操作)；中文描述在 row-desc | `_item.html` |
| 热榜 | lead 用 items[0]（`hot.html:7-20`），循环 `:35` 又含第 1 条 → **第 1 名渲染两次** | `hot.html` |
| 时间线 | 已有**客户端**按浏览器本地日插 `.date-head`（`timeline.html:21-50`，样式 `_base.html:323`）；`db.get_timeline` 先切 20 条再返回（`db.py:516-524`） | `timeline.html` |
| 模型雷达 | 4 个 stat 卡 + 免费模型表 + 新上线表 + 事件流；**aa_index 已解析** | `radar.py:62-66`, `models.html` |
| 模型数据 | OpenRouter 469 模型，122 个带 `benchmarks.artificial_analysis.intelligence_index` | 线上实测 2026-12-08 |
| 已读 | localStorage 存 url；JS 只给**未读**加 `.unread`（`_base.html:599-603`），markRead 移除它（`:597`）；服务端不可见 | `_base.html` |
| 故事合并 | **只有热榜**走 `group_stories`（`db.py:399-434`）；`_story` 在 timeline/收藏/搜索/GitHub 页不存在 | `_item.html:31-40` |
| 分类 | 不在 `_row_to_dict`；前端 JS 按 `data-title` 算（`_base.html:429-442`） | — |
| 热度分 | 绝对分：原始分上限 72（`scorer.py:25-35`），`hot_score = score × 0.5^(h/48)`；单源条目**永远到不了 80** | `scorer.py` |
| Jinja 注册 | 无先例，只有 `Jinja2Templates` 实例（`main.py:24`） | `main.py` |

## 4. 关键决策

**D1. 配色：保留 Linear 骨架，不搬 AIHOT 暖色。**
理由：紫色强调贯穿设置页/聊天/弹窗，换色是全站重做；冷灰底对深色模式更友好。AIHOT 值钱的是信息架构，不是色值。**只新增两个语义色**：`--hot`（热榜/爆，复用现有 `--rank1`）和 `--new`（新，用 `--ok` 绿）。

**D2. 模型榜：不做「AIHOT 评分」式加权综合分。**
我们只有 AA 一家评测，加权无从谈起。榜单主列用 **AA 智能指数**（第三方实测、OpenRouter 已带），没有分的模型单独一栏「未评测」，不混排。这是诚实做法，也避免假精度。

**D3. 推荐理由：不用 LLM 现生成，用已有数据拼。**
AIHOT 的「推荐理由」是 LLM 写的。我们已有 `description_cn`（LLM 翻译的一句话描述）+ 分类 + 多源数 + 价格变动，拼成一句结构化理由，零额外成本：
- 多源 ≥3：`🔥 5 家报道 · 模型`
- 价格事件：`↓ 输出价降 50%`
- 普通：`描述首句`
只在卡片信息不足时才退化为纯描述。

**D4. 涨幅 Delta：需要历史快照，本轮不做。**
AIHOT 的 `↑xx%` 依赖每 6 小时的热度快照。我们没存 hot_score 历史。加表 + 定时采样是独立任务，放第二批。

**D4b. 热度胶囊与「爆」徽章用相对分位，不用绝对阈值。**
审核指出：hot_score 是绝对分，原始分上限 72、48h 半衰，单源条目永远到不了 80——固定阈值 60/30 会让「爆」几乎不触发、胶囊长期全灰。改为**按当前页面内条目的 hot_score 分位数**算：
- 胶囊红 = 页内 top 10%，紫 = top 30%，其余灰
- 徽章 `爆` = 页内 top 10% **且** `_story.count ≥ 2`
- 分位由服务端在渲染前对该页 items 算一次，写入 `it.heat_tier`（`hot` / `warm` / `cool`）
- 页内条数 < 10 时不分档，全部紫
这样 scorer 规则再调也成立，不依赖魔法数字。

**D4c. 时间线按日分页，不按条分页。**
审核指出：先切 20 条再分桶会让同一天断在两页、日期头显示的「N 条」只是页内数。改为**一页 = N 天**（`DAYS_PER_PAGE = 3`），页内天数固定、条数不固定。分页器文案改为「← 更近 3 天 | 更早 3 天 →」。`total` 不再是条数，改为总天数。

**D4d. 时间线已有客户端日期头，改为服务端分桶后删掉客户端那段。**
`timeline.html:21-50` 的 `.date-head` 插入逻辑与 `_base.html:323` 的样式一并删除，避免双份日期头。

**D5. Token 羊毛人工区：JSON 文件，不做后台编辑。**
~15 条有公开文档的免费额度，存 `data/free_tiers.json`，每条带 `verified_at`。编辑用文本编辑器，不做 UI。用户已明确不重视签到功能，不值得投入后台。

## 5. 设计

### 5.0 服务端 Jinja 注册方式

审核确认项目无先例。在 `main.py:24` 的 `templates = Jinja2Templates(...)` 之后注册：
```python
templates.env.filters["source_color"] = _source_color
templates.env.globals["why_text"] = _why_text
templates.env.globals["heat_tier"] = _heat_tier   # 对一页 items 算分位，写 it["heat_tier"]
```
测试里用同一套函数直接 import 测，不走模板。

### 5.1 卡片（`_item.html`）

```
┌─────────────────────────────────────────────────────┐
│ 来源 · 👤👤👤 +3          整理中   [85]  收藏           │  row-top（.score 改样式成胶囊）
│ 标题（中文，17px/650）                                 │  row-main
│ 原文标题（11.5px text-3，有 title_cn 时才显示）           │  row-orig
│ 描述（13px text-2，2 行截断）                           │  row-desc
│ ─────────────────────────────────────────────────── │
│ 推荐理由 · 5 家报道 · 模型                       12-08 14:30│  row-why（新）
│ [汇总] [讨论] [✕]                                      │  row-sub
└─────────────────────────────────────────────────────┘
```

**热度胶囊**：现有 `.score`（`_item.html:8`）改样式：`heat_tier == "hot"` → `--hot` 底色，`"warm"` → `--accent`，`"cool"` → `--surface-2` 灰。`title` 写「热度 85 · 按页内分位分档」。这是**热度**不是 AI 评分，页底说明讲清楚。`_story` 页面（只有热榜）和有 `hot_score` 的页面都显示；timeline/收藏等无 `hot_score` 的页不显示（现有 `{% if it.hot_score is defined %}` 已处理）。

**头像堆叠**：只在 `_story.members` 存在时渲染（热榜）。来源名首字 → `source_color` filter → `hsl(h 40% 50%)` 圆片，纯 CSS：`.faces span{ margin-left:-6px; box-shadow:0 0 0 2px var(--surface); }`。最多 5 个 + `+N`。其他页无 `_story`，退化为现有「来源名」文本，不变。

**推荐理由**（新行 `row-why`）：细线分隔，`text-3` 12px。`why_text(it)` 分支：
- `_story.count ≥ 2`：`{count} 家报道 · {分类或来源}`
- `_story` 不存在但有 `description_cn`：`描述首句（≤40 字）`
- 两者都无：不渲染此行（不编造）
**分类**：审核指出 `category` 不在 `_row_to_dict`，是前端 JS 按 `data-title` 算的（`_base.html:429-442`）。`why_text` 不依赖 category，改用 `source_name`；`description_cn` 存在则用描述。保持 JS 分类徽标逻辑不动。

**已读变灰**：审核指出服务端看不到已读状态，JS 只给**未读**加 `.unread`。方案：`markRead`（`_base.html:597`）在移除 `.unread` 时**同时加 `.read`**；`.item.read a.title{ color:var(--text-2) } .item.read .row-desc{ color:var(--text-3) }`。**防首屏闪现**：`row-why` 默认 `display:none`，由 JS 在标记 `.read` 时对**未读**项设 `display:flex`——即已读的不显示理由行。脚本在 body 末尾，首屏会有一帧全部隐藏再出现，可接受（比闪现理由再消失好）。

**DOM 选择器约束**（审核列出，改结构时必须保留）：
- `.item[data-title]` + `.row-main` + `a.title` 三者同在，否则分类徽标不插（`_base.html:430-439`）
- `.row-sub` 必须存在，GitHub 页往里注入按钮（`:534`）
- `.block-btn` 的 `closest('.item')`（`:554-567`）
- `a.title` / `.sum-btn` → `.item[data-url]` 已读标记（`:606-608`）
- `.item[data-ts]` 新内容横幅（`:637`）
- 聊天取前 10 个 `.item .title`，**DOM 序 = 名次**（`_chat_widget.html:398-399`）
- `row-why` 里**不用** `time.rel` 类（会被 `_summary_modal.html:170` 覆写）
- 移动端 `a.title{ order:5 }`（`:372`），`row-why` 放在 `row-sub` 之前，不参与 row-main 的 order

### 5.2 热榜三档版式（`hot.html`）

**修正第 1 名双渲染**：审核指出 lead 用 `items[0]`、循环又含第 1 条。改为：
- 第 1 页：`items[0]` → Lead；`items[1:3]` → Runner ×2；`items[3:10]` → Row ×7；`items[10:]` → 普通卡片
- 第 2 页起（`page ≥ 2`）：全部普通卡片，名次 `loop.index + (page-1)*20` 不变
- `personal=1` 同样处理（版式与排序无关）
- 现有测试 `tests/test_lead.py:72,81` 断言 lead 文案「今日焦点」等，保留这些文案

```
┌───────────────────────────────────────────────┐
│ NO.01  今日焦点                    [92] 爆      │  Lead（现有 lead 升级）
│ 标题 22px                                      │
│ lead_summary.core / plain（沿用现有逻辑）         │
│ 👤👤👤 +3 · 5 家报道                            │
└───────────────────────────────────────────────┘
┌─────────────────┐ ┌─────────────────┐
│ NO.02 标题        │ │ NO.03 标题        │  Runner ×2
│ 描述 2 行 [78]    │ │ 描述 2 行 [71] 发酵│
└─────────────────┘ └─────────────────┘
 NO.04 标题 · 来源 · 描述一行          [65]  ← Row ×7
 ...
 11~20 名：普通 _item.html 卡片
```

Runner / Row **不复用 `_item.html`**（它带收藏/汇总/讨论按钮和大量 data 属性，紧凑版式放不下），单独写 `_hot_compact.html`，但保留 `.item[data-url][data-title]` 外壳和 `a.title`，让已读/分类/聊天 JS 仍能工作。Row 版式 `.item[data-ts]` 保留。

**徽章规则**（服务端 `badge(it)`，三优先级 爆 > 新 > 发酵中）：
- `爆`：`heat_tier == "hot"` 且 `_story.count ≥ 2`
- `新`：`published_at` 距今 ≤ 12h
- `发酵中`：`_story.count ≥ 2` 且不满足前两者
只对有 `_story` 的页面（热榜）渲染徽章。

**页底说明**（`<details>`）：三段白话——hot_score 公式、多源加成、徽章与胶囊的含义（强调「热度不是质量评分」）。

### 5.3 时间线按日分组（`timeline.html`）

**删除**现有客户端分头：`timeline.html:21-50` 的 `.date-head` 插入 JS 和 `_base.html:323` 的样式。

**服务端分桶 + 按日分页**（D4c）：
- 新增 `db.get_timeline_days(page, days_per_page=3)` → `list[tuple[str, list[dict]]]`，每项 `(day_label, items)`，`day_label` 形如 `今天 · 12月8日 · 周一`。分桶按 **UTC → 北京日**（`+8h` 取 date），与原客户端「浏览器本地日」行为一致（用户在北京时区）。
- 原 `db.get_timeline()` **不动**（`tests/test_batch_ab.py:127` 依赖），`main.py:123` 改调新函数。
- `total` 改为总天数，分页器：「← 更近 3 天 | 更早 3 天 →」。

```
▼ 今天 · 12月8日 · 周一 · 23 条     ← .day-header，sticky top:64px，z-index:30，不透明底
│ ● 14:30  卡片...
│ ● 13:12  卡片...
▼ 昨天 · 12月7日 · 周日 · 41 条
│ ● ...
```

**sticky 层级**（审核确认）：topbar 实高约 49px、`z-index:40`；`.day-header` 用 `top:64px`（与 `.side` 一致）、`z-index:30`、`background:var(--ground)` 不透明。弹层（55–85）在其上。**折叠容器不能加 `overflow:hidden/auto`**（会让 sticky 失效），折叠用 `.day.collapsed .day-body{ display:none }`。

桌面 1px 竖线时间轨 `.day-body::before`，移动端隐藏。折叠状态存 localStorage `tl-collapsed-days`。

**来源筛选交互**（审核指出 `:516` 直接改 `style.display`）：筛选后空的 DayHeader 会残留、计数不更新。改为筛选函数在设置 display 后扫一遍 `.day`，隐藏 `.day-body` 全空的 day，并把 header 计数改成可见条数。这段 JS 在 PR1 里一起改。

### 5.4 模型榜（`/models`，重写 `models.html`）

**顶部**：4 个 stat 卡：在观测 / 带 AA 评测 / 免费可用 / 近 7 天新上线。

**主榜**：默认按 AA 指数降序，只显示有分的模型，去变体。**变体后缀不猜**：`radar.leaderboard()` 实现时先从线上快照枚举所有 `:` 后缀（代码现在只认 `:free` `:batch`，`radar.py:83,137,141`），写进测试 fixture。

| 列 | 来源 | 备注 |
|---|---|---|
| `#` 名次 | 排序位置 | 前三 `--rank1/2/3` |
| 模型 + 厂商 | `name` / `vendor` | `open_weights` 加「开源」tag |
| AA 指数 | `aa_index` | 等宽字体 |
| 上下文 | `ctx_k` | |
| 输入价 / 输出价 | `in_per_m` / `out_per_m` | `$` 两位小数，0 显示「免费」 |
| 上线 | `created_at` | 审核指出库里是 ISO 字符串、`is_free` 是 int（`db.py:820-828`），模板现用 `created_dt`——统一在 `leaderboard()` 里转成 datetime 再给模板 |

**筛选 chips**：`全部 · 国产 · 开源 · 免费`。国产 vendor 清单审核未核实——实现时从线上 `vendor` 字段枚举，不硬编码猜测值。URL 参数 `?f=cn`。列头点击重排（纯 JS 重排 `<tr>`，不请求）。

**次榜**：`未评测（N）` 折叠区，按上线日期倒序。

**移除**：现有「免费模型榜」「近 7 天新上线」独立表格。**测试同步**：`tests/test_radar.py:243` 断言页内含「免费模型榜」——改为断言「模型榜」和「未评测」。

### 5.5 Token 羊毛页（`/free-tokens`，新建）

```
免费模型 50 个 · 12 个平台 · 数据源 OpenRouter，每 4h 更新
```
（不折算人民币——人工区无法准确折算，不造假数。）

**自动区**「OpenRouter 免费档」：复用 radar 快照，表格：模型 / 上下文 / AA / 上线。

**人工区**「各平台免费额度」：卡片列表，每张：平台 / 核实日期 / 额度 / 可用模型与限制 / 官方文档链接。初始 ~12 条（Cloudflare Workers AI / GitHub Models / Google AI Studio / Groq / Mistral / OpenRouter :free / Cerebras / SambaNova / NVIDIA NIM / Together / Hugging Face Inference），**每条实现时打开官方文档核实后再录入**，`verified_at` 填核实日。

**导航**：`_nav.html`「数据」组改为：模型榜 · Token 羊毛 · GitHub 生态。「模型雷达」改名「模型榜」。

### 5.6 导航调整

`_nav.html:9-11`「数据」组：
```
数据   模型榜(/models) · Token 羊毛(/free-tokens) · GitHub 生态(/github)
```

## 6. 文件改动清单

| 文件 | 改动 |
|---|---|
| `_base.html` | CSS：`--hot/--new` 变量、`.score` 改胶囊三档、`.row-why`、`.badge-hot/.badge-new/.badge-brewing`、`.faces`、`.day-header/.day/.day-body`、`.lead/.runner/.row` 三档、`.item.read` 变灰；**删** `.date-head` 样式（:323）；JS：`markRead` 加 `.read`（:597）、来源筛选后清理空 day（:516） |
| `_item.html` | `.score` 加 `heat_tier` 类；加 `.faces`（仅有 `_story` 时）、`.row-why`；保留全部 data 属性和选择器约束 |
| `_hot_compact.html` | **新建**：Runner / Row 紧凑版式，外壳 `.item[data-url][data-title][data-ts]` + `a.title` |
| `hot.html` | 第 1 页切片 Lead / Runner / Row / 普通卡片；`page≥2` 全普通；徽章；页底 `<details>` |
| `timeline.html` | **删**客户端 `.date-head` JS（:21-50）；服务端 `{% for day, items in days %}`；按日分页器 |
| `models.html` | 重写：主榜 + 筛选 + 列排序 + 未评测折叠区 + 事件流；删免费榜/新上线表 |
| `free_tokens.html` | 新建 |
| `_nav.html` | 「数据」组：模型榜 · Token 羊毛 · GitHub 生态（:9-11） |
| `app/main.py` | `templates.env.filters["source_color"]` / `globals["why_text","heat_tier"]`（:24 后）；`/models` 加 `f`；`/free-tokens` 路由；`/timeline`（:123）改调 `get_timeline_days` |
| `app/db.py` | **新增** `get_timeline_days(page, days_per_page=3) -> list[tuple[str, list[dict]]]`；原 `get_timeline` 不动 |
| `app/radar.py` | 新增 `leaderboard()`：枚举变体后缀去重、按 aa 降序、分有分/无分、`created_at` 转 datetime、国产 vendor 从数据枚举 |
| `data/free_tiers.json` | 新建，~12 条，每条 `verified_at` |
| `tests/test_radar.py` | `:243` 断言「免费模型榜」→「模型榜」+「未评测」 |
| `tests/test_lead.py` | `:72,81` lead 文案保留，不改 |

## 7. 测试

- **单元**：`radar.leaderboard()` 排序 / 变体去重 / 国产判定（fixture 含线上枚举的后缀）；`heat_tier()` 分位（<10 条全 warm、top10% hot、top30% warm）；`badge()` 三优先级；`why_text()` 三分支；`get_timeline_days()` 北京日分桶跨 UTC 日界（如 UTC 16:30 = 北京次日）、按日分页边界
- **模板快照**：卡片含 `.row-why` / `.score.heat-*`；hot 第 1 页含 `.lead` 1 个 + `.runner` 2 个 + `.row` 7 个 + 普通卡片；第 2 页无 `.lead`；第 1 名 URL 全页只出现一次；timeline 含 `.day-header` 且不含 `.date-head`
- **回归**：现有测试全过（审核未运行，PR1 开始前先跑一遍基线）；收藏/屏蔽/摘要/聊天/分类徽标/GitHub 注入按钮手动点一遍
- **性能**：首页 HTML 体积对比，JS 增量 < 8KB

## 8. 留给实现者的

- Lead 卡的「AI 摘要首段」——沿用现有 `lead_summary` 逻辑
- 变体后缀清单——从线上快照枚举，写进 fixture
- DayHeader 折叠——`.day.collapsed .day-body{display:none}`，**不得**用 overflow
- 列排序 JS——事件委托，代码少
- Runner/Row 内是否放收藏按钮——放（`.star` 有 `data-url` 即可），不放汇总/讨论

## 9. 实施顺序（三个独立 PR）

1. **PR1 UI 骨架**：`_base.html` CSS+JS + `_item.html` + `_hot_compact.html` + `hot.html` + `timeline.html` + `db.get_timeline_days` + Jinja 注册。不影响数据层。
2. **PR2 模型榜**：`radar.leaderboard()` + `models.html` 重写 + `_nav.html` 改名 + 测试同步。
3. **PR3 Token 羊毛**：JSON + 路由 + 模板 + 侧栏加入口。

每个 PR 独立部署验证，PR1 上线后即可看到主要效果。
