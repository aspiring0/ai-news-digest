from app.editorial import taxonomy


def test_prompts_dir_has_32_files():
    from pathlib import Path
    d = Path(__file__).resolve().parents[1] / "industry" / "prompts"
    assert len(list(d.glob("*.md"))) == 32


def test_allowed_tags_is_union():
    assert "模型发布" in taxonomy.ALLOWED_TAGS      # CATEGORY_TAGS
    assert "Agent" in taxonomy.ALLOWED_TAGS         # TOPIC_TAGS
    assert "OpenAI" in taxonomy.ALLOWED_TAGS        # ENTITY_TAGS
    assert taxonomy.ALLOWED_TAGS == frozenset(taxonomy.CATEGORY_TAGS) | frozenset(taxonomy.TOPIC_TAGS) | frozenset(taxonomy.ENTITY_TAGS)


def test_category_keys_stable():
    keys = [c["key"] for c in taxonomy.CATEGORIES]
    assert keys == ["ai-models", "ai-products", "industry", "paper", "tip", "opinion"]


def test_identity_lexicon_has_openai():
    ids = {e["id"] for e in taxonomy.IDENTITY_LEXICON}
    assert "openai" in ids
    openai = next(e for e in taxonomy.IDENTITY_LEXICON if e["id"] == "openai")
    assert "OpenAI" in openai["aliases"] or openai["name"] == "OpenAI"
