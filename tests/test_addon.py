"""Addon WoW (Lua, exécuté avec lupa en simulant l'API du jeu), client local (lecture des SavedVariables, Data.lua) et
API du site (/api/addon/…)."""
import asyncio
import json
import sys
import time
from pathlib import Path

import pytest

from wowplanner.addon import hash_token, match_recipes, parse_inventory, profession_key, GameRecipe

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "client"))
import wowplanner_client as client  # noqa: E402

ADDON = ROOT / "addon" / "WowPlanner"

# Simulation minimale de l'API du jeu : 2 sacs, la banque, un métier ouvert, l'enchantement, l'infobulle.
WOW_API = r"""
NUM_BAG_SLOTS, NUM_BANKBAGSLOTS, BANK_CONTAINER = 4, 6, -1
printed = {}
DEFAULT_CHAT_FRAME = { AddMessage = function(self, text) printed[#printed + 1] = text end }
floor = math.floor
strlower, strtrim = string.lower, function(s) return (s:gsub("^%s+", ""):gsub("%s+$", "")) end
function select(n, ...) local t = { ... } return t[n] end
function date(fmt, t) return os.date(fmt, t) end
function time() return 1795000000 end
function GetCoinTextureString(c) return c .. "c" end
format, tinsert, unpack = string.format, table.insert, unpack or table.unpack
function strsplit(sep, text)
  local out = {}
  for part in (text .. sep):gmatch("(.-)" .. sep:gsub("%p", "%%%0")) do out[#out + 1] = part end
  return unpack(out)
end
clock = 1000
function GetTime() return clock end
BAGS = {
  [0] = { [1] = { 2589, 20 }, [2] = { 2589, 7 }, [3] = { 4306, 5 } },
  [1] = { [1] = { 2592, 3 } },
  [-1] = { [1] = { 4306, 40 } },
  [5] = { [2] = { 14047, 12 } },
}
C_Container = {
  GetContainerNumSlots = function(bag) return BAGS[bag] and 4 or 0 end,
  GetContainerItemInfo = function(bag, slot)
    local x = BAGS[bag] and BAGS[bag][slot]
    if x then return { itemID = x[1], stackCount = x[2], hyperlink = "|Hitem:" .. x[1] .. ":0|h" } end
  end,
}
VENDOR = { [2589] = 1300, [4306] = 300 }  -- prix marchand d'un exemplaire (11e valeur de GetItemInfo)
function GetItemInfo(id) return "objet", nil, nil, nil, nil, nil, nil, nil, nil, nil, VENDOR[id] end
function GetMoney() return 123456 end
function UnitLevel() return 42 end
function UnitName() return "Elwyn" end
function UnitClass() return "Mage", "MAGE" end
function GetRealmName() return "Forever" end
SKILLS = { { "Métiers", true }, { "Couture", false, false, 215 }, { "Secourisme", false, false, 150 },
  { "Armes", true }, { "Épées", false, false, 200 } }
function GetNumSkillLines() return #SKILLS end
function GetSkillLineInfo(i) local s = SKILLS[i] return s[1], s[2], s[3], s[4] end
TRADE = { { "Tissus", "header" }, { "Rouleau d'étoffe de lin", "easy", 2996 }, { "Chemise rouge", "optimal", 2575 } }
function GetTradeSkillLine() return "Couture", 215, 225 end
function GetNumTradeSkills() return #TRADE end
function GetTradeSkillInfo(i) return TRADE[i][1], TRADE[i][2] end
function GetTradeSkillItemLink(i) return TRADE[i][3] and ("|Hitem:" .. TRADE[i][3] .. ":0|h") end
function GetCraftDisplaySkillLine() return "Enchantement", 120, 150 end
function GetNumCrafts() return 1 end
function GetCraftInfo(i) return "Enchanter bracelets - Endurance", "", "medium" end
function GetCraftItemLink(i) return "|Henchant:7457|h" end
reloaded = false
function ReloadUI() reloaded = true end
SlashCmdList = {}

local function newTooltip(name)
  local t = { lines = {}, scripts = {}, name = name }
  function t:HookScript(event, fn) self.scripts[event] = fn end
  function t:AddDoubleLine(a, b) self.lines[#self.lines + 1] = a .. " = " .. b end
  function t:AddLine(a) self.lines[#self.lines + 1] = a end
  function t:GetItem() return "x", self.link end
  function t:GetOwner() return self.owner end
  return t
end
GameTooltip, ItemRefTooltip = newTooltip("GameTooltip"), newTooltip("ItemRefTooltip")

frames = {}
-- Cadre, texte ou texture de l'interface : les méthodes utiles sont simulées, les autres ne font rien.
function mock(kind, name)
  local o = { events = {}, scripts = {}, kind = kind, name = name, shown = true }
  function o:RegisterEvent(e) self.events[e] = true end
  function o:SetScript(event, fn) self.scripts[event] = fn; if event == "OnEvent" then self.handler = fn end end
  function o:Show() self.shown = true; if self.scripts.OnShow then self.scripts.OnShow(self) end end
  function o:Hide() self.shown = false end
  function o:IsShown() return self.shown end
  function o:SetText(t) self.label = t end
  function o:GetText() return self.label end
  function o:CreateFontString() return mock("FontString") end
  function o:CreateTexture() return mock("Texture") end
  function o:GetWidth() return 140 end
  function o:GetCenter() return 100, 100 end
  function o:GetEffectiveScale() return 1 end
  function o:Click() if self.scripts.OnClick then self.scripts.OnClick(self) end end
  return setmetatable(o, { __index = function() return function() end end })
end
function CreateFrame(kind, name)
  local f = mock(kind, name)
  frames[#frames + 1] = f
  if name then _G[name] = f end
  return f
end
UIParent, Minimap, UISpecialFrames = mock("Frame"), mock("Frame"), {}
function fire(event, ...) for _, f in ipairs(frames) do if f.events[event] then f.handler(f, event, ...) end end end

function hover(link, owner)
  GameTooltip.lines, GameTooltip.link, GameTooltip.owner = {}, link, owner
  GameTooltip.scripts.OnTooltipSetItem(GameTooltip)
  return GameTooltip.lines
end
function button(name, bag, slot)
  return { GetName = function() return name end, GetID = function() return slot end,
    GetParent = function() return { GetID = function() return bag end } end }
end
"""


def to_lua(value, indent=0) -> str:
    """Sérialise comme le jeu le fait pour les SavedVariables."""
    if isinstance(value, dict):
        pad = "\t" * (indent + 1)
        parts = []
        for k, v in value.items():
            key = f"[{k}]" if isinstance(k, (int, float)) else f'["{k}"]'
            parts.append(f"{pad}{key} = {to_lua(v, indent + 1)},")
        return "{\n" + "\n".join(parts) + "\n" + "\t" * indent + "}"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'
    return repr(value)


def lua_to_python(obj):
    if hasattr(obj, "items"):
        return {k: lua_to_python(v) for k, v in obj.items()}
    return obj


def toc_files() -> list[str]:
    lines = (ADDON / "WowPlanner.toc").read_text(encoding="utf-8").splitlines()
    return [line.strip() for line in lines if line.strip() and not line.startswith("#")]


def run_addon(prices: dict | None, extra: str = "", data: str | None = None):
    """Charge l'addon comme le jeu : les fichiers du .toc dans l'ordre, chacun avec (nom de l'addon, espace commun)."""
    lupa = pytest.importorskip("lupa")
    lua = lupa.LuaRuntime(unpack_returned_tuples=True)
    lua.execute(WOW_API + extra)
    if data is None:
        data = client.lua_prices(prices) if prices else (ADDON / "Data.lua").read_text(encoding="utf-8")
    namespace = lua.table()
    for name in toc_files():
        code = data if name == "Data.lua" else (ADDON / name).read_text(encoding="utf-8")
        chunk = lua.globals().load(code, "=" + name)
        assert chunk is not None, name
        chunk("WowPlanner", namespace)
    lua.globals().NS = namespace  # espace commun des fichiers de l'addon (ns), pour les tests
    return lua


def test_addon_lua_scans_and_tooltips():
    prices = {"ts": 1795000000 - 3600, "generated": 1795000000, "items": [[2589, 1200, 1500, 340], [4306, 900, 900, 0]]}
    lua = run_addon(prices)
    fire = lua.globals().fire
    fire("ADDON_LOADED", "WowPlanner")
    fire("PLAYER_LOGIN")
    fire("BANKFRAME_OPENED")
    fire("TRADE_SKILL_SHOW")
    fire("CRAFT_SHOW")
    g = lua.globals()

    # Infobulles : prix unitaire, pile survolée dans un sac, prix marchand à l'unité, bénéfice ou perte à l'HdV
    # (au plus bas, moins 5 %) par rapport au marchand, ventes ; pas de prix médian ; rien pour un objet sans prix.
    lines = list(g.hover("|Hitem:2589:0|h", g.button("ContainerFrame1Item2", 0, 1)).values())
    assert "l'unité" in lines[0] and lines[0].endswith("= 1200c") and lines[1].endswith("= 24000c")
    assert "Marchand (l'unité)" in lines[2] and lines[2].endswith("= 1300c")
    assert "Perte à l'HdV (les 20)" in lines[3] and lines[3].endswith("= -3200c")  # 22800 net - 26000 marchand
    assert lines[4].endswith("~340 / jour") and not any("médian" in line for line in lines)
    lines = list(g.hover("|Hitem:4306:0|h", g.button("BankFrameItem1", -1, 1)).values())
    assert lines[1].endswith("= 36000c")  # pile de 40
    assert "Bénéfice à l'HdV (les 40)" in lines[3] and lines[3].endswith("= +22200c")  # 34200 net - 12000
    lines = list(g.hover("|Hitem:4306:0|h", None).values())  # hors d'un sac : un exemplaire
    assert len(lines) == 3 and lines[2].endswith("= +555c")  # 855 net - 300
    assert len(g.hover("|Hitem:9999:0|h", None)) == 0
    g.SlashCmdList.WOWPLANNER("off")
    assert len(g.hover("|Hitem:2589:0|h", None)) == 0
    g.SlashCmdList.WOWPLANNER("on")
    g.SlashCmdList.WOWPLANNER("maj")
    assert g.reloaded
    g.SlashCmdList.WOWPLANNER("info")
    about = " | ".join(g.printed.values())
    assert "ideapub" in about and "Claude Code" in about and "MIT" in about
    assert "logo:0|t" in about  # petit logo devant chaque message

    # Ce que le jeu enregistre, relu par le client puis par le site.
    saved = "WowPlannerDB = " + to_lua(lua_to_python(g.WowPlannerDB)) + "\n"
    payload = client.inventory_payload(client.parse_lua_assignments(saved))
    (c,) = payload["characters"]
    assert c["name"] == "Elwyn" and c["level"] == 42 and c["money"] == 123456
    assert c["bags"] == {"2589": 27, "4306": 5, "2592": 3} and c["bank"] == {"4306": 40, "14047": 12}
    assert c["professions"] == {"Couture": 215, "Secourisme": 150, "Épées": 200}
    (game,) = parse_inventory(json.loads(json.dumps(payload)))
    assert game.professions == {"couture": 215, "secourisme": 150}  # les armes ne sont pas des métiers
    assert {r.item for r in game.recipes["couture"]} == {2996, 2575}
    assert game.recipes["enchantement"][0].spell == 7457


COMBAT_LOG_API = """
logging, instance, cvars = false, "none", { advancedCombatLogging = "0" }
ignored, dead = 0, false  -- demandes que le jeu ignore encore (chargement d'un donjon), mort ou fantôme
function LoggingCombat(on)
  if on ~= nil then if ignored > 0 then ignored = ignored - 1 else logging = on end end
  return logging
end
function UnitIsDeadOrGhost() return dead end
timers = {}
C_Timer = { After = function(delay, fn) timers[#timers + 1] = fn end }
function runTimers() local t = timers; timers = {}; for _, fn in ipairs(t) do fn() end return #t end
function IsInInstance() return instance ~= "none", instance end
function GetCVar(name) return cvars[name] end
function SetCVar(name, value) cvars[name] = value end
"""


def test_addon_combat_log_settings():
    """Réglages : journal de combat jamais touché par défaut, en donjon et raid seulement, tout le temps, journal
    avancé ; /wp reglages ne plante pas sans le menu Options du jeu."""
    lua = run_addon(None, COMBAT_LOG_API)
    g = lua.globals()
    fire, wp = g.fire, g.SlashCmdList.WOWPLANNER
    fire("ADDON_LOADED", "WowPlanner")
    fire("PLAYER_ENTERING_WORLD")
    while g.runTimers():  # lecture des sorts après la connexion (rien à lire ici)
        pass
    assert g.logging is False and g.WowPlannerDB.settings.combatLog == "off"
    g.logging = True  # /combatlog tapé à la main : l'addon n'y touche pas en mode « off »
    fire("ZONE_CHANGED_NEW_AREA")
    assert g.logging is True
    g.logging = False

    wp("journal donjons")
    assert g.WowPlannerDB.settings.combatLog == "instances" and g.logging is False  # en extérieur
    g.instance = "party"
    fire("ZONE_CHANGED_NEW_AREA")
    assert g.logging is True
    g.instance = "raid"
    fire("PLAYER_ENTERING_WORLD")
    assert g.logging is True
    g.instance = "none"
    fire("ZONE_CHANGED_NEW_AREA")
    assert g.logging is False  # sorti : arrêté

    # Forever ignore le journal quelques secondes après le chargement d'un donjon : l'addon réessaie.
    while g.runTimers():  # vérifications après les chargements précédents (dehors : rien à relancer)
        pass
    assert g.logging is False
    g.instance, g.ignored = "party", 3
    fire("PLAYER_ENTERING_WORLD")
    assert g.logging is False and len(g.timers) >= 1
    while g.runTimers():
        pass
    assert g.logging is True
    # Le jeu coupe le journal en silence peu après le chargement (Monastère écarlate) : l'addon le relance, après
    # quelques secondes ou au début du combat suivant.
    fire("PLAYER_ENTERING_WORLD")
    g.logging = False
    while g.runTimers():
        pass
    assert g.logging is True
    g.logging = False
    fire("PLAYER_REGEN_DISABLED")
    assert g.logging is True
    # Mort, fantôme qui revient depuis l'entrée : le journal reste ; ressuscité dehors : arrêté.
    g.dead, g.instance = True, "none"
    fire("ZONE_CHANGED_NEW_AREA")
    assert g.logging is True
    g.dead = False
    fire("PLAYER_UNGHOST")
    assert g.logging is False
    # Le jeu refuse pendant 30 s : abandon avec un message.
    g.instance, g.ignored = "party", 99
    fire("ZONE_CHANGED_NEW_AREA")
    while g.runTimers():
        pass
    assert g.logging is False and any("refusé" in line for line in g.printed.values())
    g.ignored, g.instance = 0, "none"

    wp("journal on")
    assert g.logging is True
    # En extérieur, le jeu coupe le journal à un changement de zone : relancé sans message.
    before = len(g.printed)
    g.logging = False
    fire("ZONE_CHANGED_NEW_AREA")
    assert g.logging is True and len(g.printed) == before
    wp("journal off")
    assert g.logging is False  # l'addon coupe ce qu'il avait lancé…
    g.logging = True
    fire("ZONE_CHANGED_NEW_AREA")
    assert g.logging is True  # … puis ne touche plus au journal

    wp("avance on")
    assert g.cvars.advancedCombatLogging == "1"
    wp("avance off")
    assert g.cvars.advancedCombatLogging == "0"
    wp("reglages")
    printed = " | ".join(g.printed.values())
    assert "journal de combat |cff7fff7factivé|r" in printed and "/wp journal on" in printed


def test_addon_tooltip_on_modern_client():
    """Client récent : plus de GetItemInfo (C_Item.GetItemInfo), boutons de sac sans nom qui donnent leur sac ;
    une API manquante ne casse pas l'infobulle (erreur gardée pour /wp)."""
    modern = """
C_Item = { GetItemInfo = GetItemInfo }
GetItemInfo = nil
function modernButton(bag, slot)
  return { GetName = function() return nil end, GetID = function() return slot end, GetBagID = function() return bag end }
end
"""
    prices = {"ts": 1795000000 - 3600, "generated": 1795000000, "items": [[2589, 1200, 1500, 340]]}
    lua = run_addon(prices, modern)
    g = lua.globals()
    g.fire("ADDON_LOADED", "WowPlanner")
    g.fire("PLAYER_LOGIN")
    lines = list(g.hover("|Hitem:2589:0|h", g.modernButton(0, 1)).values())  # pile de 20 dans le sac à dos
    assert lines[1].endswith("= 24000c") and "Marchand (l'unité)" in lines[2]
    assert "Perte à l'HdV (les 20)" in lines[3] and lines[4].endswith("~340 / jour")

    lua.execute("C_Item = nil")  # aucune API de prix marchand : le reste de l'infobulle s'affiche quand même
    lines = list(g.hover("|Hitem:2589:0|h", None).values())
    assert len(lines) == 2 and lines[1].endswith("~340 / jour")
    lua.execute("C_Container.GetContainerItemInfo = function() error('boum') end")
    lines = list(g.hover("|Hitem:2589:0|h", g.modernButton(0, 1)).values())  # pile illisible : un exemplaire
    assert len(lines) == 2 and lines[0].endswith("= 1200c")
    g.SlashCmdList.WOWPLANNER("aide")
    assert any("boum" in line for line in g.printed.values())


def test_addon_reagent_bag():
    """Client avec un emplacement « composants » (conteneur 5) : lu avec les sacs, banque décalée d'un cran."""
    lua = run_addon(None, """
NUM_REAGENTBAG_SLOTS = 1
BAGS[5] = { [1] = { 2447, 60 } }   -- sac de composants (herbes)
BAGS[6] = { [3] = { 14047, 12 } }  -- premier sac de banque
""")
    g = lua.globals()
    g.fire("ADDON_LOADED", "WowPlanner")
    g.fire("PLAYER_LOGIN")
    g.fire("BANKFRAME_OPENED")
    me = g.WowPlannerDB.chars["Elwyn - Forever"]
    assert me.bags[2447] == 60 and me.bags[14047] is None
    assert me.bank[14047] == 12 and me.bank[4306] == 40 and me.bank[2447] is None
    g.SlashCmdList.WOWPLANNER("sacs")
    shown = " | ".join(g.printed.values())
    assert "conteneurs 0 à 5" in shown and "conteneur 5 : 4 emplacements, 1 occupés" in shown
    assert "conteneur 6 : 4 emplacements, 1 occupés (pas lu" in shown


def test_addon_without_prices():
    lua = run_addon(None)
    g = lua.globals()
    g.fire("ADDON_LOADED", "WowPlanner")
    g.fire("PLAYER_LOGIN")
    assert len(g.hover("|Hitem:2589:0|h", None)) == 0
    g.SlashCmdList.WOWPLANNER("aide")
    assert "pas encore de prix" in "".join(g.printed.values())


def test_lua_parser_and_prices_file(tmp_path):
    text = r'''
WowPlannerDB = {
	["chars"] = {
		["Elwyn - Forever"] = {
			["name"] = "Elwyn",
			["note"] = "a \"b\"\n\233t\195\169", -- commentaire
			["list"] = {
				1, -- [1]
				2.5, -- [2]
				-3, -- [3]
			},
			["flag"] = true,
			[12] = false,
			["none"] = nil,
		},
	},
}
Other = { x = 1, [2] = "y" }
'''
    got = client.parse_lua_assignments(text)
    elwyn = got["WowPlannerDB"]["chars"]["Elwyn - Forever"]
    assert elwyn["note"] == 'a "b"\n\ufffdté' and elwyn["list"] == [1, 2.5, -3] and elwyn["flag"] is True
    assert elwyn[12] is False and got["Other"] == {"x": 1, 2: "y"}
    with pytest.raises(client.LuaError):
        client.parse_lua_assignments("X = { 1, 2")
    # Data.lua relu par le parseur (même syntaxe).
    data = client.parse_lua_assignments(client.lua_prices({"ts": 5, "generated": 6, "items": [[10, 1, 2, 3]]}))
    assert data["WowPlannerData"] == {"ts": 5, "generated": 6, "items": {10: [1, 2, 3]}}


def test_client_game_folder_and_install(tmp_path):
    game = tmp_path / "World of Warcraft"
    era = game / "_classic_era_"
    (era / "WTF" / "Account" / "ABC" / "SavedVariables").mkdir(parents=True)
    assert client.game_root(game) == era and client.game_root(era / "WTF") == era
    assert client.game_root(tmp_path / "nope") is None
    assert client.install_addon(era, ADDON) is True
    installed = era / "Interface" / "AddOns" / "WowPlanner"
    assert (installed / "WowPlanner.toc").read_text(encoding="utf-8").startswith("## Interface: 16001")
    (installed / "Data.lua").write_text("WowPlannerData = { ts = 1 }", encoding="utf-8")
    assert client.install_addon(era, ADDON) is False  # rien de changé, prix gardés
    assert "ts = 1" in (installed / "Data.lua").read_text(encoding="utf-8")
    sv = era / "WTF" / "Account" / "ABC" / "SavedVariables" / "WowPlanner.lua"
    sv.write_text("WowPlannerDB = {}", encoding="utf-8")
    assert client.saved_variables(era) == [sv]
    assert (installed / "logo.tga").read_bytes()[:3] == b"\x00\x00\x02" and (installed / "LICENSE.txt").exists()
    assert client.bundled_file("logo.png").read_bytes()[1:4] == b"PNG"
    toc = (ADDON / "WowPlanner.toc").read_text(encoding="utf-8")
    assert r"## IconTexture: Interface\AddOns\WowPlanner\logo" in toc and "Claude" in toc


def test_addon_payload_parsing():
    assert profession_key("Dépeçage") == "depecage" and profession_key("First Aid") == "secourisme"
    assert profession_key("Épées") is None
    chars = parse_inventory({"characters": [
        {"name": " Elwyn ", "level": 300, "bags": {"12": 3, "x": 1, "13": -4, "14": True}, "bank": None,
         "professions": {"Minage": 75, "Pêche": "?"}},
        "garbage", {"name": ""},
    ]})
    assert len(chars) == 1 and chars[0].name == "Elwyn" and chars[0].level is None
    assert chars[0].bags == {12: 3} and chars[0].bank is None and chars[0].professions == {"minage": 75, "peche": None}
    with pytest.raises(ValueError):
        parse_inventory({"nope": 1})
    known = [{"id": 1, "name": "Rouleau d'étoffe de lin", "name_en": "Bolt of Linen Cloth", "crafted_item_id": 2996},
             {"id": 2, "name": "Enchanter bracelets : endurance", "name_en": "Enchant Bracer - Stamina",
              "crafted_item_id": None}]
    ids, missing = match_recipes([GameRecipe(2996, None, "x"), GameRecipe(None, 7457, "Enchant Bracer - Stamina"),
                                  GameRecipe(None, None, "Inconnue")], known)
    assert ids == {1, 2} and missing == 1


def test_find_character_by_game_name():
    from types import SimpleNamespace
    from wowplanner.webaddon import find_character

    hollie, holly2, grom = (SimpleNamespace(name=n) for n in ("Hollie Tétine", "Hollie", "Grom Hurlenfer"))
    assert find_character("Hollie", [hollie, grom]) is hollie  # le jeu ne donne que le premier mot
    assert find_character("hollie tetine", [hollie]) is hollie
    assert find_character("Hollie", [hollie, holly2]) is holly2  # le nom exact passe avant
    twins = [hollie, SimpleNamespace(name="Hollie Autre")]
    assert find_character("Hollie", twins) is None and find_character("Bob", [grom]) is None


def test_addon_api(tmp_path):
    aiohttp = pytest.importorskip("aiohttp")
    from wowplanner.db import Database
    from wowplanner.web import WebSite

    db = Database(tmp_path / "t.db")
    site = WebSite(db, lambda: 1)
    uid = 77
    db.conn.execute(
        "INSERT INTO characters (user_id, name, wow_class, race, created_at) VALUES (?, 'Elwyn', 'mage', 'humain', 0)",
        (uid,),
    )
    cid = db.get_characters(uid)[0].id
    db.conn.execute("INSERT INTO recipes (id, profession, name_en, crafted_item_id) VALUES (9, 'couture', 'Bolt', 2996)")
    db.replace_character_recipes(cid, {"couture": []})
    now = int(time.time())
    db.conn.execute("INSERT INTO ah_latest VALUES (2589, ?, 1200, 1500, 50, 4)", (now,))
    db.store_ah_sales(now // 3600 * 3600, {2589: 30})
    db.conn.commit()
    token = "wp_test"
    db.set_addon_token(uid, hash_token(token), now)
    got = {}

    async def scenario():
        await site.start("127.0.0.1", 0)
        port = next(iter(site._runner.sites))._server.sockets[0].getsockname()[1]
        base = f"http://127.0.0.1:{port}"
        auth = {"Authorization": f"Bearer {token}"}
        async with aiohttp.ClientSession() as s:
            async with s.get(base + "/api/addon/prix") as r:
                got["anon"] = r.status
            async with s.get(base + "/api/addon/moi", headers=auth) as r:
                got["me"] = await r.json()
            async with s.get(base + "/api/addon/prix", headers=auth) as r:
                got["prices"] = (r.status, await r.json(), r.headers.get("ETag"))
            async with s.get(base + "/api/addon/prix", headers={**auth, "If-None-Match": got["prices"][2]}) as r:
                got["cached"] = r.status
            body = {"characters": [
                {"name": "elwyn", "level": 33, "money": 99, "updated_at": now, "bags": {"2589": 4}, "bank": {"2589": 6},
                 "bank_at": now, "professions": {"Couture": 120},
                 "recipes": {"Couture": [{"item": 2996, "name": "Rouleau"}, {"item": 1, "name": "?"}]}},
                {"name": "Inconnu", "bags": {}},
            ]}
            async with s.post(base + "/api/addon/inventaire", headers=auth, json=body) as r:
                got["inv"] = (r.status, await r.json())
            body["characters"][0].update(bags={"2589": 1}, bank=None)  # banque pas rouverte : gardée
            async with s.post(base + "/api/addon/inventaire", headers=auth, json=body) as r:
                got["inv2"] = r.status
            async with s.post(base + "/api/addon/inventaire", headers=auth, data="{oops") as r:
                got["bad"] = r.status
            async with s.get(base + "/addon/WowPlanner.zip") as r:
                got["zip"] = (r.status, (await r.read())[:2])
            async with s.get(base + "/api/addon/version") as r:
                got["version_anon"] = r.status
            async with s.get(base + "/api/addon/version", headers=auth) as r:
                got["version"] = await r.json()

        # Le client met à jour l'addon du jeu (version plus ancienne) depuis le site, sans toucher aux prix.
        lines = []
        sync = client.Sync(client.Settings(server=base, token=token), lines.append)
        api = client.Api(base, token)
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, sync.update_addon, api, game)
        got["update"] = list(lines)
        await loop.run_in_executor(None, sync.update_addon, api, game)  # déjà à jour : rien
        got["update2"] = lines[len(got["update"]):]
        await site.stop()

    game = tmp_path / "game"
    old = game / "Interface" / "AddOns" / "WowPlanner"
    old.mkdir(parents=True)
    (old / "WowPlanner.toc").write_text("## Interface: 16001\n## Version: 0.9\nWowPlanner.lua\n", encoding="utf-8")
    (old / "Data.lua").write_text("WowPlannerData = { ts = 5 }", encoding="utf-8")

    asyncio.run(scenario())
    assert got["anon"] == 401 and got["me"] == {"characters": ["Elwyn"]}
    status, prices, etag = got["prices"]
    assert status == 200 and prices["items"] == [[2589, 1200, 1500, 30]] and got["cached"] == 304
    assert got["inv"] == (200, {"updated": ["Elwyn"], "unknown": ["Inconnu"], "unmatched_recipes": 1})
    assert got["inv2"] == 200 and got["bad"] == 400
    meta, items = db.game_inventory(cid)
    assert items == {2589: 7} and meta["bank_at"] == now and meta["money"] == 99
    character = db.get_character(cid)
    assert character.level == 33 and character.professions == {"couture": 120}
    assert db.character_recipe_ids(cid) == {9}
    db.replace_character_recipes(cid, {"couture": []})  # synchro armurerie : la recette vue en jeu reste
    assert db.character_recipe_ids(cid) == {9}
    assert got["zip"] == (200, b"PK")
    current = client.addon_version(ADDON)
    assert got["version_anon"] == 401 and got["version"]["version"] == current and len(got["version"]["sha256"]) == 64
    assert got["update"] == [f"Addon mis à jour : 0.9 → {current} (en jeu : /reload pour le prendre)."]
    assert got["update2"] == []
    assert client.addon_version(old) == current and (old / "WowPlanner.lua").exists() and (old / "logo.tga").exists()
    assert (old / "Data.lua").read_text(encoding="utf-8") == "WowPlannerData = { ts = 5 }"  # prix gardés
    db.close()


def test_client_addon_update_safety(tmp_path):
    """L'addon reçu du site ne peut écrire que dans son dossier, et celui du client ne remplace pas un plus récent."""
    import io
    import zipfile

    def archive(files):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as z:
            for name, data in files.items():
                z.writestr(name, data)
        return buffer.getvalue()

    root = tmp_path / "game"
    toc = "## Version: 9.0\n"
    for bad in ("WowPlanner/../evil.lua", "WowPlanner/..\\evil.lua", "Autre/x.lua", "WowPlanner/sous/x.lua",
                "/WowPlanner/x.lua", "WowPlanner/C:x.lua"):
        with pytest.raises(ValueError):
            client.install_addon_zip(root, archive({"WowPlanner/WowPlanner.toc": toc, bad: "x"}))
    with pytest.raises(ValueError, match="sans fichier .toc"):
        client.install_addon_zip(root, archive({"WowPlanner/WowPlanner.lua": "x"}))
    assert not (tmp_path / "evil.lua").exists() and not (root / "Interface").exists()  # rien d'écrit

    assert client.install_addon_zip(root, archive({"WowPlanner/WowPlanner.toc": toc, "WowPlanner/Data.lua": "x"}))
    installed = root / "Interface" / "AddOns" / "WowPlanner"
    assert client.addon_version(installed) == "9.0"
    assert client.install_addon(root, ADDON) is False and client.addon_version(installed) == "9.0"  # pas de retour arrière
    assert client.parse_version("1.0.10") > client.parse_version("1.0.9") > client.parse_version(None)


SPELL_API = """
function GetLocale() return "frFR" end
bit = { band = function(a, b)
  local r, p = 0, 1
  while a > 0 and b > 0 do
    if a % 2 == 1 and b % 2 == 1 then r = r + p end
    a, b, p = math.floor(a / 2), math.floor(b / 2), p * 2
  end
  return r
end }
CLEU = {}
function CombatLogGetCurrentEventInfo() return table.unpack(CLEU) end
combat = false
function InCombatLockdown() return combat end
GAME_SPELLS = { [116] = { "Éclair de givre", "Inflige 515 à 555 points de dégâts de Givre." } }
loads = 0
Spell = {}
function Spell:CreateFromSpellID(id)
  local s = { id = id }
  function s:IsSpellEmpty() return GAME_SPELLS[self.id] == nil end
  function s:ContinueOnSpellLoad(fn) loads = loads + 1; fn() end
  function s:GetSpellName() return GAME_SPELLS[self.id][1] end
  function s:GetSpellDescription() return GAME_SPELLS[self.id][2] end
  return s
end
"""


def test_spell_texts_from_game_to_site(tmp_path):
    """Sorts des journaux : le site les demande dans Data.lua ; l'addon les lit au clic (bouton ou /wp sorts), par
    paquets, et note tout seul ceux vus en combat (lus hors combat) ; le client envoie ce que le jeu a enregistré, le
    site garde le texte de Forever pour ses bulles, même d'un sort qu'aucun journal n'a encore montré."""
    aiohttp = pytest.importorskip("aiohttp")
    from wowplanner.db import Database
    from wowplanner.quests import lua_data
    from wowplanner.web import WebSite

    db = Database(tmp_path / "t.db")
    db.want_spell_icons({116: "Éclair de givre", 99999: "Sort retiré", 172: "Corruption"})
    db.set_spell_icon(116, None, 1, "Texte du jeu actuel : 1056 points de dégâts.")
    assert db.spells_to_read() == [116, 172, 99999]
    data = lua_data({"ts": 0, "generated": 0, "items": []}, {}, [], spells=[116, 99999])
    assert "spells = {116,99999}," in data

    lua = run_addon(None, COMBAT_LOG_API + SPELL_API, data)
    g = lua.globals()
    g.fire("ADDON_LOADED", "WowPlanner")
    g.fire("PLAYER_LOGIN")
    g.fire("PLAYER_ENTERING_WORLD")
    assert g.loads == 0 and not (g.WowPlannerDB.spells and len(g.WowPlannerDB.spells))  # rien au chargement
    (button,) = [f for f in g.frames.values() if f.label == "Lire les descriptions des sorts"]
    button.Click(button)
    while g.runTimers():
        pass
    assert g.WowPlannerDB.spells[116].n == "Éclair de givre" and g.WowPlannerDB.spells[99999].n is None
    g.SlashCmdList.WOWPLANNER("sorts")  # déjà tout lu
    printed = " | ".join(g.printed.values())
    assert "lecture de 2 sort(s)" in printed and "1 sort(s) inconnu(s)" in printed and "déjà lus" in printed

    # Tout seul : les sorts vus en combat par moi ou mon groupe, lus une fois sorti du combat, sans message.
    g.GAME_SPELLS[133] = lua.table_from({1: "Boule de feu", 2: "Inflige des dégâts de Feu."})
    g.combat = True
    for spell_id, flags in ((133, 0x511), (999, 0x548)):  # le mien ; celui d'un passant : ignoré
        g.CLEU = lua.table_from({1: 0, 2: "SPELL_DAMAGE", 3: False, 4: "Player-1", 5: "x", 6: flags, 7: 0,
                                 8: "Creature-1", 9: "y", 10: 0xa48, 11: 0, 12: spell_id, 13: "z", 14: 4})
        g.fire("COMBAT_LOG_EVENT_UNFILTERED")
    while g.runTimers():
        pass
    assert g.WowPlannerDB.spells[133] is None  # pas pendant le combat
    g.combat = False
    g.fire("PLAYER_REGEN_ENABLED")
    while g.runTimers():
        pass
    assert g.WowPlannerDB.spells[133].n == "Boule de feu" and g.WowPlannerDB.spells[999] is None
    assert " | ".join(g.printed.values()) == printed

    saved = "WowPlannerDB = " + to_lua(lua_to_python(g.WowPlannerDB)) + "\n"
    payload = client.spells_payload(client.parse_lua_assignments(saved))
    assert payload["locale"] == "frFR" and sorted(s["id"] for s in payload["spells"]) == [116, 133, 99999]

    db.conn.execute("INSERT INTO characters (user_id, name, wow_class, race, created_at) VALUES (5, 'Elwyn', 'mage', "
                    "'humain', 0)")
    db.conn.commit()
    db.set_addon_token(5, hash_token("wp_spells"), int(time.time()))
    site = WebSite(db, lambda: 1)
    got = {}

    async def scenario():
        await site.start("127.0.0.1", 0)
        port = next(iter(site._runner.sites))._server.sockets[0].getsockname()[1]
        base, auth = f"http://127.0.0.1:{port}", {"Authorization": "Bearer wp_spells"}
        async with aiohttp.ClientSession() as s:
            async with s.post(base + "/api/addon/sorts", json=payload) as r:
                got["post"] = (r.status, await r.json())
            async with s.post(base + "/api/addon/sorts", json={"spells": []}, headers=auth) as r:
                got["nolocale"] = r.status
            async with s.post(base + "/api/addon/sorts", json=payload, headers=auth) as r:
                got["ok"] = (r.status, await r.json())
            async with s.get(base + "/api/addon/data", headers=auth) as r:
                got["data"] = await r.text()
        await site.stop()

    asyncio.run(scenario())
    assert got["post"][0] == 401 and got["nolocale"] == 400
    assert got["ok"] == (200, {"stored": 3, "received": 3})  # 133 : vu en combat, encore dans aucun journal
    assert db.spell_descriptions([116, 172]) == {116: ("Inflige 515 à 555 points de dégâts de Givre.", True)}
    assert db.spell_descriptions([133]) == {133: ("Inflige des dégâts de Feu.", True)}
    assert db.spells_to_read() == [172] and "spells = {172}," in got["data"]
