"""模型雷达（v0.4.9）：OpenRouter 快照 diff → 自动生成事件。

核心被测行为：
- 首跑防灌水：快照为空时只报 created ≤ 3 天的模型
- 价格变动 ≥20% 才触发，小幅波动静默
- 免费档新增 / 下线事件
- 幂等：同一份数据跑两轮，第二轮零新事件，first_seen 不被覆盖
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import app.radar as radar
from app import db

NOW = datetime(2026, 11, 13, 12, 0, tzinfo=timezone.utc)


def _ts(days_ago: float) -> int:
    return int((NOW - timedelta(days=days_ago)).timestamp())


def _entry(mid, created_days_ago=10, prompt="0.000002", completion="0.00001",
           ctx=1048576, aa=None, hf=None):
    return {
        "id": mid,
        "name": mid.split("/")[-1],
        "created": _ts(created_days_ago),
        "context_length": ctx,
        "hugging_face_id": hf,
        "pricing": {"prompt": prompt, "completion": completion},
        "benchmarks": {"artificial_analysis": {"intelligence_index": aa}} if aa else {},
    }


class _Resp:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self._payload


def _mock_api(monkeypatch, models):
    monkeypatch.setattr(radar.requests, "get", lambda *a, **k: _Resp({"data": models}))


def _wipe_snapshot():
    with db._connect() as conn:
        conn.execute("DELETE FROM model_snapshot")
        conn.execute("DELETE FROM news_items WHERE source_name = '模型雷达'")


def _radar_titles():
    with db._connect() as conn:
        return [r[0] for r in conn.execute(
            "SELECT title FROM news_items WHERE source_name = '模型雷达'")]


# ---------------- diff：首跑 / 新模型 ----------------

def test_first_run_only_recent_launches(clean_db, monkeypatch):
    """首跑（快照空）：1 天前上线 → 事件；30 天前 → 不回溯；batch 变体不双报。"""
    monkeypatch.setattr(radar, "_now", lambda: NOW)
    _wipe_snapshot()
    events = radar.diff_events(
        [radar._parse_model(_entry("acme/new-hot", 1)),
         radar._parse_model(_entry("acme/new-hot:batch", 1)),
         radar._parse_model(_entry("acme/old-stable", 30))],
        {}, NOW,
    )
    assert len(events) == 1
    assert "new-hot" in events[0]["title"]
    assert "新模型上线" in events[0]["title"]


def test_new_model_after_first_run_fires(clean_db, monkeypatch):
    """非首跑：未见过的模型即使 created 稍早（≤3 天）也报。"""
    monkeypatch.setattr(radar, "_now", lambda: NOW)
    seen = radar._parse_model(_entry("acme/base", 10))
    events = radar.diff_events(
        [seen, radar._parse_model(_entry("acme/fresh", 2))],
        {seen["id"]: {"model_id": seen["id"], "is_free": 0, "out_per_m": seen["out_per_m"], "in_per_m": seen["in_per_m"]}},
        NOW,
    )
    assert len(events) == 1 and "fresh" in events[0]["title"]


# ---------------- diff：价格变动 ----------------

def test_price_change_threshold(clean_db, monkeypatch):
    monkeypatch.setattr(radar, "_now", lambda: NOW)
    old = radar._parse_model(_entry("acme/m", 10, completion="0.00001"))     # 输出 $10
    bump = radar._parse_model(_entry("acme/m", 10, completion="0.00002"))    # $20 (+100%)
    tiny = radar._parse_model(_entry("acme/m", 10, completion="0.000011"))   # $11 (+10%)
    prev = {"acme/m": {"model_id": "acme/m", "is_free": 0,
                       "in_per_m": old["in_per_m"], "out_per_m": old["out_per_m"]}}
    big = radar.diff_events([bump], prev, NOW)
    assert len(big) == 1 and "$10.0 → $20.0" in big[0]["title"] and "降价" not in big[0]["title"]
    assert radar.diff_events([tiny], prev, NOW) == []


def test_price_drop_wording(clean_db, monkeypatch):
    monkeypatch.setattr(radar, "_now", lambda: NOW)
    old = radar._parse_model(_entry("acme/m", 10, completion="0.00002"))     # $20
    drop = radar._parse_model(_entry("acme/m", 10, completion="0.00001"))    # $10 (-50%)
    prev = {"acme/m": {"model_id": "acme/m", "is_free": 0,
                       "in_per_m": old["in_per_m"], "out_per_m": old["out_per_m"]}}
    ev = radar.diff_events([drop], prev, NOW)
    assert len(ev) == 1 and "降价" in ev[0]["title"]


# ---------------- diff：免费档 ----------------

def test_free_add_and_remove(clean_db, monkeypatch):
    monkeypatch.setattr(radar, "_now", lambda: NOW)
    paid = radar._parse_model(_entry("acme/m", 10, prompt="0.000002", completion="0.00001"))
    free = radar._parse_model(_entry("acme/m:free", 10, prompt="0", completion="0"))
    prev = {"acme/m": {"model_id": "acme/m", "is_free": 0, "name": "m",
                       "vendor": "acme", "page": "https://openrouter.ai/acme/m",
                       "in_per_m": paid["in_per_m"], "out_per_m": paid["out_per_m"]}}
    # 付费 → 出现 :free 变体：新增免费事件
    ev = radar.diff_events([paid, free], prev, NOW)
    assert any("免费上新" in e["title"] for e in ev)
    # 旧免费条目消失：下线事件（page 取自旧快照）
    gone = radar.diff_events(
        [],
        {"acme/m:free": {"model_id": "acme/m:free", "is_free": 1, "name": "m:free",
                          "vendor": "acme", "page": "https://openrouter.ai/acme/m:free",
                          "in_per_m": 0.0, "out_per_m": 0.0}},
        NOW,
    )
    assert len(gone) == 1 and "免费下线" in gone[0]["title"]


# ---------------- run 集成：入库 / 幂等 / 快照 ----------------

def test_run_idempotent_and_first_seen_kept(clean_db, monkeypatch):
    monkeypatch.setattr(radar, "_now", lambda: NOW)
    _wipe_snapshot()
    models = [_entry("acme/a", 10), _entry("acme/b:free", 10, prompt="0", completion="0")]
    _mock_api(monkeypatch, models)

    s1 = radar.run()
    assert s1["ok"] and s1["fetched"] == 2
    snap = db.get_model_snapshot()
    assert len(snap) == 2
    a_first = next(m["first_seen"] for m in snap if m["model_id"] == "acme/a")

    # 第二轮：同一数据，零新事件；first_seen 不被覆盖
    later = NOW + timedelta(hours=4)
    monkeypatch.setattr(radar, "_now", lambda: later)
    s2 = radar.run()
    assert s2["ok"] and "无新事件" in s2["detail"]
    assert _radar_titles() == []
    snap2 = db.get_model_snapshot()
    assert next(m["first_seen"] for m in snap2 if m["model_id"] == "acme/a") == a_first


def test_run_price_change_between_rounds(clean_db, monkeypatch):
    monkeypatch.setattr(radar, "_now", lambda: NOW)
    _wipe_snapshot()
    _mock_api(monkeypatch, [_entry("acme/m", 10, completion="0.00001")])
    radar.run()

    later = NOW + timedelta(hours=4)
    monkeypatch.setattr(radar, "_now", lambda: later)
    _mock_api(monkeypatch, [_entry("acme/m", 10, completion="0.00002")])
    s2 = radar.run()
    assert s2["ok"] and "1 个新事件" in s2["detail"]
    titles = _radar_titles()
    assert len(titles) == 1 and "涨价" in titles[0]


def test_run_failure_returns_not_ok(clean_db, monkeypatch):
    def boom(*a, **k):
        raise ConnectionError("no network")

    monkeypatch.setattr(radar.requests, "get", boom)
    s = radar.run()
    assert s["ok"] is False and "no network" in s["error"]


# ---------------- 打分与注册 ----------------

def test_radar_score_class():
    from app.scorer import SCORE_RULES, static_score

    assert SCORE_RULES["radar"] == (72, 2, 55)
    assert static_score("radar", 0) == 72
    assert static_score("radar", 20) == 55  # 下限


def test_reddit_source_registered_with_custom_ua(monkeypatch):
    from app.fetchers import FETCHERS
    from app.fetchers import reddit_locallama as rl

    assert any(getattr(m, "SOURCE_NAME", None) == "r/LocalLLaMA" for m in FETCHERS)
    captured = {}

    def fake(url, name, limit=30, headers=None):
        captured.update(url=url, name=name, limit=limit, headers=headers)
        return []

    monkeypatch.setattr(rl, "parse_rss", fake)
    rl.fetch()
    assert captured["url"].endswith("/hot/.rss")
    assert captured["headers"] is rl.HEADERS
    assert "ai-news-oss" in captured["headers"]["User-Agent"]


# ---------------- /models 页面 ----------------

def test_models_page_renders(client):
    from datetime import datetime as _dt, timezone as _tz

    with db._connect() as conn:
        conn.execute("DELETE FROM model_snapshot")
        conn.execute("DELETE FROM news_items WHERE source_name = '模型雷达'")
    now = _dt.now(_tz.utc)
    db.save_model_snapshot(
        [
            {"id": "acme/free-m:free", "name": "Free M", "vendor": "acme",
             "page": "https://openrouter.ai/acme/free-m:free",
             "in_per_m": 0.0, "out_per_m": 0.0, "ctx_k": 128, "is_free": True,
             "open_weights": True, "aa_index": 60.5,
             "created_at": now.isoformat(), "first_seen": now.isoformat()},
        ],
        now,
    )
    db.insert_items([{
        "url": "https://openrouter.ai/acme/x#price-20261113",
        "title": "模型降价：X 输出价 $20.0 → $10.0（-50%）",
        "source_name": "模型雷达", "published_at": now, "fetched_at": now,
        "score": 72.0, "summary": "测试事件",
    }])
    r = client.get("/models")
    assert r.status_code == 200
    body = r.text
    assert "模型雷达" in body and "免费模型榜" in body
    assert "Free M" in body
    assert "模型降价" in body
