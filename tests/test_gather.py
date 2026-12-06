"""Points de récolte (Gather.lua) : relevé à la cueillette, au minage ou à l'ouverture d'un coffre, fusion des points
proches, affichage sur la carte du monde et sur la minimap, options."""
from __future__ import annotations

import math

from test_addon import run_addon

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

    g.SlashCmdList.WOWPLANNER("recolte")
    text = " | ".join(g.printed.values())
    assert "2 points de récolte notés : 1 herbes (masqués), 1 minerais, 0 coffres" in text
