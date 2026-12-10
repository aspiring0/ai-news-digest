"""提示词加载与模板展开。

每个编辑提示词都是 industry/ 包里的 Markdown 文件（industry/prompts/*.md），
换一个行业只改文字、不改代码。模板只有两种形式，没有别的：

  {{name}}      调用方传入的值（外加 siteName，统一从 SITE_NAME 注入）
  {{> file}}    另一个提示词文件，原样插入（共享规则）

缺值、缺文件、include 成环都是硬错误，绝不静默留空——否则模型会收到
残缺的规范，而调用方无从察觉。
"""
from __future__ import annotations

import re
from pathlib import Path

SITE_NAME = "AI 资讯"
PROMPTS_DIR = Path(__file__).resolve().parents[2] / "industry" / "prompts"

# group(1) 是 ">" include 标记（可能带空白），group(2) 是名字。
TOKEN = re.compile(r"\{\{(>\s*)?([A-Za-z][\w.-]*)\s*\}\}")

_cache: dict[str, str] = {}


def _raw(name: str) -> str:
    """读 industry/prompts/<name>.md（UTF-8），按名字缓存。"""
    if name not in _cache:
        _cache[name] = (PROMPTS_DIR / f"{name}.md").read_text(encoding="utf-8")
    return _cache[name]


def _expand_text(text: str, seen: list[str]) -> str:
    """把 text 里的 {{> file}} 全部替换成展开后的文件内容。"""

    def repl(match: re.Match[str]) -> str:
        if not match.group(1):
            return match.group(0)  # {{var}} 留给 fill
        return _expand(match.group(2), seen)

    return TOKEN.sub(repl, text)


def _expand(name: str, seen: list[str] | None = None) -> str:
    """文件内容，include 已递归展开。"""
    seen = list(seen or [])
    if name in seen:
        raise ValueError(f"prompt include cycle: {' → '.join([*seen, name])}")
    return _expand_text(_raw(name), [*seen, name])


def _fill(name: str, text: str, values: dict[str, str]) -> str:
    """把 {{var}} 换成调用方给的值；缺值抛 KeyError。"""
    all_values = {"siteName": SITE_NAME, **values}

    def repl(match: re.Match[str]) -> str:
        key = match.group(2)
        if key not in all_values:
            raise KeyError(key)
        return all_values[key]

    return TOKEN.sub(repl, text)


def render(name: str, values: dict[str, str] | None = None) -> str:
    """读一个提示词，展开 include，填充变量，返回最终文本。"""
    return _fill(name, _expand(name), values or {})
