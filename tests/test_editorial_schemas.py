"""editorial schema 兜底：模型输出不合规时返回 fallback，绝不抛。"""
from app.editorial import schemas


def test_safe_parse_returns_fallback_on_garbage():
    assert schemas.safe_parse(schemas.ScoreResult, "not a dict", None) is None


def test_safe_parse_coerces_numeric_string():
    r = schemas.safe_parse(schemas.ScoreResult, {"attentionScore": "87"}, None)
    assert r is not None and r.attentionScore == 87


def test_safe_parse_rejects_out_of_range():
    assert schemas.safe_parse(schemas.ScoreResult, {"attentionScore": 150}, None) is None


def test_prefilter_label_uppercased():
    r = schemas.safe_parse(schemas.PrefilterResult, {"label": " pass ", "reason": "ok"}, None)
    assert r is not None and r.label == "PASS"


def test_prefilter_label_catch_default():
    # label 非法 → 整个 schema 失败（label 是 enum 无 catch），safe_parse 返回 fallback
    assert schemas.safe_parse(schemas.PrefilterResult, {"label": "MAYBE"}, None) is None


def test_structure_tags_catch_empty():
    r = schemas.safe_parse(schemas.StructureResult, {"scope": "single", "category": "ai-models",
        "tags": "not-a-list", "subjects": [], "fact": None}, None)
    assert r is not None and r.tags == []
