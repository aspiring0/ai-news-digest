"""T7：11 列迁移、tick 调度、title_zh 合并、BLOCK 过滤、日上限两级检查。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest import mock

from app import db
from app.editorial import analyze, runner


def _row(url, source, **kw):
    now = datetime.now(timezone.utc)
    r = {"url": url, "title": f"T {url}", "source_name": source,
         "published_at": now, "fetched_at": now, "score": 60}
    r.update(kw)
    return r


def _analysis(**kw):
    base = dict(prefilter="PASS", score_a=80, score_b=78, attention=79, selected=1,
                category="ai-models", tags=["模型发布"], title_zh="标题", summary_zh="摘要", error=None)
    base.update(kw)
    return analyze.Analysis(**base)


# ---------------- 迁移 ----------------

def test_init_db_adds_editorial_columns(clean_db):
    with db._connect() as c:
        cols = {r[1] for r in c.execute("PRAGMA table_info(news_items)")}
    for col in ("prefilter", "score_a", "score_b", "attention", "selected", "category",
                "tags", "title_zh", "summary_zh", "analyzed_at", "analysis_error"):
        assert col in cols, col


def test_init_db_idempotent(clean_db):
    db.init_db()
    db.init_db()  # 第二次不抛


# ---------------- pending ----------------

def test_pending_prefers_tiered_and_recent(clean_db):
    db.insert_items([_row("https://e.com/gh", "GitHub Trending"), _row("https://e.com/oa", "OpenAI")])
    urls = [it["url"] for it in runner.pending(10)]
    assert urls[0] == "https://e.com/oa"


def test_pending_excludes_over_24h(clean_db):
    old = datetime.now(timezone.utc) - timedelta(hours=30)
    db.insert_items([_row("https://e.com/old", "OpenAI", fetched_at=old)])
    assert runner.pending(10) == []


def test_pending_excludes_already_analyzed(clean_db):
    db.insert_items([_row("https://e.com/1", "OpenAI")])
    with db._connect() as c:
        c.execute("UPDATE news_items SET analyzed_at = '2026-12-10T00:00:00+00:00'")
    assert runner.pending(10) == []


# ---------------- tick ----------------

def test_tick_marks_over_window_as_skip(clean_db):
    old = datetime.now(timezone.utc) - timedelta(hours=30)
    db.insert_items([_row("https://e.com/old", "OpenAI", fetched_at=old)])
    r = runner.tick()
    assert r["skipped_window"] == 1
    with db._connect() as c:
        row = c.execute("SELECT prefilter FROM news_items").fetchone()
    assert row["prefilter"] == "SKIP"


def test_tick_processes_and_writes_back(clean_db, monkeypatch):
    db.insert_items([_row("https://e.com/1", "OpenAI")])
    monkeypatch.setattr(analyze, "run", lambda it: _analysis())
    r = runner.tick()
    assert r["processed"] == 1 and r["errors"] == 0
    with db._connect() as c:
        row = c.execute("SELECT * FROM news_items WHERE url = 'https://e.com/1'").fetchone()
    assert row["selected"] == 1 and row["attention"] == 79 and row["title_zh"] == "标题"
    assert row["tags"] == '["模型发布"]' and row["analyzed_at"] is not None


def test_tick_counts_errors(clean_db, monkeypatch):
    db.insert_items([_row("https://e.com/1", "OpenAI")])
    monkeypatch.setattr(analyze, "run", lambda it: _analysis(error="structure"))
    r = runner.tick()
    assert r["processed"] == 1 and r["errors"] == 1


def test_tick_survives_run_exception(clean_db, monkeypatch):
    db.insert_items([_row("https://e.com/1", "OpenAI")])
    monkeypatch.setattr(analyze, "run", mock.Mock(side_effect=RuntimeError("boom")))
    r = runner.tick()
    assert r["processed"] == 1 and r["errors"] == 1
    with db._connect() as c:
        row = c.execute("SELECT prefilter, analysis_error FROM news_items").fetchone()
    assert row["prefilter"] == "UNKNOWN" and "boom" in row["analysis_error"]


def test_tick_respects_daily_cap(clean_db, monkeypatch):
    monkeypatch.setenv("EDITORIAL_DAILY_CAP", "1")
    db.insert_items([_row("https://e.com/1", "OpenAI"), _row("https://e.com/2", "OpenAI")])
    calls = {"n": 0}

    def fake_run(it):
        calls["n"] += 1
        return _analysis(selected=0)
    monkeypatch.setattr(analyze, "run", fake_run)
    r = runner.tick()
    assert r["processed"] == 1 and calls["n"] == 1  # cap=1：第二条本轮跳过


def test_tick_skips_whole_round_when_day_budget_spent(clean_db, monkeypatch):
    monkeypatch.setenv("EDITORIAL_DAILY_CAP", "5")
    db.set_meta("editorial_calls_date", __import__("app.editorial.llm", fromlist=["_today_str"])._today_str())
    db.set_meta("editorial_calls_today", "5")
    db.insert_items([_row("https://e.com/1", "OpenAI")])
    monkeypatch.setattr(analyze, "run", mock.Mock())
    r = runner.tick()
    assert r["processed"] == 0 and r["calls"] == 5
    analyze.run.assert_not_called()


# ---------------- 读回合并 ----------------

def test_row_to_dict_merges_title_zh(clean_db):
    db.insert_items([_row("https://e.com/1", "OpenAI")])
    with db._connect() as c:
        c.execute("UPDATE news_items SET title_zh = '中文标题' WHERE url = 'https://e.com/1'")
        rows = c.execute("SELECT * FROM news_items").fetchall()
    it = db._row_to_dict(rows[0])
    assert it["title_cn"] == "中文标题" and it["title_zh"] == "中文标题"
    assert "processing_status" not in it  # 合并后不再"整理中"


def test_row_to_dict_decodes_tags(clean_db):
    db.insert_items([_row("https://e.com/1", "OpenAI")])
    with db._connect() as c:
        c.execute("UPDATE news_items SET tags = '[\"模型发布\",\"Agent\"]' WHERE url = 'https://e.com/1'")
        rows = c.execute("SELECT * FROM news_items").fetchall()
    it = db._row_to_dict(rows[0])
    assert it["tags"] == ["模型发布", "Agent"]


def test_row_to_dict_defaults_for_unprocessed(clean_db):
    db.insert_items([_row("https://e.com/1", "OpenAI")])
    with db._connect() as c:
        rows = c.execute("SELECT * FROM news_items").fetchall()
    it = db._row_to_dict(rows[0])
    assert it["prefilter"] is None and it["attention"] is None and it["tags"] == []


# ---------------- BLOCK 过滤 ----------------

def test_blocked_items_filtered(clean_db):
    db.insert_items([_row("https://e.com/1", "OpenAI"), _row("https://e.com/2", "OpenAI")])
    with db._connect() as c:
        c.execute("UPDATE news_items SET prefilter = 'BLOCK' WHERE url = 'https://e.com/1'")
        rows = c.execute("SELECT * FROM news_items").fetchall()
    items = db._filter_blocked([db._row_to_dict(r) for r in rows])
    assert {it["url"] for it in items} == {"https://e.com/2"}


def test_blocked_filtered_even_without_user_blocks(clean_db):
    """BLOCK 过滤不依赖用户是否配了屏蔽规则（早返回之前）。"""
    db.insert_items([_row("https://e.com/1", "OpenAI")])
    with db._connect() as c:
        c.execute("UPDATE news_items SET prefilter = 'BLOCK'")
        rows = c.execute("SELECT * FROM news_items").fetchall()
    assert db._filter_blocked([db._row_to_dict(r) for r in rows]) == []


# ---------------- 翻译器让路 ----------------

def test_translator_skips_analyzed(clean_db):
    db.insert_items([_row("https://e.com/1", "OpenAI", title="English title here")])
    with db._connect() as c:
        c.execute("UPDATE news_items SET analyzed_at = '2026-12-10T00:00:00+00:00'")
    from app import translator
    with mock.patch("app.translator._call_llm_translate") as m:
        translator.translate_untranslated()
        m.assert_not_called()


def test_pending_translation_counts_excludes_analyzed(clean_db):
    db.insert_items([_row("https://e.com/1", "OpenAI", title="English title"),
                     _row("https://e.com/2", "OpenAI", title="Another english")])
    with db._connect() as c:
        c.execute("UPDATE news_items SET analyzed_at = '2026-12-10T00:00:00+00:00' WHERE url = 'https://e.com/1'")
    counts = db.pending_translation_counts()
    assert counts.get("OpenAI") == 1


def test_tick_bumps_data_version_for_hot_cache(clean_db, monkeypatch):
    """写回后必须让热榜缓存失效，否则 BLOCK 条目会一直挂到下次抓取。"""
    db.insert_items([_row("https://e.com/1", "OpenAI")])
    before = db._data_version
    monkeypatch.setattr(analyze, "run", lambda it: _analysis())
    runner.tick()
    assert db._data_version > before


def test_tick_no_bump_when_nothing_done(clean_db):
    db.insert_items([_row("https://e.com/1", "OpenAI")])
    with db._connect() as c:
        c.execute("UPDATE news_items SET analyzed_at = '2026-12-10T00:00:00+00:00'")
    before = db._data_version
    runner.tick()
    assert db._data_version == before
