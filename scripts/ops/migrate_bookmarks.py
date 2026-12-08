"""把导出的 bookmarks.json 导入线上库（按 url 去重，不覆盖已有）。"""
import json
import sqlite3
import sys

sys.stdout.reconfigure(encoding="utf-8")
SERVER = "/opt/ai-news/data/news.db"

rows = json.load(open("/tmp/bookmarks.json", encoding="utf-8"))
dst = sqlite3.connect(SERVER)
dst.execute("""CREATE TABLE IF NOT EXISTS bookmarks (
    url TEXT PRIMARY KEY, title TEXT NOT NULL, source_name TEXT NOT NULL,
    bookmarked_at TEXT NOT NULL, snapshot TEXT)""")
added = skipped = 0
for r in rows:
    cur = dst.execute(
        "INSERT OR IGNORE INTO bookmarks (url, title, source_name, bookmarked_at, snapshot) VALUES (?,?,?,?,?)",
        (r["url"], r["title"], r["source_name"], r["bookmarked_at"], r.get("snapshot")),
    )
    added += cur.rowcount
    skipped += 1 - cur.rowcount
    print(f"  {'+' if cur.rowcount else '='} {r['title'][:60]}")
dst.commit()
print(f"\nserver bookmarks now: {dst.execute('SELECT COUNT(*) FROM bookmarks').fetchone()[0]} (added {added}, existed {skipped})")
