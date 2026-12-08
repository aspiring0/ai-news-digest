"""一次性消化存量翻译积压：反复调用 translate_untranslated 直到无剩余。"""
from app import db
from app.translator import translate_untranslated

db.init_db()
rounds = 0
total = 0
while True:
    n = translate_untranslated(limit=60)
    rounds += 1
    total += n
    print(f"round {rounds}: translated {n} (total {total})")
    if n == 0:
        break
    if rounds > 20:
        print("超过 20 轮，停止（剩余下轮抓取自动继续）")
        break

with db._connect() as conn:
    left = conn.execute(
        "SELECT COUNT(*) FROM news_items WHERE (title_cn IS NULL OR title_cn = '')"
        " AND source_name NOT LIKE 'arXiv%'"
    ).fetchone()[0]
print(f"剩余未翻译（非 arXiv）: {left}")
