"""Durée des vols (Flight.lua) : vol chronométré du décollage à l'atterrissage, durée au survol des destinations de la
carte des vols (notée, sinon estimée d'après la longueur du trajet), compteur pendant le vol."""
from __future__ import annotations

from test_addon import run_addon

# Carte des vols à Hurlevent : trois destinations ; Lac Placide en deux étapes. Le joueur est en Elwynn (continent 1415).
TAXI_API = r"""
NODES = {
  { "Hurlevent, Elwynn", "CURRENT", {} },
  { "Sentinelles, Marche de l'Ouest", "REACHABLE", { { 0.5, 0.5, 0.5, 0.7 } } },
  { "Lac Placide, Les Carmines", "REACHABLE", { { 0.5, 0.5, 0.6, 0.5 }, { 0.6, 0.5, 0.6, 0.6 } } },
  { "Menethil, Les Paluns", "NONE", {} },
}
function NumTaxiNodes() return #NODES end
function TaxiNodeName(i) return NODES[i][1] end
function TaxiNodeGetType(i) return NODES[i][2] end
function GetNumRoutes(i) return #NODES[i][3] end
function TaxiGetSrcX(i, h) return NODES[i][3][h][1] end
function TaxiGetSrcY(i, h) return NODES[i][3][h][2] end
function TaxiGetDestX(i, h) return NODES[i][3][h][3] end
function TaxiGetDestY(i, h) return NODES[i][3][h][4] end
ON_TAXI = false
function UnitOnTaxi() return ON_TAXI end
function TakeTaxiNode(i) end
MAPS = { [1429] = { mapType = 3, parentMapID = 1415 }, [1415] = { mapType = 2, parentMapID = 947 } }
C_Map = { GetBestMapForUnit = function() return 1429 end, GetMapInfo = function(m) return MAPS[m] end }
function hooksecurefunc(name, fn)
  local orig = _G[name]
  _G[name] = function(...) local r = orig(...) fn(...) return r end
end
function GameTooltip:Show() end
function TaxiNodeOnButtonEnter(button) GameTooltip.lines = {} end
function wait(seconds)  -- le temps passe, une image toutes les 0,5 s
  for _ = 1, seconds * 2 do
    clock = clock + 0.5
    for _, f in ipairs(frames) do if f.scripts.OnUpdate then f.scripts.OnUpdate(f, 0.5) end end
  end
end
function enter(i)
  TaxiNodeOnButtonEnter({ GetID = function() return i end })
  return GameTooltip.lines
end
"""


def test_flights_are_timed_and_shown_on_the_flight_map():
    lua = run_addon(None, TAXI_API)
    g = lua.globals()
    g.fire("ADDON_LOADED", "WowPlanner")
    g.fire("PLAYER_LOGIN")
    g.fire("TAXIMAP_OPENED")

    # Rien de noté : pas de durée, pas d'estimation.
    assert list(g.enter(2).values()) == ["Durée du vol : pas encore connue"]
    assert len(g.enter(4)) == 0  # destination inaccessible : rien d'ajouté

    # Vol vers Sentinelles : 2 s avant de décoller, 100 s de vol.
    g.TakeTaxiNode(2)
    g.wait(2)
    g.ON_TAXI = True
    g.wait(50)
    bar = g.WowPlannerFlightBar
    assert bar.shown and "0:50" in bar.text.label and "Sentinelles" in bar.title.label
    g.wait(50)
    g.ON_TAXI = False
    g.wait(1)
    assert not bar.shown
    f = g.WowPlannerDB.flights["Hurlevent, Elwynn>Sentinelles, Marche de l'Ouest"]
    assert 99 <= f.s <= 101 and f.n == 1 and f.c == 1415 and abs(f.d - 0.2) < 1e-9
    assert any("1 min 4" in line for line in g.printed.values())  # « vol … : 1 min 40 (noté) »

    # Survol : durée notée pour Sentinelles, estimation pour Lac Placide (même vitesse, trajet 0,1 + 0,1 = 0,2).
    (line,) = g.enter(2).values()
    assert line.startswith("Durée du vol : 1 min 4")
    (line,) = g.enter(3).values()
    assert line.startswith("Durée du vol : ≈ 1 min 4") and "estimation" in line

    # Le vol vers Lac Placide affiche le restant estimé ; un vol pas parti (pas assez d'argent) n'est pas noté.
    g.TakeTaxiNode(3)
    g.ON_TAXI = True
    g.wait(30)
    assert "≈1:4" in bar.text.label and "reste 1:1" in bar.text.label
    g.ON_TAXI = False
    g.wait(1)
    assert "Hurlevent, Elwynn>Lac Placide, Les Carmines" in g.WowPlannerDB.flights
    g.TakeTaxiNode(2)
    g.wait(20)
    assert g.WowPlannerDB.flights["Hurlevent, Elwynn>Sentinelles, Marche de l'Ouest"].n == 1

    # /wp vol : plus de compteur.
    g.SlashCmdList.WOWPLANNER("vol")
    assert g.WowPlannerDB.settings.flightTimer is False
    g.TakeTaxiNode(2)
    g.ON_TAXI = True
    g.wait(10)
    assert not bar.shown
