"""LLM 客户端：调用户配置的 OpenAI-compatible /chat/completions。

复用 `app.summarizer._call_llm` 的调用方式（requests.post + Bearer + model/messages
/ temperature / max_tokens），**不加 response_format**（GLM 等 OpenAI 兼容端点对它的
支持参差不齐，加了反而 400）。

三条硬约束：
1. 只读响应对象的 `.status_code` 与 `.json()`——测试用 `mock.Mock(status_code=..., json=lambda: ...)`
   构造响应，读 `.text` / `.headers` 会拿到 Mock 而不是字符串，判定全乱。
2. 网络异常 / 5xx 重试 1 次；4xx 不重试（重试不会变好，只会浪费配额）。
3. 1301（GLM 内容审核拒绝）与 content_filter 不是错误，是"被拒绝"：返回 refused=True，
   上层据此跳过而非记 error，避免把审核拒绝当成系统故障反复重试。
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

import requests

from .. import db, providers

logger = logging.getLogger("ai-news-oss")

# 本地时区（与 db.py 一致；不从 db import 是为了避免与 db 的常量耦合）
LOCAL_TZ = ZoneInfo("Asia/Shanghai")

# 剥 markdown 围栏：```json\n{...}\n``` / ```JSON\n{...}\n``` / ```\n{...}\n``` / 裸 {...}
# IGNORECASE：GLM 会吐大写 JSON，与 summarizer 里 .lower() 的判断等价
_FENCE_RE = re.compile(r"^```(?:json)?\s*\n?|```\s*$", re.IGNORECASE)

# 内容审核拒绝的两种标记（GLM 错误码 1301 / OpenAI 系 content_filter）
_REFUSE_MARKERS = ("1301", "content_filter")

_MAX_RETRIES = 1  # 失败后最多再试 1 次（总共 2 次请求）

_CALLS_KEY = "editorial_calls_today"
_CALLS_DATE_KEY = "editorial_calls_date"


@dataclass
class LLMResult:
    """call_text 结果：text 空 + refused 表示被审核拒绝；error 非空表示系统失败。"""

    text: str = ""
    refused: bool = False
    error: str | None = None


@dataclass
class JResult:
    """call_json 结果：data=None 表示没拿到可用 dict（拒绝 / 失败 / JSON 非法）。"""

    data: dict | None = None
    refused: bool = False
    error: str | None = None


def strip_fence(text: str) -> str:
    """去掉模型偶尔包上的 ``` / ```json 围栏，返回裸文本。"""
    if not text:
        return ""
    return _FENCE_RE.sub("", text.strip()).strip()


# ---------------- 日调用计数（T7 日配额用） ----------------

def _today_str() -> str:
    return datetime.now(LOCAL_TZ).date().isoformat()


def _calls_today() -> int:
    """今天已发起的调用数。

    日期不是今天一律返回 0：T7 的 cap 检查只读本函数（`_count_call` 的日切归零
    发生在「真的发出一次请求之后」），若这里忽略日期，跨天后第一次 tick 会读到昨天
    的满额计数直接 break，流水线永久停摆。
    meta 未初始化/锁住/脏值都按 0 处理——tick 不能因此挂掉。
    """
    try:
        if db.get_meta(_CALLS_DATE_KEY) != _today_str():
            return 0
        return int(db.get_meta(_CALLS_KEY) or "0")
    except Exception:  # noqa: BLE001 - 计数是旁路：sqlite3 未建表/加锁都当 0
        return 0


def _count_call() -> None:
    """记录一次真实调用；日期变了归零重计。计数失败不影响主流程。"""
    try:
        today = _today_str()
        if db.get_meta(_CALLS_DATE_KEY) != today:
            db.set_meta(_CALLS_DATE_KEY, today)
            db.set_meta(_CALLS_KEY, "1")
            return
        db.set_meta(_CALLS_KEY, str(_calls_today() + 1))
    except Exception as e:  # noqa: BLE001 - 计数是旁路，不能拖垮分析
        logger.debug("调用计数写入失败: %s", e)


# ---------------- HTTP ----------------

def _post(
    system: str,
    user: str,
    *,
    temperature: float,
    max_tokens: int,
    timeout: int,
) -> requests.Response | None:
    """发一次 chat/completions；没有默认 provider 时返回 None。"""
    provider = providers.get_default()
    if not provider:
        return None
    return requests.post(
        providers.chat_url(provider["id"], provider["base_url"]),
        headers={
            "Authorization": f"Bearer {provider['api_key']}",
            "Content-Type": "application/json",
        },
        json={
            "model": provider.get("model") or "default",
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
        },
        timeout=timeout,
    )


def _is_refusal(resp) -> bool:
    """400 且 body 带 1301 / content_filter → 内容审核拒绝。"""
    try:
        body = json.dumps(resp.json(), ensure_ascii=False)
    except Exception:  # noqa: BLE001 - body 非 JSON 就当不是拒绝
        return False
    return any(marker in body for marker in _REFUSE_MARKERS)


def call_text(
    system: str,
    user: str,
    *,
    temperature: float = 0.2,
    max_tokens: int = 1200,
    timeout: int = 120,
) -> LLMResult:
    """调模型拿纯文本；网络/5xx 重试 1 次，4xx 不重试，1301/content_filter → refused。"""
    last_err: str | None = None
    for attempt in range(_MAX_RETRIES + 1):
        try:
            resp = _post(
                system,
                user,
                temperature=temperature,
                max_tokens=max_tokens,
                timeout=timeout,
            )
        except requests.RequestException as e:
            last_err = str(e) or e.__class__.__name__
            continue
        if resp is None:  # 没有默认 provider
            return LLMResult("", False, "no_provider")
        _count_call()  # 请求真的发出去了才计数（含 5xx，服务器已经处理过）
        status = resp.status_code
        if status >= 500:
            last_err = f"http_{status}"
            continue
        if status == 400 and _is_refusal(resp):
            return LLMResult("", True, None)
        if status != 200:
            return LLMResult("", False, f"http_{status}")
        try:
            content = resp.json()["choices"][0]["message"]["content"]
        except Exception as e:  # noqa: BLE001 - 200 但结构不对
            return LLMResult("", False, f"bad_response: {e}")
        if not isinstance(content, str):
            return LLMResult("", False, "bad_response: content 非字符串")
        return LLMResult(content.strip(), False, None)
    return LLMResult("", False, last_err or "unknown_error")


def call_json(
    system: str,
    user: str,
    *,
    temperature: float = 0.2,
    max_tokens: int = 1200,
    timeout: int = 120,
) -> JResult:
    """调模型并解析 JSON（自动剥 ``` 围栏）；失败 data=None。"""
    r = call_text(
        system,
        user,
        temperature=temperature,
        max_tokens=max_tokens,
        timeout=timeout,
    )
    if r.refused:
        return JResult(None, True, None)
    if r.error:
        return JResult(None, False, r.error)
    try:
        data = json.loads(strip_fence(r.text))
    except (ValueError, TypeError) as e:
        logger.debug("LLM 返回不是合法 JSON: %s", e)
        return JResult(None, False, "bad_json")
    if not isinstance(data, dict):
        return JResult(None, False, "bad_json")
    return JResult(data, False, None)
