"""Suivi des métiers dans l'addon : relevé de la fenêtre de métier, coût d'un point de métier et rentabilité aux prix
de l'HdV, stock des sacs et de la banque déduit, courses pour le panneau de l'HdV."""
from __future__ import annotations

from test_addon import run_addon

# Couture : Rouleau d'étoffe de lin (vert, 2 Étoffes de lin) et Chemise rouge (orange, 1 Rouleau + 1 Fil grossier).
TRADE_API = r"""
TRADE = { { "Tissus", "header" }, { "Rouleau d'étoffe de lin", "easy", 2996 }, { "Chemise rouge", "optimal", 2575 },
  { "Gants en lin", "trivial", 2595 } }
REAGENTS = { [2] = { { 2589, 2 } }, [3] = { { 2996, 1 }, { 2320, 1 } }, [4] = { { 2589, 1 } } }
function GetTradeSkillNumMade(i) return 1, 1 end
function GetTradeSkillNumReagents(i) return REAGENTS[i] and #REAGENTS[i] or 0 end
function GetTradeSkillReagentInfo(i, r) return "composant", nil, REAGENTS[i][r][2], 0 end
function GetTradeSkillReagentItemLink(i, r) return "|Hitem:" .. REAGENTS[i][r][1] .. ":0|h" end
function field(t, k) return rawget(t, k) end
COUNTS = { [2589] = 27 }  -- sacs et banque
function GetItemCount(id, bank) return COUNTS[id] or 0 end
"""

DATA = """WowPlannerData = { ts = 1794990000, generated = 1794990000,
items = { [2589]={100,100,50}, [2996]={500,500,10}, [2575]={2000,2000,5} }, vendor = { [2320]=10 } }"""


def texts(g, attr):
    """Textes des boutons de l'addon qui portent `attr` (lignes de la liste ou du détail), dans l'ordre de création."""
    get, out = g.field, []
    for f in g.frames.values():
        text, right = get(f, "text"), get(f, "right")
        if get(f, attr) is not None and text is not None and get(text, "label"):
            out.append((get(text, "label"), (get(right, "label") or "") if right is not None else "", f))
    return out


def frame(g, **wanted):
    return next(f for f in g.frames.values() if all(g.field(f, k) == v for k, v in wanted.items()))


def test_trade_window():
    lua = run_addon(None, TRADE_API, DATA)
    g = lua.globals()
    g.fire("ADDON_LOADED", "WowPlanner")
    g.fire("PLAYER_LOGIN")
    g.fire("TRADE_SKILL_SHOW")
    couture = g.WowPlannerDB.chars["Elwyn - Forever"].trade.Couture
    assert couture.rank == 215 and couture.max == 225
    shirt = couture.r["Chemise rouge"]
    assert shirt.item == 2575 and shirt.color == "optimal" and shirt.reagents[1][1] == 2996

    # Monter : coût d'un point, stock déduit. Le Rouleau ne coûte rien (27 Étoffes de lin en stock) ; la Chemise :
    # Rouleau fabriqué (2 × 100 = 200, moins cher que 500 à l'HdV) + Fil grossier au marchand (10). Gants gris : absents.
    g.SlashCmdList.WOWPLANNER("metiers")
    rows = [(t, r) for t, r, f in texts(g, "recipe")]
    assert [t.split("|r")[0][10:] for t, _ in rows] == ["Rouleau d'étoffe de lin", "Chemise rouge"]
    assert rows[0][1].startswith("0c") and rows[1][1].startswith("210c")

    # Détail de la Chemise : composants, stock, à acheter, prix et source ; vendue à l'HdV.
    shirt_row = next(f for t, r, f in texts(g, "recipe") if "Chemise" in t)
    shirt_row.scripts.OnClick(shirt_row)
    lines = [(t, r) for t, r, f in texts(g, "item") if "tu en as" in t]
    assert lines[0][0].startswith("1 × objet") and "à acheter : 1" in lines[0][1] and "200c" in lines[0][1]
    assert "fab." in lines[0][1] and "10c" in lines[1][1] and "marchand" in lines[1][1]
    detail = next(f for f in g.frames.values() if g.field(f, "totals") is not None)
    text = detail.totals.label
    assert "À payer (stock déduit) : |cffffd100210c" in text and "+1690c" in text  # 2000 × 0,95 − 210

    # Rentable : la Chemise d'abord (+1 690), puis le Rouleau (475 − 200).
    tab = frame(g, label="Rentable")
    tab.scripts.OnClick(tab)
    rows = [(t, r) for t, r, f in texts(g, "recipe") if f.shown]
    assert "Chemise" in rows[0][0] and "+1690c" in rows[0][1] and "+275c" in rows[1][1]

    # Courses : ce qui manque part dans l'onglet Courses du panneau de l'HdV.
    shop = frame(g, label="Ajouter aux courses")
    shop.scripts.OnClick(shop)
    assert dict(g.WowPlannerDB.shopping.items()) == {2996: 1, 2320: 1}
    assert "2 composant(s) ajouté(s) aux courses" in " ".join(g.printed.values())
