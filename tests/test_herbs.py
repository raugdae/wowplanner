"""Composants rares d'une herbe dans son infobulle (Herbs.lua) : wiki, taux de la guilde (Data.lua, calculés par le
site) et du compte ; taux envoyés par le site."""
from __future__ import annotations

from zoneinfo import ZoneInfo

from test_addon import run_addon

from wowplanner import gather, quests

TZ = ZoneInfo("Europe/Paris")
LICHEN, ROSECAP, LOTUS, SEEDS = 249399, 249424, 13468, 268416

NAMES = r"""
NAMES = { [3356] = "Sang-royal", [3818] = "Pâlerette", [3820] = "Etouffante", [248823] = "Hantefeuille",
  [249424] = "Chaperose" }
function GetItemInfo(id) return NAMES[id], nil, nil, nil, nil, nil, nil, nil, nil, nil, 0 end
GameTooltipTextLeft1 = { GetText = function() return SHOWN end }
function GameTooltip:GetName() return "GameTooltip" end
function GameTooltip:Show() end
function GameTooltip:NumLines() return 1 + #self.lines end  -- le titre (nom de l'objet) + les lignes ajoutées
function worldHover(name, owner, unit)
  SHOWN = name
  GameTooltip.lines, GameTooltip.link, GameTooltip.owner = {}, nil, owner or UIParent
  GameTooltip.GetUnit = function() return unit end
  GameTooltip.scripts.OnShow(GameTooltip)
  return GameTooltip.lines
end
-- Infobulle encore affichée (elle s'estompe) et réutilisée pour un autre objet : pas d'OnShow, seulement OnUpdate.
function reuse(name, cleared)
  SHOWN = name
  GameTooltip.lines = {}
  if cleared then GameTooltip.scripts.OnTooltipCleared(GameTooltip) end
  GameTooltip.scripts.OnUpdate(GameTooltip, 0.2)
  return GameTooltip.lines
end
"""


def data_lua(rates: dict[str, gather.LootRates] | None = None) -> str:
    herbs = gather.lua_herb_rates(rates) if rates else None
    return quests.lua_data({"ts": 0, "generated": 0, "items": []}, {}, [], herbs=herbs)


def hover(lua, name, **kw) -> list[str]:
    return list(lua.globals().worldHover(name, kw.get("owner"), kw.get("unit")).values())


def test_wiki_only():
    lua = run_addon(None, NAMES, data_lua())
    lines = hover(lua, "Sang-royal")
    assert lines == ["Composants rares", "Lichen à volants = possible (wiki)"]  # nom pas en cache : nom connu
    assert hover(lua, "Pâlerette") == ["Composants rares", "Chaperose = possible (wiki)"]
    assert hover(lua, "Étouffante")[1] == "Lichen à volants = possible (wiki)"  # accent en plus : même herbe
    assert hover(lua, "Filon de cuivre") == []          # pas une herbe connue
    assert hover(lua, "Sang-royal", unit="target") == []  # un perso ou un monstre
    assert hover(lua, "Sang-royal", owner=lua.globals().Minimap) == []  # infobulle d'un bouton de l'interface


def test_tooltip_reused_while_fading():
    """Deuxième plante survolée pendant que l'infobulle s'estompe : pas d'OnShow, les lignes viennent quand même."""
    lua = run_addon(None, NAMES, data_lua())
    g = lua.globals()
    assert hover(lua, "Sang-royal")[1] == "Lichen à volants = possible (wiki)"
    assert list(g.reuse("Pâlerette").values())[1] == "Chaperose = possible (wiki)"       # autre plante
    assert list(g.reuse("Pâlerette", True).values())[1] == "Chaperose = possible (wiki)"  # même plante, effacée
    g.GameTooltip.scripts.OnUpdate(g.GameTooltip, 0.2)
    assert len(g.GameTooltip.lines) == 2  # déjà ajoutées : pas de doublon
    # Une erreur pendant l'ajout ne bloque pas les suivantes.
    lua.execute("REAL = NS.herbRareLines; NS.herbRareLines = function() error('boum') end")
    assert hover(lua, "Sang-royal") == []
    lua.execute("NS.herbRareLines = REAL")
    assert hover(lua, "Dorépine") == [] and hover(lua, "Sang-royal")[1] == "Lichen à volants = possible (wiki)"


def test_guild_rates_complete_the_wiki():
    rates = {
        "Sang-royal": gather.LootRates("Sang-royal", "herb", 39, 3356,
                                       [(3356, 2.36, 1.0), (LICHEN, 0.08, 0.077), (SEEDS, 0.05, 0.051)]),
        # Herbe dont le wiki ne dit rien de rare : le Lotus noir vu par la guilde s'affiche.
        "Hantefeuille": gather.LootRates("Hantefeuille", "herb", 50, 248823,
                                         [(248823, 2.0, 1.0), (LOTUS, 0.02, 0.02)]),
        "Filon de cuivre": gather.LootRates("Filon de cuivre", "mine", 10, 2770, [(2770, 2, 1.0), (774, 0.1, 0.1)]),
    }
    lua = run_addon(None, NAMES, data_lua({k: v for k, v in rates.items() if v.kind == "herb"}))
    lines = hover(lua, "Sang-royal")
    assert lines[0] == "Composants rares · 39 récoltes de la guilde"
    assert lines[1] == "Lichen à volants = 8 % (guilde)"
    assert lines[2] == "objet 268416 = 5 % (guilde)"     # autre composant vu (graines), après les suivis
    # Stranglevigne du wiki sur Hantefeuille (incertain), et le Lotus noir vu par la guilde.
    lines = hover(lua, "Hantefeuille")
    assert "Lotus noir = 2 % (guilde)" in lines and "Stranglevigne = possible (wiki)" in lines


def test_account_rates_when_no_guild_data():
    lua = run_addon(None, NAMES, data_lua())
    g = lua.globals()
    lua.execute("""
      NS.gatherRates = function(name)
        if name == "Mage royal (point)" then
          return { n = 4, kind = "herb", list = { { 785, "Mage royal", 2, 1, true }, { 249399, "Lichen", 0.25, 0.25, false } } }
        end
      end""")
    lines = list(g.worldHover("Mage royal (point)", None, None).values())
    # Reconnu par sa récolte principale (Mage royal), taux du compte.
    assert lines == ["Composants rares · 4 récoltes de ton compte", "Lichen à volants = 25 % (toi)"]


def test_site_herb_rates():
    """Taux envoyés à l'addon : herbes seulement, depuis le patch quand il y a assez de récoltes, sinon tout."""
    patch = gather.patch_time(gather.PATCHES[-1], TZ)
    old = [gather.Harvest(patch - 86400 - i, "Sang-royal", "herb", 1, {3356: 2, LICHEN: 1}) for i in range(40)]
    new = [gather.Harvest(patch + 3600 + i, "Sang-royal", "herb", 1, {3356: 4}) for i in range(10)]
    ore = [gather.Harvest(patch + i, "Filon de cuivre", "mine", 1, {2770: 2, 774: 1}) for i in range(5)]
    now = patch + 86400
    rates = gather.herb_rates(old + new + ore, [], TZ, now)
    assert set(rates) == {"Sang-royal"}
    assert rates["Sang-royal"].n == 50  # 10 depuis le patch : trop peu, tout l'historique
    more = [gather.Harvest(patch + 7200 + i, "Sang-royal", "herb", 1, {3356: 4, LICHEN: 1}) for i in range(30)]
    recent = gather.herb_rates(old + new + more, [], TZ, now)["Sang-royal"]
    assert recent.n == 40 and dict((i, r) for i, _, r in recent.items)[LICHEN] == 0.75
    text = gather.lua_herb_rates({"Sang-royal": recent})
    assert text == 'herbRates = {["Sang-royal"]={n=40,{249399,0.7500}}},'
    assert "herbRates" in data_lua({"Sang-royal": recent})
