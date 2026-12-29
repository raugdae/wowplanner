"""Hauts faits d'exploration et vitesse de monture relevés en jeu (Explore.lua), puis envoyés par le client."""
from __future__ import annotations

from test_addon import client, lua_to_python, run_addon, to_lua

# Deux catégories : Exploration (un haut fait de zone, deux sous-zones dont une découverte ; obtenu le 28/12/26) et
# Quêtes (un haut fait sans critère d'exploration). Le haut fait 42 apparaît aussi dans une sous-catégorie.
ACHIEVEMENT_API = r"""
timers = {}
C_Timer = { After = function(delay, fn) timers[#timers + 1] = { delay, fn } end }
function runTimers(max)  -- lance les minuteries en attente (et celles qu'elles posent), le temps avançant
  for _ = 1, max or 50 do
    local t = timers
    if #t == 0 then return end
    timers = {}
    for _, x in ipairs(t) do clock = clock + x[1]; x[2]() end
  end
end
function time(t) if t then return os.time(t) end return 1795000000 end
ACH = {
  [42] = { "Explorer la forêt d'Elwynn", true, 12, 28, 26, {
    { "Abbaye de Northshire", 43, true, 1001, 801 }, { "Comté de l'Or", 43, false, 1002, 802 } } },
  [77] = { "Mille quêtes", false, 0, 0, 0, { { "Quêtes", 27, false, 0, 900 } } },
}
CATS = { [97] = { 42 }, [14777] = { 42 }, [96] = { 77 } }
function GetCategoryList() return { 97, 14777, 96 } end
function GetCategoryNumAchievements(cat) return #CATS[cat] end
function GetAchievementInfo(a, i)
  local id = i and CATS[a][i] or a
  local x = ACH[id]
  return id, x[1], 10, x[2], x[3], x[4], x[5], "", 0, "", "", false, x[2], ""
end
function GetAchievementNumCriteria(id) return #ACH[id][6] end
calls = 0
function GetAchievementCriteriaInfo(id, i)
  calls = calls + 1
  local c = ACH[id][6][i]
  return c[1], c[2], c[3], 0, 1, "", 0, c[4], "", c[5], true
end
MOUNTED, TAXI, SWIM, SPEED = false, false, false, 7
function IsMounted() return MOUNTED end
function UnitOnTaxi() return TAXI end
function IsSwimming() return SWIM end
function GetUnitSpeed() return SPEED, SPEED, 7, 4.7 end
function tick(seconds)
  for _, f in ipairs(frames) do if f.scripts.OnUpdate then f.scripts.OnUpdate(f, seconds) end end
end
"""


def saved_payload(g):
    saved = "WowPlannerDB = " + to_lua(lua_to_python(g.WowPlannerDB)) + "\n"
    (c,) = client.inventory_payload(client.parse_lua_assignments(saved))["characters"]
    return c


def test_exploration_achievements_are_read_and_sent():
    lua = run_addon(None, ACHIEVEMENT_API)
    g = lua.globals()
    g.fire("ADDON_LOADED", "WowPlanner")
    g.fire("PLAYER_LOGIN")
    me = g.NS.me
    assert me.explore is None  # recherche quelques secondes après la connexion
    g.runTimers()
    explore = lua_to_python(me.explore)
    assert explore["t"] == 1795000000 and list(explore["a"]) == [42]  # « Mille quêtes » ignoré
    a = explore["a"][42]
    assert a["c"] is True and a["d"] == lua.eval("os.time({ year = 2026, month = 12, day = 28, hour = 12 })")
    assert [lua_to_python(k) for k in a["k"].values()] == [
        {"id": 801, "a": 1001, "n": "Abbaye de Northshire", "f": True},
        {"id": 802, "a": 1002, "n": "Comté de l'Or", "f": False},
    ]

    # Un critère avance : un seul relevé, 5 s après le dernier événement, des seuls hauts faits trouvés.
    lua.execute("ACH[42][6][2][3] = true; calls = 0")
    for _ in range(20):
        g.fire("CRITERIA_UPDATE")
    assert len(g.timers) == 1
    g.runTimers()
    assert g.calls == 2 and me.explore.a[42].k[2].f is True

    c = saved_payload(g)
    assert c["exploration"] == {"ts": 1795000000, "achievements": [{
        "id": 42, "done": True, "date": a["d"], "criteria": [
            {"id": 801, "asset": 1001, "name": "Abbaye de Northshire", "done": True},
            {"id": 802, "asset": 1002, "name": "Comté de l'Or", "done": True}]}]}
    assert c["mount_speed"] is None


def test_no_achievement_api_does_nothing():
    lua = run_addon(None, ACHIEVEMENT_API + "GetAchievementInfo = nil\n")
    g = lua.globals()
    g.fire("ADDON_LOADED", "WowPlanner")
    g.fire("PLAYER_LOGIN")
    g.runTimers()
    g.fire("CRITERIA_UPDATE")
    g.fire("ACHIEVEMENT_EARNED", 42)
    g.runTimers()
    g.fire("PLAYER_LOGOUT")
    assert g.NS.me.explore is None
    assert saved_payload(g)["exploration"] is None


def test_mount_speed_is_read_when_mounted():
    lua = run_addon(None, ACHIEVEMENT_API)
    g = lua.globals()
    g.fire("ADDON_LOADED", "WowPlanner")
    g.fire("PLAYER_LOGIN")
    me = g.NS.me
    g.tick(10)
    assert me.mount is None  # à pied
    lua.execute("MOUNTED, SPEED = true, 14.0000001")
    g.tick(10)
    assert me.mount.s == 14 and me.mount.t == 1795000000
    lua.execute("TAXI, SPEED = true, 30")  # vol de taxi : ignoré
    g.tick(10)
    lua.execute("TAXI, SWIM = false, true")  # nage : ignorée
    g.tick(10)
    lua.execute("SWIM, SPEED = false, 7.5")  # ralenti, monté : ignoré
    g.tick(10)
    assert me.mount.s == 14
    lua.execute("SPEED = 11.2")  # dernière lecture gardée, pas la plus haute
    g.fire("PLAYER_MOUNT_DISPLAY_CHANGED")
    g.runTimers()
    assert abs(me.mount.s - 11.2) < 1e-9
    assert saved_payload(g)["mount_speed"] == {"speed": 11.2, "ts": 1795000000}


def test_client_exploration_and_mount_payloads():
    ok = {"t": 1795000000, "a": {42: {"c": False, "k": [
        {"id": 801, "a": 1001, "n": "Abbaye", "f": True},
        {"id": "x", "a": 1, "n": "illisible", "f": True},  # critère sans numéro : écarté
        "pas une table"]},
        "77": {"c": True, "d": 1798000000, "k": {1: {"id": 5, "n": "Sans zone"}}},
        "abc": {"c": True, "k": [{"id": 1}]},  # numéro de haut fait illisible
        90: {"c": True, "k": []}}}  # sans critère : écarté
    assert client.exploration_payload(ok) == {"ts": 1795000000, "achievements": [
        {"id": 42, "done": False, "date": None, "criteria": [{"id": 801, "asset": 1001, "name": "Abbaye",
                                                             "done": True}]},
        {"id": 77, "done": True, "date": 1798000000, "criteria": [{"id": 5, "asset": 0, "name": "Sans zone",
                                                                  "done": False}]}]}
    # Haut fait numéro 1 seul : relu comme une liste.
    assert client.exploration_payload({"t": 1, "a": [{"c": True, "k": [{"id": 3}]}]})["achievements"][0]["id"] == 1
    for bad in (None, "x", 3, {}, {"t": 1}, {"t": 1, "a": "x"}, {"t": 1, "a": {}}, {"a": {42: "x"}}):
        assert client.exploration_payload(bad) is None

    assert client.mount_payload({"s": 14, "t": 1795000000}) == {"speed": 14.0, "ts": 1795000000}
    assert client.mount_payload({"s": 11.2}) == {"speed": 11.2, "ts": 0}
    for bad in (None, "x", {}, {"s": "14"}, {"s": 0}, {"s": True}):
        assert client.mount_payload(bad) is None

    saved = {"WowPlannerDB": {"chars": {"Elwyn - Forever": {"name": "Elwyn", "explore": "abîmé", "mount": [1]}}}}
    (c,) = client.inventory_payload(saved)["characters"]
    assert c["exploration"] is None and c["mount_speed"] is None
