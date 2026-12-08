"""模型榜页面（/models）：AA 排行 / 筛选 chips / 未评测折叠。"""
from __future__ import annotations


def _snap(monkeypatch, models):
    monkeypatch.setattr("app.main.db.get_model_snapshot", lambda: models)


def _m(i, aa=None, ow=False, free=0):
    # 模拟 db.get_model_snapshot() 的真实行形状：主键是 model_id（不是 id）
    return {"model_id": i, "name": i.split("/")[-1], "vendor": i.split("/")[0], "page": f"#",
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


def test_old_free_table_gone(client, monkeypatch):
    _snap(monkeypatch, [_m("openai/o", 65)])
    assert "免费模型榜" not in client.get("/models").text
