"""服务器一次性脚本：清理已入库的 GitHub 刷星垃圾条目。"""
import sqlite3

from app.fetchers.github_trending import _is_spam_repo

c = sqlite3.connect('/opt/ai-news/data/news.db')
rows = c.execute(
    "select url, title from news_items where source_name = 'GitHub Trending'"
).fetchall()
print('github items:', len(rows))
removed = 0
for url, title in rows:
    owner_repo = url.replace('https://github.com/', '').strip('/')
    desc = title.split('：', 1)[1] if '：' in title else ''
    if _is_spam_repo(owner_repo, desc):
        c.execute("delete from news_items where url = ?", (url,))
        print('removed:', url)
        removed += 1
c.commit()
print('removed total:', removed)
