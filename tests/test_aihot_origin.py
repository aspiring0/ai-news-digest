"""AIHOT 原文链接修复（v0.4.8）。

根因：AIHOT RSS 的 <link> 是站内页（aihot.news/items/...），旧逻辑直接入库导致
点击跳转到 AIHOT 站内。真实原文 URL 在 <description> 的「阅读原文」锚点里。
"""
from __future__ import annotations

import app.fetchers.aihot as aihot

_FEED = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"><channel><title>AIHOT</title>
<item>
  <title>黄仁勋辞去英伟达总裁兼CEO</title>
  <link>https://aihot.news/items/aaa</link>
  <description><![CDATA[<p>英伟达公告黄仁勋辞去总裁、CEO 和董事职务。</p>
<p>🔗 <a href="https://mp.weixin.qq.com/s/abc">阅读原文</a></p>
<p>via AIHOT · <a href="https://aihot.news/items/aaa">https://aihot.news/items/aaa</a></p>]]></description>
  <pubDate>Thu, 12 Nov 2026 23:56:00 GMT</pubDate>
</item>
<item>
  <title>无原文锚点的条目</title>
  <link>https://aihot.news/items/bbb</link>
  <description><![CDATA[<p>这条没有阅读原文锚点，应回退站内页。</p>]]></description>
  <pubDate>Thu, 12 Nov 2026 22:00:00 GMT</pubDate>
</item>
</channel></rss>"""


class _Resp:
    def __init__(self, body: str):
        self.content = body.encode("utf-8")

    def raise_for_status(self) -> None:  # noqa: D102
        pass


def test_aihot_uses_origin_url(monkeypatch):
    """「阅读原文」锚点的 URL 必须取代站内页成为条目 URL；无锚点时回退站内页。"""
    monkeypatch.setattr(aihot.requests, "get", lambda *a, **k: _Resp(_FEED))
    items = aihot.fetch()
    assert [it.url for it in items] == [
        "https://mp.weixin.qq.com/s/abc",
        "https://aihot.news/items/bbb",
    ]


def test_aihot_summary_strips_tail(monkeypatch):
    """摘要不应带「🔗 阅读原文 / via AIHOT · 站内链」尾巴。"""
    monkeypatch.setattr(aihot.requests, "get", lambda *a, **k: _Resp(_FEED))
    items = aihot.fetch()
    assert items[0].summary == "英伟达公告黄仁勋辞去总裁、CEO 和董事职务。"
    assert "aihot.news" not in (items[0].summary or "")
    assert items[1].summary == "这条没有阅读原文锚点，应回退站内页。"
