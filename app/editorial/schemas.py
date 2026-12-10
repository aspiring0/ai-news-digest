"""LLM 输出的 schema 定义与兜底解析。

模型返回的 JSON 不可信：可能是字符串数字、超范围分数、非法枚举、把 list 写成
字符串……`safe_parse` 保证任何输入都不抛异常，解析失败一律返回 fallback，
让上层（T6 analyze）用兜底值继续跑，而不是整条流水线崩掉。

pydantic v2：用 `BeforeValidator` 在类型校验前做清洗（转数字/去空格大写/截断），
用 `Field(ge=, le=)` 做范围约束——范围外的值必须失败而不是被截断，因为
150 分意味着模型理解错了任务，硬截成 100 会污染排序。
"""
from __future__ import annotations

import logging
import re
from typing import Annotated, Any, Literal, TypeVar

from pydantic import BaseModel, BeforeValidator, Field

logger = logging.getLogger("ai-news-oss")

T = TypeVar("T")

# 从任意字符串里抽第一个整数（"87" / "87 分" / "score: 87" 都能用）
_INT_RE = re.compile(r"-?\d+")


def _coerce_int(v: Any) -> int:
    """把 "87" / 87 / 87.0 统一成 int；抽不到抛 ValueError（pydantic 转成校验错）。"""
    if isinstance(v, bool):
        # bool 是 int 的子类，但 True 当分数没有意义
        raise ValueError("bool 不是有效整数")
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        if v.is_integer():
            return int(v)
        raise ValueError(f"非整数: {v!r}")
    if isinstance(v, str):
        m = _INT_RE.search(v)
        if not m:
            raise ValueError(f"无法从 {v!r} 解析整数")
        return int(m.group())
    raise ValueError(f"不支持的类型: {type(v).__name__}")


def _norm_label(v: Any) -> Any:
    """' pass ' → 'PASS'；非字符串原样返回，交给 Literal 校验。"""
    return v.strip().upper() if isinstance(v, str) else v


def _clip_reason(v: Any) -> str:
    """reason 一律截到 200 字（不因超长让整个 schema 失败）。"""
    if v is None:
        return ""
    return str(v)[:200]


def _str_list(limit: int):
    """构造 tag/subject 列表清洗器：非 list → []，逐项转 str 并截到 limit 条。"""

    def _clean(v: Any) -> list[str]:
        if not isinstance(v, list):
            return []
        out = [str(x).strip() for x in v if x is not None and str(x).strip()]
        return out[:limit]

    return _clean


class PrefilterResult(BaseModel):
    """预筛：PASS 进流水线 / BLOCK 丢弃 / UNKNOWN 待定。"""

    label: Annotated[Literal["PASS", "BLOCK", "UNKNOWN"], BeforeValidator(_norm_label)]
    reason: Annotated[str, BeforeValidator(_clip_reason)] = ""


class ScoreResult(BaseModel):
    """注意力分（0-100）。范围外为非法，交给 safe_parse 兜底。"""

    attentionScore: Annotated[int, BeforeValidator(_coerce_int), Field(ge=0, le=100)]


class StructureResult(BaseModel):
    """结构化：scope/category/tags/subjects/fact。"""

    scope: Literal["single", "composite", "unknown"] = "unknown"
    category: str | None = None
    tags: Annotated[list[str], BeforeValidator(_str_list(12))] = []
    subjects: Annotated[list[str], BeforeValidator(_str_list(6))] = []
    fact: dict | None = None


class SummarizeResult(BaseModel):
    """翻译/摘要结果（titleZh + summaryZh）。"""

    titleZh: str
    summaryZh: str


def safe_parse(model_cls: type[T], raw: dict | str | None, fallback: T) -> T:
    """用 model_cls 校验 raw；任何异常都返回 fallback，绝不向上抛。"""
    try:
        return model_cls.model_validate(raw)  # type: ignore[attr-defined]
    except Exception as e:  # noqa: BLE001 - 解析边界必须兜住一切
        logger.debug("schema 校验失败，用兜底值 [%s]: %s", getattr(model_cls, "__name__", model_cls), e)
        return fallback
