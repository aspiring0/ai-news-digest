"""一次性回填：给已入库的 GitHub 条目补 stars/forks/language。

用法（服务器）：cd /opt/ai-news && PYTHONPATH=/opt/ai-news .venv/bin/python backfill_stars.py
需要 GITHUB_TOKEN 环境变量（systemd 已注入，手动跑需先 source /etc/ai-news.env）。
"""
import re

from app import db
from app.fetchers.base import HEADERS
import requests
import os

GITHUB_SOURCES = ("GitHub Trending", "Star 飙升")


def _repo_from_url(url: str) -> str | None:
    m = re.fullmatch(r"https://github\.com/([A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+)", url)
    return m.group(1) if m else None


def main() -> None:
    db.init_db()  # 补列（存量库 ALTER TABLE）
    token = os.environ.get("GITHUB_TOKEN", "")
    headers = dict(HEADERS)
    if token:
        headers["Authorization"] = f"Bearer {token}"

    with db._connect() as conn:
        rows = conn.execute(
            "SELECT url, source_name FROM news_items WHERE (stars IS NULL OR stars = '')"
            " AND source_name IN (?, ?)",
            GITHUB_SOURCES,
        ).fetchall()
    print(f"待回填: {len(rows)} 条")

    updated, failed = 0, 0
    for r in rows:
        repo = _repo_from_url(r["url"])
        if not repo:
            continue
        try:
            resp = requests.get(
                f"https://api.github.com/repos/{repo}", headers=headers, timeout=20
            )
            resp.raise_for_status()
            meta = resp.json()
        except Exception as e:  # noqa: BLE001
            print(f"  失败 {repo}: {e}")
            failed += 1
            continue
        with db._connect() as conn:
            conn.execute(
                "UPDATE news_items SET stars = ?, forks = ?, language = ? WHERE url = ?",
                (meta.get("stargazers_count"), meta.get("forks_count"),
                 meta.get("language"), r["url"]),
            )
        updated += 1
    print(f"回填完成: {updated} 成功, {failed} 失败")

    # 顺便做一次 releases 修剪
    from app.fetchers.github_releases import REPOS
    pruned = db.prune_github_releases([rp for rp, _ in REPOS])
    print(f"releases 修剪旧版本: {pruned} 条")


if __name__ == "__main__":
    main()
