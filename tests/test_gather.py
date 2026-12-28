"""Points de récolte (Gather.lua) : relevé à la cueillette, au minage ou à l'ouverture d'un coffre, fusion des points
proches, affichage sur la carte du monde et sur la minimap, options."""
from __future__ import annotations

import asyncio
import math
import time

import pytest

from test_addon import client, run_addon
from wowplanner.addon import hash_token
from wowplanner.db import Database

# Carte 1429 (Forêt d'Elwynn) de 4 000 × 2 000 mètres ; joueur au milieu. Les cadres gardent leur position (SetPoint).
MAP_API = r"""
local base = mock
function mock(kind, name)
  local o = base(kind, name)
  function o:SetPoint(...) self.point = { ... } end
  function o:SetChecked(v) self.checked = v end
  function o:GetChecked() return self.checked end
  return o
end
PX, PY, MAPID = 0.5, 0.5, 1429
C_Map = {
  GetBestMapForUnit = function() return MAPID end,
  GetPlayerMapPosition = function(map) return { x = PX, y = PY } end,
  GetMapWorldSize = function(map) return 4000, 2000 end,
}
SPELLS = { [2366] = "Cueillette", [2575] = "Minage", [3365] = "Ouverture" }
C_Spell = { GetSpellName = function(id) return SPELLS[id] end }
ROTATE, FACING = "0", 0
function GetCVar(name) if name == "rotateMinimap" then return ROTATE end end
function GetPlayerFacing() return FACING end
function IsIndoors() return false end
function IsShiftKeyDown() return true end
WorldMapFrame = CreateFrame("Frame", "WorldMapFrame")
WorldMapFrame.ScrollContainer = { Child = CreateFrame("Frame") }
SHOWN_MAP = 1429
function WorldMapFrame:GetMapID() return SHOWN_MAP end
function WorldMapFrame.ScrollContainer.Child:GetWidth() return 1000 end
function WorldMapFrame.ScrollContainer.Child:GetHeight() return 500 end
function WorldMapFrame.ScrollContainer.Child:GetScale() return 2 end
function tick_frames()  -- une image : les OnUpdate des cadres
  for _, f in ipairs(frames) do if f.kind == "Frame" and f.scripts.OnUpdate then f.scripts.OnUpdate(f, 1) end end
end
function gather(spell, target, cast, ok)
  fire("UNIT_SPELLCAST_SENT", "player", target, cast, spell)
  fire(ok and "UNIT_SPELLCAST_SUCCEEDED" or "UNIT_SPELLCAST_INTERRUPTED", "player", cast, spell)
end
"""


def shown(pool):
    return [p for p in pool.values() if p.shown]


def test_gathering_nodes_are_recorded_and_shown():
    lua = run_addon(None, MAP_API)
    g = lua.globals()
    g.fire("ADDON_LOADED", "WowPlanner")
    g.fire("PLAYER_LOGIN")

    g.gather(2366, "Feuillargent", "Cast-1", True)
    g.PX = 0.501  # 4 mètres plus loin : même point, compté deux fois
    g.gather(2366, "Feuillargent", "Cast-2", True)
    g.PX = 0.52  # 80 mètres : un autre point
    g.gather(2575, "Filon de cuivre", "Cast-3", True)
    g.gather(2575, "Filon d'étain", "Cast-4", False)  # interrompu : rien
    g.gather(3365, "Caisse de ravitaillement", "Cast-5", True)  # objet de quête : pas un coffre
    g.PX = 0.48
    g.gather(3365, "Coffre usé", "Cast-6", True)

    nodes = g.WowPlannerDB.nodes[1429]
    got = {(n.name, n.kind, n.n, n.x) for n in nodes.values()}
    assert got == {("Feuillargent", "herb", 2, 0.5), ("Filon de cuivre", "mine", 1, 0.52),
                   ("Coffre usé", "chest", 1, 0.48)}

    # Minimap (zoom 0 : 466 mètres de diamètre sur 140 pixels), joueur au milieu.
    g.PX = 0.5
    assert g.WowPlannerGatherMapToggle.checked
    # Les trois points sont à 0, 80 et 80 mètres : tous dans le cercle (rayon 233 m).
    count = lua.eval("function() local n = 0 for _, f in ipairs(frames) do "
                     "if rawget(f, 'node') and f.shown and f.point[2] == Minimap then n = n + 1 end end "
                     "return n end")
    g.fire("ZONE_CHANGED_NEW_AREA")
    assert count() == 3
    mine = lua.eval("function() for _, f in ipairs(frames) do if rawget(f, 'node') and f.shown "
                    "and f.point[2] == Minimap and f.node.name == 'Filon de cuivre' then return f end end end")()
    per_yard = 140 / (466 + 2 / 3)
    assert math.isclose(mine.point[4], 80 * per_yard, rel_tol=1e-6) and abs(mine.point[5]) < 1e-9
    # Minimap qui tourne, joueur tourné vers l'est (facing = -pi/2) : le filon, à l'est, passe en haut.
    g.ROTATE, g.FACING = "1", -math.pi / 2
    g.fire("ZONE_CHANGED_NEW_AREA")
    assert abs(mine.point[4]) < 1e-6 and math.isclose(mine.point[5], 80 * per_yard, rel_tol=1e-6)

    # Carte du monde : positions sur le canevas (1 000 × 500), masquer les herbes.
    world = lua.eval("function() local out = {} for _, f in ipairs(frames) do "
                     "if rawget(f, 'node') and f.shown and f.point[2] == WorldMapFrame.ScrollContainer.Child "
                     "then out[#out + 1] = f end end return out end")
    g.tick_frames()
    pins = list(world().values())
    assert len(pins) == 3
    herb = next(p for p in pins if p.node.name == "Feuillargent")
    assert herb.point[4] == 500 and herb.point[5] == -250

    g.SlashCmdList.WOWPLANNER("recolte herbes")
    g.tick_frames()
    assert {p.node.name for p in world().values()} == {"Filon de cuivre", "Coffre usé"}

    # Case « Récolte » de la carte du monde : tout masquer, puis réafficher.
    box = g.WowPlannerGatherMapToggle
    box.checked = False
    box.scripts.OnClick(box)
    g.tick_frames()
    assert len(world()) == 0 and g.WowPlannerDB.settings.gatherMap is False
    g.SlashCmdList.WOWPLANNER("récolte carte")
    assert box.checked is True and g.WowPlannerDB.settings.gatherMap is True

    # Maj + clic droit sur un point de la carte : oublié.
    g.tick_frames()
    chest = next(p for p in world().values() if p.node.name == "Coffre usé")
    chest.scripts.OnMouseUp(chest, "RightButton")
    assert {n.name for n in g.WowPlannerDB.nodes[1429].values()} == {"Feuillargent", "Filon de cuivre"}

    g.SlashCmdList.WOWPLANNER("recolte test")  # diagnostic de la carte du monde
    assert "points de cette carte : 2, affichés 1" in " | ".join(g.printed.values())  # herbes masquées
    g.SlashCmdList.WOWPLANNER("recolte")
    text = " | ".join(g.printed.values())
    assert "2 points de récolte notés : 1 herbes (masqués), 1 minerais, 0 coffres" in text


def test_guild_nodes_from_the_site_are_shown_in_game():
    data = ('WowPlannerData = { ts = 1, generated = 1, items = {}, nodes = {[1429]={{0.5000,0.5000,"Feuillargent","h"},'
            '{0.6000,0.5000,"Pacifique","h"},{0.4000,0.5000,"Filon de fer","m"}}} }')
    lua = run_addon(None, MAP_API, data)
    g = lua.globals()
    g.fire("ADDON_LOADED", "WowPlanner")
    g.fire("PLAYER_LOGIN")
    g.gather(2366, "Feuillargent", "Cast-1", True)  # le même point que celui de la guilde : affiché une fois
    g.tick_frames()
    world = lua.eval("function() local out = {} for _, f in ipairs(frames) do if rawget(f, 'node') and f.shown "
                     "and f.point[2] == WorldMapFrame.ScrollContainer.Child then out[#out + 1] = f end end return out end")
    pins = {(p.node.name, bool(p.node.guild)) for p in world().values()}
    assert pins == {("Feuillargent", False), ("Pacifique", True), ("Filon de fer", True)}
    # Maj + clic droit sur un point de la guilde : masqué pour ce compte seulement.
    iron = next(p for p in world().values() if p.node.name == "Filon de fer")
    iron.scripts.OnMouseUp(iron, "RightButton")
    g.tick_frames()
    assert {p.node.name for p in world().values()} == {"Feuillargent", "Pacifique"}
    # Points de la guilde masqués d'un coup.
    g.SlashCmdList.WOWPLANNER("recolte guilde")
    g.tick_frames()
    assert {p.node.name for p in world().values()} == {"Feuillargent"}


def test_site_shares_gathering_nodes(tmp_path, monkeypatch):
    aiohttp = pytest.importorskip("aiohttp")
    from wowplanner import gather, webgather
    from wowplanner.web import WebSite

    elwynn = {1429: {"name": "Forêt d'Elwynn", "w": 1002, "h": 668, "yards": [3470.8, 2314.6], "continent": "Royaumes de l'Est"}}
    monkeypatch.setattr(gather, "zones", lambda: elwynn)
    monkeypatch.setattr(webgather, "zones", lambda: elwynn)

    db = Database(tmp_path / "t.db")
    site = WebSite(db, lambda: 1)
    uid, now = 77, int(time.time())
    db.conn.execute(
        "INSERT INTO characters (user_id, name, wow_class, race, created_at) VALUES (?, 'Elwyn', 'mage', 'humain', 0)",
        (uid,))
    # Objets récoltés (icônes de la carte) : la plante porte le nom du point, le filon donne son minerai.
    db.conn.executemany("INSERT INTO ah_items (id, name, search, quality) VALUES (?, ?, 'x', 'COMMON')",
                        [(765, "Feuillargent"), (2770, "Minerai de cuivre")])
    db.conn.executemany("INSERT INTO item_icons (item_id, url) VALUES (?, ?)",
                        [(765, "https://render.worldofwarcraft.com/forever-eu/icons/56/inv_misc_herb_10.jpg"),
                         (2770, "https://render.worldofwarcraft.com/eu/icons/56/inv_ore_copper_01.jpg")])
    db.conn.commit()
    token = "wp_test"
    db.set_addon_token(uid, hash_token(token), now)
    # Ce que le jeu enregistre (WowPlannerDB.nodes), relu par le client.
    saved = {"WowPlannerDB": {"chars": {"Elwyn - Forever": {"name": "Elwyn", "bags": {}}}, "nodes": {
        1429: [{"x": 0.5, "y": 0.5, "name": "Feuillargent", "kind": "herb", "n": 2, "t": now - 100},
               {"x": 0.52, "y": 0.5, "name": "Filon de cuivre", "kind": "mine", "n": 1, "t": now - 50}],
        1437: {1: {"x": 0.3, "y": 0.7, "name": "Feuillargent", "kind": "herb", "n": 1, "t": now - 10}}},
        "gatherLoot": {"Feuillargent": {"n": 20, "kind": "herb", "items": {
            765: {"q": 50, "h": 20, "name": "Feuillargent"}, 2452: {"q": 3, "h": 3, "name": "Chardonnerette"}}}}}}
    payload = client.inventory_payload(saved)
    assert len(payload["nodes"]) == 3 and payload["nodes"][0]["map"] in (1429, 1437)
    other = [{"map": 1429, "x": 0.5005, "y": 0.5, "name": "Feuillargent", "kind": "herb", "t": now},  # même point
             {"map": 1429, "x": 0.9, "y": 0.9, "name": "Coffre usé", "kind": "chest", "t": now},
             {"map": 1429, "x": 1.5, "y": 0.9, "name": "Hors carte", "kind": "herb", "t": now},     # ignoré
             {"map": 1429, "x": 0.1, "y": 0.1, "name": "Autre", "kind": "poisson", "t": now}]     # ignoré
    got = {}

    async def scenario():
        await site.start("127.0.0.1", 0)
        port = next(iter(site._runner.sites))._server.sockets[0].getsockname()[1]
        base, auth = f"http://127.0.0.1:{port}", {"Authorization": f"Bearer {token}"}
        chars = [{"name": "Elwyn", "bags": {}}]
        async with aiohttp.ClientSession() as s:
            for key, nodes in (("first", payload["nodes"]), ("second", other)):
                extra = {"gather_loot": payload["gather_loot"]} if key == "first" else {}
                async with s.post(base + "/api/addon/inventaire", headers=auth,
                                  json={"characters": chars, "nodes": nodes, **extra}) as r:
                    got[key] = await r.json()
            async with s.get(base + "/api/addon/data", headers=auth) as r:
                got["data"] = await r.text()
            for key, path in (("page", "/recolte?r=Feuillargent&periode=tout"), ("zone", "/recolte/zone/1429?r=Feuillargent")):
                async with s.get(base + path) as r:
                    got[key] = (r.status, await r.text())
        await site.stop()

    asyncio.run(scenario())
    assert got["first"]["nodes"] == {"received": 3, "new": 3}
    assert got["first"]["gather_loot"] == {"received": 1, "changed": 1}
    # Butin des récoltes sur la page : 2,5 Feuillargent par récolte, Chardonnerette sur 15 % des récoltes.
    assert "Butin par récolte" in got["page"][1] and "Feuillargent × 2.5" in got["page"][1]
    assert "objet n° 2452 <b>15 %</b>" in got["page"][1]
    # Tri par colonne sur les deux tableaux (zones, butin) ; valeur triée en cuivre, date en heure exacte.
    assert got["page"][1].count('class="ah-table sortable"') == 2 and "table.sortable" in got["page"][1]
    assert got["second"]["nodes"] == {"received": 2, "new": 1}
    rows = {(r["map"], r["name"]): r for r in db.gather_nodes()}
    assert rows[(1429, "Feuillargent")]["hits"] == 2 and len(rows) == 4
    assert ('nodes = {[1429]={{0.9000,0.9000,"Coffre usé","c"},{0.5000,0.5000,"Feuillargent","h"},'
            '{0.5200,0.5000,"Filon de cuivre","m"}},[1437]={{0.3000,0.7000,"Feuillargent","h"}}},') in got["data"]
    status, page = got["page"]
    # Sans connexion Discord configurée, les pages des membres sont ouvertes.
    assert status == 200 and "/recolte/zone/1429" in page and "/recolte/zone/1437" in page and "Forêt d&#x27;Elwynn" in page
    status, zone = got["zone"]
    # Icônes : Feuillargent en avant, le filon (icône du minerai) estompé, le coffre (sans icône) en point estompé.
    assert status == 200 and zone.count('class="pin"') == 1 and zone.count('class="pin dim"') == 1
    assert zone.count('class="dot dim"') == 1 and 'class="dot"' not in zone
    assert "https://render.worldofwarcraft.com/eu/icons/56/inv_misc_herb_10.jpg" in zone  # CDN principal
    assert "inv_ore_copper_01.jpg" in zone and "inv_misc_herb_10.jpg" in page
    assert "/static/zones/1429.webp" in zone
    db.close()


def test_world_pins_sit_between_map_layers_and_game_pins():
    # Fond de la carte dans un sous-cadre de niveau 50, flèche du joueur (cadre « pin » de la carte) au niveau 300.
    extra = MAP_API + r"""
local canvas = WorldMapFrame.ScrollContainer.Child
function canvas:GetFrameLevel() return 3 end
local layer = { GetFrameLevel = function() return 50 end }
local player = { pinTemplate = "GroupMembersPinTemplate", GetFrameLevel = function() return 300 end }
function canvas:GetChildren() return layer, player end
LEVELS = {}
local base = mock
function mock(kind, name)
  local o = base(kind, name)
  function o:SetFrameLevel(l) LEVELS[#LEVELS + 1] = l end
  return o
end
"""
    lua = run_addon(None, extra)
    g = lua.globals()
    g.fire("ADDON_LOADED", "WowPlanner")
    g.fire("PLAYER_LOGIN")
    g.gather(2366, "Feuillargent", "Cast-1", True)
    g.LEVELS = lua.table()
    g.tick_frames()
    assert 299 in list(g.LEVELS.values())  # au-dessus du fond (50), sous la flèche du joueur (300)


LOOT_API = r"""
LOOT = {}
function GetNumLootItems() return #LOOT end
function GetLootSlotLink(i) return "|cffffffff|Hitem:" .. LOOT[i][1] .. ":0|h[" .. LOOT[i][2] .. "]|h|r" end
function GetLootSlotInfo(i) return "icone", LOOT[i][2], LOOT[i][3] end
-- Messages du jeu (français) ; horloge réglable (NOW) et une seconde de jeu à la fois (advance).
LOOT_ITEM_SELF, LOOT_ITEM_SELF_MULTIPLE = "Vous recevez le butin : %s.", "Vous recevez le butin : %sx%d."
LOOT_ITEM_PUSHED_SELF, LOOT_ITEM_CREATED_SELF = "Vous recevez l'objet : %s.", "Vous créez : %s."
YOU_LOOT_MONEY, LOOT_MONEY_SPLIT = "Vous ramassez %s", "Votre part du butin est de %s."
GOLD_AMOUNT, SILVER_AMOUNT, COPPER_AMOUNT = "%d Or", "%d Argent", "%d Cuivre"
NOW = 1795000000
function time() return NOW end
function advance(seconds) for _ = 1, seconds do NOW = NOW + 1; NS.farmTick() end end
function link(id, name) return "|cffffffff|Hitem:" .. id .. ":0|h[" .. name .. "]|h|r" end
function loot_message(id, name, n)
  local text = n > 1 and LOOT_ITEM_SELF_MULTIPLE:format(link(id, name), n) or LOOT_ITEM_SELF:format(link(id, name))
  fire("CHAT_MSG_LOOT", text)
end
function loot_gather(cast, items)
  gather(2366, "Mage royal", cast, true)
  LOOT = items
  fire("LOOT_READY")
  fire("LOOT_OPENED")  -- le même butin : lu une seule fois
  for _, x in ipairs(items) do loot_message(x[1], x[2], x[3]) end  -- puis le jeu les met dans les sacs
  LOOT = {}
end
"""


def test_rare_components_and_session_value():
    # Mage royal à 1 pa à l'HdV, Chardonnerette à 5 pa ; 4 récoltes en 10 minutes, Chardonnerette sur 1 sur 4.
    data = "WowPlannerData = { ts = 1, generated = 1, items = { [785]={100,120,5}, [2452]={500,600,1} } }"
    lua = run_addon(None, MAP_API + LOOT_API, data)
    g = lua.globals()
    g.fire("ADDON_LOADED", "WowPlanner")
    g.fire("PLAYER_LOGIN")
    mage = lambda n: [785, "Mage royal", n]  # noqa: E731
    thistle = [2452, "Chardonnerette", 1]
    for i, items in enumerate(([mage(2)], [mage(3), thistle], [mage(2)], [mage(1)])):
        g.PX = 0.1 + i * 0.1  # quatre points différents
        g.loot_gather(f"Cast-{i}", lua.table_from([lua.table_from(x) for x in items]))
        g.advance(150)  # 4 récoltes en 10 minutes
    stats = g.WowPlannerDB.gatherLoot["Mage royal"]
    assert stats.n == 4 and stats["items"][785].q == 8 and stats["items"][2452].h == 1

    rates = g.NS.gatherRates("Mage royal")
    main, rare = rates.list[1], rates.list[2]
    assert main[2] == "Mage royal" and main[3] == 2 and main[5]  # 2 par récolte, récolte principale
    assert rare[2] == "Chardonnerette" and rare[4] == 0.25 and not rare[5]  # 25 %

    # Chaque récolte est datée (pour les moyennes par période du site), avec sa carte ; les totaux d'avant sont figés.
    log = g.WowPlannerDB.gatherLog
    assert len(log) == 4 and log[1].t == 1795000000 and log[4].t == 1795000450 and log[2].i[2452] == 1
    assert log[1].n == "Mage royal" and log[1].k == "herb" and log[1].m == 1429
    assert len(g.WowPlannerDB.gatherLootLegacy) == 0  # rien avant cette version
    report = g.NS.gatherSessionReport()
    # 8 Mage royal × 100 + 1 Chardonnerette × 500 = 1 300, moins 5 % = 1 235 ; 4 points ; 7 410 par heure.
    assert report.nodes == 4 and report.quantity == 9 and report.value == 1235
    assert report.perNode == 308 and report.perHour == 7410 and report.running
    # La fenêtre Récolte s'ouvre avec la session et les taux (sans erreur), montants en po/pa/pc.
    lua.execute("""
      TEXTS = {}
      local create = CreateFrame
      CreateFrame = function(...)
        local f = create(...)
        local make = f.CreateFontString
        f.CreateFontString = function(self, ...)
          local fs = make(self, ...)
          TEXTS[#TEXTS + 1] = fs
          return fs
        end
        return f
      end
    """)
    g.SlashCmdList.WOWPLANNER("")
    tabs = {b.tab.key: b for b in g.WowPlannerTabs.buttons.values()}
    tabs["recolte"].scripts.OnClick(tabs["recolte"])
    assert g.WowPlannerGatherWindow.shown
    shown = "\n".join(str(t.label) for t in g.TEXTS.values() if t.label)
    assert "12pa 35pc" in shown and "74pa 10pc" in shown and "1235c" not in shown
    g.NS.stopGatherSession()
    report = g.NS.gatherSessionReport()  # la dernière session terminée
    assert not report.running and report.nodes == 4
    g.NS.resetGatherSession()
    assert g.NS.gatherSessionReport().nodes == 0 and g.NS.gatherSessionReport().running

