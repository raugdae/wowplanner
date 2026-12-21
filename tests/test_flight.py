"""Durée des vols (Flight.lua) : vol chronométré du décollage à l'atterrissage, durée au survol des destinations de la
carte des vols (notée, sinon estimée d'après la longueur du trajet), compteur pendant le vol ; partage par le site."""
from __future__ import annotations

import asyncio
import time

import pytest

from test_addon import client, run_addon
from wowplanner.addon import hash_token
from wowplanner.db import Database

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


def test_guild_flight_times_from_the_site():
    # Sentinelles connu de la guilde (100 s, trajet 0,2) : durée exacte, et vitesse pour estimer Lac Placide.
    data = ('WowPlannerData = { ts = 1, generated = 1, items = {}, flights = {'
            '["Hurlevent, Elwynn>Sentinelles, Marche de l\'Ouest"]={100,0.2000,1415}} }')
    lua = run_addon(None, TAXI_API, data)
    g = lua.globals()
    g.fire("ADDON_LOADED", "WowPlanner")
    g.fire("PLAYER_LOGIN")
    g.fire("TAXIMAP_OPENED")
    assert list(g.enter(2).values()) == ["Durée du vol : 1 min 40 (guilde)"]
    assert list(g.enter(3).values()) == ["Durée du vol : ≈ 1 min 40 (estimation)"]


def test_site_shares_flight_times(tmp_path):
    aiohttp = pytest.importorskip("aiohttp")
    from wowplanner.web import WebSite

    db = Database(tmp_path / "t.db")
    site = WebSite(db, lambda: 1)
    uid, now = 77, int(time.time())
    db.conn.execute(
        "INSERT INTO characters (user_id, name, wow_class, race, created_at) VALUES (?, 'Elwyn', 'mage', 'humain', 0)",
        (uid,))
    db.conn.commit()
    token = "wp_test"
    db.set_addon_token(uid, hash_token(token), now)
    # Ce que le jeu enregistre (WowPlannerDB.flights), relu par le client.
    saved = {"WowPlannerDB": {"chars": {"Elwyn - Forever": {"name": "Elwyn", "bags": {}}}, "flights": {
        "Hurlevent, Elwynn>Sentinelles, Marche de l'Ouest": {"s": 100, "d": 0.2, "c": 1415, "n": 2, "t": now - 100},
        "Hurlevent, Elwynn>Forgefer, Dun Morogh": {"s": 190, "d": 0.31, "c": 1415, "n": 1, "t": now - 50}}}}
    payload = client.inventory_payload(saved)
    assert {(f["from"], f["to"], f["s"]) for f in payload["flights"]} == {
        ("Hurlevent, Elwynn", "Sentinelles, Marche de l'Ouest", 100), ("Hurlevent, Elwynn", "Forgefer, Dun Morogh", 190)}
    later = [{"from": "Hurlevent, Elwynn", "to": "Forgefer, Dun Morogh", "s": 188, "d": 0.31, "c": 1415, "n": 3,
              "t": now},                                                                    # plus récent : remplace
             {"from": "Hurlevent, Elwynn", "to": "Sentinelles, Marche de l'Ouest", "s": 130, "c": 1415,
              "t": now - 500},                                                              # plus ancien : ignoré
             {"from": "Theramore", "to": "Ratchet", "s": 2, "c": 1414, "t": now},           # trop court : ignoré
             {"from": "Theramore", "to": "Ratchet", "s": 75, "d": 0.12, "c": 1414, "t": now}]
    got = {}

    async def scenario():
        await site.start("127.0.0.1", 0)
        port = next(iter(site._runner.sites))._server.sockets[0].getsockname()[1]
        base, auth = f"http://127.0.0.1:{port}", {"Authorization": f"Bearer {token}"}
        chars = [{"name": "Elwyn", "bags": {}}]
        async with aiohttp.ClientSession() as s:
            for key, flights in (("first", payload["flights"]), ("second", later)):
                async with s.post(base + "/api/addon/inventaire", headers=auth,
                                  json={"characters": chars, "flights": flights}) as r:
                    got[key] = await r.json()
            async with s.get(base + "/api/addon/data", headers=auth) as r:
                got["data"] = await r.text()
            for key, path in (("page", "/vols"), ("search", "/vols?q=ratchet")):
                async with s.get(base + path) as r:
                    got[key] = (r.status, await r.text())
        await site.stop()

    asyncio.run(scenario())
    assert got["first"]["flights"] == {"received": 2, "changed": 2}
    assert got["second"]["flights"] == {"received": 3, "changed": 2}
    rows = {(r["origin"], r["dest"]): r for r in db.flights()}
    assert rows[("Hurlevent, Elwynn", "Forgefer, Dun Morogh")]["seconds"] == 188
    assert rows[("Hurlevent, Elwynn", "Forgefer, Dun Morogh")]["samples"] == 3
    assert rows[("Hurlevent, Elwynn", "Sentinelles, Marche de l'Ouest")]["seconds"] == 100
    assert '["Theramore>Ratchet"]={75,0.1200,1414}' in got["data"]
    assert '["Hurlevent, Elwynn>Forgefer, Dun Morogh"]={188,0.3100,1415}' in got["data"]
    status, page = got["page"]
    assert status == 200 and "Kalimdor" in page and "Royaumes de l&#x27;Est" in page and "3 min 08" in page
    status, page = got["search"]
    listed = page[page.index('id="chronos"'):]  # la carte, elle, garde tous les maîtres de vol
    assert "Ratchet" in listed and "Forgefer, Dun Morogh" not in listed
    assert "travel-data" in page and "≈ 6 min" in page  # carte et fréquence des transports
    db.close()


def test_travel_map_uses_recorded_flights():
    from wowplanner.travel import TAXI_SPEED, faction_of, map_data, travel

    def row(origin, dest, seconds):
        return {"origin": origin, "dest": dest, "seconds": seconds}

    data = travel()
    nodes = data["nodes"]
    yards = {(f["from"], f["to"]): f["yards"] for f in data["flights"]}
    for f in data["flights"]:
        assert str(f["from"]) in nodes and str(f["to"]) in nodes and len(f["line"]) >= 2
    for n in nodes.values():
        assert 0 <= n["x"] <= data["w"] and 0 <= n["y"] <= data["h"], n
    for line in data["lines"]:  # tous les arrêts existent ; cycle de quelques minutes
        assert all(str(i) in nodes and nodes[str(i)]["faction"] & line["faction"] for s in line["stops"] for i in s["nodes"])
        assert 240 <= line["period"] <= 600

    plain = {(a, b): (s, known) for a, b, s, known, _ in map_data([])["flights"]}
    assert plain[(2, 6)] == (round(yards[(2, 6)] / TAXI_SPEED), 0)
    # Nom français (accents, casse et apostrophe libres) ou anglais ; une ville neutre a un maître de vol par faction.
    got = map_data([row("Hurlevent, Elwynn", "forgefer, dun morogh", 200), row("Stormwind, Elwynn", "Darkshire, Duskwood", 90),
                    row("Gadgetzan, Tanaris", "Nulle part", 50)])
    times = {(a, b): (s, known) for a, b, s, known, _ in got["flights"]}
    assert times[(2, 6)] == (200, 1) and times[(2, 12)] == (90, 1) and times[(6, 2)][1] == 0
    assert got["recorded"] == {"2>6": 200, "2>12": 90}
    # Assez de vols directs chronométrés : leur vitesse sert aux estimations.
    direct = [k for k in yards if k[0] == 6 and nodes[str(k[1])]["faction"] == 1][:4]
    rows = [row(nodes[str(a)]["name"], nodes[str(b)]["name"], round(yards[(a, b)] / 16)) for a, b in direct]
    times = {(a, b): s for a, b, s, _, _ in map_data(rows)["flights"]}
    assert times[(2, 6)] == pytest.approx(yards[(2, 6)] / 16, rel=0.02)
    assert faction_of([]) == 1 and faction_of(["orc", "humain", "troll"]) == 2
