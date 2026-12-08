"""Token 羊毛页（/free-tokens）：JSON 归一化 + 免费模型快照 + 页面渲染。"""
from __future__ import annotations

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


def test_load_coerces_non_string_fields(tmp_path):
    """手改 JSON 写错类型（url: 123）不能让页面模板 startswith 崩掉：一律降级成哨兵。"""
    p = tmp_path / "f.json"
    p.write_text(json.dumps([{"platform": "X", "url": 123, "quota": None,
                              "models": "   ", "limits": ["a"], "verified_at": 20261208}]),
                 encoding="utf-8")
    out = free_tiers.load(p)
    assert out == [{"platform": "X", "quota": "未标注", "models": "未标注", "limits": "未标注",
                    "url": "未标注", "verified_at": "未标注"}]


def test_default_path_follows_data_dir(tmp_path, monkeypatch):
    """DATA_DIR 是 .env 的数据目录（start.sh/bat 用它映射 DB_PATH），JSON 要跟着走。"""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    (tmp_path / "free_tiers.json").write_text(json.dumps([{"platform": "X"}]), encoding="utf-8")
    assert free_tiers.default_path() == tmp_path / "free_tiers.json"
    assert free_tiers.load()[0]["platform"] == "X"      # 默认路径真的读到了 DATA_DIR


def test_missing_data_dir_file_falls_back_to_shipped(tmp_path, monkeypatch):
    """只按 DEPLOY.md 设了 DATA_DIR、目录里没有这份 JSON 的部署，不能静默 0 条卡片。"""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))       # 空目录：不存在 free_tiers.json
    assert not (tmp_path / "free_tiers.json").exists()
    assert free_tiers.default_path() == free_tiers.DEFAULT_PATH
    out = free_tiers.load()                              # 无参 → 回退仓库自带文件
    assert len(out) >= 8


def test_shipped_json_is_valid():
    out = free_tiers.load()                    # 默认路径
    assert len(out) >= 8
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
    # 简报里写的是 `in html`，那是对 Response 对象做成员判断（必然 TypeError），这里取 .text
    assert html.status_code == 200 and "Token 羊毛" in html.text
