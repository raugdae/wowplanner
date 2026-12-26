"""Équipement des sacs et de la banque : lu en jeu par l'addon (infobulle, liée, fin d'échange), transmis par le
client, gardé par le site, et rendu par l'outil inventaire du Conseiller IA (filtre, pagination, comparaison)."""
from __future__ import annotations

import time
from zoneinfo import ZoneInfo

import pytest

from test_addon import client, lua_to_python, run_addon
from wowplanner import assistant, gearcompare
from wowplanner.addon import parse_gear, parse_inventory

MORDRESH = {"id": 13396, "name": "Crâne sans vie de Mordresh", "slot": "INVTYPE_HOLDABLE", "quality": 3, "ilvl": 63,
            "req_level": 58, "class": 4, "subclass": 0, "worn_slot": 17, "bound": True,
            "lines": ["Lié", "Tenu en main gauche", "+5 Esprit",
                      "Équipé : Augmente les dégâts infligés par les sorts et effets d'Ombre de 16 au maximum."]}
BURNING = {"id": 18000, "name": "Crâne des ténèbres ardentes", "slot": "INVTYPE_HOLDABLE", "quality": 3, "ilvl": 62,
           "req_level": 57, "class": 4, "subclass": 0, "bound": True, "vendor": 21936,
           "lines": ["Lié", "Tenu en main gauche", "+10 Résistance au Feu", "+10 Résistance à l'Ombre",
                     "Requiert le niveau 57", "Équipé : Augmente de 1% vos chances de toucher avec les sorts."]}
RING = {"id": 7777, "name": "Anneau de l'aigle", "slot": "INVTYPE_FINGER", "quality": 2, "ilvl": 50,
        "req_level": 45, "class": 4, "subclass": 0, "bound": False, "vendor": 2500,
        "lines": ["Lié quand équipé", "Doigt", "+8 Intelligence", "+7 Esprit"]}
WORN_RINGS = [
    {"id": 7001, "name": "Bague A", "slot": "INVTYPE_FINGER", "class": 4, "subclass": 0, "worn_slot": 11,
     "lines": ["+6 Intelligence"]},
    {"id": 7002, "name": "Bague B", "slot": "INVTYPE_FINGER", "class": 4, "subclass": 0, "worn_slot": 12,
     "lines": ["+9 Esprit", "Équipé : Rend 3 points de mana toutes les 5 sec."]},
]
UNKNOWN = {"id": 9623, "name": "Robe de Civinad", "slot": "INVTYPE_ROBE", "quality": 2, "class": 4, "subclass": 1,
           "req_level": 30, "bound": True, "vendor": 1800, "lines": ["Lié", "Torse", "Tissu", "+9 Intelligence"]}


def test_tooltip_lines_become_stats():
    stats, effects = gearcompare.piece_stats(BURNING["lines"])
    assert stats == {"Résistance Feu": 10, "Résistance Ombre": 10, "Toucher des sorts (%)": 1} and effects == []
    stats, _ = gearcompare.piece_stats(MORDRESH["lines"])
    assert stats == {"Esprit": 5, "Dégâts Ombre": 16}
    assert gearcompare.line_stats("Équipé : Augmente les dégâts et les soins prodigués par les sorts et effets "
                                  "magiques de 12 au maximum.") == {"Dégâts et soins des sorts": 12}
    assert gearcompare.line_stats("Armure : 120") == {"Armure": 120}
    assert gearcompare.line_stats("(21,6 dégâts par seconde)") == {"DPS de l'arme": 21.6}
    assert gearcompare.line_stats("+15 à toutes les résistances")["Résistance Arcanes"] == 15
    # Effet qu'on ne sait pas chiffrer : gardé tel quel.
    stats, effects = gearcompare.piece_stats(["Utiliser : Vous rend invisible pendant 10 sec."])
    assert stats == {} and effects == ["Utiliser : Vous rend invisible pendant 10 sec."]
    # Rien dans l'infobulle : les stats de C_Item.GetItemStats.
    assert gearcompare.piece_stats([], {"ITEM_MOD_SPIRIT_SHORT": 5})[0] == {"Esprit": 5}


def _base(tmp_path):
    from wowplanner.auctions import ItemRecord, PricePoint
    from wowplanner.db import Database

    db = Database(tmp_path / "t.db")
    now = int(time.time()) // 3600 * 3600
    db.upsert_ah_items([
        ItemRecord(7777, "Anneau de l'aigle", "UNCOMMON", 4, "Armure", 0, "Divers", 50, 45, 2500, False),
        ItemRecord(2589, "Étoffe de lin", "COMMON", 7, "Artisanat", 5, "Tissu", 5, 0, 13, True),
        ItemRecord(2244, "", "EPIC", 2, "Arme", 7, "Épée", 63, 58, 30000, False),
        ItemRecord(4306, "Étoffe de soie", "COMMON", 7, "Artisanat", 5, "Tissu", 25, 0, 150, True),
    ])
    db.store_ah_snapshot(now, {7777: PricePoint(40000, 45000, 3, 2), 2589: PricePoint(30, 35, 200, 5),
                               2244: PricePoint(900000, 950000, 1, 1), 4306: PricePoint(1200, 1300, 80, 6)})
    db.conn.execute("INSERT INTO characters (user_id, name, wow_class, race, created_at, level) "
                    "VALUES (77, 'Ombrelune', 'pretre', 'humain', 0, 59)")
    db.conn.commit()
    priest = db.get_characters(77)[0]
    return db, now, priest


def _store(db, priest, now, bank=True):
    db.store_game_character(priest.id, level=59, money=5000, updated_at=now - 60,
                            bags={18000: 1, 7777: 1, 9623: 1, 2244: 1, 2589: 20, 4306: 3}, bank=None, bank_at=None,
                            professions=None, recipe_ids=None)
    burning = {**BURNING, "trade_until": now + 5400}
    raw = {"ts": now - 60, "worn": [MORDRESH, *WORN_RINGS], "bags": [burning, RING, UNKNOWN],
           "bank": [] if bank else None}
    db.store_game_gear(priest.id, parse_gear(raw), now - 30 if bank else None)


def test_inventory_equipment_category(tmp_path):
    """Cas du prêtre Ombre : le Crâne des ténèbres ardentes face au Crâne sans vie de Mordresh porté."""
    db, now, priest = _base(tmp_path)
    _store(db, priest, now)
    ctx = assistant.Context(db, 77, None, 2034, ZoneInfo("Europe/Paris"), now=now)
    out = assistant.inventory(ctx, {"perso": "Ombrelune", "categorie": "equipement"})
    assert out["categorie"] == "equipement" and "addon" in out["equipement_porte"]
    pieces = {p["nom"]: p for p in out["objets"]}
    skull = pieces["Crâne des ténèbres ardentes"]
    assert skull["ou"] == "sacs" and skull["qualite"] == "RARE" and skull["emplacement"] == "Tenu en main gauche"
    assert skull["niveau_requis"] == 57 and skull["liee"] is True and skull["portable"] is True
    assert skull["marchand"] == "2 po 19 pa 36 pc" and "prix_hdv" not in skull  # liée : pas d'HdV
    assert skull["echangeable_jusqua"]  # encore échangeable (heure absolue)
    assert "+10 Résistance au Feu" in skull["effets"] and "Lié" not in skull["effets"]
    (cmp,) = skull["comparaison"]
    assert cmp["face_a"] == "Crâne sans vie de Mordresh" and cmp["emplacement"] == SLOT("OFF_HAND")
    assert {g["stat"]: g["ecart"] for g in cmp["ecarts"]} == {
        "Résistance Feu": 10, "Résistance Ombre": 10, "Toucher des sorts (%)": 1, "Esprit": -5, "Dégâts Ombre": -16}
    # Bague non liée : prix HdV, comparée aux deux bagues portées.
    ring = pieces["Anneau de l'aigle"]
    assert ring["liee"] is False and ring["prix_hdv"] == "4 po" and ring["emplacement"] == "Doigt"
    a, b = ring["comparaison"]
    assert (a["face_a"], b["face_a"]) == ("Bague A", "Bague B")
    assert {g["stat"]: g["ecart"] for g in a["ecarts"]} == {"Intelligence": 2, "Esprit": 7}
    assert {g["stat"]: g["ecart"] for g in b["ecarts"]} == {"Intelligence": 8, "Esprit": -2, "Mana / 5 s": -3}
    # Hors catalogue : nom et stats lus en jeu ; tissu portable par un prêtre.
    robe = pieces["Robe de Civinad"]
    assert robe["type"] == "Tissu" and robe["effets"] == ["+9 Intelligence"] and robe["portable"] is True
    assert robe["comparaison"][0]["note"].startswith("emplacement vide")
    # Pièce sans fiche lue en jeu (2244 : catalogue sans nom) : ce que dit le catalogue.
    assert any(p["id"] == 2244 and "pas de fiche" in p["note"] for p in out["objets"])


def SLOT(key):
    return gearcompare.slot_label(key)


def test_inventory_default_unchanged_and_pagination(tmp_path):
    db, now, priest = _base(tmp_path)
    _store(db, priest, now)
    ctx = assistant.Context(db, 77, None, 2034, ZoneInfo("Europe/Paris"), now=now)
    out = assistant.inventory(ctx, {"perso": "Ombrelune"})
    assert "decalage" not in out and "categorie" not in out and out["objets_non_montres"] == 0
    names = [x.get("nom") for x in out["objets"]]
    # Hors catalogue : nom lu en jeu au lieu d'« objet inconnu du catalogue » ; 2244 sans nom au catalogue aussi.
    assert "Robe de Civinad" in names and "Crâne des ténèbres ardentes" in names
    assert not any(x.get("note") == "objet inconnu du catalogue" for x in out["objets"])
    # Pagination jusqu'au dernier objet.
    seen, offset = [], 0
    while True:
        page = assistant.inventory(ctx, {"perso": "Ombrelune", "limite": 2, "decalage": offset})
        seen += [x["id"] for x in page["objets"]]
        if "decalage_suivant" not in page:
            assert page["objets_non_montres"] == 0
            break
        offset = page["decalage_suivant"]
    assert sorted(seen) == sorted([18000, 7777, 9623, 2244, 2589, 4306]) and len(seen) == 6
    # Filtre artisanat.
    crafts = assistant.inventory(ctx, {"perso": "Ombrelune", "categorie": "artisanat"})
    assert {x["id"] for x in crafts["objets"]} == {2589, 4306}
    with pytest.raises(assistant.ToolError):
        assistant.inventory(ctx, {"perso": "Ombrelune", "categorie": "bijoux"})


def test_old_addon_sync_and_kept_bank(tmp_path):
    """Une synchro d'un ancien addon (sans "gear") ne touche pas à l'équipement ; une synchro sans banque garde
    les pièces de la banque déjà connues."""
    (old,) = parse_inventory({"characters": [{"name": "Ombrelune", "bags": {"2589": 3}}]})
    assert old.gear is None
    db, now, priest = _base(tmp_path)
    db.store_game_gear(priest.id, parse_gear({"ts": now - 100, "worn": [], "bags": [], "bank": [RING]}), now - 100)
    db.store_game_gear(priest.id, parse_gear({"ts": now, "worn": [MORDRESH], "bags": [BURNING]}))
    read_at, bank_at, data = db.game_gear(priest.id)
    assert read_at == now and bank_at == now - 100 and [p["id"] for p in data["bank"]] == [7777]
    assert data["worn"][0]["slot"] == "HOLDABLE" and data["bags"][0]["name"] == BURNING["name"]
    # Équipement demandé sans fiche reçue : avertissement, pièces du catalogue seulement.
    db.store_game_character(priest.id, level=59, money=1, updated_at=now, bags={7777: 1}, bank=None, bank_at=None,
                            professions=None, recipe_ids=None)
    db.conn.execute("DELETE FROM game_gear")
    ctx = assistant.Context(db, 77, None, 2034, ZoneInfo("Europe/Paris"), now=now)
    out = assistant.inventory(ctx, {"perso": "Ombrelune", "categorie": "equipement"})
    assert "avertissement" in out and out["objets"][0]["id"] == 7777


# Infobulle simulée dans le jeu : un crâne dans le sac 0, une bague portée, un objet pas encore chargé.
GEAR_API = r"""
BIND_TRADE_TIME_REMAINING = "Vous pouvez échanger cet objet avec les autres joueurs ayant pu le ramasser pendant les %s suivantes."
ITEM_SOULBOUND = "Lié"
BAGS[0][4] = { 18000, 1 }
BAGS[1][2] = { 9999, 1 }
LOADED = { [18000] = true, [7001] = true }
local link = function(id) return "|cff0070dd|Hitem:" .. id .. "::::::::59:::::|h[x]|h|r" end
local getInfo = C_Container.GetContainerItemInfo
C_Container.GetContainerItemInfo = function(bag, slot)
  local info = getInfo(bag, slot)
  if info and (info.itemID == 18000 or info.itemID == 9999) then
    info.hyperlink = link(info.itemID); info.isBound = info.itemID == 18000
  end
  return info
end
function GetItemInfoInstant(l)
  local id = tonumber(tostring(l):match("item:(%d+)"))
  if id == 18000 or id == 9999 then return id, "Armure", "Divers", "INVTYPE_HOLDABLE", 0, 4, 0 end
  if id == 7001 then return id, "Armure", "Divers", "INVTYPE_FINGER", 0, 4, 0 end
  return id, "Artisanat", "Tissu", "", 0, 7, 5
end
local oldInfo = GetItemInfo
function GetItemInfo(l)
  local id = tonumber(tostring(l):match("item:(%d+)"))
  if id == 18000 then return "Crâne des ténèbres ardentes", l, 3, 62, 57, "Armure", "Divers", 1, "INVTYPE_HOLDABLE", 0, 21936 end
  if id == 7001 then return "Bague A", l, 2, 50, 45, "Armure", "Divers", 1, "INVTYPE_FINGER", 0, 900 end
  if id == 9999 then return nil end  -- pas encore chargé
  return oldInfo(l)
end
TIPS = {
  [18000] = { "Crâne des ténèbres ardentes", "Lié", "Tenu en main gauche", "+10 Résistance au Feu",
    "Équipé : Augmente de 1% vos chances de toucher avec les sorts.",
    "Vous pouvez échanger cet objet avec les autres joueurs ayant pu le ramasser pendant les 1 heure 30 minutes suivantes." },
  [7001] = { "Bague A", "Lié", "Doigt", "|cff00ff00+6 Intelligence|r" },
}
local function tip(id)
  local lines = {}
  for _, text in ipairs(TIPS[id] or {}) do lines[#lines + 1] = { leftText = text } end
  return { lines = lines }
end
C_TooltipInfo = {
  GetBagItem = function(bag, slot) local x = BAGS[bag][slot] return tip(x[1]) end,
  GetInventoryItem = function(unit, slot) if slot == 11 then return tip(7001) end end,
}
function GetInventoryItemLink(unit, slot) if slot == 11 then return link(7001) end end
AFTER = {}
C_Timer = { After = function(delay, fn)  -- seulement les relectures de l'équipement
  if debug.traceback():find("retryPending") then AFTER[#AFTER + 1] = fn end
end }
"""


def test_addon_reads_gear_tooltips():
    lua = run_addon(None, GEAR_API)
    g = lua.globals()
    g.fire("ADDON_LOADED", "WowPlanner")
    g.fire("PLAYER_LOGIN")
    me = next(iter(g.WowPlannerDB.chars.values()))
    gear = lua_to_python(me.gear)
    bags = list(gear["bags"].values())
    (skull,) = bags  # l'objet pas encore chargé n'est pas noté vide
    assert skull["n"] == "Crâne des ténèbres ardentes" and skull["l"] == "INVTYPE_HOLDABLE" and skull["b"] is True
    assert skull["v"] == 21936 and skull["r"] == 57 and skull["i"] == 62 and skull["c"] == 4
    assert skull["tu"] == 1795000000 + 5400  # fin d'échange en heure absolue
    lines = list(skull["t"].values())
    assert "+10 Résistance au Feu" in lines and not any("échanger" in t for t in lines)
    assert skull["k"].startswith("|cff0070dd|Hitem:18000:")
    (ring,) = gear["worn"].values()
    assert ring["s"] == 11 and list(ring["t"].values())[-1] == "+6 Intelligence" and ring["b"] is True
    assert len(g.AFTER) == 1  # relecture prévue pour l'objet pas encore chargé
    # Chargé entre-temps : la relecture le note.
    lua.execute('TIPS[9999] = { "Crâne neuf", "Tenu en main gauche", "+3 Esprit" }; '
                'local o = GetItemInfo; function GetItemInfo(l) if tostring(l):find("item:9999") then '
                'return "Crâne neuf", l, 2, 40, 35 end return o(l) end')
    g.AFTER[1]()
    names = {e["n"] for e in lua_to_python(next(iter(g.WowPlannerDB.chars.values())).gear)["bags"].values()}
    assert names == {"Crâne des ténèbres ardentes", "Crâne neuf"}
    assert g.NS.tradeSeconds("Vous pouvez échanger cet objet avec les autres joueurs ayant pu le ramasser pendant les "
                             "45 min suivantes.") == 2700

    # Le client l'envoie, le site le lit.
    payload = client.gear_payload(lua_to_python(next(iter(g.WowPlannerDB.chars.values())).gear))
    assert payload["bank"] is None and {p["name"] for p in payload["bags"]} == names
    parsed = parse_gear(payload)
    skull = next(p for p in parsed["bags"] if p["id"] == 18000)
    assert skull["slot"] == "HOLDABLE" and skull["bound"] and skull["trade_until"] == 1795000000 + 5400
    assert skull["vendor"] == 21936 and parsed["worn"][0]["worn_slot"] == 11
