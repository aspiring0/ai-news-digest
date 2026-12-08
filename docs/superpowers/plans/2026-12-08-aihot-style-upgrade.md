# AIHOT 式信息架构升级 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把 AIHOT 的信息层级搬到本站：卡片五层信息、热榜三档版式、时间线按日分组、模型榜按 AA 评测分排序、Token 羊毛信息页。

**Architecture:** 纯服务端渲染（Jinja2 + 原生 CSS + 内联 JS），不引入框架。新增三个纯函数模块（`heat` / `leaderboard` / `free_tiers`）承担所有可测逻辑，模板只做展示。时间线从「按条分页」改为「按日分页」，新增 db 函数不改动旧函数。

**Tech Stack:** Python 3.11+ / FastAPI / Jinja2 / SQLite / pytest（现有栈，零新依赖）

**Spec:** `docs/superpowers/specs/2026-12-08-aihot-style-upgrade-design.md`

## Global Constraints

- 不引入任何前端框架或新依赖；JS 增量 < 8KB，全内联
- 保留 Linear 冷色骨架：`--accent #5E6AD2` 不变；只新增 `--hot`（= `--rank1`）和 `--new`（= `--ok`）
- 热度分档用**页内分位**（top 10% hot / top 30% warm / 其余 cool；页内 < 10 条全 warm），不得用绝对阈值
- 时间线按**北京日**（`main.LOCAL_TZ`）分桶，`days_per_page = 3`
- 模型榜不展示任何自造综合分；主榜只含 `aa_index` 非空的模型
- 变体后缀白名单：`:batch` `:free` `:tee`（线上枚举 2026-12-08，不得增减）
- 国产 vendor 白名单：`qwen` `z-ai` `deepseek` `moonshotai` `minimax` `tencent` `inclusionai` `xiaomi`；`~` 前缀 vendor 一律视为非国产
- 模板必须保留的 DOM 约束：`.item[data-url][data-title]`、`.row-main > a.title`、`.row-sub`、`.block-btn`、`.item[data-ts]`；聊天取前 10 个 `.item .title`，DOM 序 = 名次
- `row-why` 内不得使用 `time.rel` 类
- DayHeader 折叠不得用 `overflow:hidden/auto`（会让 sticky 失效）
- 所有新函数的测试走 pytest 直接 import，不走模板渲染
- 每个 Task 结束：`pytest tests/ -q` 全过 + 一次 git commit

## Review Focus

1. **页内条目恰好 10 条**：分位边界（top 10% = 第 1 条），不得越界成全 hot 或全 cool — Task 1 测试
2. **UTC 16:30 发布的条目**：北京已是次日 00:30，必须归入次日桶，且「今天/昨天」标签按北京日算 — Task 2 测试
3. **某天在库里只有被屏蔽的条目**：该天不出现在分页里，`total_days` 不计它，不产生空 DayHeader — Task 2 测试
4. **OpenRouter 返回 `~google/gemini-x`（未验证 vendor）**：`leaderboard` 不得把它算进「国产」也不得崩；`aa_index` 为 `null` 时进「未评测」组 — Task 5 测试
5. **`free_tiers.json` 缺字段或 `verified_at` 格式错**：页面照常渲染该条（显示「未标注」），不 500 — Task 8 测试

---

### Task 1: 热度分档与推荐理由纯函数

**Files:**
- Create: `app/heat.py`
- Test: `tests/test_heat.py`

**Interfaces:**
- Produces:
  - `assign_heat_tier(items: list[dict]) -> list[dict]`：原地给每个 dict 写 `heat_tier ∈ {"hot","warm","cool"}`，返回同一 list。无 `hot_score` 的条目不写键。
  - `badge(it: dict, now: datetime) -> str | None`：返回 `"爆" | "新" | "发酵中" | None`，优先级 爆 > 新 > 发酵中
  - `why_text(it: dict) -> str | None`：推荐理由，无素材返回 `None`
  - `source_color(name: str) -> str`：返回 `"hsl(H 40% 50%)"` 字符串，H = 稳定哈希 0–359

- [ ] **Step 1: 写失败测试**

```python
from datetime import datetime, timedelta, timezone
from app.heat import assign_heat_tier, badge, why_text, source_color

def _items(scores):
    return [{"url": f"u{i}", "hot_score": s} for i, s in enumerate(scores)]

def test_tier_top10pct_hot_top30pct_warm():
    items = _items(list(range(100, 0, -1)))  # 100 条，100..1
    out = assign_heat_tier(items)
    assert out[0]["heat_tier"] == "hot" and out[9]["heat_tier"] == "hot"
    assert out[10]["heat_tier"] == "warm" and out[29]["heat_tier"] == "warm"
    assert out[30]["heat_tier"] == "cool" and out[99]["heat_tier"] == "cool"

def test_tier_exactly_ten_items_boundary():
    out = assign_heat_tier(_items([10, 9, 8, 7, 6, 5, 4, 3, 2, 1]))
    assert [x["heat_tier"] for x in out] == ["hot"] + ["warm"] * 9

def test_tier_under_ten_all_warm():
    out = assign_heat_tier(_items([5, 4, 3]))
    assert all(x["heat_tier"] == "warm" for x in out)

def test_tier_skips_items_without_hot_score():
    items = _items([9, 8]) + [{"url": "x"}]
    out = assign_heat_tier(items)
    assert "heat_tier" not in out[2] and out[0]["heat_tier"] == "warm"

def test_badge_priority_and_rules():
    now = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
    hot_multi = {"heat_tier": "hot", "_story": {"count": 3},
                 "published_at": now - timedelta(hours=1)}
    assert badge(hot_multi, now) == "爆"            # 爆优先于新
    fresh = {"heat_tier": "cool", "_story": {"count": 3},
             "published_at": now - timedelta(hours=2)}
    assert badge(fresh, now) == "新"                # 新优先于发酵中
    brewing = {"heat_tier": "warm", "_story": {"count": 2},
               "published_at": now - timedelta(hours=30)}
    assert badge(brewing, now) == "发酵中"
    assert badge({"heat_tier": "hot", "published_at": now - timedelta(days=3)}, now) is None  # hot 但单源

def test_why_text_branches():
    assert why_text({"_story": {"count": 5}, "source_name": "IT之家"}) == "5 家报道 · IT之家"
    assert why_text({"description_cn": "一句话描述。第二句。" * 3}) .startswith("一句话描述。")
    assert len(why_text({"description_cn": "很" * 100})) <= 40
    assert why_text({"url": "x"}) is None

def test_source_color_stable_and_in_range():
    assert source_color("IT之家") == source_color("IT之家")
    assert source_color("IT之家") != source_color("量子位")
    import re
    for n in ("a", "IT之家", "GitHub Trending"):
        h = int(re.search(r"hsl\((\d+)", source_color(n)).group(1))
        assert 0 <= h <= 359
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/test_heat.py -q`
Expected: FAIL `ModuleNotFoundError: No module named 'app.heat'`

- [ ] **Step 3: 实现 `app/heat.py`**

`assign_heat_tier`：收集有 `hot_score` 的条目按分降序；n < 10 → 全 warm；否则 hot_cut = ceil(n×0.1)，warm_cut = max(ceil(n×0.3), min(n, 10))（前 10 名至少 warm，cool 仅在 n>10 时出现——这样 n=100 仍是精确 10/20/70 分位，n=10 不会出现大半冷灰）；rank < hot_cut → hot，rank < warm_cut → warm，其余 cool。`badge`：`爆` = tier hot 且 `_story.count ≥ 2`；`新` = `published_at` 距 now ≤ 12h（`published_at` 为 None 跳过）；`发酵中` = `_story.count ≥ 2`。`why_text`：有 `_story.count ≥ 2` → `"{count} 家报道 · {source_name}"`；否则 `description_cn` 取首句（到第一个 `。！？` 或 40 字截断）；否则 None。`source_color`：`hashlib.md5(name.encode()).digest()[0]` 映射到 0–359（用 `* 360 // 256`），返回 `f"hsl({h} 40% 50%)"`——不用内置 `hash()`（跨进程随机）。

- [ ] **Step 4: 跑测试确认通过**

Run: `pytest tests/test_heat.py -q`
Expected: 7 passed

- [ ] **Step 5: Commit**

```bash
git add app/heat.py tests/test_heat.py
git commit -m "feat(heat): 页内分位热度分档、徽章、推荐理由纯函数"
```

---

### Task 2: 时间线按北京日分桶与按日分页

**Files:**
- Modify: `app/db.py`（在 `get_timeline` 之后新增函数，**不动** `get_timeline`）
- Test: `tests/test_timeline_days.py`

**Interfaces:**
- Produces: `db.get_timeline_days(page: int = 1, days_per_page: int = 3) -> tuple[list[tuple[str, list[dict]]], int]`
  - 返回 `(days, total_days)`；`days` 每项是 `(day_label, items)`，`items` 按 `published_at or fetched_at` 降序
  - `day_label` 形如 `"今天 · 12月8日 · 周一"` / `"昨天 · 12月7日 · 周日"` / `"12月5日 · 周五"`，按 `main.LOCAL_TZ`（Asia/Shanghai）取日，weekday 用 `周一周二周三周四周五周六周日`
  - 空 list 表示无更多天

> **勘误（执行时发现）**：下方 Step 1 的测试 fixture 有两处缺陷，已由 Task 2 实现者修正、controller 裁定接受：(a) 写死 `12月8日`/`12月7日` 断言无前缀，但 2026-12-08 正是执行当天，按规则必输出「今天/昨天」前缀——固定标签断言改用过去日期（11/1–11/11），今天/昨天用相对 `now`/`now-24h` 覆盖；(b) `p1` 三天各 1 条应为 3 条，不是 7 条。实际落地的测试见 `tests/test_timeline_days.py`，语义与本 Interfaces 块一致。

- [ ] **Step 1: 写失败测试**

> db 隔离用现有 `clean_db` fixture（`tests/conftest.py:87`，共享临时库 + 清表）。**不要** `monkeypatch.setattr(db, "DB_PATH")`——`DB_PATH` 在 import 时读取，运行时改不生效。

```python
from datetime import datetime, timezone
from app import db

def _ts(y, m, d, h, mi=0):
    return datetime(y, m, d, h, mi, tzinfo=timezone.utc).isoformat()

def test_utc_evening_goes_to_next_beijing_day(clean_db):
    db.insert_items([
        {"url": "a", "title": "甲", "source_name": "S", "published_at": None,
         "fetched_at": datetime.fromisoformat(_ts(2026, 12, 7, 16, 30)), "score": 60},
        {"url": "b", "title": "乙", "source_name": "S", "published_at": None,
         "fetched_at": datetime.fromisoformat(_ts(2026, 12, 7, 10, 0)), "score": 60},
    ])
    days, total = db.get_timeline_days(1, 3)
    assert total == 2                                   # 北京 12/8 和 12/7 两天
    assert [d[0] for d in days] == ["12月8日 · 周二", "12月7日 · 周一"]
    assert days[0][1][0]["url"] == "a" and days[1][1][0]["url"] == "b"

def test_today_yesterday_labels(clean_db):
    now = datetime.now(timezone.utc)
    db.insert_items([{"url": "a", "title": "甲", "source_name": "S", "published_at": None,
                      "fetched_at": now, "score": 60}])
    days, _ = db.get_timeline_days(1, 3)
    assert days[0][0].startswith("今天 · ")

def test_paging_by_days_and_total_days(clean_db):
    rows = []
    for d in range(1, 8):                              # 北京日 12/1..12/7（取 UTC 04:00）
        for k in range(5 if d == 3 else 1):
            rows.append({"url": f"u{d}-{k}", "title": "t", "source_name": "S", "published_at": None,
                         "fetched_at": datetime.fromisoformat(_ts(2026, 12, d, 4, 0)), "score": 60})
    db.insert_items(rows)
    p1, total = db.get_timeline_days(1, 3)
    p2, _ = db.get_timeline_days(2, 3)
    p3, _ = db.get_timeline_days(3, 3)
    assert total == 7 and len(p1) == 3 and len(p2) == 3 and len(p3) == 1
    assert p1[0][0].startswith("12月7日") and sum(len(x[1]) for x in p1) == 7   # 12/7,12/6,12/5
    assert sum(len(x[1]) for x in p2) == 7                                        # 12/4,12/3(5条),12/2
    assert db.get_timeline_days(4, 3)[0] == []

def test_day_with_only_blocked_items_is_skipped(clean_db):
    db.insert_items([
        {"url": "keep", "title": "甲", "source_name": "S", "published_at": None,
         "fetched_at": datetime.fromisoformat(_ts(2026, 12, 7, 4)), "score": 60},
        {"url": "gone", "title": "乙", "source_name": "BlockedSrc", "published_at": None,
         "fetched_at": datetime.fromisoformat(_ts(2026, 12, 6, 4)), "score": 60},
    ])
    db.add_block("source", "BlockedSrc")
    days, total = db.get_timeline_days(1, 3)
    assert total == 1 and len(days) == 1 and days[0][1][0]["url"] == "keep"

def test_original_get_timeline_untouched(clean_db):
    items, total = db.get_timeline(1, 20)
    assert items == [] and total == 0
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/test_timeline_days.py -q`
Expected: FAIL `AttributeError: module 'app.db' has no attribute 'get_timeline_days'`

- [ ] **Step 3: 实现 `db.get_timeline_days`**

复用 `get_timeline` 的前半段（取全量 → `_filter_blocked` → 按 `published_at or fetched_at` 降序），然后：用 `main.LOCAL_TZ` 把每个时间转成北京 `date`，按 date 分桶（保持降序）；取 `days_per_page` 个桶为当前页；`total_days` = 桶总数。标签：今天/昨天用 `datetime.now(LOCAL_TZ).date()` 比较；weekday 映射 `_WEEKDAYS = "周一周二周三周四周五周六周日"`，取 `[_WEEKDAYS[d.weekday()*2:d.weekday()*2+2]]`。为避免 `db → main` 循环导入，在 `db.py` 顶部自行 `LOCAL_TZ = ZoneInfo(os.environ.get("TZ", "Asia/Shanghai"))`（与 `main.py:28` 同表达式）。`add_block(kind, value)` 签名已核对（`db.py:660`）。

- [ ] **Step 4: 跑测试确认通过**

Run: `pytest tests/test_timeline_days.py -q`
Expected: 5 passed

- [ ] **Step 5: Commit**

```bash
git add app/db.py tests/test_timeline_days.py
git commit -m "feat(timeline): 按北京日分桶与按日分页"
```

---

### Task 3: Jinja 注册 + 卡片改造

**Files:**
- Modify: `app/main.py:24`（`templates = Jinja2Templates(...)` 之后）
- Modify: `templates/_item.html`
- Modify: `templates/_base.html`（CSS 变量区 + `.score` 样式 + 新增 `.row-why` `.faces` `.item.read`）
- Test: `tests/test_card_render.py`

**Interfaces:**
- Consumes: Task 1 的 `assign_heat_tier` `badge` `why_text` `source_color`
- Produces:
  - `templates.env.filters["source_color"]`、`templates.env.globals["why_text"]` `["badge"]`
  - 路由层在渲染前调 `assign_heat_tier(items)`
  - 卡片 DOM：`.score.heat-{hot|warm|cool}`、`.faces`（仅有 `_story` 时）、`.row-why`（仅 `why_text` 非 None 时）

- [ ] **Step 1: 写失败测试**

```python
from datetime import datetime, timezone
from app.main import templates
def test_jinja_registrations():
    assert "source_color" in templates.env.filters
    assert "why_text" in templates.env.globals and "badge" in templates.env.globals

def test_card_has_heat_tier_and_why(client, monkeypatch):
    now = datetime.now(timezone.utc)
    items = [
        {"url": "https://e.com/1", "title": "T1", "title_cn": "中一", "source_name": "S",
         "published_at": now, "fetched_at": now, "score": 70, "hot_score": 65,
         "description_cn": "这是描述。", "_story": {"count": 3, "sources": ["A", "B", "C"],
         "members": [{"url": "https://e.com/m", "title": "m", "source_name": "A"}]}},
    ]
    monkeypatch.setattr("app.main.db.get_hot", lambda *a, **k: (items, 1))
    html = client.get("/hot").text
    assert 'class="score heat-' in html
    assert 'class="faces"' in html
    assert 'class="row-why"' in html and "3 家报道" in html

def test_card_without_story_has_no_faces(client, monkeypatch):
    now = datetime.now(timezone.utc)
    items = [{"url": "https://e.com/2", "title": "T2", "source_name": "S", "published_at": now,
              "fetched_at": now, "score": 60, "hot_score": 50, "description_cn": "描述。"}]
    monkeypatch.setattr("app.main.db.get_timeline", lambda *a, **k: (items, 1))
    html = client.get("/timeline").text
    assert 'class="faces"' not in html
    assert 'class="row-why"' in html          # 无 _story 退化为描述

def test_dom_constraints_preserved(client, monkeypatch):
    now = datetime.now(timezone.utc)
    items = [{"url": "https://e.com/3", "title": "T3", "source_name": "S", "published_at": now,
              "fetched_at": now, "score": 60, "hot_score": 50}]
    monkeypatch.setattr("app.main.db.get_timeline", lambda *a, **k: (items, 1))
    html = client.get("/timeline").text
    for needle in ('data-url="https://e.com/3"', 'data-title="T3"', 'class="row-main"',
                   '<a class="title"', 'class="row-sub"', 'class="block-btn"'):
        assert needle in html, needle
    assert '<time class="rel"' not in html.split('class="row-why"')[1].split('</div>')[0]  # row-why 内无 time.rel
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/test_card_render.py -q`
Expected: FAIL `AssertionError: 'source_color' not in filters` 或 `'class="score heat-' not in html`

- [ ] **Step 3: 在 `main.py:24` 后注册 Jinja，并在 `hot_page` / `timeline_page` / `github_page` 渲染前调 `assign_heat_tier(items)`**

```python
from . import heat
templates.env.filters["source_color"] = heat.source_color
templates.env.globals["why_text"] = heat.why_text
templates.env.globals["badge"] = heat.badge
```

- [ ] **Step 4: 改 `_item.html`**

`.score` 的 class 改为 `score heat-{{ it.heat_tier }}`（`heat_tier` 不存在时用 `heat-cool`）。`row-top` 的 `.src` 之后、`.spacer` 之前：`{% if it._story is defined and it._story.members %}<span class="faces">{% for m in it._story.members[:5] %}<span style="background:{{ m.source_name|source_color }}" title="{{ m.source_name }}">{{ m.source_name[:1] }}</span>{% endfor %}{% if it._story.count > 5 %}<i>+{{ it._story.count - 5 }}</i>{% endif %}</span>{% endif %}`。在 `row-desc` 之后、`row-sub` 之前：`{% set _why = why_text(it) %}{% if _why %}<div class="row-why"><span>推荐理由</span>{{ _why }}</div>{% endif %}`。**不改**任何 data 属性、`.row-main`、`.row-sub`、按钮。

- [ ] **Step 5: 在 `_base.html` 加 CSS**

变量区加 `--hot:var(--rank1); --new:var(--ok);`（dark 段同样）。`.score.heat-hot{ background:color-mix(in srgb,var(--hot) 14%,transparent); color:var(--hot); font-weight:700 }`、`.score.heat-warm{ background:var(--accent-soft); color:var(--accent-strong); font-weight:600 }`、`.score.heat-cool`（现有样式不变）。`.row-why{ display:flex; gap:8px; align-items:baseline; margin-top:6px; padding-top:6px; border-top:1px solid var(--border); font-size:12px; color:var(--text-3) }`、`.row-why span{ flex-shrink:0; color:var(--text-3); opacity:.8 }`。`.faces{ display:inline-flex; align-items:center; margin-left:4px }`、`.faces span{ width:18px; height:18px; border-radius:50%; display:inline-flex; align-items:center; justify-content:center; font-size:10px; color:#fff; margin-left:-6px; box-shadow:0 0 0 2px var(--surface) }`、`.faces span:first-child{ margin-left:0 }`、`.faces i{ font-style:normal; font-size:11px; color:var(--text-3); margin-left:3px }`。`.item.read a.title{ color:var(--text-2) }`、`.item.read .row-desc{ color:var(--text-3) }`。

- [ ] **Step 6: 跑测试确认通过 + 全量回归**

Run: `pytest tests/test_card_render.py tests/test_lead.py -q && pytest tests/ -q`
Expected: 新测试 4 passed；全量无 fail（`test_lead.py` 若因 lead 文案位置失败，Task 4 会重排，此处允许它 fail 但其他不得 fail）

- [ ] **Step 7: Commit**

```bash
git add app/main.py templates/_item.html templates/_base.html tests/test_card_render.py
git commit -m "feat(card): 热度胶囊、多源头像堆叠、推荐理由行"
```

---

### Task 4: 热榜三档版式

**Files:**
- Create: `templates/_hot_compact.html`
- Modify: `templates/hot.html`
- Modify: `templates/_base.html`（`.lead` 升级 + `.runner` `.hot-row` `.badge-*` CSS）
- Modify: `tests/test_lead.py`（若断言依赖旧位置）
- Test: `tests/test_hot_layout.py`

**Interfaces:**
- Consumes: Task 1 `badge`、Task 3 `heat_tier`
- Produces: 第 1 页 DOM：`.lead` ×1（items[0]）、`.runner` ×2（items[1:3]）、`.hot-row` ×7（items[3:10]）、其余 `_item.html`；`page ≥ 2` 全 `_item.html`。Runner/Row 外壳仍是 `.item[data-url][data-title][data-ts] > a.title`，含 `.star` 收藏按钮，不含 `.sum-btn` `.discuss-btn`

- [ ] **Step 1: 写失败测试**

```python
from datetime import datetime, timezone
from app.main import PER_PAGE
def _mk(n):
    now = datetime.now(timezone.utc)
    return [{"url": f"https://e.com/{i}", "title": f"T{i}", "source_name": "S", "published_at": now,
             "fetched_at": now, "score": 70, "hot_score": 90 - i,
             "_story": {"count": 3, "sources": ["A", "B"], "members": []}} for i in range(n)]

def test_first_page_three_tiers(client, monkeypatch):
    items = _mk(PER_PAGE)
    monkeypatch.setattr("app.main.db.get_hot", lambda *a, **k: (items, PER_PAGE))
    html = client.get("/hot").text
    assert html.count('class="lead"') == 1
    assert html.count('class="runner"') == 2
    assert html.count('class="item hot-row"') == 7
    # 第 1 名 URL 在 lead 出现后，不再以 .item 出现第二次
    assert html.count('data-url="https://e.com/0"') == 1

def test_second_page_no_lead(client, monkeypatch):
    items = _mk(PER_PAGE)
    monkeypatch.setattr("app.main.db.get_hot", lambda *a, **k: (items, PER_PAGE * 2))
    html = client.get("/hot?page=2").text
    assert 'class="lead"' not in html and 'class="runner"' not in html
    assert html.count('<a class="title"') == PER_PAGE

def test_badge_rendered(client, monkeypatch):
    items = _mk(12)
    monkeypatch.setattr("app.main.db.get_hot", lambda *a, **k: (items, 12))
    html = client.get("/hot").text
    assert 'class="badge-hot">爆<' in html          # items[0] tier=hot 且 count≥2

def test_compact_rows_keep_dom_contract(client, monkeypatch):
    items = _mk(12)
    monkeypatch.setattr("app.main.db.get_hot", lambda *a, **k: (items, 12))
    html = client.get("/hot").text
    assert 'data-title="T4"' in html and 'data-ts=' in html
    assert 'class="star"' in html
    # 聊天取前 10 个 .item .title，DOM 序必须是名次序
    import re
    order = re.findall(r'data-url="https://e.com/(\d+)"', html)[:10]
    assert order == [str(i) for i in range(10)]
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/test_hot_layout.py -q`
Expected: FAIL `'class="lead"'` count 不为 1 或 `'class="runner"'` 不存在

- [ ] **Step 3: 新建 `templates/_hot_compact.html`**

Jinja 接收 `it` 和 `kind`（`"runner"` | `"row"`）。结构：`<div class="item {{ kind }}" data-source data-url data-title data-ts data-hot>` → `<a class="title">` → runner 多一行 `.rc-desc`（`description_cn` 2 行截断）→ `.rc-meta`（`.score heat-*` + `badge(it, now)` 渲染的 `.badge-{hot|new|brewing}` + `.star` 收藏按钮）。**不放** `.sum-btn` `.discuss-btn` `.block-btn`。`now` 由路由传入模板 context。

- [ ] **Step 4: 改 `hot.html`**

第 1 页：`items[0]` 渲染升级版 `.lead`（加 `NO.01` 等宽标、`.score heat-*`、徽章、`.faces`）；`{% for it in items[1:3] %}{% include "_hot_compact.html" with context %}{% set kind="runner" %}` → 用 `{% with kind="runner" %}` 包裹；`items[3:10]` 同理 `kind="row"`；`items[10:]` 用 `_item.html`。`page ≥ 2`：全部 `_item.html`，`rank = loop.index + (page-1)*PER_PAGE`。页底加 `<details class="algo-note">` 三段说明（hot_score 公式 / 多源加成 / 「热度不是质量评分」）。保留「今日焦点」「展开完整 AI 解读」等现有文案。

- [ ] **Step 5: 在 `_base.html` 加 CSS**

`.lead` 加 `.lead-rank{ font-family:var(--mono); font-size:12px; color:var(--rank1); letter-spacing:.1em }`。`.runner` 网格：`.runners{ display:grid; grid-template-columns:1fr 1fr; gap:12px; margin-bottom:12px }`，移动端 `@media (max-width:720px){ .runners{ grid-template-columns:1fr } }`。`.item.hot-row{ padding:8px 14px }` `.hot-row .title{ font-size:14px }` `.hot-row .rc-meta{ display:inline-flex; gap:8px; margin-left:8px }`。徽章：`.badge-hot,.badge-new,.badge-brewing{ font-size:11px; font-weight:600; padding:1px 6px; border-radius:var(--r-s); white-space:nowrap }`，`.badge-hot{ background:color-mix(in srgb,var(--hot) 14%,transparent); color:var(--hot) }`、`.badge-new{ background:color-mix(in srgb,var(--new) 14%,transparent); color:var(--new) }`、`.badge-brewing{ background:var(--surface-2); color:var(--text-2) }`。`.algo-note{ margin-top:20px; font-size:12px; color:var(--text-3) }` `.algo-note summary{ cursor:pointer }`。

- [ ] **Step 6: 跑测试确认通过 + 修 `test_lead.py`**

Run: `pytest tests/test_hot_layout.py tests/test_lead.py -q && pytest tests/ -q`
Expected: 新测试 4 passed；`test_lead.py` 若断言 lead 文案仍存在则应通过（文案保留），否则调整断言到新位置；全量无 fail

- [ ] **Step 7: Commit**

```bash
git add templates/_hot_compact.html templates/hot.html templates/_base.html tests/test_hot_layout.py tests/test_lead.py
git commit -m "feat(hot): Lead/Runner/Row 三档版式与爆/新/发酵中徽章"
```

---

### Task 5: 模型榜 leaderboard 纯函数

**Files:**
- Modify: `app/radar.py`（文件末尾新增）
- Test: `tests/test_leaderboard.py`

**Interfaces:**
- Produces: `radar.leaderboard(models: list[dict]) -> dict`
  - 返回 `{"ranked": [...], "unevaluated": [...]}`，每项是 `dict(m, base_id=..., variant=..., is_cn=bool, created_dt=datetime|None)`
  - `ranked`：`aa_index` 非 None、`variant` 非 `batch`、同 `base_id` 只留一个（优先无后缀 > `free` > `tee`），按 `aa_index` 降序、同分按 `name`
  - `unevaluated`：`aa_index` 为 None，同样去重，按 `created_dt` 降序（None 排最后）
  - `variant`：id 末尾 `:batch` `:free` `:tee` 之一或 `""`；`base_id`：去掉该后缀
  - `is_cn`：`vendor.lstrip("~") in CN_VENDORS` 且 `vendor` 不以 `~` 开头

- [ ] **Step 1: 写失败测试**

```python
from datetime import datetime, timezone
from app.radar import leaderboard, CN_VENDORS

def _m(i, aa=None, created="2026-12-01T00:00:00+00:00", ow=False):
    return {"id": i, "name": i.split("/")[-1], "vendor": i.split("/")[0], "page": f"https://openrouter.ai/{i}",
            "in_per_m": 1.0, "out_per_m": 2.0, "ctx_k": 128, "is_free": 0, "open_weights": ow,
            "aa_index": aa, "created_at": created, "first_seen": None}

def test_cn_vendors_exact():
    assert CN_VENDORS == {"qwen", "z-ai", "deepseek", "moonshotai", "minimax", "tencent", "inclusionai", "xiaomi"}

def test_ranked_sorts_by_aa_and_dedups_variants():
    out = leaderboard([
        _m("a/x:batch", 60), _m("a/x", 60), _m("a/x:free", 60), _m("b/y", 65), _m("c/z", 55),
    ])
    ids = [m["id"] for m in out["ranked"]]
    assert ids == ["b/y", "a/x", "c/z"]              # batch 剔除；同 base 留无后缀

def test_dedup_prefers_free_over_tee():
    out = leaderboard([_m("a/x:tee", 50), _m("a/x:free", 50)])
    assert [m["id"] for m in out["ranked"]] == ["a/x:free"]

def test_unevaluated_sorted_by_created_desc_none_last():
    out = leaderboard([
        _m("a/old", None, "2026-01-01T00:00:00+00:00"),
        _m("b/new", None, "2026-12-01T00:00:00+00:00"),
        _m("c/nd", None, None),
    ])
    ids = [m["id"] for m in out["unevaluated"]]
    assert ids == ["b/new", "a/old", "c/nd"]
    assert out["unevaluated"][0]["created_dt"].tzinfo is not None

def test_is_cn_rules():
    out = leaderboard([_m("qwen/q", 60), _m("~qwen/q", 60), _m("openai/o", 60)])
    by = {m["id"]: m["is_cn"] for m in out["ranked"]}
    assert by["qwen/q"] is True and by["~qwen/q"] is False and by["openai/o"] is False

def test_unknown_suffix_is_not_treated_as_variant():
    out = leaderboard([_m("weird/model:something", 60)])
    assert out["ranked"][0]["variant"] == "" and out["ranked"][0]["base_id"] == "weird/model:something"
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/test_leaderboard.py -q`
Expected: FAIL `ImportError: cannot import name 'leaderboard'`

- [ ] **Step 3: 实现 `radar.CN_VENDORS` 与 `radar.leaderboard`**

`CN_VENDORS = frozenset({...})`。`_split_variant(mid) -> (base_id, variant)`：遍历 `(":batch", ":free", ":tee")`，`mid.endswith(s)` 则拆；否则 `(mid, "")`。去重：按 `base_id` 分组，优先级 `"" < ":free" < ":tee"`（`batch` 直接丢弃），取优先级最高者。`created_dt` 用 `db._parse(m["created_at"])`。

- [ ] **Step 4: 跑测试确认通过**

Run: `pytest tests/test_leaderboard.py -q`
Expected: 6 passed

- [ ] **Step 5: Commit**

```bash
git add app/radar.py tests/test_leaderboard.py
git commit -m "feat(radar): leaderboard 去变体、AA 降序、国产判定"
```

---

### Task 6: 模型榜页面重写

**Files:**
- Modify: `app/main.py`（`models_page`，`:214-245`）
- Rewrite: `templates/models.html`
- Modify: `tests/test_radar.py:243`
- Test: `tests/test_models_page.py`

**Interfaces:**
- Consumes: Task 5 `radar.leaderboard`
- Produces: `GET /models?f={all|cn|ow|free}`（默认 `all`）；模板 context 新增 `ranked` `unevaluated` `f` `ev_count`；`snap_count` 保留

- [ ] **Step 1: 写失败测试**

```python

def _snap(monkeypatch, models):
    monkeypatch.setattr("app.main.db.get_model_snapshot", lambda: models)

def _m(i, aa=None, ow=False, free=0):
    return {"id": i, "name": i.split("/")[-1], "vendor": i.split("/")[0], "page": f"#",
            "in_per_m": 0.0 if free else 1.0, "out_per_m": 0.0 if free else 2.0, "ctx_k": 128,
            "is_free": free, "open_weights": ow, "aa_index": aa, "created_at": None, "first_seen": None}

def test_models_page_renders_ranked_and_unevaluated(client, monkeypatch):
    _snap(monkeypatch, [_m("openai/o", 65), _m("qwen/q", 60), _m("x/uneval", None)])
    html = client.get("/models").text
    assert "模型榜" in html and "未评测" in html and "免费模型榜" not in html
    assert html.index("openai/o") < html.index("qwen/q")     # AA 降序

def test_filter_cn_ow_free(client, monkeypatch):
    _snap(monkeypatch, [_m("qwen/q", 60), _m("openai/o", 65, ow=True), _m("m/f", 55, free=1)])
    cn = client.get("/models?f=cn").text; ow = client.get("/models?f=ow").text; fr = client.get("/models?f=free").text
    assert "qwen/q" in cn and "openai/o" not in cn
    assert "openai/o" in ow and "qwen/q" not in ow
    assert "m/f" in fr and "qwen/q" not in fr

def test_unknown_filter_falls_back_to_all(client, monkeypatch):
    _snap(monkeypatch, [_m("openai/o", 65)])
    assert "openai/o" in client.get("/models?f=zzz").text

def test_existing_radar_test_updated():
    import tests.test_radar as t
    src = open(t.__file__, encoding="utf-8").read()
    assert "免费模型榜" not in src
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/test_models_page.py -q`
Expected: FAIL `"未评测" not in html`（或 `test_existing_radar_test_updated` FAIL）

- [ ] **Step 3: 改 `models_page`**

读 `f = request.query_params.get("f")`，`in ("cn","ow","free")` 才生效否则 `"all"`。`snap = db.get_model_snapshot()` → `lb = radar.leaderboard(snap)` → 按 `f` 过滤 `ranked`（`cn`: `is_cn`；`ow`: `open_weights`；`free`: `is_free`）。`unevaluated` 不受 `f` 过滤（折叠区始终全量）。context 加 `ranked` `unevaluated` `f` `ev_count=len(ranked_total)`。`events` 逻辑不变。

- [ ] **Step 4: 重写 `models.html`**

顶部 4 个 stat 卡：在观测 `snap_count` / 带 AA 评测 `ev_count` / 免费可用 `free_count` / 近 7 天新上线 `fresh_count`（后两个沿用现有计算）。筛选 chips `?f=`。主榜 `<table id="lb">`：列 `#` 模型+tag AA 上下文 输入价 输出价 上线；`<th data-sort="aa|price_in|ctx|created">` 可点排序。折叠 `<details>`「未评测（N）」。事件流保留。删「免费模型榜」「近 7 天新上线」两张表。价格：`0` 显示「免费」，`None` 显示「—」。

- [ ] **Step 5: 改 `tests/test_radar.py:243`**

把 `assert "免费模型榜" in html` 改为 `assert "模型榜" in html and "未评测" in html`。

- [ ] **Step 6: 列排序内联 JS（放 `models.html` 末尾 `<script>`）**

事件委托在 `#lb thead`：读 `th.dataset.sort`，取每行 `tr.dataset.{key}`，数字比较（`aa` `ctx` `price_in` 用 `parseFloat`，`created` 用字符串比较），降序/升序切换由 `th` 的 `aria-sort` 记录。重排 `tbody` 内 `tr`。约 25 行。

- [ ] **Step 7: 跑测试确认通过 + 全量**

Run: `pytest tests/test_models_page.py tests/test_radar.py -q && pytest tests/ -q`
Expected: 新测试 4 passed；全量无 fail

- [ ] **Step 8: Commit**

```bash
git add app/main.py templates/models.html tests/test_models_page.py tests/test_radar.py
git commit -m "feat(models): AA 评测分模型榜，筛选与列排序"
```

---

### Task 7: 时间线模板改服务端分桶

**Files:**
- Modify: `app/main.py`（`timeline_page`，`:120-134`）
- Rewrite: `templates/timeline.html`
- Modify: `templates/_base.html`（**删** `.date-head` 样式 `:323-325`；加 `.day` `.day-header` `.day-body` CSS；改来源筛选 JS `:516` 附近；`markRead` `:597` 加 `.read`）
- Test: `tests/test_timeline_page.py`
- 不动：`tests/test_batch_ab.py:127` 调的是 `db.get_timeline()` 函数本身，原函数保留，不受影响

**Interfaces:**
- Consumes: Task 2 `db.get_timeline_days`
- Produces: `GET /timeline?page=N`，context `days` `page` `total_pages` `total_days`；DOM `.day > .day-header + .day-body > .item`

- [ ] **Step 1: 写失败测试**

```python
from datetime import datetime, timezone

def test_timeline_renders_day_headers_not_client_heads(client, monkeypatch):
    days = [("今天 · 12月8日 · 周二", [{"url": "https://e.com/1", "title": "T", "source_name": "S",
              "published_at": datetime.now(timezone.utc), "fetched_at": datetime.now(timezone.utc),
              "score": 60, "hot_score": 50}]),
            ("昨天 · 12月7日 · 周一", [])]
    monkeypatch.setattr("app.main.db.get_timeline_days", lambda *a, **k: (days, 5))
    html = client.get("/timeline").text
    assert html.count('class="day-header"') == 2
    assert 'class="date-head"' not in html and "日期分组头" not in html   # 客户端脚本已删
    assert "更早 3 天" in html                                            # 按日分页文案

def test_timeline_page2_and_last(client, monkeypatch):
    monkeypatch.setattr("app.main.db.get_timeline_days", lambda *a, **k: ([], 4))
    html = client.get("/timeline?page=2").text
    assert "更近 3 天" in html
    assert "更早 3 天" not in html                                         # 第 2 页已是末页(4天/3=2页)

def test_day_header_count_and_items_inside_body(client, monkeypatch):
    it = {"url": "https://e.com/1", "title": "T", "source_name": "S",
          "published_at": datetime.now(timezone.utc), "fetched_at": datetime.now(timezone.utc),
          "score": 60, "hot_score": 50}
    monkeypatch.setattr("app.main.db.get_timeline_days", lambda *a, **k: ([("12月8日 · 周二", [it])], 1))
    html = client.get("/timeline").text
    assert "12月8日 · 周二 · 1 条" in html
    assert html.index('class="day-body"') < html.index('data-url="https://e.com/1"')
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/test_timeline_page.py -q`
Expected: FAIL `'class="day-header"'` count 不为 2 或 `"更早 3 天" not in html`

- [ ] **Step 3: 改 `timeline_page`**

调 `db.get_timeline_days(page, 3)` → `(days, total_days)`；`total_pages = max(1, ceil(total_days / 3))`；对 `days` 内每个 items 调 `assign_heat_tier` 与 `_mark_bookmarks`；context 传 `days` `page` `total_pages` `total_days`。

- [ ] **Step 4: 重写 `timeline.html`**

删掉 `<script>` 日期分组块（原 `:21-50`）。主体：
```jinja
{% for label, its in days %}
<section class="day" data-day="{{ label }}">
  <button class="day-header" type="button" aria-expanded="true">{{ label }} · {{ its|length }} 条</button>
  <div class="day-body">{% for it in its %}{% include "_item.html" %}{% endfor %}</div>
</section>
{% endfor %}
```
分页器：`← 更近 3 天` / `更早 3 天 →`，`<span class="cur">第 {{ page }} / {{ total_pages }} 页 · 共 {{ total_days }} 天</span>`。

- [ ] **Step 5: 改 `_base.html`**

**删** `:323-325` 的 `.date-head` 两条规则。加：`.day{ margin-bottom:8px }`、`.day-header{ position:sticky; top:64px; z-index:30; width:100%; text-align:left; border:none; background:var(--ground); padding:8px 0 6px; font-size:12px; font-weight:600; color:var(--text-3); cursor:pointer; display:flex; align-items:center; gap:8px }`、`.day-header::before{ content:"▾"; font-size:10px; transition:transform .15s var(--ease) }`、`.day.collapsed .day-header::before{ transform:rotate(-90deg) }`、`.day.collapsed .day-body{ display:none }`、`.day-body{ position:relative; padding-left:14px; border-left:1px solid var(--border); margin-left:4px }`、`@media (max-width:720px){ .day-body{ padding-left:0; border-left:none; margin-left:0 } }`。JS：`markRead` 在 `classList.remove("unread")` 后加 `el.classList.add("read")`；`.row-why` 默认 `display:none`，在 `:602` 给未读加 `.unread` 的同一循环里对未读项的 `.row-why` 设 `style.display="flex"`；来源筛选函数（`:516` 附近）在设置 `display` 后遍历 `.day`，若 `.day-body` 内无可见 `.item` 则 `day.style.display="none"`，否则更新 header 文案为 `"{label} · {可见数} 条"`；DayHeader 点击切换 `.collapsed` 并存 `localStorage["tl-collapsed-days"]`（存 label 数组）。

- [ ] **Step 6: 跑测试 + 全量**

Run: `pytest tests/test_timeline_page.py -q && pytest tests/ -q`
Expected: 新测试 3 passed；全量无 fail（`test_batch_ab.py` 调原 `db.get_timeline()`，不受影响）

- [ ] **Step 7: Commit**

```bash
git add app/main.py templates/timeline.html templates/_base.html tests/test_timeline_page.py
git commit -m "feat(timeline): 服务端按日分桶、吸顶可折叠日期头、按日分页"
```

---

### Task 8: Token 羊毛页

**Files:**
- Create: `data/free_tiers.json`
- Create: `app/free_tiers.py`
- Modify: `app/main.py`（新路由 `/free-tokens`）
- Create: `templates/free_tokens.html`
- Modify: `templates/_nav.html:9-11`
- Test: `tests/test_free_tiers.py`

**Interfaces:**
- Produces:
  - `free_tiers.load(path: str | Path | None = None) -> list[dict]`：读 JSON，每条归一化为 `{platform, quota, models, limits, url, verified_at}`；缺失字段填 `"未标注"`；文件不存在返回 `[]`，**不抛**
  - `free_tiers.from_snapshot(models: list[dict]) -> list[dict]`：`is_free` 为真的模型，按 `aa_index or 0` 降序
  - 路由 `GET /free-tokens`，context `tiers` `auto_models` `platform_count`
  - 默认路径 `app/free_tiers.py` 同级 `../data/free_tiers.json`

- [ ] **Step 1: 写失败测试**

```python
import json
from app import free_tiers

def test_load_normalizes_missing_fields(tmp_path):
    p = tmp_path / "f.json"
    p.write_text(json.dumps([{"platform": "X", "url": "https://x", "verified_at": "2026-12-08"},
                             {"platform": "Y"}]), encoding="utf-8")
    out = free_tiers.load(p)
    assert out[0]["quota"] == "未标注" and out[0]["models"] == "未标注"
    assert out[1] == {"platform": "Y", "quota": "未标注", "models": "未标注", "limits": "未标注",
                      "url": "未标注", "verified_at": "未标注"}

def test_load_missing_file_returns_empty(tmp_path):
    assert free_tiers.load(tmp_path / "nope.json") == []

def test_load_malformed_json_returns_empty(tmp_path):
    p = tmp_path / "bad.json"; p.write_text("{not json", encoding="utf-8")
    assert free_tiers.load(p) == []

def test_shipped_json_is_valid():
    out = free_tiers.load()                    # 默认路径
    assert len(out) >= 10
    assert all(t["url"].startswith("http") for t in out)
    assert all(t["verified_at"] != "未标注" for t in out)

def test_from_snapshot_sorts_by_aa():
    ms = [{"id": "a/x:free", "is_free": 1, "aa_index": 50}, {"id": "b/y:free", "is_free": 1, "aa_index": 60},
          {"id": "c/paid", "is_free": 0, "aa_index": 70}]
    out = free_tiers.from_snapshot(ms)
    assert [m["id"] for m in out] == ["b/y:free", "a/x:free"]

def test_page_renders_with_and_without_json(client, monkeypatch):
    monkeypatch.setattr("app.main.free_tiers.load", lambda *a, **k: [])
    html = client.get("/free-tokens")
    assert html.status_code == 200 and "Token 羊毛" in html
```

- [ ] **Step 2: 跑测试确认失败**

Run: `pytest tests/test_free_tiers.py -q`
Expected: FAIL `ModuleNotFoundError: No module named 'app.free_tiers'`

- [ ] **Step 3: 核实并写 `data/free_tiers.json`**

逐条打开官方文档核实后写入（每条 `platform` `quota` `models` `limits` `url` `verified_at`，`verified_at` 填核实当日 `"2026-12-08"`）。候选：Cloudflare Workers AI、GitHub Models、Google AI Studio、Groq、Mistral La Plateforme、OpenRouter `:free`、Cerebras、SambaNova、NVIDIA NIM、Together、Hugging Face Inference、Cohere Trial。**核实不到额度数字的条目不写**，宁少勿错。

- [ ] **Step 4: 实现 `app/free_tiers.py`**

`load`：`path or DEFAULT_PATH`；`json.load` 包 `try/except (OSError, ValueError)` 返回 `[]`；`_FIELDS = ("quota","models","limits","url","verified_at")`，缺失填 `"未标注"`。`from_snapshot`：`[m for m in models if m.get("is_free")]` 按 `(m.get("aa_index") or 0)` 降序。

- [ ] **Step 5: 加路由与模板**

`main.py`：`from . import free_tiers`；`@app.get("/free-tokens")` → `tiers = free_tiers.load()`、`auto_models = free_tiers.from_snapshot(db.get_model_snapshot())`，渲染 `free_tokens.html`。模板：顶部统计条「免费模型 N 个 · M 个平台 · 数据源 OpenRouter，每 4h 更新」；「OpenRouter 免费档」表（模型 / 上下文 / AA / 上线）；「各平台免费额度」卡片列表（平台名 / 核实日期 / 额度 / 模型与限制 / `[官方文档 ↗]`，`url == "未标注"` 时不渲染链接）。`_nav.html` 「数据」组改为 `模型榜(/models) · Token 羊毛(/free-tokens) · GitHub 生态(/github)`，`models` 的 `nav_active` 值不变。

- [ ] **Step 6: 跑测试确认通过 + 全量**

Run: `pytest tests/test_free_tiers.py -q && pytest tests/ -q`
Expected: 新测试 6 passed；全量无 fail

- [ ] **Step 7: Commit**

```bash
git add data/free_tiers.json app/free_tiers.py app/main.py templates/free_tokens.html templates/_nav.html tests/test_free_tiers.py
git commit -m "feat(free-tokens): 免费额度信息页与模型榜导航"
```

---

### Task 9: 部署与线上验证

**Files:** 无代码改动；部署到服务器 `/opt/ai-news`

- [ ] **Step 1: 本地终验**

Run: `pytest tests/ -q`
Expected: 全部 passed，0 fail

- [ ] **Step 2: 打包上传改动文件**

改动文件清单（Task 3–8 涉及）：`app/main.py app/db.py app/radar.py app/heat.py app/free_tiers.py data/free_tiers.json templates/_base.html templates/_item.html templates/_hot_compact.html templates/hot.html templates/timeline.html templates/models.html templates/free_tokens.html templates/_nav.html`。`scp` 到服务器对应路径。

- [ ] **Step 3: 重启并冒烟**

```bash
ssh ${DEPLOY_USER}@${DEPLOY_HOST} "systemctl restart ai-news && sleep 4 && systemctl is-active ai-news"
```
Expected: `active`

- [ ] **Step 4: 线上逐页检查**

| URL | 检查点 |
|---|---|
| `/hot` | `.lead` 1 个、`.runner` 2 个、`.hot-row` 7 个；第 1 名 URL 仅出现一次；徽章可见 |
| `/hot?page=2` | 无 `.lead`，20 张普通卡片 |
| `/timeline` | `.day-header` 吸顶、可点击折叠；无 `.date-head` |
| `/models` | 主榜按 AA 降序；`?f=cn` 只剩国产；「未评测」折叠区存在 |
| `/free-tokens` | 200；自动区表格 + 人工区卡片；侧栏「模型榜」「Token 羊毛」 |
| `/github` | 卡片 `.row-why` 可见；注入按钮仍在 `.row-sub` |
| 收藏 / 屏蔽 / 摘要弹窗 / 聊天 | 各点一次，功能正常 |
| 已读 | 点开一条后返回，标题变灰、`row-why` 隐藏 |

- [ ] **Step 5: 性能对比**

`curl -s https://ai-news.x719056042.workers.dev/hot | wc -c` 与改前基线（约 138KB）对比，增量 < 8KB。

- [ ] **Step 6: 标记 release**

```bash
git tag v0.6.0 && git push origin v0.6.0 2>/dev/null || true
```
