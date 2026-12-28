"""Récoltes datées (moyennes par période, avant / après un patch) et sessions de farm : addon (Lua, lupa), client,
site (/api/addon/inventaire, pages Récolte et Mes sessions) et outils MCP recolte / sessions_farm."""
from __future__ import annotations

import asyncio
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from test_addon import client, lua_to_python, run_addon, to_lua
from test_gather import LOOT_API, MAP_API
from wowplanner import assistant
from wowplanner.addon import hash_token
from wowplanner.auctions import PricePoint
from wowplanner.db import Database
from wowplanner.farm import FarmSession, current_valuations, frozen_valuation, parse_farm_sessions, per_hour
from wowplanner.gather import (GatherLoot, Harvest, PATCHES, before_after, make_period, parse_gather_log,
                               patch_time, period_rates)

TZ = ZoneInfo("Europe/Zurich")
PATCH = patch_time(PATCHES[-1], TZ)                    # 18/12/2026, minuit
DAY = 86400
ROYAL, LICHEN = 8845, 22784   # Sang-royal, Lichen à volants (numéros d'essai)

ZONES_API = r"""
ZONES = { [1429] = "Forêt d'Elwynn", [1437] = "Les Paluns" }
C_Map.GetMapInfo = function(m) return ZONES[m] and { name = ZONES[m] } end
"""


def ts(text: str) -> int:
    return int(datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=TZ).timestamp())


# ============================================================ récoltes datées : calcul

def royal(t: int, herbs: int, lichen: int = 0) -> Harvest:
    return Harvest(t, "Sang-royal", "herb", 1437, {ROYAL: herbs, **({LICHEN: lichen} if lichen else {})})


def test_patch_config_and_periods():
    assert PATCHES[-1].date == "2026-12-18" and PATCHES[-1].label
    now = ts("2026-12-28 12:00")
    p = make_period("patch", TZ, now)
    assert p.start == ts("2026-12-18 00:00") and p.end is None and not p.undated
    assert p.contains(ts("2026-12-18 00:00")) and not p.contains(ts("2026-12-17 23:59"))  # le jour du patch : après
    assert p.bounds(TZ) == {"depuis": "2026-12-18", "jusqua": None}
    assert make_period("tout", TZ, now).undated and make_period("7j", TZ, now).start == now - 7 * DAY
    dates = make_period("", TZ, now, "2026-12-10", "2026-12-17")
    assert dates.key == "dates" and dates.contains(ts("2026-12-17 23:59")) and not dates.contains(ts("2026-12-18 00:00"))
    assert dates.bounds(TZ) == {"depuis": "2026-12-10", "jusqua": "2026-12-17"}
    with pytest.raises(ValueError):
        make_period("", TZ, now, "18/12/2026")
    with pytest.raises(ValueError):
        make_period("", TZ, now, "2026-12-20", "2026-12-10")


def test_rates_by_period_before_after_and_undated():
    before = [royal(ts("2026-12-10 20:00") + i * 60, 2, lichen=1 if i % 4 == 0 else 0) for i in range(40)]
    same_day = [royal(ts("2026-12-18 09:30") + i * 60, 4) for i in range(10)]     # le jour du patch : après
    after = [royal(ts("2026-12-20 20:00") + i * 60, 4, lichen=1 if i % 5 == 0 else 0) for i in range(30)]
    harvests = before + same_day + after
    legacy = [GatherLoot("Sang-royal", "herb", 100, {ROYAL: (150, 100), LICHEN: (20, 20)})]  # sans date

    since = period_rates(harvests, legacy, make_period("patch", TZ, ts("2026-12-28 12:00")))["Sang-royal"]
    assert since.n == 40 and since.main == ROYAL and not since.unreliable
    per = {i: (p, r) for i, p, r in since.items}
    assert per[ROYAL] == (4.0, 1.0) and per[LICHEN] == (6 / 40, 6 / 40)  # 6 Lichen sur 40 récoltes après le patch

    everything = period_rates(harvests, legacy, make_period("tout", TZ, 0))["Sang-royal"]
    assert everything.n == 40 + 10 + 30 + 100  # les totaux sans date ne comptent que dans « tout »

    # Avant / après : récoltes datées seulement, le jour du patch du côté « après ».
    b, a = before_after(harvests, legacy, PATCH)
    assert b["Sang-royal"].n == 40 and a["Sang-royal"].n == 40
    assert dict((i, p) for i, p, _ in b["Sang-royal"].items)[ROYAL] == 2.0
    assert dict((i, r) for i, _, r in b["Sang-royal"].items)[LICHEN] == 0.25

    # Composant connu mais jamais tombé sur la période : 0 % ; moins de 30 récoltes : peu fiable.
    week = period_rates(same_day, legacy, make_period("", TZ, 0, "2026-12-18", "2026-12-18"))["Sang-royal"]
    assert week.n == 10 and week.unreliable and (LICHEN, 0.0, 0.0) in week.items

    # Période vide : aucun point.
    assert period_rates(harvests, legacy, make_period("", TZ, 0, "2026-11-01", "2026-11-02")) == {}


def test_parse_gather_log_rejects_bad_entries():
    now = ts("2026-12-28 12:00")
    raw = [{"t": now - 60, "name": "Sang-royal", "kind": "herb", "map": 1437, "items": {str(ROYAL): 4, str(LICHEN): 1}},
           {"t": now - 60, "name": "", "kind": "herb", "items": {"1": 1}},                 # sans nom
           {"t": 12, "name": "Sang-royal", "items": {"1": 1}},                             # date impossible
           {"t": now + 10 * DAY, "name": "Sang-royal", "items": {"1": 1}},                 # dans le futur
           {"t": now, "name": "Sang-royal", "items": {}},                                   # sans butin
           "n'importe quoi"]
    got = parse_gather_log(raw, now)
    assert got == [Harvest(now - 60, "Sang-royal", "herb", 1437, {ROYAL: 4, LICHEN: 1})]


# ============================================================ addon : journal des récoltes et sessions de farm

DATA = "WowPlannerData = { ts = 1795000000, generated = 1, items = { [785]={100,120,5}, [2589]={1200,1300,4} } }"


def addon(saved: dict | None = None, now: int = 1795000000):
    extra = MAP_API + LOOT_API + ZONES_API + f"\nNOW = {now}\n"
    if saved is not None:
        extra += "WowPlannerDB = " + to_lua(saved) + "\n"
    lua = run_addon(None, extra, DATA)
    g = lua.globals()
    g.fire("ADDON_LOADED", "WowPlanner")
    g.fire("PLAYER_LOGIN")
    return lua, g


def test_farm_session_counts_only_what_is_looted():
    lua, g = addon()
    ns = g.NS
    wool, linen = [2592, "Étoffe de laine"], [2589, "Étoffe de lin"]
    # Pas de session : le butin des monstres ne démarre rien (seule une récolte, ou « Démarrer », le fait).
    g.loot_message(*linen, 3)
    assert not ns.gatherSessionReport().running and ns.gatherSessionReport().quantity == 0
    ns.startFarmSession()
    t0 = g.NOW
    g.loot_message(*linen, 3)                                                 # monstres : 3 étoffes de lin
    g.fire("CHAT_MSG_MONEY", "Vous ramassez 1 Or, 2 Argent, 3 Cuivre")
    g.fire("CHAT_MSG_MONEY", "Votre part du butin est de 5 Cuivre.")         # en groupe
    # Rien d'autre ne compte : sacs du départ, banque, courrier, quête, craft, butin d'un autre joueur.
    g.fire("CHAT_MSG_LOOT", "Vous recevez l'objet : " + g.link(4306, "Étoffe de soie") + ".")
    g.fire("CHAT_MSG_LOOT", "Vous créez : " + g.link(2996, "Rouleau d'étoffe de lin") + ".")
    g.fire("CHAT_MSG_LOOT", "Bob reçoit le butin : " + g.link(2589, "Étoffe de lin") + "x5.")
    g.BAGS[0][4] = lua.table_from([14047, 20])
    for event in ("BANKFRAME_OPENED", "BAG_UPDATE", "MAIL_INBOX_UPDATE", "TRADE_CLOSED"):
        g.fire(event, 0)
    g.advance(120)                                                            # 2 min dans la Forêt d'Elwynn
    g.MAPID = 1437
    g.loot_message(*wool, 1)
    g.advance(60)
    r = ns.gatherSessionReport()
    assert r.running and r.quantity == 4 and r.money == 10208 and r.elapsed == 180
    # Valeur : le marchand (13 pa) bat l'HdV (12 pa moins 5 %) ; l'étoffe de laine n'a aucun prix : à part.
    assert r.value == 3 * 1300 + 10208 and list(r.unpriced.values()) == ["Étoffe de laine"]
    s = g.WowPlannerDB.farm.current
    assert s.char == "Elwyn" and s["items"][2589] == 3 and s["items"][2592] == 1 and s.start == t0
    assert s.zones["1429"].s == 120 and s.zones["1437"].s == 60 and s.zones["1437"].n == "Les Paluns"

    # Pause : sans gain, le chrono s'arrête 10 minutes après le dernier gain.
    g.advance(900)
    assert s.active == 120 + 600 and s.zones["1437"].s == 600

    # /reload ou déconnexion : la session survit, le temps hors ligne ne compte pas.
    g.fire("PLAYER_LOGOUT")
    saved = lua_to_python(g.WowPlannerDB)
    assert saved["farm"]["current"]["value"] == 3 * 1300 + 10208
    lua, g = addon(saved, now=g.NOW + 1800)                                   # revenu 30 minutes plus tard
    ns, s = g.NS, g.WowPlannerDB.farm.current
    assert s is not None and s.active == 720
    g.advance(30)
    assert s.active == 720                                                    # toujours en pause (pas de gain)
    ns.setFarmNote("  Tournée des Paluns  ")
    g.loot_message(*linen, 1)
    g.advance(60)                                                             # de retour en Forêt d'Elwynn
    assert s.active == 780 and s.note == "Tournée des Paluns" and s["items"][2589] == 4

    # Session oubliée : 3 h plus tard, terminée à son dernier gain ; la suivante démarre à la prochaine récolte.
    last = s.last
    g.NOW = g.NOW + 3 * 3600
    g.fire("PLAYER_LOGIN")
    farm = g.WowPlannerDB.farm
    assert farm.current is None and len(farm.done) == 1 and farm.done[1].stop == last and farm.done[1].active == 780
    g.loot_gather("Cast-1", lua.table_from([lua.table_from([785, "Mage royal", 2])]))
    assert farm.current.harvests == 1 and farm.current.nodes["Mage royal"] == 1 and farm.current["items"][785] == 2

    # Autre perso : la session du premier est terminée.
    lua.execute('function UnitName() return "Autre" end')
    g.advance(1)
    assert farm.current is None and len(farm.done) == 2

    # Ce que le client envoie au site.
    payload = client.farm_sessions_payload(lua_to_python(g.WowPlannerDB))
    first = payload[0]
    assert len(payload) == 2 and first["char"] == "Elwyn" and first["note"] == "Tournée des Paluns"
    assert first["active"] == 780 and first["money"] == 10208 and first["items"] == {"2589": 4, "2592": 1}
    assert first["value"] == 4 * 1300 + 10208 and first["per_hour"] == int((4 * 1300 + 10208) * 3600 / 780)
    assert not first["running"] and first["stop"] == last
    assert {z["name"]: z["s"] for z in first["zones"]} == {"Forêt d'Elwynn": 180, "Les Paluns": 600}


def test_old_gather_session_is_kept_as_approximate():
    old = {"gatherSession": {"start": 1794990000, "last": 1794990600, "nodes": 4, "items": {785: 8}, "names": {785: "Mage royal"}},
           "gatherLoot": {"Mage royal": {"n": 4, "kind": "herb", "items": {785: {"q": 8, "h": 4}}}}}
    lua, g = addon(old)
    farm = g.WowPlannerDB.farm
    assert g.WowPlannerDB.gatherSession is None and farm.current is None
    s = farm.done[1]
    assert s.approx and s.active == 600 and s.harvests == 4 and s["items"][785] == 8
    # Les anciens totaux sont figés à part (sans date), le journal daté démarre vide.
    assert g.WowPlannerDB.gatherLootLegacy["Mage royal"].n == 4 and g.WowPlannerDB.gatherLog is None
    saved = lua_to_python(g.WowPlannerDB)
    saved["gatherLoot"]["Mage royal"]["n"] = 9                              # récoltes datées depuis : pas recomptées
    assert client.gather_loot_payload(saved)[0]["n"] == 4


# ============================================================ site : envoi deux fois, pages, MCP

def farm_entry(**over) -> dict:
    entry = {"id": "1795000000-123456", "char": "Elwyn", "realm": "Forever", "start": ts("2026-12-27 23:30"),
             "stop": ts("2026-12-28 00:30"), "last": ts("2026-12-28 00:30"), "active": 3600, "running": False,
             "zones": [{"map": 1437, "name": "Les Paluns", "s": 3000}, {"map": 1429, "name": "Forêt d'Elwynn", "s": 600}],
             "items": {"2589": 10, "9999": 2}, "names": {"2589": "Étoffe de lin", "9999": "Truc rare"},
             "nodes": {"Sang-royal": 12}, "harvests": 12, "money": 5000, "note": "Paluns de nuit",
             "value": 10 * 1300 + 5000, "per_hour": 10 * 1300 + 5000, "price_ts": ts("2026-12-28 00:20")}
    entry.update(over)
    return entry


def prepare_db(tmp_path) -> Database:
    db = Database(tmp_path / "t.db")
    db.conn.executemany("INSERT INTO ah_items (id, name, search, quality, sell_price) VALUES (?, ?, 'x', 'COMMON', ?)",
                        [(2589, "Étoffe de lin", 1300), (ROYAL, "Sang-royal", 0), (LICHEN, "Lichen à volants", 0)])
    db.conn.execute(
        "INSERT INTO characters (user_id, name, wow_class, race, created_at) VALUES (77, 'Elwyn', 'mage', 'humain', 0)")
    db.conn.commit()
    # Relevé de l'HdV proche de la fin (minuit 20) puis relevé actuel, plus cher.
    db.store_ah_snapshot(ts("2026-12-28 00:20"), {2589: PricePoint(1200, 1300, 50, 4), LICHEN: PricePoint(9000, 9000, 3, 1)})
    db.store_ah_snapshot(ts("2026-12-28 10:00"), {2589: PricePoint(2000, 2100, 50, 4), LICHEN: PricePoint(9000, 9000, 3, 1)})
    return db


def test_farm_sessions_storage_and_values(tmp_path):
    db = prepare_db(tmp_path)
    now = ts("2026-12-28 12:00")
    store = lambda entries, uid=77: db.store_farm_sessions(  # noqa: E731
        uid, parse_farm_sessions(entries, now), now, lambda s: frozen_valuation(db, s))
    running = farm_entry(id="run-1", running=True, stop=None, start=ts("2026-12-28 10:30"), last=ts("2026-12-28 10:40"),
                         active=0, items={"2589": 1}, value=None, per_hour=None)
    assert store([farm_entry(), running]) == (2, 0)
    assert store([farm_entry(), running]) == (0, 0)                           # envoyée deux fois : pas de doublon
    assert store([farm_entry(), {**running, "active": 600, "items": {"2589": 3}}]) == (0, 1)  # en cours : mise à jour
    rows = {r["id"]: r for r in db.farm_sessions(77)}
    assert len(rows) == 2 and rows["run-1"]["running"] and rows["run-1"]["frozen_value"] is None

    # Valeur figée : relevé de minuit 20 (12 pa moins 5 % < marchand 13 pa), la même qu'en jeu ; l'objet sans prix
    # est à part.
    s = FarmSession.from_row(rows["1795000000-123456"])
    fixed = frozen_valuation(db, s)
    assert fixed.value == 10 * 1300 + 5000 == s.addon_value and fixed.unpriced == [(9999, 2)]
    assert fixed.price_ts == ts("2026-12-28 00:20") and rows["1795000000-123456"]["frozen_value"] == fixed.value
    assert per_hour(fixed.value, s.active) == s.addon_per_hour                # mêmes po/h que l'addon
    # Valeur actuelle : 20 pa moins 5 % = 19 pa à l'HdV, meilleur que le marchand.
    current = current_valuations(db, [s])[s.id]
    assert current.value == 10 * 1900 + 5000 and current.price_ts == ts("2026-12-28 10:00")
    # Durée nulle : pas de po/h (pas de division par zéro).
    assert per_hour(1000, 0) is None

    # La session en cours disparaît de l'envoi (terminée en jeu sans gain) : terminée ici à son dernier gain.
    assert store([farm_entry()]) == (0, 1)
    row = next(r for r in db.farm_sessions(77) if r["id"] == "run-1")
    assert not row["running"] and row["stop"] == ts("2026-12-28 10:40") and row["frozen_value"] == 3 * 1900 + 5000
    # À cheval sur minuit : la session compte au jour de son début.
    assert [r["id"] for r in db.farm_sessions(77, ts("2026-12-27 00:00"), ts("2026-12-28 00:00"))] == ["1795000000-123456"]
    # Un autre membre ne voit rien des sessions de 77.
    assert db.farm_sessions(78) == []
    db.close()


def test_mcp_tools_recolte_and_sessions_farm(tmp_path):
    db = prepare_db(tmp_path)
    now = ts("2026-12-28 12:00")
    db.conn.execute("INSERT INTO gather_nodes (map, x, y, kind, name, hits, first_ts, last_ts) "
                    "VALUES (1437, .5, .5, 'herb', 'Sang-royal', 3, 0, 0)")
    db.conn.commit()
    harvests = [royal(ts("2026-12-10 20:00") + i * 60, 2, lichen=1 if i % 4 == 0 else 0) for i in range(8)] + \
        [royal(ts("2026-12-18 08:00") + i * 60, 4) for i in range(5)]
    assert db.store_gather_harvests(77, harvests) == 13
    assert db.store_gather_harvests(77, harvests) == 0                       # deuxième synchro : rien de recompté
    db.store_gather_loot(78, [GatherLoot("Sang-royal", "herb", 50, {ROYAL: (100, 50), LICHEN: (5, 5)})], now)
    db.store_farm_sessions(77, parse_farm_sessions([farm_entry()], now), now, lambda s: frozen_valuation(db, s))
    db.store_farm_sessions(78, parse_farm_sessions([farm_entry(id="autre", char="Bob")], now), now,
                           lambda s: frozen_valuation(db, s))
    ctx = assistant.Context(db, 77, None, 0, TZ, now)
    run = lambda name, **args: assistant.call(ctx, name, args)  # noqa: E731

    # Par défaut : depuis le patch (le jour même compte), avec la période et le nombre de récoltes.
    got = run("recolte", ressource="lichen")                                  # trouvé par l'objet obtenu
    point = got["ressources"][0]
    assert point["point"] == "Sang-royal" and point["trouve_par"] == "objet obtenu sur ce point"
    assert got["periode"]["depuis"] == "2026-12-18" and got["periode"]["recoltes_datees"] == 5
    assert got["periode"]["recoltes_sans_date_exclues"] == 50
    loot = point["butin_par_recolte"]
    assert loot["recoltes_suivies"] == 5 and loot["peu_fiable"] and loot["principal"]["par_recolte"] == 4
    assert loot["composants_rares"] == [{"objet": "Lichen à volants", "id": LICHEN, "taux_pct": 0.0, "par_recolte": 0.0,
                                         "prix_unitaire_net": "85 pa 50 pc"}]
    split = point["avant_apres_patch"]
    assert split["avant"]["recoltes_suivies"] == 8 and split["avant"]["composants_rares"][0]["taux_pct"] == 25
    assert split["apres"]["recoltes_suivies"] == 5
    old = run("recolte", ressource="sang", depuis="2026-12-01", jusqua="2026-12-17")
    assert old["periode"]["recoltes_datees"] == 8 and old["ressources"][0]["butin_par_recolte"]["recoltes_suivies"] == 8
    empty = run("recolte", ressource="sang", depuis="2026-11-01", jusqua="2026-11-02")
    assert empty["periode"]["recoltes_datees"] == 0
    assert empty["ressources"][0]["butin_par_recolte"]["recoltes_suivies"] == 0
    with pytest.raises(assistant.ToolError):
        run("recolte", depuis="18/12/2026")

    # Sessions : seulement celles du joueur connecté.
    mine = run("sessions_farm")
    assert [s["session_id"] for s in mine["sessions"]] == ["1795000000-123456"]
    s = mine["sessions"][0]
    assert s["valeur_figee_pc"] == 18000 and s["po_heure_figee_pc"] == 18000 and s["valeur_actuelle_pc"] == 24000
    assert s["objets_sans_prix"] == ["Truc rare"] and s["zones"][0] == {"zone": "Les Paluns", "minutes": 50}
    assert s["releve_fige"]["date"] == "28/12/2026 00:20" and not s["en_cours"] and not s["peu_fiable"]
    assert mine["par_zone"][0]["zone"] == "Les Paluns" and mine["par_zone"][0]["peu_fiable"]
    detail = run("sessions_farm", session_id="1795000000-123456")["sessions"][0]
    assert detail["recoltes_par_point"] == {"Sang-royal": 12} and detail["affiche_en_jeu"]["valeur"] == "1 po 80 pa"
    with pytest.raises(assistant.ToolError):
        run("sessions_farm", session_id="autre")                              # session d'un autre joueur
    with pytest.raises(assistant.ToolError):
        run("sessions_farm", perso="Bob")
    assert run("sessions_farm", zone="elwynn")["sessions"] and not run("sessions_farm", zone="tanaris")["sessions"]
    assert run("sessions_farm", depuis="2026-12-28")["sessions"] == []        # commencée la veille (23 h 30)
    db.close()


def test_site_receives_harvests_and_sessions_and_shows_them_privately(tmp_path, monkeypatch):
    aiohttp = pytest.importorskip("aiohttp")
    from wowplanner.web import WebSite
    from wowplanner.webauth import SESSION_COOKIE, DiscordOAuth, sign

    db = prepare_db(tmp_path)
    now = int(time.time())
    token = "wp_test"
    db.set_addon_token(77, hash_token(token), now)
    site = WebSite(db, lambda: 1)
    secret = b"k" * 32

    async def is_member(user_id):
        return True
    site.enable_auth(DiscordOAuth(None, "1", "s", "https://wow.fr/auth/callback"), secret, is_member,
                     secure_cookies=False)
    mine = sign({"id": 77, "name": "Elwyn", "chk": now, "exp": now + 3600}, secret)
    other = sign({"id": 78, "name": "Bob", "chk": now, "exp": now + 3600}, secret)
    log = [{"t": now - 600, "name": "Sang-royal", "kind": "herb", "map": 1437, "items": {str(ROYAL): 4}}]
    body = {"characters": [{"name": "Elwyn", "bags": {}}], "gather_log": log,
            "farm_sessions": [farm_entry(start=now - 4000, stop=now - 300, last=now - 300)]}
    got = {}

    async def scenario():
        await site.start("127.0.0.1", 0)
        port = next(iter(site._runner.sites))._server.sockets[0].getsockname()[1]
        base, auth = f"http://127.0.0.1:{port}", {"Authorization": f"Bearer {token}"}
        async with aiohttp.ClientSession() as s:
            for key in ("first", "second"):                                   # même synchro, deux fois
                async with s.post(base + "/api/addon/inventaire", headers=auth, json=body) as r:
                    got[key] = await r.json()
        for who, cookie in (("mine", mine), ("other", other)):
            async with aiohttp.ClientSession(cookies={SESSION_COOKIE: cookie}) as s:
                for key, path in (("list", "/sessions"), ("detail", "/sessions/1795000000-123456"),
                                  ("gather", "/recolte?r=Sang-royal&periode=7j")):
                    async with s.get(base + path) as r:
                        got[(who, key)] = (r.status, await r.text())
        await site.stop()

    asyncio.run(scenario())
    assert got["first"]["gather_log"] == {"received": 1, "new": 1} and got["second"]["gather_log"]["new"] == 0
    assert got["first"]["farm_sessions"] == {"received": 1, "new": 1, "changed": 0}
    assert got["second"]["farm_sessions"] == {"received": 1, "new": 0, "changed": 0}
    status, page = got[("mine", "list")]
    assert status == 200 and "Paluns de nuit" in page and "Les Paluns" in page and "Comparaison par zone" in page
    assert 'class="ah-table sortable"' in page and "sans prix" in page
    status, page = got[("mine", "detail")]
    assert status == 200 and "Truc rare" in page and "Sang-royal × 12" in page and "En jeu, l'addon affichait" in page
    # Un autre membre ne voit pas ces sessions, ni leur détail.
    assert "Paluns de nuit" not in got[("other", "list")][1] and got[("other", "detail")][0] == 404
    status, page = got[("mine", "gather")]
    assert status == 200 and "7 derniers jours" in page and "1 récolte(s) datée(s)" in page and "peu fiable" in page
    db.close()
