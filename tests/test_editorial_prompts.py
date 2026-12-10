"""提示词加载与模板展开：{{> file}} 递归展开 + {{var}} 填充。"""
import re

import pytest

from app.editorial import prompts

_VAR = re.compile(r"\{\{(\w+)\}\}")


def _needed_vars(name: str) -> list[str]:
    """展开 include 后仍未填的变量名（siteName 由 render 自动注入，不算）。"""
    text = prompts._expand(name, [])
    return sorted({k for k in _VAR.findall(text) if k != "siteName"})


def test_render_fills_site_name():
    out = prompts.render("prefilter")
    assert "{{siteName}}" not in out
    assert "AI 资讯" in out


def test_render_expands_include():
    # understand.md 用 {{> content-understanding}} 等
    out = prompts.render("understand")
    assert "{{>" not in out
    assert len(out) > 1000   # 展开后应该是几个文件的总和


def test_render_missing_value_raises():
    with pytest.raises(KeyError):
        prompts.render("summarize-article")   # 需要 title/body 等变量


def test_render_with_values():
    out = prompts.render("summarize-article", {"publishedDate": "2026-12-09", "today": "2026-12-09",
        "sourceName": "OpenAI", "identity": "未识别到明确发布主体", "title": "T", "body": "B"})
    assert "T" in out and "B" in out and "{{" not in out


def test_include_cycle_detected(tmp_path, monkeypatch):
    (tmp_path / "a.md").write_text("{{> b}}", encoding="utf-8")
    (tmp_path / "b.md").write_text("{{> a}}", encoding="utf-8")
    monkeypatch.setattr(prompts, "PROMPTS_DIR", tmp_path)
    prompts._cache.clear()
    with pytest.raises(ValueError, match="cycle"):
        prompts.render("a")


def test_all_32_prompts_renderable():
    names = [p.stem for p in prompts.PROMPTS_DIR.glob("*.md")]
    assert len(names) == 32
    for n in names:
        try:
            out = prompts.render(n, {k: "x" for k in _needed_vars(n)})
        except KeyError as e:
            pytest.fail(f"{n} missing var {e}")
        assert "{{" not in out, f"{n} 渲染后仍有未替换的模板标记"
