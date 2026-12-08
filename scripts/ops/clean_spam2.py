"""清理已入库的 GitHub 垃圾条目：团伙指纹 + 已被 GitHub 删除（404）的仓库。"""
import os
import re

import requests

from app import db
from app.fetchers.base import HEADERS
from app.fetchers.github_trending import SPAM_GANG_PAT

db.init_db()
with db._connect() as conn:
    rows = conn.execute(
        "SELECT url, title FROM news_items WHERE source_name IN ('GitHub Trending','Star 飙升')"
    ).fetchall()

token = os.environ.get("GITHUB_TOKEN", "")
headers = dict(HEADERS)
if token:
    headers["Authorization"] = f"Bearer {token}"
pat = re.compile(r"https://github\.com/([A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+)")

gang = dead = 0
for r in rows:
    repo = (pat.fullmatch(r["url"]) or [None, None])[1]
    if not repo:
        continue
    if SPAM_GANG_PAT.search(repo) or SPAM_GANG_PAT.search(r["title"]):
        with db._connect() as conn:
            conn.execute("DELETE FROM news_items WHERE url = ?", (r["url"],))
        gang += 1
        print("GANG:", repo)
        continue
    try:
        resp = requests.get(f"https://api.github.com/repos/{repo}", headers=headers, timeout=20)
        if resp.status_code == 404:
            with db._connect() as conn:
                conn.execute("DELETE FROM news_items WHERE url = ?", (r["url"],))
            dead += 1
            print("DEAD:", repo)
    except Exception as e:  # noqa: BLE001
        print("ERR:", repo, e)
print(f"清理团伙指纹 {gang} 条，404 死链 {dead} 条")
