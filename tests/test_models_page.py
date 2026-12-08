"""模型榜页面（/models）：AA 排行 / 筛选 chips / 未评测折叠。"""
from __future__ import annotations

import re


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


def test_filter_keeps_global_aa_rank(client, monkeypatch):
    """`#` 是「全量 AA 名次」，在筛选之前固定：f=cn 的第一行不能显示成 1。"""
    _snap(monkeypatch, [_m("openai/o", 65, ow=True), _m("qwen/q", 60)])
    html = client.get("/models?f=cn").text
    row = re.search(r'data-id="qwen/q".*?</tr>', html, re.S).group(0)
    assert '<td class="num">2</td>' in row, "国产筛选下 qwen 的全量名次是 2"
    assert '<td class="num">1</td>' not in row


def test_old_free_table_gone(client, monkeypatch):
    _snap(monkeypatch, [_m("openai/o", 65)])
    assert "免费模型榜" not in client.get("/models").text


def test_sort_headers_map_to_row_data_attributes(client, monkeypatch):
    """列排序契约：每个 data-sort 键都必须在行上有同名 data-X 属性（数据集键对得上）。

    HTML 的 data-price-in 会映射成 dataset.priceIn，而 JS 用 dataset["price_in"]
    读取——两者对不上时该列排序静默失效，这里把契约钉住。
    """
    _snap(monkeypatch, [_m("openai/o", 65, ow=True), _m("qwen/q", 60)])
    html = client.get("/models").text
    keys = re.findall(r'data-sort="([^"]+)"', html)
    assert keys, "主榜没有可排序列"
    for key in keys:
        assert f'data-{key}=' in html, f"data-sort={key} 缺少行属性 data-{key}"


def test_aa_header_defaults_to_descending(client, monkeypatch):
    """服务端已按 AA 降序返回，AA 表头默认 aria-sort 应声明 descending。"""
    _snap(monkeypatch, [_m("openai/o", 65), _m("qwen/q", 60)])
    html = client.get("/models").text
    assert 'data-sort="aa" aria-sort="descending"' in html

def test_free_filter_and_count_use_any_free(client, monkeypatch):
    """v0.6.1：「免费可用 N」与「免费档」chip 同口径——付费基名 + :free 变体的模型两者都算。"""
    _snap(monkeypatch, [_m("a/x", 60), _m("a/x:free", 55, free=1), _m("b/y", 50, free=1), _m("c/paid", 40)])
    html = client.get("/models?f=free").text
    assert "a/x" in html and "b/y" in html and "c/paid" not in html
    full = client.get("/models").text
    assert "免费可用" in full and ">2<" in full or "2</div>" in full   # 去重后 2 个免费 base
