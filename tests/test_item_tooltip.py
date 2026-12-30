"""Infobulle des objets de l'HdV : lignes du jeu (Blizzard, gardées en base), usages dans la guilde, API au survol."""
import asyncio
import time

import aiohttp

from wowplanner.armory import ArmoryError, parse_item
from wowplanner.auctions import ItemRecord, PricePoint
from wowplanner.db import Database
from wowplanner.webauction import item_tooltip_html

# Extraits réels de /data/wow/item/{id} (static-forever, fr_FR).
POTION = {"id": 13444, "name": "Potion de mana majeure", "quality": {"type": "COMMON"},
          "preview_item": {"quality": {"type": "COMMON"}, "name": "Potion de mana majeure",
                           "inventory_type": {"type": "NON_EQUIP", "name": "Objet hors équipement"},
                           "spells": [{"description": "Utiliser : Rend 1350 à 2250 points de mana. (2 min de recharge.)"}],
                           "requirements": {"level": {"value": 49, "display_string": "Niveau 49 requis"}}}}
THORIUM = {"id": 12359, "name": "Barre de thorium", "quality": {"type": "COMMON"},
           "preview_item": {"quality": {"type": "COMMON"}, "name": "Barre de thorium",
                            "inventory_type": {"type": "NON_EQUIP", "name": "Objet hors équipement"},
                            "crafting_reagent": "Composant d’artisanat"}}


def catalog(db):
    db.upsert_ah_items([
        ItemRecord(13444, "Potion de mana majeure", "COMMON", 0, "Consommable", 1, "Potion", 49, 49, 1200, True),
        ItemRecord(12359, "Barre de thorium", "COMMON", 7, "Artisanat", 7, "Métal & pierre", 50, 0, 600, True),
    ])
    db.store_ah_snapshot(int(time.time()) // 3600 * 3600, {13444: PricePoint(9000, 9500, 40, 8),
                                                           12359: PricePoint(400, 450, 300, 20)})


def test_tooltip_html(tmp_path):
    db = Database(tmp_path / "t.db")
    catalog(db)
    row = db.ah_item(13444)
    html = item_tooltip_html(row, parse_item(POTION), [], [], [])
    assert "Potion de mana majeure" in html and "Consommable · Potion" in html
    assert '<div class="effect">Utiliser : Rend 1350 à 2250 points de mana.' in html
    assert '<div class="req">Niveau 49 requis</div>' in html and "au marchand" in html

    # Composant sans description dans le jeu : à quoi il sert dans la guilde.
    class R:
        def __init__(self, name, crafters):
            self.name, self.crafters = name, crafters
    row = db.ah_item(12359)
    uses = [R(f"Recette {i}", []) for i in range(10)]
    html = item_tooltip_html(row, parse_item(THORIUM), [R("Barre de thorium", ["Grom", "Aelys"])], uses,
                             ["commission Barres (20 demandé(s))"])
    assert "Fabriqué par</span> Aelys, Grom" in html
    assert "Composant de</span> Recette 0" in html and "et 2 autre(s)" in html
    assert "Commerce</span> commission Barres" in html
    # Rien du tout : on le dit.
    assert "Pas de description dans le jeu" in item_tooltip_html(row, parse_item(THORIUM), [], [], [])
    db.close()


def test_tooltip_api_and_cache(tmp_path):
    from wowplanner.web import WebSite
    from wowplanner.webauth import SESSION_COOKIE, DiscordOAuth, sign

    db = Database(tmp_path / "t.db")
    catalog(db)
    calls = []

    class Bridge:
        armory_enabled = True
        timezone = None

        async def item_tooltip(self, item_id):
            calls.append(item_id)
            if item_id == 12359:
                raise ArmoryError(503, "x", "Blizzard indisponible")
            return parse_item(POTION)

    class FakeOAuth(DiscordOAuth):
        async def fetch_user(self, code):
            raise AssertionError("pas utilisé")

    async def is_member(user_id):
        return True

    site = WebSite(db, lambda: 42)
    secret = b"k" * 32
    site.enable_auth(FakeOAuth(None, "1", "s", "https://wow.fr/auth/callback"), secret, is_member, secure_cookies=False)
    site.auction_house = 111
    site.actions = Bridge()
    stamp = int(time.time())
    session = sign({"id": 5, "name": "Raug", "chk": stamp, "exp": stamp + 3600}, secret)
    got = {}

    async def scenario():
        await site.start("127.0.0.1", 0)
        port = next(iter(site._runner.sites))._server.sockets[0].getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        async with aiohttp.ClientSession(cookies={SESSION_COOKIE: session}) as s:
            for key, path in (("potion", "/api/hdv/13444/infobulle"), ("again", "/api/hdv/13444/infobulle"),
                              ("down", "/api/hdv/12359/infobulle"), ("unknown", "/api/hdv/424242/infobulle")):
                async with s.get(base + path) as resp:
                    got[key] = resp.status, await resp.json()
            async with s.get(base + "/hdv/objet/13444") as resp:
                got["page"] = resp.status, await resp.text()
            async with s.get(base + "/hdv") as resp:
                got["list"] = await resp.text()
        await site.stop()

    asyncio.run(scenario())
    status, data = got["potion"]
    assert status == 200 and "Utiliser : Rend 1350" in data["html"]
    assert got["again"] == got["potion"] and calls.count(13444) == 1  # gardée en base : Blizzard une seule fois
    status, data = got["down"]  # Blizzard ne répond pas : infobulle sans les lignes du jeu, rien gardé
    assert status == 200 and "Barre de thorium" in data["html"] and db.item_tooltip(12359) is None
    assert got["unknown"][0] == 404
    status, page = got["page"]
    assert status == 200 and 'class="tt ah-desc"' in page and "Utiliser : Rend 1350" in page
    assert "/api/hdv/${id}/infobulle" in got["list"]  # script du survol sur la liste
    db.close()
