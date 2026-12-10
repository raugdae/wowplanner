"""Nouveautés du client et de l'addon : toaster du site et liste de la page Addon WoW."""
from __future__ import annotations

import asyncio
import re
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def test_news_match_repo_versions():
    """La nouveauté la plus récente annonce les versions du dépôt : penser à l'ajouter à chaque sortie."""
    from wowplanner import news
    from wowplanner.webaddon import addon_version

    client = re.search(r'^VERSION = "([^"]+)"', (ROOT / "client" / "wowplanner_client.py").read_text(encoding="utf-8"),
                       re.MULTILINE).group(1)
    assert news.newest_versions() == (addon_version(), client)
    assert len({n.key for n in news.NEWS}) == len(news.NEWS)
    assert all(a.day >= b.day for a, b in zip(news.NEWS, news.NEWS[1:]))  # la plus récente en tête


def test_news_toast(tmp_path, monkeypatch):
    aiohttp = pytest.importorskip("aiohttp")
    from wowplanner import news
    from wowplanner.db import Database
    from wowplanner.web import WebSite

    item = news.latest()
    fresh = time.mktime(item.day.timetuple()) + 86400
    assert news.current(fresh) is item
    assert news.current(fresh + news.SHOW_DAYS * 86400) is None  # trop vieille : plus de toaster

    db = Database(tmp_path / "t.db")
    site = WebSite(db, lambda: 1)
    pages = {}

    async def scenario():
        await site.start("127.0.0.1", 0)
        port = next(iter(site._runner.sites))._server.sockets[0].getsockname()[1]
        async with aiohttp.ClientSession() as session:
            async with session.get(f"http://127.0.0.1:{port}/metiers") as resp:
                pages["fresh"] = await resp.text()
            monkeypatch.setattr(news, "current", lambda now=None: None)
            async with session.get(f"http://127.0.0.1:{port}/metiers") as resp:
                pages["old"] = await resp.text()
        await site.stop()

    monkeypatch.setattr(news, "current", lambda now=None: item)
    asyncio.run(scenario())
    page = pages["fresh"]
    assert 'id="news-toast"' in page and f'data-news="{item.key}"' in page and "hidden" in page
    assert 'href="/addon#nouveautes"' in page and "Ne plus afficher" in page and "wp-news-never" in page
    assert item.title in page and item.items[0] in page  # « addon x », « client y » ou les deux
    assert 'id="news-toast"' not in pages["old"]
    db.close()


def test_news_on_addon_page():
    from wowplanner import news
    from wowplanner.webaddon import news_html

    html = news_html()
    assert all(n.title in html for n in news.NEWS) and news.NEWS[0].day.strftime("%d/%m/%Y") in html
