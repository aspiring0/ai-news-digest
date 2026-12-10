import importlib
import pkgutil

from app import fetchers
from app.editorial import policy, taxonomy


def test_threshold_t1_t2():
    assert policy.threshold_for("OpenAI") == 60
    assert policy.threshold_for("TechCrunch AI") == 76
    assert policy.threshold_for("Azure AI Blog") == 65


def test_threshold_none_for_untiered():
    assert policy.threshold_for("GitHub Trending") is None
    assert policy.threshold_for("arXiv") is None
    assert policy.threshold_for("模型雷达") is None
    assert policy.threshold_for("自定义源") is None


def test_every_fetcher_source_name_is_classified():
    """所有 app/fetchers/*.py 的 SOURCE_NAME 必须在 SOURCE_TIER 里（有 tier）或明确列为无 tier。"""
    untiered_ok = {"GitHub Trending", "GitHub Releases", "Star 飙升", "arXiv", "模型雷达",
                   "r/LocalLLaMA", "Product Hunt", "Hacker News AI", "TLDR AI", "The Rundown",
                   "Superhuman", "Tessl"}
    seen = 0
    skipped: list[str] = []
    for m in pkgutil.iter_modules(fetchers.__path__):
        try:
            mod = importlib.import_module(f"app.fetchers.{m.name}")
        except Exception as exc:  # 抓取器只在导入期定义常量，导入失败本身是问题，但不该让本测试变成噪音
            skipped.append(f"{m.name}: {exc}")
            continue
        name = getattr(mod, "SOURCE_NAME", None)
        if not name:
            continue
        seen += 1
        assert name in policy.SOURCE_TIER or name in untiered_ok, f"{name} 未分类"
    assert seen >= 30, f"只读到 {seen} 个 SOURCE_NAME，枚举可能失效；导入失败：{skipped}"
    assert not skipped, f"这些抓取器导入失败，未能校验：{skipped}"


def test_daily_cap_default_unlimited(monkeypatch):
    monkeypatch.delenv("EDITORIAL_DAILY_CAP", raising=False)
    assert policy.daily_cap() == 0
    monkeypatch.setenv("EDITORIAL_DAILY_CAP", "1500")
    assert policy.daily_cap() == 1500
    monkeypatch.setenv("EDITORIAL_DAILY_CAP", "0")
    assert policy.daily_cap() == 0


def test_source_entity_values_exist_in_taxonomy():
    """SOURCE_ENTITY 的值必须是 taxonomy.ENTITIES 的真实键；未命中 = 主体会整片缺失。"""
    # tier 名写错（比如 "T1_5 " 多个空格）只有在运行时调用 threshold_for 才会 KeyError，这里先兜住。
    assert set(policy.SOURCE_TIER.values()) <= set(policy.TIER_THRESHOLD)
    for src, entity_id in policy.SOURCE_ENTITY.items():
        assert src in policy.SOURCE_TIER, f"{src} 没有 tier，却给了实体映射"
        assert entity_id in taxonomy.ENTITIES, f"{src}→{entity_id} 不在 taxonomy.ENTITIES"
