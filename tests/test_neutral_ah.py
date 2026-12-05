"""Hôtel des ventes neutre (Baie-du-Butin) comparé à celui de l'Alliance : le trouver, le relever, les écarts, l'addon."""
from __future__ import annotations

import time

from wowplanner.auctions import FACTION_CUT, NEUTRAL_CUT, PricePoint, neutral_house
from wowplanner.db import Database

# Liste réelle de Forever (/data/wow/ruleset/1/auctions/, décembre 2026), réduite.
INDEX = {"auctions": [
    {"name": "Hôtel des ventes de l’Alliance", "id": i} for i in (110, 111, 112)
] + [{"name": "Hôtel des ventes de la Horde", "id": i} for i in (113, 114, 115)] + [
    {"name": "Hôtel des ventes des Flots noirs", "id": i} for i in (116, 117, 118)
] + [{"name": "Hôtel des ventes de l’Alliance", "id": 119}, {"name": "Hôtel des ventes des Flots noirs", "id": 121}]}


def test_neutral_house_from_index():
    assert neutral_house(INDEX, 111) == 117  # même rang que 111 parmi les hôtels de l'Alliance
    assert neutral_house(INDEX, 110) == 116 and neutral_house(INDEX, 119) == 121
    assert neutral_house(INDEX, 114) == 117  # Horde
    assert neutral_house(INDEX, 999) is None and neutral_house({}, 111) is None


def test_gaps_and_addon_prices(tmp_path):
    db = Database(tmp_path / "t.db")
    db.conn.executemany("INSERT INTO ah_items (id, name, search, quality) VALUES (?, ?, 'x', 'COMMON')",
                        [(1, "Cher ici"), (2, "Cher là-bas"), (3, "Pareil")])
    db.conn.commit()
    now = int(time.time()) // 3600 * 3600
    db.store_ah_snapshot(now, {1: PricePoint(10000, 10000, 5, 2), 2: PricePoint(1000, 1000, 9, 3),
                               3: PricePoint(500, 500, 1, 1)})
    db.store_ah_snapshot(now, {1: PricePoint(5000, 5000, 3, 1), 2: PricePoint(3000, 3000, 4, 2),
                               3: PricePoint(500, 500, 1, 1)}, neutral=True)
    assert db.ah_neutral_snapshot_time() == now and db.ah_neutral(1)["quantity"] == 3
    cuts = (FACTION_CUT, NEUTRAL_CUT)
    # Acheter à Baie-du-Butin (50 pa), revendre à l'Alliance (1 po, moins 5 %) : 45 pa à l'unité.
    (row,) = db.ah_gaps(True, cuts, 1, 10)
    assert (row["item_id"], row["buy_price"], row["sell_price"], row["gain"]) == (1, 5000, 10000, 4500)
    # Dans l'autre sens, la commission du neutre (15 %) : 30 pa × 0,85 − 10 pa = 15,5 pa.
    (row,) = db.ah_gaps(False, cuts, 1, 10)
    assert (row["item_id"], row["gain"]) == (2, 1550)
    assert db.ah_gaps(False, cuts, 2000, 10) == []  # sous le gain minimum
    # Data.lua : le prix neutre en 4e valeur ; l'ancienne route du client garde 4 colonnes.
    rows = {r[0]: r for r in db.addon_prices(now)}
    assert rows[1][4] == 5000 and rows[2][4] == 3000
    from wowplanner.quests import lua_data
    text = lua_data({"ts": now, "generated": now, "items": list(rows.values())}, {}, [])
    assert "[1]={10000,10000,0,5000}," in text
    db.close()


def test_addon_tooltip_shows_booty_bay():
    from test_addon import run_addon

    data = "WowPlannerData = { ts = 1795000000, generated = 1795000000, items = { [2589]={1000,1000,4,1500} } }"
    lua = run_addon(None, "", data)
    g = lua.globals()
    g.fire("ADDON_LOADED", "WowPlanner")
    g.fire("PLAYER_LOGIN")
    lines = " | ".join(g.hover("|Hitem:2589:0|h", None).values())
    assert "Baie-du-Butin (l'unité)|r = 1500c (+50 %)" in lines
