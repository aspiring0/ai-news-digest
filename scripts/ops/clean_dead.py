"""清理 404 已删除仓库的条目 + 检查 releases 条目分布。"""
import os
import re

import requests

from app import db
from app.fetchers.base import HEADERS

db.init_db()

with db._connect() as conn:
    rows = conn.execute(
        "SELECT url, source_name FROM news_items WHERE stars IS NULL AND source_name IN ('GitHub Trending','Star 飙升')"
    ).fetchall()
    rel = conn.execute(
        "SELECT url, title FROM news_items WHERE source_name = 'GitHub Releases' ORDER BY published_at DESC"
    ).fetchall()
print(f'无 star 待查: {len(rows)}, releases 条目: {len(rel)}')
for r in rel[:25]:
    print('  REL:', r['url'], '|', r['title'][:40])

token = os.environ.get("GITHUB_TOKEN", "")
headers = dict(HEADERS)
if token:
    headers["Authorization"] = f"Bearer {token}"

pat = re.compile(r"https://github\.com/([A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+)")
dead = 0
for r in rows:
    m = pat.fullmatch(r["url"])
    if not m:
        continue
    try:
        resp = requests.get(f"https://api.github.com/repos/{m.group(1)}",
                            headers=headers, timeout=20)
        if resp.status_code == 404:
            with db._connect() as conn:
                conn.execute("DELETE FROM news_items WHERE url = ?", (r["url"],))
            dead += 1
            print('  DEL:', m.group(1))
    except Exception as e:  # noqa: BLE001
        print('  ERR:', m.group(1), e)
print(f'清理 404 死链: {dead} 条')
