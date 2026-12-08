"""Token 羊毛：手工核实的各平台免费额度（JSON）+ OpenRouter 免费模型（快照自动）。

原则「宁少勿错」：JSON 每条都必须能在官方文档上查到对应数字，
查不到就整条不写；页面只展示有据可查的额度，不猜。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

# 仓库自带的默认数据文件：app/free_tiers.py 的上两级 → data/free_tiers.json
DEFAULT_PATH = Path(__file__).resolve().parent.parent / "data" / "free_tiers.json"

# 缺失字段统一填这个哨兵，模板据此决定「不渲染链接」等降级行为
NOT_SET = "未标注"
_FIELDS = ("quota", "models", "limits", "url", "verified_at")


def default_path() -> Path:
    """free_tiers.json 的实际位置：DATA_DIR 下的同名文件优先；不存在则回退到仓库自带的 data/free_tiers.json。

    `DATA_DIR` 是 .env 里的「数据目录」（start.sh / start.bat 用它映射出 DB_PATH）。
    用户改过数据目录时，这份可手工编辑的 JSON 跟着走，否则「备份 data/ 就够」的说法
    不成立；但目录里没有这份文件时不能静默变空——按 DEPLOY.md 只设 DATA_DIR 的部署
    也要看到仓库自带的 8 条。每次调用都读环境变量（与 db.py 的 import 期读取不同），
    这样测试和 `DATA_DIR` 的运行时改动都能生效。
    """
    data_dir = (os.environ.get("DATA_DIR") or "").strip()
    if data_dir:
        p = Path(data_dir) / "free_tiers.json"
        if p.exists():
            return p
    return DEFAULT_PATH


def load(path: str | Path | None = None) -> list[dict]:
    """读免费额度 JSON 并归一化；文件缺失 / JSON 损坏 / 结构不是列表都返回 []。

    页面是纯展示路由，宁可空着也不能因为数据文件手改成坏格式就 500。
    """
    p = Path(path) if path is not None else default_path()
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
        # 手改 JSON 写错类型（url: 123 / quota: null / models: "  "）时降级成哨兵：
        # 模板会对 url 做 startswith 判断，原样透传非字符串会 500。
        platform = row.get("platform")
        item = {"platform": platform if isinstance(platform, str) and platform.strip() else NOT_SET}
        for field in _FIELDS:
            v = row.get(field)
            item[field] = v if isinstance(v, str) and v.strip() else NOT_SET
        out.append(item)
    return out


def from_snapshot(models: list[dict]) -> list[dict]:
    """快照里 is_free 为真的模型，按 AA 智能指数降序（无评测的 aa_index 视 0）。"""
    free = [m for m in models if m.get("is_free")]
    return sorted(free, key=lambda m: m.get("aa_index") or 0, reverse=True)
