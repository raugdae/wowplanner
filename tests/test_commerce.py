"""Réputation Commerce (Administration commerciale d'Azeroth) : lecture de l'API, calcul du moins cher, page du site,
Data.lua et relevés de l'addon."""
from __future__ import annotations

import asyncio

import pytest

from wowplanner import commerce

# Réponses réelles de l'API (static-forever, 03/12/2026), réduites à ce qui sert.
WRIT_ITEM = {"id": 264053, "name": "Commission d’artisan : kilt coloré", "preview_item": {
    "name_description": {"display_string": "Compagnon"},
    "item_starts_quest": {"quest": {"id": 94253, "name": "Commission d’artisan : kilt coloré"}}}}
WRIT_QUEST = {"id": 94253, "is_daily": True, "rewards": {"reputations": [
    {"reward": {"id": 2586, "name": "Administration commerciale d’Azeroth"}, "value": 75},
    {"reward": {"id": 2587, "name": "Transports logistiques Durotar"}, "value": 75}]}}


def test_parse_and_targets():
    row = commerce.parse_writ(WRIT_ITEM, WRIT_QUEST)
    assert row == {"item_id": 264053, "quest_id": 94253, "name": "Commission d’artisan : kilt coloré",
                   "rank": "compagnon", "rep": 75, "daily": True}
    expert = dict(WRIT_ITEM, preview_item=dict(WRIT_ITEM["preview_item"], name_description={"display_string": "Expert"}))
    assert commerce.parse_writ(expert, None)["rep"] == 125  # quête illisible : réputation du rang
    sealed = {"id": 262889, "name": "Commission d’expert scellée", "preview_item": {}}
    assert commerce.parse_writ(sealed, None) is None

    names = {commerce.norm("Kilt coloré"): [10048], commerce.norm("Potion de mana inférieure"): [287969, 3385]}
    assert commerce.find_target(264053, "Commission d’artisan : kilt coloré", names) == 10048
    # Deux objets du même nom : l'objet d'origine (plus petit identifiant).
    assert commerce.find_target(1, "Commission d’artisan : potion de mana inférieure", names) == 3385
    # Traduction différente : table WRIT_TARGETS.
    assert commerce.find_target(264133, "Commission d’artisan : coutelas d’ébène", names) == 7947
    assert commerce.norm("Élixir d’Agilité") == commerce.norm("Elixir d'agilité")


def test_crates_table():
    """Table vérifiée contre l'API : 30 caisses, chaque lot une seule fois, rangs et niveaux cohérents."""
    assert len(commerce.CRATES) == 30 and len(commerce.CRATES_BY_ID) == 30
    levels = {"apprenti": 10, "compagnon": 10, "expert": 20, "artisan": 35}
    for c in commerce.CRATES:
        assert c.level == levels[c.rank] and c.favor > 0 and c.options
    wool = commerce.CRATES_BY_ID[248688]
    assert (20, 2592) in wool.options  # 20 étoffes de laine (le guide disait 40)
    assert (20, 11370) in commerce.CRATES_BY_ID[248697].options  # minerai de sombrefer


class Row(dict):
    """Ligne du catalogue (sqlite3.Row) simulée."""


def item(item_id, price, name="x", purchase=None):
    return Row(id=item_id, name=name, quality="COMMON", min_price=price, purchase_price=purchase,
               purchase_quantity=1, icon=None)


class Recipe:
    def __init__(self, reagents, crafters):
        self.reagents, self.crafters, self.crafted_quantity = reagents, crafters, 1.0


def sample():
    """(commissions, catalogue avec prix, recettes de la guilde) d'exemple."""
    items = {
        264053: item(264053, 2000), 10048: item(10048, 9000),  # kilt : 90 pa à l'HdV
        264035: item(264035, 4000), 7506: item(7506, 4500),
        2592: item(2592, 50), 2319: item(2319, 300), 4306: item(4306, 100),  # laine, cuir moyen, soie
        248688: item(248688, 300),  # caisse de textiles de compagnon, vide
        248692: item(248692, 80),  # caisse de minerai d'expert, vide (sans lot en vente)
        262888: item(262888, 5000),
    }
    recipes = {10048: Recipe([(2, "Laine", 2592), (1, "Cuir", 2319)], ["Hollie"])}  # 4 pa : moins cher que l'HdV
    writs = [
        {"item_id": 264053, "name": "Commission d’artisan : kilt coloré", "rank": "compagnon", "rep": 75,
         "target_id": 10048, "target_qty": 1, "qty_seen": 1, "quest_id": 94253},
        {"item_id": 264035, "name": "Commission d’artisan : télécommande", "rank": "compagnon", "rep": 75,
         "target_id": 7506, "target_qty": 2, "qty_seen": 0},
        {"item_id": 264999, "name": "Commission d’artisan : sans prix", "rank": "expert", "rep": 125,
         "target_id": None, "target_qty": 1, "qty_seen": 0},
    ]
    return writs, items, recipes


def test_compute():
    writs, items, recipes = sample()
    c = commerce.compute(writs, items, recipes)
    kilt, remote, unknown = c.writs
    assert kilt.target.source == "fabrication" and kilt.target.unit == 400 and kilt.target.crafters == ["Hollie"]
    assert kilt.total == 2400 and kilt.per_rep == 32
    assert remote.total == 4000 + 2 * 4500 and remote.target.source == "hdv"
    assert unknown.total is None and c.best_writs() == [kilt, remote]
    # Faveur : caisse de textiles de compagnon (3 pa) + 20 laines (10 pa) = 13 pa pour 10 Faveurs.
    assert c.favor_crate.crate.id == 248688 and c.favor == 130
    # Faux reçu : caisse vide la moins chère (80 pc) + 15 Faveurs.
    assert c.empty_crate.crate.id == 248692 and c.receipt_total == 80 + 15 * 130
    assert c.receipt_per_rep == pytest.approx((80 + 1950) / 50)
    # Scellée compagnon : 50 pa + coût moyen des objets compagnon ((400 + 9000) / 2).
    assert c.sealed_total("compagnon") == 5000 + 4700 and c.sealed_per_rep("expert") is None
    assert commerce.item_ids(writs, recipes) >= {264053, 10048, 2592, 2319, 248688, 262902}

    lua = pytest.importorskip("lupa").LuaRuntime()
    lua.execute("data = {" + commerce.lua_commerce(c) + "}")
    t = lua.globals().data.commerce
    assert list(t.w[264053].values()) == [1, 75, 10048, 1, 2400, "f", 2000, 94253]
    assert t.w[264999][5] is None and t.fav == 130 and t.rec[2] == 248692
    assert t.c[248688][1] == 10 and t.s[262888][3] == 9700


def test_writ_reports():
    raw = {"quests": [
        {"id": 94253, "title": "Commission d’artisan : kilt coloré", "need": [{"item": 10048, "name": "Kilt coloré",
                                                                              "qty": 2}]},
        {"id": 94235, "need": [{"name": "Télécommande universelle gnome", "qty": 1}]},
        {"id": 5, "title": "quête normale"},
        {"id": 6, "need": [{"item": 1, "qty": 0}]},  # quantité impossible
        {"id": 7, "need": [{"item": 1, "qty": 1}, {"item": 2, "qty": 1}]},  # deux objets : pas une commission
    ]}
    assert commerce.parse_writ_reports(raw) == [(94253, 10048, "Kilt coloré", 2),
                                                (94235, None, "Télécommande universelle gnome", 1)]
    assert commerce.parse_writ_reports(None) == []


def test_page_and_storage(tmp_path):
    aiohttp = pytest.importorskip("aiohttp")
    from wowplanner.db import Database
    from wowplanner.web import WebSite

    db = Database(tmp_path / "t.db")
    db.conn.executemany("INSERT INTO ah_items (id, name, search, quality) VALUES (?, ?, ?, 'COMMON')", [
        (264053, "Commission d’artisan : kilt coloré", "x"), (10048, "Kilt coloré", "x"),
        (7506, "Télécommande universelle gnome", "x"), (248692, "Caisse détournée : minerai d’expert", "x"),
    ])
    db.conn.executemany("INSERT INTO ah_latest (item_id, ts, min_price, median_price, quantity, listings) "
                        "VALUES (?, 1795000000, ?, ?, 5, 1)", [(264053, 2000, 2000), (10048, 9000, 9000),
                                                               (248692, 80, 80)])
    db.conn.commit()
    names = db.item_ids_by_name({commerce.norm("kilt coloré")}, commerce.norm)
    row = commerce.parse_writ(WRIT_ITEM, WRIT_QUEST)
    row["target_id"] = commerce.find_target(264053, row["name"], names)
    db.store_commerce_writs([row], 100)
    assert db.commerce_writs()[0]["target_id"] == 10048 and not db.commerce_writs()[0]["qty_seen"]
    version = db.commerce_version()
    # Relevé de l'addon : quantité vue en jeu, gardée à la synchro suivante.
    assert db.store_writ_reports([(94253, 10048, "Kilt coloré", 3)], 200, commerce.norm) == 1
    db.store_commerce_writs([dict(row, target_id=1)], 300)
    w = db.commerce_writs()[0]
    assert (w["target_id"], w["target_qty"], w["qty_seen"]) == (10048, 3, 1) and db.commerce_version() != version

    site = WebSite(db, lambda: 42)
    pages = {}

    async def scenario():
        await site.start("127.0.0.1", 0)
        port = next(iter(site._runner.sites))._server.sockets[0].getsockname()[1]
        async with aiohttp.ClientSession() as session:
            async with session.get(f"http://127.0.0.1:{port}/commerce") as resp:
                pages["status"], pages["body"] = resp.status, await resp.text()
        await site.stop()

    asyncio.run(scenario())
    body = pages["status"], pages["body"]
    assert body[0] == 200
    page = body[1]
    assert "Réputation Commerce" in page and "Kilt coloré" in page and "3 × " in page
    assert "Les plus rentables en ce moment" in page and "Faux reçu" in page and "Pour 1 000" not in page
    db.close()


# API du jeu pour la fenêtre de remise d'une commission et les noms d'objets.
QUEST_API = r"""
NAMES = { [264053] = "Commission d’artisan : kilt coloré", [10048] = "Kilt coloré", [248688] = "Caisse détournée : textiles de compagnon",
  [2592] = "Etoffe de laine", [248692] = "Caisse détournée : minerai d’expert" }
function GetItemInfo(id) return NAMES[id], "|Hitem:" .. id .. ":0|h", nil, nil, nil, nil, nil, nil, nil, nil, 100 end
function GetItemCount(id) return id == 264053 and 1 or 0 end
completed = {}
C_QuestLog = { IsQuestFlaggedCompleted = function(q) return completed[q] or false end }
timers = {}
C_Timer = { After = function(delay, fn) timers[#timers + 1] = fn end }
function GetQuestID() return 94253 end
function GetTitleText() return "Commission d’artisan : kilt coloré" end
function GetNumQuestItems() return 1 end
function GetQuestItemInfo(kind, i) return "Kilt coloré", "icone", 2 end
function GetQuestItemLink(kind, i) return "|cff1eff00|Hitem:10048::::|h[Kilt coloré]|h|r" end
"""


def test_addon_commerce():
    """Addon : infobulles d'une commission et d'une caisse, fenêtre Commerce, relevé de la commission rendue."""
    from wowplanner.quests import lua_data
    from test_addon import run_addon

    writs, items, recipes = sample()
    block = commerce.lua_commerce(commerce.compute(writs, items, recipes))
    data = lua_data({"ts": 1795000000 - 3600, "generated": 1795000000, "items": []}, {}, [], commerce=block)
    lua = run_addon(None, QUEST_API, data)
    g = lua.globals()
    g.fire("ADDON_LOADED", "WowPlanner")
    g.fire("PLAYER_LOGIN")

    tip = " | ".join(g.hover("|Hitem:264053:0|h").values())
    assert "Compagnon" in tip and "75 de réputation" in tip and "1 × Kilt coloré (fab.)" in tip
    assert "Coût de la commission = 2400c" in tip and "dont la commission à l'HdV = 2000c" in tip
    assert "1 000" not in tip
    g.completed[94253] = True
    assert "Déjà rendue aujourd'hui" in " | ".join(g.hover("|Hitem:264053:0|h").values())
    crate = " | ".join(g.hover("|Hitem:248688:0|h").values())
    assert "10 Faveurs marchandes" in crate and "20 × Etoffe de laine" in crate and "(130c la Faveur)" in crate

    g.SlashCmdList.WOWPLANNER("commerce")
    assert g.WowPlannerCommerce.shown
    labels = lua.eval("""function()
      local out = {}
      for _, f in ipairs(frames) do
        local t, r = rawget(f, "text"), rawget(f, "right")
        if t and f.shown and rawget(t, "label") then out[#out + 1] = { t.label, r and rawget(r, "label") or "" } end
      end
      return out
    end""")()
    shown = [(row[1], row[2]) for row in labels.values()]
    # Le plus rentable d'abord : le kilt, puis la télécommande, puis le faux reçu ; à droite, le coût d'une commission.
    kilt = next(i for i, (t, _) in enumerate(shown) if "kilt coloré" in t)
    receipt = next(i for i, (t, _) in enumerate(shown) if "Faux reçu" in t)
    assert kilt < receipt and "(dans tes sacs)" in shown[kilt][0] and "rendue aujourd'hui" in shown[kilt][0]
    assert shown[kilt][1] == "2400c" and shown[receipt][1] == f"{80 + 15 * 130}c"

    # Commission rendue : objet exact et quantité notés pour le site (chasse au trésor).
    g.fire("QUEST_PROGRESS")
    need = g.WowPlannerDB.hunt.quests[94253].need[1]
    assert (need.item, need.name, need.qty) == (10048, "Kilt coloré", 2)
