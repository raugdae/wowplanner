"""Chasse au butin (boss -> objets), quêtes vues avancer dans un donjon, quêtes de réputation, journal Blizzard,
onglet Boss (butin dépliable, filtres, comparaison) et bouton « Chercher un groupe »."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from test_addon import client, lua_to_python, run_addon
from test_quests import QUEST_API, click, find, texts

# Dans une instance, avec un journal de quêtes, des corps à looter et des objets connus du jeu.
LOOT_API = QUEST_API + r"""
INSTANCE = nil  -- nom de l'instance où se trouve le joueur
function IsInInstance() return INSTANCE ~= nil, INSTANCE and "party" or "none" end
function GetInstanceInfo() return INSTANCE end
QLOG = {}  -- { id, title, objectives = { "texte" }, complete }
function GetNumQuestLogEntries() return #QLOG end
function GetQuestLogTitle(i) local q = QLOG[i] return q.title, 20, nil, false, false, q.complete, nil, q.id end
function GetNumQuestLeaderBoards(i) return #QLOG[i].objectives end
function GetQuestLogLeaderBoard(j, i) return QLOG[i].objectives[j] end
LOOT = {}  -- { link, guid }
function GetNumLootItems() return #LOOT end
function GetLootSlotLink(i) return LOOT[i].link end
function GetLootSourceInfo(i) return LOOT[i].guid, 1 end
TARGET = nil  -- { guid, name }
local unitGUID, unitName = UnitGUID, UnitName
function UnitGUID(unit) if unit == "target" then return TARGET and TARGET.guid end return unitGUID(unit) end
function UnitName(unit) if unit == "target" then return TARGET and TARGET.name end return unitName(unit) end
ITEMS = {
  [1937] = { "Hache à manche de bois", 3, "Armes", "Haches à une main", "INVTYPE_WEAPON", 2, 0 },
  [5194] = { "Gantelets de taillefer", 2, "Armure", "Maille", "INVTYPE_HAND", 4, 3 },
  [5195] = { "Bandeau du forgeron", 2, "Armure", "Tissu", "INVTYPE_HEAD", 4, 1 },
}
function GetItemInfo(id)
  local it = ITEMS[id]
  if it then return it[1], "|cff1eff00|Hitem:" .. id .. "::|h[" .. it[1] .. "]|h|r", it[2], 20, 18, it[3], it[4], 1, it[5], "icon" .. id end
end
function GetItemInfoInstant(id)
  local it = ITEMS[id]
  if it then return id, it[3], it[4], it[5], "icon" .. id, it[6], it[7] end
end
GameTooltip.SetOwner = function(self, owner) self.owner = owner end
GameTooltip.SetHyperlink = function(self, link) self.link = link end
GameTooltip.Show = function() end
GameTooltip.Hide = function() end
GameTooltip.SetText = function() end
COMPARED = 0
function GameTooltip_ShowCompareItem() COMPARED = COMPARED + 1 end
CHANNELS = { RechercheDeGroupe = 4 }
function GetChannelName(name) return CHANNELS[name] or 0 end
function ChatFrame_OpenChat(text) CHAT = text end
"""


def hit(lua, text):
    """Survol d'une ligne (OnEnter)."""
    frame = find(lua, text)
    frame.scripts.OnEnter(frame)


def test_reputation_only_quests_are_not_dungeon_quests():
    """Une quête qui ne rapporte que de la réputation (dons à la Confrérie du thorium…) n'est pas une quête du
    donjon ; sauf les quêtes de raid gardées (Hyjal : plus d'XP au niveau 60)."""
    from wowplanner.quests import AREAS, listed, parse_blizzard_quest

    gift = parse_blizzard_quest({"id": 6642, "title": "Faveur auprès de la Confrérie", "type": {"name": "Donjon"},
                                 "rewards": {"reputations": [{"reward": {"name": "Confrérie du thorium"}, "value": 50}]}})
    real = parse_blizzard_quest({"id": 166, "title": "La Confrérie défias", "rewards": {
        "experience": 6200, "reputations": [{"reward": {"name": "Stormwind"}, "value": 250}]}})
    assert gift["rep_only"] == 1 and real["rep_only"] == 0
    molten = next(g for g in AREAS.values() if g.name == "Cœur du Magma")
    hyjal = next(g for g in AREAS.values() if g.name == "Sommet d'Hyjal")
    assert not listed(gift, molten, 6642)
    assert listed({**gift, "kind": "Raid"}, hyjal, 99602)  # gardée à la main


def test_quest_progress_in_dungeon_and_places(tmp_path):
    """Une quête qui avance dans un donjon (objectif, quête prise sur place) est notée avec le nom de l'instance ;
    le site la range dans ce donjon même si Blizzard la place ailleurs."""
    from wowplanner.db import Database
    from wowplanner.quests import lua_data, parse_places
    from wowplanner.webquests import quests_section

    lua = run_addon(None, LOOT_API)
    g = lua.globals()
    g.fire("ADDON_LOADED", "WowPlanner")
    lua.execute('QLOG = { { id = 1234, title = "Les cristaux", objectives = { "Cristal : 0/5" } } }')
    g.fire("QUEST_LOG_UPDATE")  # hors instance : rien
    lua.execute('INSTANCE = "Les Mortemines"')
    g.fire("PLAYER_ENTERING_WORLD")  # point de départ dans l'instance
    g.fire("QUEST_LOG_UPDATE")
    assert not g.WowPlannerDB.hunt.quests[1234]  # pas d'avancée : rien
    lua.execute('QLOG[1].objectives[1] = "Cristal : 1/5"')
    lua.execute('QLOG[2] = { id = 1240, title = "Prise sur place", objectives = {} }')
    g.fire("QUEST_LOG_UPDATE")
    hunt = lua_to_python(g.WowPlannerDB.hunt)
    assert hunt["quests"][1234]["inst"] == "Les Mortemines" and hunt["quests"][1240]["title"] == "Prise sur place"

    payload = client.hunt_payload({"hunt": hunt})
    places = parse_places(payload)
    assert sorted(places) == [(1234, "Les Mortemines"), (1240, "Les Mortemines")]
    assert parse_places({"quests": [{"id": 5, "inst": "Ailleurs"}]}) == []  # instance inconnue

    db = Database(tmp_path / "t.db")
    db.upsert_quests([{"id": 1234, "title": "Les cristaux", "area_id": 40, "kind": None, "faction": None,
                       "description": None, "xp": 900, "money": None, "items": None, "rep_only": 0}], 1)
    assert db.store_places(places, 1) == 2 and db.store_places(places, 2) == 0
    assert 1240 in db.quests_to_fetch(set())  # à lire chez Blizzard
    count, html = quests_section(db, "the-deadmines", False)
    assert count == 1 and "Les cristaux" in html  # zone Blizzard : Marche de l'Ouest (40), vue avancer dans le donjon
    assert "q={1234}" in lua_data({"ts": 1, "generated": 1, "items": []}, db.quest_rows(), [], db.quest_places())
    db.close()


def test_loot_hunt_boss_tab_and_group_search(tmp_path):
    """Chasse au butin : le loot d'un boss (verts et mieux) est noté, envoyé par le client, fusionné par le site et
    rendu dans Data.lua ; l'onglet Boss déplie le butin, filtre par type, compare au survol ; « Chercher un groupe »."""
    from wowplanner.db import Database
    from wowplanner.quests import lua_data, parse_loot

    lua = run_addon(None, LOOT_API)
    g = lua.globals()
    g.fire("ADDON_LOADED", "WowPlanner")
    g.fire("PLAYER_LOGIN")
    lua.execute('INSTANCE = "Les Mortemines"')
    lua.execute('TARGET = { guid = "Creature-0-1-2-3-639-0001", name = "Edwin VanCleef" }')
    lua.execute('LOOT = { { link = "|cff0070dd|Hitem:5193::|h[Cape]|h|r", guid = TARGET.guid },'
                '         { link = "|cff9d9d9d|Hitem:2589::|h[Gris]|h|r", guid = TARGET.guid },'
                '         { link = "|cff1eff00|Hitem:5194::|h[Gants]|h|r", guid = TARGET.guid } }')
    g.fire("LOOT_OPENED")
    g.fire("LOOT_OPENED")  # même corps rouvert : pas de doublon
    lua.execute('TARGET = { guid = "Creature-0-1-2-3-1732-0002", name = "Gardien défias" }')
    lua.execute('LOOT = { { link = "|cff1eff00|Hitem:9999::|h[Trash]|h|r", guid = TARGET.guid } }')
    g.fire("LOOT_OPENED")  # pas un boss : ignoré
    hunt = lua_to_python(g.WowPlannerDB.hunt)
    assert [(e["boss"], list(e["items"].values())) for e in hunt["loot"].values()] == [("Edwin VanCleef", [5193, 5194])]

    payload = client.hunt_payload({"hunt": hunt})
    drops = parse_loot(payload)
    assert drops == [("Les Mortemines", "Edwin VanCleef", 5193, "Elwyn"), ("Les Mortemines", "Edwin VanCleef", 5194, "Elwyn")]
    db = Database(tmp_path / "t.db")
    assert db.store_loot([d[:3] for d in drops], "hunt", "Elwyn", 1) == 2
    assert db.store_loot([d[:3] for d in drops], "hunt", "Elwyn", 2) == 0  # renvoyé : rien de neuf
    db.store_loot([("Les Mortemines", "Rhahk'Zor", 5195), ("Les Mortemines", "Rhahk'Zor", 1937)], "hunt", "Elwyn", 3)
    text = lua_data({"ts": 1, "generated": 1, "items": []}, db.quest_rows(), [], None, db.boss_loot())
    assert '["Les Mortemines"]={["Edwin VanCleef"]={5193,5194},["Rhahk\'Zor"]={1937,5195}}' in text
    db.close()

    lua = run_addon(None, LOOT_API, data=text)
    g = lua.globals()
    g.fire("ADDON_LOADED", "WowPlanner")
    g.fire("PLAYER_LOGIN")
    g.SlashCmdList.WOWPLANNER("quetes")
    click(find(lua, "Les Mortemines"))
    click(find(lua, "Boss"))
    shown = texts(lua)
    assert any("Zor" in t and "2 objet(s)" in t for t in shown)  # « Rhahk’Zor » du guide = « Rhahk'Zor » relevé and not any("Bandeau" in t for t in shown)
    assert any(t.endswith("Tissu|r") or "Tissu" in t for t in shown)  # filtres : types présents
    click(find(lua, "Zor|r"))  # déplier son butin
    shown = texts(lua)
    assert any("Bandeau du forgeron" in t and "Tissu" in t for t in shown)
    assert any("Hache à manche de bois" in t for t in shown)
    hit(lua, "Bandeau du forgeron")  # survol : infobulle de l'objet et comparaison
    assert g.GameTooltip.link == "item:5195" and g.COMPARED == 1
    click(find(lua, "Maille"))  # filtre : seulement la maille
    shown = texts(lua)
    assert any("Zor" in t and "0/2 objet(s)" in t for t in shown) and any("Rien de ce type" in t for t in shown)
    assert any("Edwin VanCleef" in t and "1/2 objet(s)" in t for t in shown)
    click(find(lua, "Tout"))
    click(find(lua, "Edwin VanCleef"))
    assert any("Objet 5193" in t for t in texts(lua))  # pas encore en cache : chargé, puis la fenêtre se redessine

    lfg = next(f for f in g.frames.values() if f.label == "Chercher un groupe")
    click(lfg)
    assert g.CHAT.startswith("/4 Cherche groupe pour Les Mortemines (17-26)")
    lua.execute("CHANNELS = {}")
    click(lfg)
    assert g.CHAT.startswith("/g Cherche groupe")  # pas de canal de recherche : la guilde


def test_journal_step_imports_blizzard_loot_when_available(tmp_path):
    """Synchro : le journal des rencontres de Blizzard (vide pour Forever aujourd'hui) est vérifié ; s'il se remplit,
    son butin est rangé avec celui de la chasse."""
    from wowplanner.cogs.sync import SyncCog
    from wowplanner.db import Database

    db = Database(tmp_path / "t.db")
    index = {"instances": []}

    class FakeClient:
        async def get(self, path, namespace):
            assert namespace == "static-forever"
            if path == "/data/wow/journal-instance/index":
                return index
            if path == "/data/wow/journal-instance/63":
                return {"id": 63, "name": "Les Mortemines", "encounters": [{"id": 89, "name": "Edwin VanCleef"}]}
            if path == "/data/wow/journal-encounter/89":
                return {"id": 89, "name": "Edwin VanCleef", "items": [{"item": {"id": 5193}}, {"item": {"id": 5191}}]}
            raise AssertionError(path)

    armory = SimpleNamespace(available=True, client=FakeClient())
    bot = SimpleNamespace(config=SimpleNamespace(timezone=None, data_dir=tmp_path), db=db,
                          get_cog=lambda name: armory if name == "ArmoryCog" else None)
    cog = SyncCog.__new__(SyncCog)
    cog.bot = bot
    icon, text = asyncio.run(cog._journal(False))
    assert "pas encore" in text and db.boss_loot() == {}
    index["instances"] = [{"id": 63, "name": "Les Mortemines"}, {"id": 99, "name": "Instance inconnue"}]
    icon, text = asyncio.run(cog._journal(False))
    assert db.boss_loot() == {"Les Mortemines": {"Edwin VanCleef": [5191, 5193]}} and "2 objet(s)" in text
    db.close()
