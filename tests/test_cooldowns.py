"""Recettes à temps de recharge (Cooldowns.lua) : relevé à la fenêtre de métier et après une fabrication, rappel quand
une recette est prête puis toutes les 15 minutes, recettes des autres persos, options."""
from __future__ import annotations

from test_addon import run_addon

# Alchimie : arcanite en recharge (1 h), fer en or prête (recette connue à temps de recharge), une potion sans recharge.
# Un autre perso du compte (Bob) a son étoffe lunaire prête dans 10 minutes.
COOLDOWN_API = r"""
NOW = 1795000000
function time() return NOW end
RECIPES = {
  [17187] = { "Transmutation : arcanite", 3600 },
  [11479] = { "Transmutation : fer en or", 0 },
  [3170] = { "Potion de soins", nil },
}
C_TradeSkillUI = {
  GetAllRecipeIDs = function() return { 17187, 11479, 3170 } end,
  GetRecipeInfo = function(id) return { name = RECIPES[id][1], learned = true } end,
  GetRecipeCooldown = function(id) return RECIPES[id][2] end,
}
SPELL_CD = {}
C_Spell = {
  GetSpellName = function(id) return RECIPES[id] and RECIPES[id][1] end,
  GetSpellCooldown = function(id)
    local cd = SPELL_CD[id]
    return { startTime = cd and cd[1] or 0, duration = cd and cd[2] or 0 }
  end,
}
WowPlannerDB = { chars = { ["Bob - Forever"] = { name = "Bob", cooldowns = {
  ["Étoffe lunaire"] = { spell = 18560, ready = NOW + 600 } } } } }
function wait(seconds)  -- le temps passe (horloge du jeu et GetTime), une image par seconde
  for _ = 1, seconds do
    clock, NOW = clock + 1, NOW + 1
    for _, f in ipairs(frames) do if f.scripts.OnUpdate then f.scripts.OnUpdate(f, 1) end end
  end
end
function alerts()
  local out = {}
  for _, line in ipairs(printed) do if line:find("prête") then out[#out + 1] = line end end
  printed = {}
  return out
end
"""


def test_cooldown_recipes_are_tracked_and_reminded():
    lua = run_addon(None, COOLDOWN_API)
    g = lua.globals()
    g.fire("ADDON_LOADED", "WowPlanner")
    g.fire("PLAYER_LOGIN")
    g.fire("TRADE_SKILL_SHOW")
    mine = g.WowPlannerDB.chars["Elwyn - Forever"].cooldowns
    assert mine["Transmutation : arcanite"].ready == g.NOW + 3600
    assert mine["Transmutation : fer en or"].ready == g.NOW and mine["Transmutation : fer en or"].spell == 11479
    assert mine["Potion de soins"] is None
    g.alerts()

    # Quelques secondes après la connexion : fer en or est prête, un seul rappel ; le suivant 15 minutes plus tard.
    g.wait(12)
    (line,) = g.alerts().values()
    assert "recette prête : Transmutation : fer en or." in line
    g.fire("TRADE_SKILL_SHOW")  # rouvrir la fenêtre ne relance pas les rappels
    g.wait(5 * 60)
    assert len(g.alerts()) == 0

    # 10 minutes : l'étoffe lunaire de Bob est prête (rappel pour les autres persos aussi).
    g.wait(5 * 60)
    (line,) = g.alerts().values()
    assert "Étoffe lunaire (Bob)" in line and "fer en or" not in line
    g.wait(5 * 60)  # 15 minutes après le premier : fer en or encore (chaque recette a son propre tour)
    (line,) = g.alerts().values()
    assert "recette prête : Transmutation : fer en or." in line

    # Fer en or refaite : temps de recharge d'un jour, plus de rappel pour elle.
    g.SPELL_CD[11479] = lua.table(g.clock, 86400)
    g.fire("UNIT_SPELLCAST_SUCCEEDED", "player", "Cast-1", 11479)
    assert mine["Transmutation : fer en or"].ready == g.NOW + 86400
    # Un sort qui n'est pas une recette (pierre de foyer) n'est pas suivi.
    g.fire("UNIT_SPELLCAST_SUCCEEDED", "player", "Cast-2", 8690)

    # Réglages : une case par recette (tous les persos) ; décocher l'étoffe lunaire de Bob coupe son rappel.
    g.NS.refreshSettings()
    boxes = {f.caption.label: f for f in g.frames.values() if f.kind == "CheckButton" and lua.eval("rawget")(f, "caption")
             and "—" in (f.caption.label or "")}
    assert any(k.startswith("Elwyn — Transmutation : arcanite") and "prête dans 44 min" in k for k in boxes)
    bob = next(f for k, f in boxes.items() if k.startswith("Bob — Étoffe lunaire"))
    bob.Click(bob)  # décochée
    assert g.WowPlannerDB.chars["Bob - Forever"].cooldowns["Étoffe lunaire"].mute is True
    g.wait(16 * 60)
    assert len(g.alerts()) == 0
    g.NS.setCooldownMuted("Bob - Forever", "Étoffe lunaire", False)
    g.wait(60)
    (line,) = g.alerts().values()
    assert "Étoffe lunaire (Bob)" in line

    # Sans les autres persos : plus de rappel pour Bob.
    g.SlashCmdList.WOWPLANNER("reglages")
    g.NS.setCooldownOption("alts", False)
    g.wait(16 * 60)
    assert len(g.alerts()) == 0

    # L'arcanite (1 h) arrive ; /wp cd off coupe tout.
    g.wait(14 * 60)
    (line,) = g.alerts().values()
    assert "Transmutation : arcanite" in line
    g.SlashCmdList.WOWPLANNER("cd off")
    g.alerts()
    g.wait(20 * 60)
    assert len(g.alerts()) == 0

    # /wp cd : la liste de tous les persos.
    g.SlashCmdList.WOWPLANNER("cd")
    lines = list(g.printed.values())
    assert any("Elwyn — Transmutation : arcanite" in line and "prête" in line for line in lines)
    assert any("Elwyn — Transmutation : fer en or : prête dans" in line for line in lines)
    assert any("Bob — Étoffe lunaire" in line for line in lines)
