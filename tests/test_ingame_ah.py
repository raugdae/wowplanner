"""Hôtel des ventes dans le jeu : relevé complet par l'addon (C_AuctionHouse.ReplicateItems), panneau à côté de l'HdV,
envoi par le client, prix repris par le site et redonnés à l'addon."""
from __future__ import annotations

import asyncio
import json
import time

import pytest

from test_addon import client, lua_to_python, run_addon, to_lua
from wowplanner.addon import hash_token
from wowplanner.auctions import PricePoint, parse_ingame_scans
from wowplanner.db import Database

# Interface actuelle de l'HdV : 4 annonces (numérotées à partir de 0), dont une sans achat immédiat ; la recherche
# d'un objet « marchandise » (2589) renvoie trois lignes, la moins chère d'abord, la 2e étant la nôtre.
AH_API = r"""
timers = {}
C_Timer = { After = function(delay, fn) timers[#timers + 1] = { delay, fn } end }
function tick()  -- lance les minuteries à 0 s (lecture du relevé par morceaux)
  local again = true
  while again do
    again = false
    for i, t in ipairs(timers) do
      if t[1] == 0 then table.remove(timers, i); t[2](); again = true; break end
    end
  end
end
function UnitFactionGroup() return "Alliance" end
ZONE = "Hurlevent"
function GetMinimapZoneText() return ZONE end
REPLICATE = {
  [0] = { 2589, 20, 24000 }, [1] = { 2589, 5, 5000 }, [2] = { 4306, 1, 0 }, [3] = { 14047, 2, 3000 },
}
replicated = 0
C_AuctionHouse = {
  ReplicateItems = function() replicated = replicated + 1 end,
  GetNumReplicateItems = function() return 4 end,
  GetReplicateItemInfo = function(i)
    local a = REPLICATE[i]
    if not a then return nil end
    return "objet", nil, a[2], 1, true, 1, 0, 0, 0, a[3], 0, false, nil, "Vendeur", nil, 0, a[1], true
  end,
  GetNumCommoditySearchResults = function() return 3 end,
  GetCommoditySearchResultInfo = function(id, i)
    return ({ { unitPrice = 900, quantity = 10 }, { unitPrice = 950, quantity = 4, containsOwnerItem = true },
      { unitPrice = 1000, quantity = 7 } })[i]
  end,
}
AuctionHouseFrame = CreateFrame("Frame", "AuctionHouseFrame")
AuctionHouseFrame.SearchBar = { SearchBox = CreateFrame("EditBox") }
searched = nil
AuctionHouseFrame.SearchBar.StartSearch = function(self) searched = self.SearchBox:GetText() end
"""

DATA = """WowPlannerData = { ts = 1794990000, generated = 1794990000, items = { [2589]={1200,1500,40,1300} },
gaps = { a = {{14047,500,1500,775,"Étoffe runique"}}, n = {} } }"""


def test_addon_scans_the_auction_house():
    lua = run_addon(None, AH_API, DATA)
    g = lua.globals()
    g.fire("ADDON_LOADED", "WowPlanner")
    g.fire("PLAYER_LOGIN")
    g.fire("AUCTION_HOUSE_SHOW")
    panel = g.WowPlannerAuctionPanel
    assert panel is not None and panel.shown
    panel.scanButton.scripts.OnClick(panel.scanButton)
    assert g.replicated == 1
    g.fire("REPLICATE_ITEM_LIST_UPDATE")
    g.tick()
    scan = g.WowPlannerDB.scans.alliance
    entries = dict(e.split(":", 1) for e in scan.data.split(","))
    # Plus bas à l'unité (24 000 / 20 = 1 200 ; 5 000 / 5 = 1 000), quantités additionnées ; enchère seule ignorée.
    assert entries == {"2589": "1000:25", "14047": "1500:2"} and scan["items"] == 2 and scan.n == 4
    assert scan.char == "Elwyn" and scan.ts == 1795000000
    # Pas deux relevés en 15 minutes (règle du jeu).
    panel.scanButton.scripts.OnClick(panel.scanButton)
    assert g.replicated == 1 and "15 minutes" in " ".join(g.printed.values())

    # Infobulle : le relevé est plus récent que les prix du site.
    lines = " | ".join(g.hover("|Hitem:2589:0|h", None).values())
    assert "Relevé en jeu, Alliance (0 min)|r = 1000c" in lines

    # Objet cherché : le moins cher hors de nos annonces, prix conseillé 1 pc dessous, prix du site.
    g.fire("COMMODITY_SEARCH_RESULTS_UPDATED", 2589)
    shown = [(l.left.label or "") + " = " + (l.right.label or "") for l in panel.itemLines.values()]
    text = " | ".join(shown)
    assert "Moins cher maintenant = 900c" in text and "Prix de vente conseillé = |cffff8080899c|r" in text
    assert "Bien sous le prix habituel" in text  # 899 < 70 % de 1 500 (médian du site)
    assert "Baie-du-Butin (site) = 1300c" in text and "Ton relevé (0 min) = 1000c" in text

    # Listes d'achat : écarts à l'Alliance (acheter ici, revendre à Baie-du-Butin) ; clic = recherche à l'HdV.
    panel.tabs.gaps.scripts.OnClick(panel.tabs.gaps)
    row = panel.rows[1]
    assert "Étoffe runique" in row.text.label and "+775c" in row.right.label
    row.scripts.OnClick(row, "LeftButton")
    assert g.searched == "Étoffe runique"

    # Le client envoie le relevé avec l'inventaire.
    saved = "WowPlannerDB = " + to_lua(lua_to_python(g.WowPlannerDB)) + "\n"
    payload = client.inventory_payload(client.parse_lua_assignments(saved))
    (sent,) = payload["scans"]
    assert sent["house"] == "alliance" and sent["char"] == "Elwyn" and sent["ts"] == 1795000000
    (parsed,) = parse_ingame_scans(json.loads(json.dumps(payload["scans"])), 1795000000)
    assert parsed.items == {2589: (1000, 25), 14047: (1500, 2)}


def test_booty_bay_scan_goes_to_the_neutral_house():
    lua = run_addon(None, AH_API + 'ZONE = "Baie-du-Butin"', DATA)
    g = lua.globals()
    g.fire("ADDON_LOADED", "WowPlanner")
    g.fire("AUCTION_HOUSE_SHOW")
    g.WowPlannerAuctionPanel.scanButton.scripts.OnClick(g.WowPlannerAuctionPanel.scanButton)
    g.fire("REPLICATE_ITEM_LIST_UPDATE")
    g.tick()
    assert g.WowPlannerDB.scans.neutral is not None and g.WowPlannerDB.scans.alliance is None


def test_scan_parsing_limits():
    now = 1795000000
    raw = [{"house": "alliance", "ts": now, "char": "Elwyn", "data": "1:100:2,2:0:5,x,3:50:1"},
           {"house": "horde", "ts": now, "data": "1:1:1"},  # hôtel que le site ne suit pas
           {"house": "neutral", "ts": now - 3 * 86400, "data": "1:1:1"},  # trop vieux
           {"house": "neutral", "ts": now, "data": ""}]
    (scan,) = parse_ingame_scans(raw, now)
    assert scan.house == "alliance" and scan.items == {1: (100, 2), 3: (50, 1)}
    assert parse_ingame_scans("pas une liste", now) == []


def test_site_takes_ingame_scans(tmp_path):
    aiohttp = pytest.importorskip("aiohttp")
    from wowplanner.web import WebSite

    db = Database(tmp_path / "t.db")
    site = WebSite(db, lambda: 1)
    uid, now = 77, int(time.time())
    db.conn.execute(
        "INSERT INTO characters (user_id, name, wow_class, race, created_at) VALUES (?, 'Elwyn', 'mage', 'humain', 0)",
        (uid,))
    db.conn.executemany("INSERT INTO ah_items (id, name, search, quality) VALUES (?, ?, 'x', 'COMMON')",
                        [(2589, "Étoffe de lin"), (14047, "Étoffe runique")])
    db.conn.execute("""INSERT INTO ah_items (id, name, search, quality, purchase_price, purchase_quantity)
                       VALUES (2320, 'Fil grossier', 'x', 'COMMON', 50, 5)""")  # 5 fils pour 50 pc au marchand
    db.conn.commit()
    api_ts = now // 3600 * 3600 - 3600
    db.store_ah_snapshot(api_ts, {2589: PricePoint(1200, 1500, 50, 4), 14047: PricePoint(3000, 3000, 9, 3)})
    db.store_ah_snapshot(api_ts, {2589: PricePoint(1300, 1300, 5, 1), 14047: PricePoint(500, 500, 4, 2)},
                         neutral=True)
    token = "wp_test"
    db.set_addon_token(uid, hash_token(token), now)
    scan = {"house": "alliance", "ts": now - 60, "char": "Elwyn", "data": "2589:1000:25"}
    got = {}

    async def scenario():
        await site.start("127.0.0.1", 0)
        port = next(iter(site._runner.sites))._server.sockets[0].getsockname()[1]
        base, auth = f"http://127.0.0.1:{port}", {"Authorization": f"Bearer {token}"}
        chars = [{"name": "Elwyn", "bags": {}}]
        async with aiohttp.ClientSession() as s:
            for key, scans in (("stranger", [{**scan, "char": "Quelquun"}]), ("ok", [scan]), ("again", [scan])):
                async with s.post(base + "/api/addon/inventaire", headers=auth,
                                  json={"characters": chars, "scans": scans}) as r:
                    got[key] = await r.json()
            async with s.get(base + "/api/addon/data", headers=auth) as r:
                got["data"] = await r.text()
        await site.stop()

    asyncio.run(scenario())
    assert "scans" not in got["stranger"]  # relevé d'un perso qui n'est pas à lui : ignoré
    assert got["ok"]["scans"] == {"stored": 1, "items": 1} and "scans" not in got["again"]  # déjà reçu
    assert db.ah_ingame(2589)["alliance"]["min_price"] == 1000 and db.ah_ingame_time("alliance") == now - 60
    # Relevé en jeu plus récent que l'API : son prix le plus bas passe devant (médian et ventes restent ceux de l'API).
    assert "[2589]={1000,1500,0,1300}," in got["data"]
    # Listes d'achat de l'addon : acheter au neutre (5 pa), revendre ici (30 pa, moins 5 %) : 23,5 pa.
    assert 'gaps = { a = {}, n = {{14047,500,3000,2350,"Étoffe runique"}} },' in got["data"]
    assert "vendor = {[2320]=10}," in got["data"]  # composants vendus par les marchands, à l'unité (fenêtre Métiers)
    # Un relevé plus ancien que celui déjà gardé ne le remplace pas.
    assert not db.store_ingame_scan("alliance", now - 3600, {2589: (5, 1)})
    db.close()
