"""Quêtes de donjon : liste Blizzard, chasse au trésor (relevés de l'addon fusionnés par le site), Data.lua, fenêtre
de l'addon (lupa), API et synchro."""
import asyncio
import json
import time

import pytest

from test_addon import ADDON, ROOT, client, lua_to_python, run_addon, to_lua
from wowplanner.quests import parse_hunt

QUEST_API = r"""
LEVEL = 20
function UnitLevel() return LEVEL end
function UnitFactionGroup() return "Alliance" end
NPC = nil  -- PNJ en face du joueur : { guid, name }
function UnitExists(unit) return unit == "npc" and NPC ~= nil end
function UnitGUID(unit) if unit == "player" then return "Player-1-0001" end return NPC and NPC.guid end
function UnitName(unit) if unit == "npc" then return NPC and NPC.name end return "Elwyn" end
GOSSIP = {}
C_GossipInfo = { GetAvailableQuests = function() return GOSSIP end }
DETAIL = nil
function GetQuestID() return DETAIL end
function GetTitleText() return "Titre " .. tostring(DETAIL) end
C_Map = {
  GetBestMapForUnit = function() return 1436 end,
  GetPlayerMapPosition = function() return { GetXY = function() return 0.56412, 0.47123 end } end,
  GetMapInfo = function() return { name = "Marche de l'Ouest" } end,
  SetUserWaypoint = function(point) WAYPOINT = point end,
  GetMapChildrenInfo = function(root) return { { name = "Marche de l'Ouest", mapID = 1436 } } end,
}
UiMapPoint = { CreateFromCoordinates = function(m, x, y) return { m = m, x = x, y = y } end }
DONE = { [65] = true }
C_QuestLog = { IsQuestFlaggedCompleted = function(id) return DONE[id] == true end }
function shownRows()
  local out = {}
  for _, f in ipairs(frames) do
    local text = rawget(f, "text")
    if text and f.shown and rawget(text, "label") then out[#out + 1] = { text.label, f } end
  end
  return out
end
"""


def rows_of(lua):
    return [(r[1], r[2]) for r in lua.globals().shownRows().values()]


def texts(lua):
    return [t for t, _ in rows_of(lua)]


def find(lua, text):
    """Première ligne affichée (menu, onglet, contenu) qui contient ce texte."""
    for label, frame in rows_of(lua):
        if text in label:
            return frame
    raise AssertionError(f"« {text} » introuvable dans : {texts(lua)}")


def click(frame):
    frame.Click(frame)  # méthode Lua : le cadre en premier argument


def printed(lua):
    return list(lua.globals().printed.values())


def test_hunt_recording_in_game():
    """L'addon note donneur, position, niveaux, faction, et la suite quand le même PNJ enchaîne après un rendu."""
    lua = run_addon(None, QUEST_API)
    g = lua.globals()
    g.fire("ADDON_LOADED", "WowPlanner")
    g.fire("PLAYER_LOGIN")
    lua.execute("""
      NPC = { guid = "Creature-0-1-2-3-234-0000AAAA", name = "Gryan Stoutmantle" }
      GOSSIP = { { questID = 65, title = "La Confrérie défias", questLevel = 14 },
                 { questID = 999, title = "Autre", questLevel = 15 } }
    """)
    g.fire("GOSSIP_SHOW")
    lua.execute("DETAIL = 65")
    g.fire("QUEST_DETAIL")
    g.fire("QUEST_COMPLETE")
    g.fire("QUEST_TURNED_IN", 65)
    lua.execute("""clock = clock + 3
      GOSSIP = { { questID = 132, title = "La Confrérie défias (2)", questLevel = 15 },
                 { questID = 999, title = "Autre", questLevel = 15 } }""")
    g.fire("GOSSIP_SHOW")  # 132 apparaît juste après le rendu : suite ; 999 était déjà proposée : pas une suite
    lua.execute('NPC = { guid = "Player-1-0001" }; DETAIL = 1234')
    g.fire("QUEST_DETAIL")  # quête commencée par un objet du sac : pas de position
    lua.execute("""NPC = { guid = "Creature-0-1-2-3-500-0000BBBB", name = "Loin" }; clock = clock + 500
      GOSSIP = { { questID = 777, title = "Trop tard", questLevel = 15 } }""")
    g.fire("GOSSIP_SHOW")  # autre PNJ, longtemps après : pas de suite

    hunt = lua_to_python(g.WowPlannerDB.hunt)
    q = hunt["quests"][65]
    assert (q["npc"], q["npcId"], q["kind"], q["map"], q["zone"]) == ("Gryan Stoutmantle", 234, "npc", 1436, "Marche de l'Ouest")
    assert (q["x"], q["y"], q["level"], q["plevel"], q["faction"], q["by"]) == (0.5641, 0.4712, 14, 20, "alliance", "Elwyn")
    assert hunt["quests"][1234]["kind"] == "item" and "map" not in hunt["quests"][1234]
    assert set(hunt["links"]) == {"65>132"}

    # Ce que le client envoie au site, puis ce que le site en lit.
    saved = "WowPlannerDB = " + to_lua(lua_to_python(g.WowPlannerDB)) + "\n"
    payload = client.inventory_payload(client.parse_lua_assignments(saved))
    sightings, links = parse_hunt(json.loads(json.dumps(payload["hunt"])))
    assert links == [(65, 132)] and {s.quest_id for s in sightings} == {65, 132, 999, 1234, 777}
    gryan = next(s for s in sightings if s.quest_id == 65)
    assert (gryan.npc_id, gryan.map_id, gryan.x, gryan.player_level, gryan.faction) == (234, 1436, 0.5641, 20, "alliance")


def test_hunt_merge_data_file_and_window(tmp_path):
    """Le site fusionne les relevés de la guilde (premier donneur gardé, plus bas niveau, factions) et prépare
    Data.lua ; la fenêtre de l'addon : menu des donjons (ailes regroupées), fiche avec onglets Quêtes / Boss /
    Entrée, quêtes dédoublonnées, suite dépliable, waypoints vers le donneur et l'entrée."""
    from wowplanner.db import Database
    from wowplanner.quests import Sighting, lua_data

    def quest(qid, title, area=1581, kind="Donjon", faction=None):
        return {"id": qid, "title": title, "area_id": area, "kind": kind, "faction": faction, "description": None,
                "xp": None, "money": None, "items": None, "rep_only": 0}

    db = Database(tmp_path / "t.db")
    now = 1_800_000_000
    db.upsert_quests([
        quest(166, "La Confrérie défias"), quest(214, "Les masques rouges en soie", faction="horde"),
        quest(300, "Héritage"), quest(301, "Héritage"), quest(302, "INUTILISÉ"),
        quest(400, "Le Recycle-o-Matic", area=133, kind="Raid"), quest(401, "Sauver Techbot", area=133),
    ], now)
    first = Sighting(65, "La Confrérie défias", 234, "Gryan Stoutmantle", "npc", 1436, "Marche de l'Ouest", 0.56, 0.47,
                     14, 20, "alliance", "Elwyn", now)
    discovered, new_links = db.store_hunt([first], [(65, 132), (132, 166)], now)
    assert discovered == [65] and new_links == 2
    other = Sighting(65, None, 999, "Imposteur", "npc", 1, "Ailleurs", 0.1, 0.1, None, 12, "horde", "Grom", now + 5)
    discovered, new_links = db.store_hunt([other], [(65, 132)], now + 5)
    assert discovered == [] and new_links == 0
    row = db.quest_rows()[65]
    assert (row["npc_name"], row["map_id"], row["min_level"], row["factions"]) == ("Gryan Stoutmantle", 1436, 12, ["alliance", "horde"])
    assert row["found_by"] == "Elwyn"
    version = db.quests_version()
    db.store_hunt([Sighting(132, "Suite", player_level=15, character="Elwyn", seen_at=now),
                   Sighting(301, "Héritage", faction="alliance", character="Elwyn", seen_at=now)], [], now + 9)
    assert db.quests_version() != version
    assert db.quests_to_fetch({166, 214, 300, 500}) == [65, 132, 500]  # suites relevées et nouvelles quêtes
    db.conn.execute("UPDATE quests SET rep_only = NULL WHERE id = 166")  # lue avant la 1.33 : relue pour la réputation
    assert db.quests_to_fetch({166, 214, 300, 500}) == [65, 132, 166, 500]
    db.conn.execute("UPDATE quests SET rep_only = 0 WHERE id = 166")

    text = lua_data({"ts": now, "generated": now, "items": [[2589, 1200, 1500, 30]]}, db.quest_rows(), db.quest_links())
    assert "INUTILISÉ" not in text and "Recycle-o-Matic" not in text and "Sauver Techbot" in text  # bruit filtré
    assert 'sf="A"' in text
    lua = run_addon(None, QUEST_API, data=text)
    g = lua.globals()
    assert g.WowPlannerData["items"][2589][1] == 1200  # les prix restent au même endroit
    g.fire("ADDON_LOADED", "WowPlanner")
    g.fire("PLAYER_LOGIN")
    g.SlashCmdList.WOWPLANNER("quetes")
    shown = texts(lua)
    # Menu : catégories selon le niveau (20), ailes sous leur donjon, côté de l'autre faction signalé.
    assert any("À TON NIVEAU" in t for t in shown) and any("PLUS TARD" in t for t in shown) and any("RAIDS" in t for t in shown)
    assert any("Monastère écarlate" in t for t in shown) and any("Cimetière" in t and "30-38" in t for t in shown)
    names = [t for t in shown if "-" in t]
    first = next(i for i, t in enumerate(names) if "Monastère écarlate" in t)
    assert "30-46" in names[first]  # le donjon, avec la tranche de toutes ses ailes
    wings = [names[first + k] for k in range(1, 5)]  # ses ailes juste dessous, dans l'ordre des niveaux
    assert [w for w in ("Cimetière", "Bibliothèque", "Armurerie", "Cathédrale") if any(w in x for x in wings)] == \
        ["Cimetière", "Bibliothèque", "Armurerie", "Cathédrale"]
    assert any("Ruines de Lordaeron" in t and "(Horde)" in t for t in shown)
    assert g.WowPlannerDB.settings.selected == "hall-of-thanes"  # premier donjon de son niveau et de sa faction

    click(find(lua, "Les Mortemines"))
    assert g.WowPlannerDB.settings.selected == "the-deadmines"
    shown = texts(lua)
    assert any("Faites :" in t and "0/2" in t and "Donneurs repérés" in t for t in shown)
    assert sum("Héritage" in t for t in shown) == 1  # doublon Alliance / Horde : une seule carte
    assert not any("masques rouges" in t for t in shown)  # quête Horde, joueur Alliance
    assert any("Suite de 3 quêtes" in t and "1 faite" in t for t in shown)
    assert any("(finale)" in t and "La Confrérie défias" in t for t in shown)  # suite dépliée par défaut
    steps = [f for label, f in rows_of(lua) if "Confrérie" in label or "Suite" in label]
    click(find(lua, "Suite de 3 quêtes"))  # repliée, puis dépliée à nouveau
    assert not any("(finale)" in t for t in texts(lua)) and g.WowPlannerDB.settings.collapsed
    click(find(lua, "Suite de 3 quêtes"))
    shown = texts(lua)
    assert any("(finale)" in t and "La Confrérie défias" in t for t in shown)
    assert any("ChatFrameExpandArrow" in t for t in shown) and steps  # étapes en escalier
    assert any("(dans le donjon)" in t for t in shown) and any("ReadyCheck-Ready" in t for t in shown)
    click(find(lua, "Gryan Stoutmantle"))  # waypoint vers le donneur de la première étape
    assert (g.WAYPOINT.m, g.WAYPOINT.x) == (1436, 0.56)
    click(find(lua, "pas encore repéré"))  # donneur inconnu : un message, pas de waypoint
    assert "toi de le trouver" in printed(lua)[-1]

    click(find(lua, "Boss"))  # onglet Boss : le parcours du guide
    shown = texts(lua)
    assert any("1." in t and "Rhahk" in t for t in shown) and any("optionnel" in t for t in shown)
    click(find(lua, "Entrée"))  # onglet Entrée : comment y aller, repère sur la carte
    assert any("/way Marche de l'Ouest 42, 72" in t for t in texts(lua))
    lua.execute("WAYPOINT = nil")
    click(find(lua, "Poser un repère"))
    assert (g.WAYPOINT.m, g.WAYPOINT.x, g.WAYPOINT.y) == (1436, 0.42, 0.72)

    click(find(lua, "Quêtes"))
    lua.execute("LEVEL = 30")  # en montant de niveau, les catégories suivent
    g.fire("PLAYER_LEVEL_UP")
    assert any("Mortemines" in t and "17-26" in t for t in texts(lua))
    g.SlashCmdList.WOWPLANNER("aide")
    assert any("quêtes de donjon : 5 connues, donneur repéré pour 0" in t for t in printed(lua))
    assert not any("erreur dans la fenêtre" in t for t in printed(lua))
    db.close()


def test_quests_window_without_data():
    lua = run_addon({"ts": 1, "generated": 1, "items": []}, QUEST_API)
    g = lua.globals()
    g.fire("ADDON_LOADED", "WowPlanner")
    g.fire("PLAYER_LOGIN")
    g.SlashCmdList.WOWPLANNER("quetes")
    shown = texts(lua)
    assert any("client WoW Planner 1.3 ou plus" in t for t in shown) and any("Les Mortemines" in t for t in shown)
    click(find(lua, "Boss"))  # les boss et l'entrée viennent de l'addon : ils s'affichent sans les données du site
    assert any("1." in t for t in texts(lua))
    g.SlashCmdList.WOWPLANNER("aide")
    assert any("pas de quêtes de donjon dans les données" in t for t in printed(lua))
    g.SlashCmdList.WOWPLANNER("bouton")
    assert "masqué" in printed(lua)[-1] and g.WowPlannerDB.settings.hideButton
    assert not any("erreur dans la fenêtre" in t for t in printed(lua))


def test_addon_dungeon_file_and_images():
    """Dungeons.lua correspond aux données du site (régénérer avec tools/addon_dungeons.py) ; ses images existent,
    et l'addon reste sous la taille que les clients acceptent en mise à jour."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("addon_dungeons", ROOT / "tools" / "addon_dungeons.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    current = (ADDON / "Dungeons.lua").read_text(encoding="utf-8")
    assert current == tool.lua(), "Dungeons.lua pas à jour : python tools/addon_dungeons.py"
    for entry in tool.entries():
        image = ADDON / f"{entry['img']}.tga"
        assert image.exists(), image
        assert image.read_bytes()[12:16] == bytes([0, 1, 128, 0])  # TGA 256 x 128
    total = sum(p.stat().st_size for p in ADDON.iterdir() if p.is_file())
    assert total < client.MAX_ADDON_SIZE


def test_intro_and_repeatable_quests(tmp_path):
    """Gnomeregan selon l'API Blizzard : les quêtes d'introduction (peu d'XP, ou ni type ni XP) et les échanges
    répétables (même titre sous plusieurs identifiants) sont rangés à part, hors du compte, sur le site et en jeu."""
    from wowplanner.db import Database
    from wowplanner.quests import GROUPS, lua_data, roles
    from wowplanner.webquests import hunt_counts, quests_section

    def quest(qid, title, xp, kind="Donjon"):
        return {"id": qid, "title": title, "area_id": 133, "kind": kind, "faction": None, "description": None,
                "xp": xp, "money": None, "items": None}

    rows = [quest(2922, "Sauver le cerveau de Techbot !", 4750), quest(2841, "Guerre des plates-formes", 8200),
            quest(2931, "Du travail pour Castpipe", 230), quest(2843, "Gnomer-paaarti !", None, kind=None),
            quest(2951, "Le Décapeur 5200 !", None), quest(2952, "Le Décapeur 5200 !", 2450),
            quest(4601, "Le Décapeur 5200 !", None)]
    assert roles({r["id"]: r for r in rows}, [r["id"] for r in rows]) == {
        2931: "intro", 2843: "intro", 2951: "repeat", 2952: "repeat", 4601: "repeat"}

    db = Database(tmp_path / "t.db")
    db.upsert_quests(rows, 1_800_000_000)
    count, html = quests_section(db, "gnomeregan", False)
    assert count == 2 and "Pour commencer" in html and html.count("Décapeur 5200") == 1
    assert hunt_counts(db) == (0, 4)  # les échanges répétables ne sont pas à chercher
    db.store_hunt([], [(2922, 2841), (2841, 2930)], 1_800_000_000)
    db.upsert_quests([quest(2930, "Sauvetage de données", 6550)], 1_800_000_000)
    _, html = quests_section(db, "gnomeregan", False)  # suite en escalier
    assert 'class="route quests nested"' in html and 'style="--d:2"' in html
    assert any(g.name == "Gnomeregan" for g in GROUPS)

    text = lua_data({"ts": 1, "generated": 1, "items": []}, db.quest_rows(), db.quest_links())
    lua = run_addon(None, QUEST_API, data=text)
    lua.execute("LEVEL = 30")
    g = lua.globals()
    g.fire("ADDON_LOADED", "WowPlanner")
    g.fire("PLAYER_LOGIN")
    g.SlashCmdList.WOWPLANNER("quetes")
    click(find(lua, "Gnomeregan"))
    shown = texts(lua)
    assert any("Faites :" in t and "0/1" in t for t in shown)  # Techbot et sa suite : une seule carte
    assert any("Pour commencer" in t for t in shown) and any("Échanges répétables" in t for t in shown)
    assert sum("Décapeur 5200" in t for t in shown) == 1 and any("Castpipe" in t for t in shown)
    db.close()


def test_quests_split_by_wing(tmp_path):
    """Donjons à ailes : chaque aile montre ses quêtes, puis celles communes à toutes (objets ramassés partout, quêtes
    pas classées) ; le menu compte le donjon entier une fois. Titres à espace insécable dédoublonnés."""
    from wowplanner.db import Database
    from wowplanner.quests import GROUPS, WINGS, in_wing, lua_data
    from wowplanner.webquests import quests_section

    slugs = {s for g in GROUPS for s in g.slugs}
    assert all(w in slugs for wings in WINGS.values() for w in wings)  # la table ne pointe que vers des ailes connues
    assert in_wing(1051, "scarlet-monastery-graveyard") and in_wing(1051, "scarlet-monastery-library") is False
    assert in_wing(1113, "scarlet-monastery-library") is None  # cœurs écarlates : partout

    def quest(qid, title, xp=8000):
        return {"id": qid, "title": title, "area_id": 796, "kind": "Donjon", "faction": None, "description": None,
                "xp": xp, "money": None, "items": None}

    db = Database(tmp_path / "t.db")
    db.upsert_quests([quest(1051, "La vengeance de Vorrel"), quest(1049, "Compendium des Déchus"),
                      quest(1113, "Des cœurs zélés"), quest(96800, "Retard de retour"),
                      quest(96801, "Retard de retour")], 1)
    count, html = quests_section(db, "scarlet-monastery-graveyard", False)
    assert "Vorrel" in html and "Compendium" not in html and "Dans toutes les ailes" in html
    assert html.index("Vorrel") < html.index("Dans toutes les ailes") < html.index("cœurs zélés")

    lua = run_addon(None, QUEST_API, data=lua_data({"ts": 1, "generated": 1, "items": []}, db.quest_rows(), []))
    lua.execute("LEVEL = 34")
    g = lua.globals()
    g.fire("ADDON_LOADED", "WowPlanner")
    g.fire("PLAYER_LOGIN")
    g.SlashCmdList.WOWPLANNER("quetes")
    assert any("Monastère écarlate" in t and "30-46" in t for t in texts(lua))  # le donjon, tranche de ses ailes
    click(find(lua, "Cimetière"))
    shown = texts(lua)
    assert any("Vorrel" in t for t in shown) and not any("Compendium" in t for t in shown)
    assert any("Dans toutes les ailes" in t for t in shown) and sum("Retard" in t for t in shown) == 1
    assert any("Faites :" in t and "0/3" in t for t in shown)
    db.close()


def test_quest_groups_and_parsing():
    from wowplanner import dungeons
    from wowplanner.quests import AREAS, GROUPS, GROUPS_SPEC, ordered_chain, parse_blizzard_quest

    assert 279 not in AREAS and AREAS[16544].name == "Cité de Dalaran"  # la ville (dons de tissu) n'est pas le donjon

    known = {d.slug for d in dungeons.DUNGEONS} | {r.slug for r in dungeons.RAIDS}
    for _, slugs, _ in GROUPS_SPEC:
        assert set(slugs) <= known, slugs  # pas de faute dans les noms des donjons
    assert len(GROUPS) == len(GROUPS_SPEC)
    sm = next(g for g in GROUPS if g.name == "Monastère écarlate")
    assert (sm.low, sm.high, len(sm.slugs)) == (30, 46, 4)
    assert not any(g.raid for g in GROUPS[:-3]) and all(g.raid for g in GROUPS[-3:])

    row = parse_blizzard_quest({
        "id": 92753, "title": "Destruction dans les Mortemines", "area": {"id": 1581, "name": "Les Mortemines"},
        "type": {"name": "Donjon"}, "requirements": {"faction": {"type": "ALLIANCE"}},
        "rewards": {"experience": 3700, "money": {"value": 1800},
                    "items": {"choice_of": [{"item": {"id": 918, "name": "Sac"}}, {"item": {"id": 919, "name": "Autre"}}]}},
    })
    assert row["area_id"] == 1581 and row["faction"] == "alliance" and row["xp"] == 3700 and row["money"] == 1800
    assert json.loads(row["items"]) == [[918, "Sac"], [919, "Autre"]]
    assert parse_blizzard_quest({"title": "sans id"}) is None
    assert row["prereqs"] == []
    forge = parse_blizzard_quest({"id": 4132, "title": "Opération : Mort à Forgehargne", "requirements": {"quests": {
        "operator": {"type": "AND"}, "conditions": [{"operator": {"type": "AND"}, "conditions": [
            {"target": {"id": 4081, "name": "TUER A VUE : nains Sombrefer"}},
            {"target": {"id": 4082, "name": "TUER A VUE : Officiers"}}]}]}}})
    assert forge["prereqs"] == [4081, 4082]  # prérequis Blizzard : des suites sans relevé en jeu

    sightings, links = parse_hunt({
        "quests": [{"id": 5, "x": 2, "y": 0.5, "map": 1}, {"id": "x"},
                   {"id": 6, "x": 0.2, "y": 0.3, "map": 1436, "kind": "hack", "faction": "Horde"}],
        "links": [[1, 2], [3, 3], ["a", 1], [4]],
    })
    assert [s.quest_id for s in sightings] == [5, 6] and sightings[0].x is None and sightings[0].map_id is None
    assert sightings[1].source == "npc" and sightings[1].faction == "horde" and links == [(1, 2)]
    assert parse_hunt("garbage") == ([], [])
    assert ordered_chain(3, [(1, 2), (2, 3), (3, 4), (9, 3)]) == [1, 9, 2, 3, 4]


def test_quest_sync_step(tmp_path):
    """Synchro : quêtes des zones de donjon, puis seulement les nouvelles (et celles des suites relevées en jeu)."""
    from types import SimpleNamespace

    from wowplanner.armory import ArmoryError
    from wowplanner.cogs.sync import SyncCog
    from wowplanner.db import Database
    from wowplanner.quests import AREAS

    db = Database(tmp_path / "t.db")
    asked = []

    class FakeClient:
        async def get(self, path, namespace):
            assert namespace == "static-forever"
            asked.append(path)
            if path == "/data/wow/quest/area/1581":
                return {"quests": [{"id": 166, "name": "La Confrérie défias"}, {"id": 167, "name": "Oh, mon frère…"}]}
            if path.startswith("/data/wow/quest/area/"):
                return {"quests": []}
            qid = int(path.rsplit("/", 1)[1])
            if qid == 167:
                raise ArmoryError(404, path)
            prereq = {"quests": {"conditions": [{"target": {"id": 164}}]}} if qid == 166 else {}
            return {"id": qid, "title": f"Quête {qid}", "area": {"id": 1581 if qid > 160 else 40}, "requirements": prereq}

    armory = SimpleNamespace(available=True, client=FakeClient())
    bot = SimpleNamespace(config=SimpleNamespace(timezone=None, data_dir=tmp_path), db=db,
                          get_cog=lambda name: armory if name == "ArmoryCog" else None)
    cog = SyncCog.__new__(SyncCog)
    cog.bot = bot
    icon, text = asyncio.run(cog._quests(False))
    assert icon == "⚠️" and "2 quête(s) dans les donjons, 1/2 lue(s)" in text
    assert db.quest_rows()[166]["area_id"] == 1581 and len(asked) == len(AREAS) + 2
    assert (164, 166) in db.quest_links()  # prérequis Blizzard rangé avec les suites
    db.store_hunt([], [(65, 166)], int(time.time()))  # suite relevée en jeu : sa première étape est demandée
    asked.clear()
    asyncio.run(cog._quests(False))
    assert [p for p in asked if not p.startswith("/data/wow/quest/area/")] == [
        "/data/wow/quest/65", "/data/wow/quest/164", "/data/wow/quest/167"]
    assert db.quest_rows()[65]["title"] == "Quête 65"
    db.close()


def test_quest_api(tmp_path):
    """/api/addon/data (Data.lua complet, ETag) et relevés de la chasse joints à l'inventaire."""
    aiohttp = pytest.importorskip("aiohttp")
    from wowplanner.addon import hash_token
    from wowplanner.db import Database
    from wowplanner.web import WebSite

    db = Database(tmp_path / "t.db")
    site = WebSite(db, lambda: 1)
    uid, token, now = 77, "wp_test", int(time.time())
    db.conn.execute(
        "INSERT INTO characters (user_id, name, wow_class, race, created_at) VALUES (?, 'Elwyn', 'mage', 'humain', 0)", (uid,)
    )
    db.conn.commit()
    db.set_addon_token(uid, hash_token(token), now)
    db.upsert_quests([{"id": 166, "title": "La Confrérie défias", "area_id": 1581, "kind": None, "faction": None,
                       "description": None, "xp": None, "money": None, "items": None}], now)
    got = {}

    async def scenario():
        await site.start("127.0.0.1", 0)
        port = next(iter(site._runner.sites))._server.sockets[0].getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        auth = {"Authorization": f"Bearer {token}"}
        async with aiohttp.ClientSession() as s:
            async with s.get(base + "/api/addon/data") as r:
                got["anon"] = r.status
            async with s.get(base + "/api/addon/data", headers=auth) as r:
                got["data"] = (r.status, await r.text(), r.headers.get("ETag"))
            async with s.get(base + "/api/addon/data", headers={**auth, "If-None-Match": got["data"][2]}) as r:
                got["cached"] = r.status
            body = {"characters": [{"name": "Elwyn", "bags": {}}], "hunt": {
                "quests": [{"id": 166, "npc": "Gryan", "map": 1436, "x": 0.5, "y": 0.4, "plevel": 18, "by": "Elwyn"}],
                "links": [[65, 166]]}}
            async with s.post(base + "/api/addon/inventaire", headers=auth, json=body) as r:
                got["inv"] = await r.json()
            async with s.post(base + "/api/addon/inventaire", headers=auth, json=body) as r:
                got["inv2"] = await r.json()
            async with s.get(base + "/api/addon/data", headers={**auth, "If-None-Match": got["data"][2]}) as r:
                got["after"] = (r.status, await r.text())
        await site.stop()

    asyncio.run(scenario())
    status, text, etag = got["data"]
    assert got["anon"] == 401 and status == 200 and "WowPlannerData = {" in text and "La Confrérie défias" in text
    assert got["cached"] == 304
    assert got["inv"]["hunt"] == {"discovered": 1, "dungeon": ["La Confrérie défias"], "links": 1}
    assert got["inv2"]["hunt"] == {"discovered": 0, "dungeon": [], "links": 0}  # déjà connu : rien de neuf
    status, text = got["after"]
    assert status == 200 and 'npc="Gryan"' in text and "found = 1, total = 1" in text and "[65]={next={166}}" in text
    db.close()


def test_alliance_and_horde_versions_share_a_card(tmp_path):
    """Souilles de Tranchebauge : « L’œil du Porte-froid » (Alliance) et « L’Œil du Porte-froid » (Horde), même quête
    pour chaque faction, une seule carte avec les deux factions ; deux étapes sans faction au même titre (« Une
    alliance impie ») restent deux cartes."""
    from wowplanner.db import Database
    from wowplanner.quests import group_of_slug
    from wowplanner.webquests import quests_section

    area = next(iter(group_of_slug("razorfen-downs").areas))

    def quest(qid, title, xp, faction=None):
        return {"id": qid, "title": title, "area_id": area, "kind": "Donjon", "faction": faction, "description": None,
                "xp": xp, "money": None, "items": None}

    db = Database(tmp_path / "t.db")
    db.upsert_quests([quest(101, "L’œil du Porte-froid", 8600, "alliance"),
                      quest(102, "L’Œil du Porte-froid", 8600, "horde"),
                      quest(103, "Une alliance impie", 7350), quest(104, "Une alliance impie", 5900),
                      quest(105, "Apportez la Lumière", 10200, "alliance")], 1_800_000_000)
    count, html = quests_section(db, "razorfen-downs", False)
    assert count == 4 and html.count("Porte-froid</b>") == 1 and html.count('class="twin"') == 2
    assert html.count("Une alliance impie</b>") == 2 and "Apportez la Lumière" in html
    db.close()
