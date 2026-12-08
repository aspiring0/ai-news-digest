"""Token 羊毛：手工核实的各平台免费额度（JSON）+ OpenRouter 免费模型（快照自动）。

原则「宁少勿错」：JSON 每条都必须能在官方文档上查到对应数字，
查不到就整条不写；页面只展示有据可查的额度，不猜。
"""
from __future__ import annotations

import json
from pathlib import Path

# 默认数据文件：app/free_tiers.py 的上两级 → data/free_tiers.json
DEFAULT_PATH = Path(__file__).resolve().parent.parent / "data" / "free_tiers.json"

# 缺失字段统一填这个哨兵，模板据此决定「不渲染链接」等降级行为
NOT_SET = "未标注"
_FIELDS = ("quota", "models", "limits", "url", "verified_at")


def load(path: str | Path | None = None) -> list[dict]:
    """读免费额度 JSON 并归一化；文件缺失 / JSON 损坏 / 结构不是列表都返回 []。

    页面是纯展示路由，宁可空着也不能因为数据文件手改成坏格式就 500。
    """
    p = Path(path) if path is not None else DEFAULT_PATH
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    for row in raw:
        if not isinstance(row, dict):
            continue
        item = {"platform": row.get("platform") or NOT_SET}
        for field in _FIELDS:
            item[field] = row.get(field) or NOT_SET
        out.append(item)
    return out


def from_snapshot(models: list[dict]) -> list[dict]:
    """快照里 is_free 为真的模型，按 AA 智能指数降序（无评测的 aa_index 视 0）。"""
    free = [m for m in models if m.get("is_free")]
    return sorted(free, key=lambda m: m.get("aa_index") or 0, reverse=True)
