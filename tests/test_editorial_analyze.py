from unittest import mock
from datetime import datetime, timezone
from app.editorial import analyze

def _item(source="OpenAI", body="OpenAI released GPT-5 today.", title="GPT-5 released", summary=None):
    # summary 默认取正文前 100 字；测试要构造「无正文无摘要」时显式传 summary=""。
    return {"url": "https://openai.com/x", "title": title, "source_name": source, "body": body,
            "summary": body[:100] if summary is None else summary,
            "published_at": datetime.now(timezone.utc),
            "title_cn": None, "description_cn": None}

def _mock_llm(monkeypatch, *, prefilter=None, scores=None, structure=None, summarize=None):
    """按调用顺序返回：prefilter → score×2 → structure → summarize。"""
    calls = []
    def fake_json(system, user, **kw):
        calls.append(("json", system[:20]))
        if "PASS" in system or "BLOCK" in system or len(calls) == 1:
            if prefilter: return mock.Mock(data=prefilter, refused=False, error=None)
        if scores is not None and len([c for c in calls if c[0]=="json"]) <= 3:
            i = len([c for c in calls if c[0]=="json"]) - 2
            if 0 <= i < 2:
                v = scores[i]
                return mock.Mock(data=None if v is None else {"attentionScore": v}, refused=v is None, error=None)
        if structure is not None:
            return mock.Mock(data=structure, refused=False, error=None)
        return mock.Mock(data=None, refused=False, error="unmapped")
    def fake_text(system, user, **kw):
        calls.append(("text", system[:20]))
        return mock.Mock(text=summarize or "", refused=False, error=None)
    monkeypatch.setattr("app.editorial.llm.call_json", fake_json)
    monkeypatch.setattr("app.editorial.llm.call_text", fake_text)
    return calls

def test_run_tiered_source_full_pipeline(monkeypatch):
    _mock_llm(monkeypatch, prefilter={"label": "PASS", "reason": ""},
              scores=[80, 78], structure={"scope": "single", "category": "ai-models", "tags": ["模型发布"], "subjects": [], "fact": None},
              summarize="title_zh: GPT-5 发布\nsummary_zh: OpenAI 今日发布 GPT-5。")
    r = analyze.run(_item())
    assert r.prefilter == "PASS"
    assert (r.score_a, r.score_b, r.attention) == (80, 78, 79)
    assert r.selected == 1          # 158 ≥ 2×60
    assert r.category == "ai-models" and r.tags == ["模型发布"]
    assert r.title_zh == "GPT-5 发布" and r.summary_zh.startswith("OpenAI")
    assert r.error is None

def test_run_untiered_source_skips_scoring(monkeypatch):
    _mock_llm(monkeypatch, structure={"scope": "single", "category": "tip", "tags": ["教程/实践"], "subjects": [], "fact": None},
              summarize="title_zh: 某仓库\nsummary_zh: 一个工具。")
    r = analyze.run(_item(source="GitHub Trending"))
    assert r.prefilter == "SKIP"
    assert r.score_a is None and r.attention is None and r.selected == 0
    assert r.title_zh == "某仓库"        # 照跑 summarize

def test_run_prefilter_block_stops(monkeypatch):
    calls = _mock_llm(monkeypatch, prefilter={"label": "BLOCK", "reason": "广告"})
    r = analyze.run(_item())
    assert r.prefilter == "BLOCK" and r.selected == 0
    assert len([c for c in calls if c[0]=="json"]) == 1   # 只调了 prefilter

def test_run_block_without_evidence_downgrades(monkeypatch):
    _mock_llm(monkeypatch, prefilter={"label": "BLOCK", "reason": ""})
    r = analyze.run(_item(body="", summary=""))   # 无正文无摘要
    assert r.prefilter == "UNKNOWN"

def test_run_score_refused_not_selected(monkeypatch):
    _mock_llm(monkeypatch, prefilter={"label": "PASS", "reason": ""}, scores=[80, None],
              structure={"scope": "single", "category": "ai-models", "tags": [], "subjects": [], "fact": None},
              summarize="title_zh: T\nsummary_zh: S")
    r = analyze.run(_item())
    assert r.score_a == 80 and r.score_b is None and r.selected == 0 and r.attention is None

def test_run_score_below_threshold_not_selected(monkeypatch):
    _mock_llm(monkeypatch, prefilter={"label": "PASS", "reason": ""}, scores=[55, 58],
              structure={"scope": "single", "category": "ai-models", "tags": [], "subjects": [], "fact": None},
              summarize="title_zh: T\nsummary_zh: S")
    r = analyze.run(_item())
    assert r.attention == 56 and r.selected == 0   # 113 < 120

def test_run_identity_guard_reverts_title(monkeypatch):
    _mock_llm(monkeypatch, prefilter={"label": "PASS", "reason": ""}, scores=[80, 80],
              structure={"scope": "single", "category": "ai-models", "tags": [], "subjects": [], "fact": None},
              summarize="title_zh: Anthropic 发布 GPT-5\nsummary_zh: Anthropic 的摘要")
    r = analyze.run(_item())   # 原文只提 OpenAI
    assert r.title_zh == "GPT-5 released" and r.summary_zh == ""

def test_run_structure_failure_does_not_block(monkeypatch):
    _mock_llm(monkeypatch, prefilter={"label": "PASS", "reason": ""}, scores=[80, 80], structure=None,
              summarize="title_zh: T\nsummary_zh: S")
    r = analyze.run(_item())
    assert r.category is None and r.title_zh == "T" and r.error is not None
