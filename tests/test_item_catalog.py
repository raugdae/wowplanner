"""Catalogue des objets de l'HdV : objets que les données de Forever de Blizzard n'ont pas (2244 Lame Krol, 16685
Ceinture de magistère…) pris dans celles de Classic, noms lus en jeu par l'addon, fiches provisoires, recherche par
numéro et par nom anglais."""
from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from test_addon import client, lua_to_python, run_addon, to_lua
from test_ingame_ah import AH_API, DATA
from wowplanner import assistant
from wowplanner.armory import ArmoryError
from wowplanner.auctions import ItemRecord, PricePoint, game_item, parse_ingame_names, parse_search_item
from wowplanner.db import Database

CLASSIC = {
    2244: {"id": 2244, "name": {"fr_FR": "Lame Krol", "en_US": "Krol Blade"}, "quality": {"type": "EPIC"},
           "item_class": {"id": 2, "name": {"fr_FR": "Arme"}}, "item_subclass": {"id": 7, "name": {"fr_FR": "Épée"}},
           "level": 63, "required_level": 58, "sell_price": 30000},
    16685: {"id": 16685, "name": {"fr_FR": "Ceinture de magistère", "en_US": "Magister's Belt"},
            "quality": {"type": "RARE"}, "item_class": {"id": 4, "name": {"fr_FR": "Armure"}},
            "item_subclass": {"id": 1, "name": {"fr_FR": "Tissu"}}, "required_level": 53},
    # Pas de nom français chez Blizzard : nom anglais, en attendant mieux.
    5555: {"id": 5555, "name": {"en_US": "Only English"}, "item_class": {"id": 15, "name": {"en_US": "Misc"}}},
}


class FakeClient:
    locale = "fr_FR"

    def __init__(self):
        self.asked: list[tuple[int, str]] = []

    async def item(self, item_id, namespace="static-forever", all_locales=False):
        assert all_locales
        self.asked.append((item_id, namespace))
        if namespace == "static-classic1x" and item_id in CLASSIC:
            return CLASSIC[item_id]
        raise ArmoryError(404, f"/data/wow/item/{item_id}")


def _cog(db):
    from wowplanner.cogs.auctions import AuctionCog

    bot = SimpleNamespace(db=db, config=SimpleNamespace(auction_house_id=111, auction_ruleset=1),
                          get_cog=lambda name: None)
    return AuctionCog(bot)


def _db(tmp_path):
    db = Database(tmp_path / "t.db")
    db.upsert_ah_items([ItemRecord(2589, "Étoffe de lin", "COMMON", 7, "Artisanat", 5, "Tissu", 5, 0, 13, True,
                                   name_en="Linen Cloth"),
                        ItemRecord(9999, "Bouclier", "COMMON", 4, "Armure", 6, "Bouclier", 5, 0, 13, False)])
    now = int(time.time()) // 3600 * 3600
    db.store_ah_snapshot(now, {2589: PricePoint(30, 35, 200, 5), 2244: PricePoint(19000, 19798, 1, 1),
                               16685: PricePoint(19000, 19798, 62, 62), 5555: PricePoint(100, 100, 1, 1),
                               287041: PricePoint(50000, 50000, 2, 2)})
    db.store_ah_snapshot(now - 7200, {990001: PricePoint(10, 10, 1, 1)}, neutral=True)  # vu seulement au neutre
    return db, now


def test_missing_items_are_found_by_name_with_their_price(tmp_path):
    db, now = _db(tmp_path)
    fake = FakeClient()
    asyncio.run(_cog(db)._unknown_items(fake))
    # Forever d'abord, Classic ensuite ; l'objet vu seulement à l'hôtel neutre aussi.
    assert {i for i, _ in fake.asked} == {2244, 16685, 5555, 287041, 990001}
    assert (2244, "static-forever") in fake.asked and (2244, "static-classic1x") in fake.asked

    ctx = assistant.Context(db, 77, None, 111, ZoneInfo("Europe/Paris"), now=now)
    for query, item_id in (("krol", 2244), ("ceinture de magistère", 16685), ("Krol Blade", 2244),
                           ("magister's belt", 16685), ("2244", 2244), ("16685", 16685), ("linen", 2589)):
        found = assistant.search_item(ctx, {"nom": query})["objets"]
        assert found and found[0]["id"] == item_id, query
        assert found[0]["prix_hdv_pc"] > 0
    krol = assistant.search_item(ctx, {"nom": "krol"})["objets"][0]
    assert krol["nom"] == "Lame Krol" and krol["nom_anglais"] == "Krol Blade" and krol["prix_hdv"] == "1 po 90 pa"
    price = assistant.item_price(ctx, {"objet_id": 16685})
    assert price["nom"] == "Ceinture de magistère" and price["type"] == "Tissu" and price["quantite_en_vente"] == 62

    # Personne ne sait le nommer : fiche provisoire, type du client du jeu, trouvable par son numéro seulement.
    row = db.ah_item(287041)
    assert row["name"] == "Objet 287041" and row["class_id"] == 4 and row["class_name"] == "Armure"
    assert assistant.search_item(ctx, {"nom": "287041"})["objets"][0]["id"] == 287041
    assert not assistant.search_item(ctx, {"nom": "objet"})["objets"]
    assert db.ah_item(5555)["name"] == "Only English"

    # Contrôle : signalé dans l'état du site.
    status = assistant.site_status(ctx, {})["hdv"]["objets_sans_nom"]
    assert status["nombre"] == 1 and status["exemples"] == [287041]

    # Le site : recherche par numéro et en anglais dans la page Hôtel des ventes.
    assert [r["item_id"] for r in db.ah_listing("2244")[0]] == [2244]
    assert [r["item_id"] for r in db.ah_listing("krol blade")[0]] == [2244]

    # Déjà vérifiés : pas redemandés avant une semaine ; ensuite, seulement les fiches incertaines.
    fake.asked.clear()
    asyncio.run(_cog(db)._unknown_items(fake))
    assert fake.asked == []
    db.conn.execute("UPDATE ah_items SET checked_at = 0")
    asyncio.run(_cog(db)._unknown_items(fake))
    assert {i for i, _ in fake.asked} == {287041, 5555, 990001}
    db.close()


def test_names_read_in_game(tmp_path):
    db, now = _db(tmp_path)
    asyncio.run(_cog(db)._unknown_items(FakeClient()))
    names = parse_ingame_names([
        {"house": "horde", "names": "287041\tJambières du chacal\t2\n5555\tSeulement anglais\t1\n"
                                    "2244\tAutre nom\t4\n2589\tLin\t1\nx\ty\n990001\t\t1"},
        "pas un relevé", {"names": 12}])
    assert names == {287041: ("Jambières du chacal", 2), 5555: ("Seulement anglais", 1), 2244: ("Autre nom", 4),
                     2589: ("Lin", 1)}
    classes = db.ah_class_names()
    changed = db.store_game_item_names([game_item(i, n, q, None, classes) for i, (n, q) in names.items()])
    assert changed == 2  # la fiche provisoire et celle en anglais ; jamais un nom français de Blizzard
    row = db.ah_item(287041)
    assert row["name"] == "Jambières du chacal" and row["class_name"] == "Armure" and row["quality"] == "UNCOMMON"
    assert db.ah_item(5555)["name"] == "Seulement anglais"
    assert db.ah_item(2244)["name"] == "Lame Krol" and db.ah_item(2589)["name"] == "Étoffe de lin"
    assert db.search_items("chacal")[0]["id"] == 287041 and db.search_items("only english")[0]["id"] == 5555
    assert db.ah_unnamed_on_sale() == (0, [])
    # Blizzard repasse : un nom seulement anglais ne remplace pas celui du jeu, un nom français si.
    db.upsert_ah_items([parse_search_item(CLASSIC[5555], source="classic")])
    assert db.ah_item(5555)["name"] == "Seulement anglais"
    db.upsert_ah_items([parse_search_item({"id": 287041, "name": {"fr_FR": "Jambières du chacal agile"}},
                                          source="classic")])
    assert db.ah_item(287041)["name"] == "Jambières du chacal agile"
    db.close()


AH_NAMES = AH_API + r"""
NAMES = { [2589] = "Étoffe de lin", [14047] = "Étoffe\truni\nque", [4306] = "Étoffe de soie" }
local info = C_AuctionHouse.GetReplicateItemInfo
C_AuctionHouse.GetReplicateItemInfo = function(i)
  local r = { info(i) }
  if not r[17] then return nil end
  r[1] = NAMES[r[17]]
  r[4] = r[17] == 14047 and 2 or 1
  return (table.unpack or unpack)(r, 1, 18)
end
"""


def test_addon_scan_sends_item_names(tmp_path):
    lua = run_addon(None, AH_NAMES, DATA)
    g = lua.globals()
    g.fire("ADDON_LOADED", "WowPlanner")
    g.fire("PLAYER_LOGIN")
    g.fire("AUCTION_HOUSE_SHOW")
    panel = g.WowPlannerAuctionPanel
    panel.scanButton.scripts.OnClick(panel.scanButton)
    g.fire("REPLICATE_ITEM_LIST_UPDATE")
    g.tick()
    scan = g.WowPlannerDB.scans.alliance
    # Toutes les annonces, même une enchère seule (4306) ; jamais le vendeur.
    assert sorted(scan.names.split("\n")) == ["14047\tÉtoffe runi que\t2", "2589\tÉtoffe de lin\t1",
                                              "4306\tÉtoffe de soie\t1"]
    assert "Vendeur" not in scan.names
    saved = "WowPlannerDB = " + to_lua(lua_to_python(g.WowPlannerDB)) + "\n"
    payload = client.inventory_payload(client.parse_lua_assignments(saved))
    assert parse_ingame_names(json.loads(json.dumps(payload["scans"]))) == {
        2589: ("Étoffe de lin", 1), 14047: ("Étoffe runi que", 2), 4306: ("Étoffe de soie", 1)}


def test_site_takes_names_from_scans_and_gear(tmp_path):
    aiohttp = pytest.importorskip("aiohttp")
    from wowplanner.addon import hash_token
    from wowplanner.web import WebSite

    db, now = _db(tmp_path)
    asyncio.run(_cog(db)._unknown_items(FakeClient()))
    site = WebSite(db, lambda: 1)
    db.conn.execute("INSERT INTO characters (user_id, name, wow_class, race, created_at) "
                    "VALUES (77, 'Elwyn', 'mage', 'humain', 0)")
    db.conn.commit()
    db.set_addon_token(77, hash_token("wp_test"), now)
    gear = {"ts": now, "worn": [], "bank": None,
            "bags": [{"id": 990001, "name": "Bottes du neutre", "quality": 3, "class": 4, "subclass": 2}]}
    payload = {"characters": [{"name": "Elwyn", "bags": {}, "gear": gear}],
               "scans": [{"house": "horde", "ts": now, "char": "Elwyn", "data": "",
                          "names": "287041\tJambières du chacal\t2"}]}

    async def scenario():
        await site.start("127.0.0.1", 0)
        port = next(iter(site._runner.sites))._server.sockets[0].getsockname()[1]
        async with aiohttp.ClientSession() as s:
            async with s.post(f"http://127.0.0.1:{port}/api/addon/inventaire", json=payload,
                              headers={"Authorization": "Bearer wp_test"}) as r:
                assert r.status == 200
        await site.stop()

    asyncio.run(scenario())
    assert db.ah_item(287041)["name"] == "Jambières du chacal"
    boots = db.ah_item(990001)
    assert boots["name"] == "Bottes du neutre" and boots["class_name"] == "Armure" and boots["quality"] == "RARE"
    db.close()
