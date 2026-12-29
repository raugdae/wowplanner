"""Conseiller IA : serveur MCP du site (protocole, jeton, limites) et ses outils (données réelles, dates des relevés,
seulement les persos du membre)."""
from __future__ import annotations

import asyncio
import json
import time

import pytest

UID, OTHER, TOKEN = 77, 88, "wpia_test"


def seeded(tmp_path):
    """Base avec un HdV (deux relevés, des ventes), un perso avec inventaire, métiers et une recette, et le perso
    d'un autre membre."""
    from wowplanner.auctions import ItemRecord, PricePoint
    from wowplanner.db import Database
    from wowplanner.webassistant import hash_token

    db = Database(tmp_path / "t.db")
    now = int(time.time()) // 3600 * 3600
    db.upsert_ah_items([
        ItemRecord(2589, "Étoffe de lin", "COMMON", 7, "Artisanat", 5, "Tissu", 5, 0, 13, True),
        ItemRecord(4306, "Étoffe de soie", "COMMON", 7, "Artisanat", 5, "Tissu", 25, 0, 150, True),
        ItemRecord(785, "Mage royal", "COMMON", 7, "Artisanat", 9, "Herbe", 15, 0, 25, True),
        ItemRecord(2996, "Rouleau d'étoffe de lin", "COMMON", 7, "Artisanat", 5, "Tissu", 5, 0, 40, True),
    ])
    db.store_ah_snapshot(now - 86400 - 60, {2589: PricePoint(40, 45, 100, 3), 4306: PricePoint(1500, 1600, 50, 4)})
    db.store_ah_snapshot(now, {2589: PricePoint(30, 35, 200, 5), 4306: PricePoint(1200, 1300, 80, 6),
                               785: PricePoint(400, 450, 30, 2), 2996: PricePoint(300, 320, 40, 3)})
    db.store_ah_sales(now - 3600, {2589: 12, 4306: 7})
    for uid, name in ((UID, "Elwyn Tétine"), (OTHER, "Grom")):
        db.conn.execute("INSERT INTO characters (user_id, name, wow_class, race, created_at) VALUES (?, ?, 'mage', "
                        "'humain', 0)", (uid, name))
        db.conn.execute("INSERT INTO guild_members (guild_id, user_id) VALUES (1, ?)", (uid,))
    elwyn = db.get_characters(UID)[0]
    grom = db.get_characters(OTHER)[0]
    db.replace_professions(elwyn.id, {"herboristerie": 75, "couture": 120})
    db.conn.execute("INSERT INTO recipes (id, profession, name_en, name, reagents, crafted_item_id, crafted_qty) "
                    "VALUES (2963, 'couture', 'Bolt of Linen Cloth', 'Rouleau d''étoffe de lin', ?, 2996, 1)",
                    (json.dumps([[2, "Étoffe de lin", 2589]]),))
    db.conn.execute("INSERT INTO character_recipes (character_id, recipe_id) VALUES (?, 2963)", (elwyn.id,))
    db.conn.commit()
    db.store_game_character(elwyn.id, level=20, money=123456, updated_at=now - 600, bags={2589: 40, 4306: 5},
                            bank=None, bank_at=None, professions=None, recipe_ids=None)
    db.store_game_character(grom.id, level=30, money=1, updated_at=now, bags={4306: 99}, bank=None, bank_at=None,
                            professions=None, recipe_ids=None)
    db.set_assistant_token(UID, hash_token(TOKEN), now)
    return db, now


def test_assistant_tools(tmp_path):
    """Les outils lisent les vraies données, avec la date du relevé ; un membre ne voit que ses persos."""
    from zoneinfo import ZoneInfo

    from wowplanner import assistant

    db, now = seeded(tmp_path)
    ctx = assistant.Context(db, UID, 1, 2034, ZoneInfo("Europe/Paris"), now=now + 300)

    def run(name, **args):
        return assistant.plain(assistant.call(ctx, name, args))

    status = run("etat_du_site")
    assert status["hdv"]["numero"] == 2034 and status["hdv"]["releve"]["il_y_a"] == "5 min"
    assert status["tes_donnees_de_jeu"][0]["perso"] == "Elwyn Tétine"

    found = run("chercher_objet", nom="etoffe")  # sans accent, un bout suffit
    names = [o["nom"] for o in found["objets"]]
    assert names[:2] == ["Étoffe de lin", "Étoffe de soie"] and found["objets"][0]["ventes_24h"] == 12

    price = run("prix_objet", objet_id=4306)
    assert price["prix_le_plus_bas"] == "12 pa" and price["il_y_a_24h"] == "15 pa"
    assert price["tendance_24h_pct"] == -20 and price["ventes_estimees"]["24h"] == 7
    assert price["net_apres_commission"] == "11 pa 40 pc" and price["meilleure_vente"] == "hdv"

    hist = run("historique_prix", objets_ids=[4306, 2589], jours=7)
    soie = hist["objets"][0]
    assert soie["nom"] == "Étoffe de soie" and soie["pas"] == "jour" and len(soie["lignes"]) == 2
    assert [ln[1] for ln in soie["lignes"]] == [1500, 1200] and sum(ln[5] or 0 for ln in soie["lignes"]) == 7
    assert soie["resume"]["prix_actuel"] == "12 pa" and soie["resume"]["moyenne_pc"] == 1350
    assert soie["resume"]["evolution_debut_fin_pct"] == -20 and soie["resume"]["ventes_estimees_total"] == 7
    assert len([ln for ln in run("historique_prix", objets_ids=[4306], jours=2)["objets"][0]["lignes"] if ln[1]]) == 2
    assert "Aucun relevé" in run("historique_prix", objets_ids=[4306], hotel="neutre")["objets"][0]["note"]
    week = run("historique_prix", objets_ids=[4306], jours=7, pas="heure")["objets"][0]
    assert week["pas"] == "heure" and [ln[1] for ln in week["lignes"] if ln[1]] == [1500, 1200]
    with pytest.raises(assistant.ToolError, match="7 jours au plus"):
        run("historique_prix", objets_ids=[4306], jours=8, pas="heure")
    with pytest.raises(assistant.ToolError, match="Au plus 6"):
        run("historique_prix", objets_ids=list(range(7)))
    with pytest.raises(assistant.ToolError, match="inconnu"):
        run("historique_prix", objets_ids=[123])

    persos = run("mes_persos")["persos"]
    assert [p["nom"] for p in persos] == ["Elwyn Tétine"]  # pas Grom
    assert persos[0]["argent"] == "12 po 34 pa 56 pc" and persos[0]["metiers"]["Couture"] == 120

    bag = run("inventaire", perso="elwyn")  # premier mot du nom, sans majuscule
    assert bag["objets"][0]["nom"] == "Étoffe de soie" and bag["objets"][0]["valeur_totale"] == "57 pa"
    assert bag["valeur_totale_des_objets"] == "68 pa 20 pc"  # 5 × 1140 + 40 × 28 (net de commission)
    with pytest.raises(assistant.ToolError, match="introuvable"):
        run("inventaire", perso="Grom")  # le perso d'un autre membre

    jobs = run("metiers_rentables", perso="Elwyn")
    by_job = {m["metier"]: m for m in jobs["metiers"]}
    craft = by_job["Couture"]["fabrication"][0]
    assert craft["recette"] == "Rouleau d'étoffe de lin" and craft["benefice"] == "2 pa 25 pc"  # 285 - 2 × 30
    assert by_job["Herboristerie"]["recolte"][0]["nom"] == "Mage royal"
    with pytest.raises(assistant.ToolError, match="inconnu"):
        run("metiers_rentables", perso="Elwyn", metier="Astrologie")

    loot = run("butin_donjon", donjon="mortemines")
    assert loot["donjon"] == "Les Mortemines" and any(b["boss"] == "Edwin VanCleef" for b in loot["boss"])
    with pytest.raises(assistant.ToolError, match="Donjon inconnu"):
        run("butin_donjon", donjon="Atlantide")
    db.close()


def test_assistant_market_tools(tmp_path):
    """Outils des analyses croisées : commerce marchand (voies, commissions avec l'objet fabriqué par la guilde),
    recettes de la guilde, écarts entre hôtels, objets par type, tendances, récolte, liens d'un objet."""
    from zoneinfo import ZoneInfo

    from wowplanner import assistant
    from wowplanner.auctions import ItemRecord, PricePoint
    from wowplanner.gather import Node

    db, now = seeded(tmp_path)
    writ = 264001
    db.upsert_ah_items([ItemRecord(writ, "Commission d’artisan : rouleau d'étoffe de lin", "COMMON", 12, "Quête", 0,
                                   "Quête", 20, 0, 0, False)])
    for days in (3, 2):  # de quoi calculer une moyenne sur la période
        db.store_ah_snapshot(now - days * 86400, {4306: PricePoint(1500, 1600, 50, 4)})
    db.store_ah_snapshot(now, {2589: PricePoint(30, 35, 200, 5), 4306: PricePoint(1200, 1300, 80, 6),
                               785: PricePoint(400, 450, 30, 2), 2996: PricePoint(300, 320, 40, 3),
                               writ: PricePoint(500, 500, 3, 3)})
    db.store_ah_snapshot(now, {4306: PricePoint(900, 950, 10, 2)}, neutral=True)
    db.store_commerce_writs([{"item_id": writ, "quest_id": 1, "name": "Commission d’artisan : rouleau d'étoffe de lin",
                              "rank": "compagnon", "rep": 75, "target_id": 2996}], now)
    db.store_gather_nodes([Node(1429, 0.5, 0.5, "Mage royal", "herb", now)], now)
    ctx = assistant.Context(db, UID, 1, 2034, ZoneInfo("Europe/Paris"), now=now + 300)

    def run(name, **args):
        return assistant.plain(assistant.call(ctx, name, args))

    shop = run("commerce_marchand")
    line = shop["commissions"][0]
    assert line["objet_demande"] == "Rouleau d'étoffe de lin" and line["moins_cher"] == "fabrication"
    assert line["fabricants_guilde"] == ["Elwyn Tétine"] and line["cout_total"] == "5 pa 60 pc"  # 500 + 2 × 30
    assert shop["voies_les_moins_cheres"][0]["po_par_point"] == "7 pc" and "paliers" in shop["regles"]
    assert shop["tes_persos"][0]["perso"] == "Elwyn Tétine"
    with pytest.raises(assistant.ToolError, match="rang"):
        run("commerce_marchand", rang="légendaire")
    assert assistant._rep_left({"tier": 5, "value": 2000, "max": 12000}) == {
        "rang": "Honoré", "progression": "2000/12000", "reste_palier_suivant": 10000, "palier_suivant": "Révéré",
        "reste_jusqu_a_exalte": 31000}

    recipes = run("recettes_guilde", recherche="lin")  # composant ou nom de recette
    assert recipes["recettes"][0]["recette"] == "Rouleau d'étoffe de lin"
    assert recipes["recettes"][0]["fabricants"] == ["Elwyn Tétine"] and recipes["recettes"][0]["benefice"] == "2 pa 25 pc"

    gaps = run("ecarts_hdv", gain_min_pc=100)
    assert gaps["objets"][0]["nom"] == "Étoffe de soie" and gaps["objets"][0]["gain_unitaire_net"] == "2 pa 40 pc"

    assert "Tissu" in run("objets_par_type")["types"][0]["sous_types"]
    cloth = run("objets_par_type", type="tissu", tri="prix")
    assert cloth["type"] == "Artisanat · Tissu" and cloth["objets"][0]["nom"] == "Étoffe de soie"

    movers = run("tendances_marche", sens="baisse", jours=7)
    assert movers["objets"][0]["nom"] == "Étoffe de soie" and movers["objets"][0]["ecart_pct"] == -20

    herbs = run("recolte", ressource="mage")
    assert herbs["ressources"][0]["point"] == "Mage royal" and herbs["ressources"][0]["objet_recolte"][0]["id"] == 785
    assert "butin_par_recolte" not in herbs["ressources"][0]  # pas encore de butin noté
    # Butin noté par deux membres : 40 récoltes, 90 Mage royal, Chardonnerette sur 4 récoltes (10 %).
    from wowplanner.gather import GatherLoot
    db.store_gather_loot(UID, [GatherLoot("Mage royal", "herb", 30, {785: (70, 30), 2452: (4, 4)})], now)
    db.store_gather_loot(UID + 1, [GatherLoot("Mage royal", "herb", 10, {785: (20, 10)})], now)
    # Totaux sans date (addon 1.18 ou moins) : exclus de la période par défaut (depuis le patch), comptés dans « tout ».
    default = run("recolte", ressource="mage")
    assert default["periode"]["recoltes_sans_date_exclues"] == 40 and default["periode"]["depuis"] == "2026-12-18"
    assert default["ressources"][0]["butin_par_recolte"]["recoltes_suivies"] == 0
    loot = run("recolte", ressource="mage", periode="tout")["ressources"][0]["butin_par_recolte"]
    assert loot["recoltes_suivies"] == 40 and loot["principal"] == {"objet": "Mage royal", "par_recolte": 2.25}
    assert loot["peu_fiable"] is False
    assert loot["composants_rares"][0]["taux_pct"] == 10 and loot["composants_rares"][0]["id"] == 2452
    assert loot["valeur_par_recolte"] == "8 pa 55 pc"  # 2,25 × 380 (400 moins 5 %) ; Chardonnerette sans prix

    links = run("prix_objet", objet_id=2996)
    assert links["fabrique_par_la_guilde"][0]["fabricants"] == ["Elwyn Tétine"]
    assert "Commission" in links["commerce_marchand"]["demande_par_commissions"][0]
    assert run("prix_objet", objet_id=2589)["composant_de"] == ["Rouleau d'étoffe de lin"]
    assert run("prix_objet", objet_id=4306)["hdv_neutre"]["prix_le_plus_bas"] == "9 pa"
    db.close()


def test_mcp_endpoint(tmp_path, monkeypatch, caplog):
    """Protocole MCP sur POST /mcp : jeton obligatoire, initialize (consignes), liste et appel d'outils, erreurs,
    notifications, pas de flux GET, limite d'appels ; avec la connexion Discord activée comme en production : /mcp
    sans cookie, et un vrai 404 sur /.well-known/ (découverte OAuth du client MCP), pas la page de connexion."""
    import logging

    aiohttp = pytest.importorskip("aiohttp")
    from wowplanner import webassistant
    from wowplanner.web import WebSite
    from wowplanner.webauth import DiscordOAuth

    db, now = seeded(tmp_path)
    site = WebSite(db, lambda: 1)

    async def is_member(user_id):
        return True

    site.enable_auth(DiscordOAuth(None, "1", "s", "https://wow.fr/auth/callback"), b"k" * 32, is_member,
                     secure_cookies=False)
    caplog.set_level(logging.INFO, logger="wowplanner.webassistant")
    monkeypatch.setattr(webassistant, "CALLS_PER_HOUR", 3)
    got = {}

    def rpc(method, msg_id=1, **params):
        return {"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params}

    async def scenario():
        await site.start("127.0.0.1", 0)
        port = next(iter(site._runner.sites))._server.sockets[0].getsockname()[1]
        url = f"http://127.0.0.1:{port}/mcp"
        auth = {"Authorization": f"Bearer {TOKEN}"}
        async with aiohttp.ClientSession() as s:
            async with s.post(url, json=rpc("initialize")) as r:
                got["anon"] = (r.status, await r.json())
            for path in ("/.well-known/oauth-protected-resource", "/.well-known/oauth-authorization-server"):
                async with s.get(f"http://127.0.0.1:{port}{path}") as r:
                    got.setdefault("wellknown", []).append((r.status, "connexion" in (await r.text()).lower()))
            async with s.post(url, headers={"Authorization": "Bearer wpia_faux"}, json=rpc("ping")) as r:
                got["bad"] = r.status
            async with s.post(url, headers=auth, json=rpc("initialize", protocolVersion="2025-06-18",
                                                          capabilities={}, clientInfo={"name": "test"})) as r:
                got["init"] = await r.json()
            async with s.post(url, headers=auth, json={"jsonrpc": "2.0", "method": "notifications/initialized"}) as r:
                got["notif"] = r.status
            async with s.post(url, headers=auth, json=rpc("tools/list", 2)) as r:
                got["list"] = await r.json()
            for i, (name, args) in enumerate([("prix_objet", {"objet_id": 2589}), ("inventaire", {"perso": "Grom"}),
                                               ("etat_du_site", {}), ("mes_persos", {})]):
                async with s.post(url, headers=auth, json=rpc("tools/call", 10 + i, name=name, arguments=args)) as r:
                    got[f"call{i}"] = await r.json()
            async with s.post(url, headers=auth, json=rpc("resources/list", 20)) as r:
                got["unknown"] = await r.json()
            async with s.post(url, headers=auth, data="{pas du json") as r:
                got["parse"] = r.status
            async with s.get(url, headers=auth) as r:
                got["get"] = r.status
            async with s.get(f"http://127.0.0.1:{port}/assistant") as r:
                got["page"] = await r.text()
        await site.stop()

    asyncio.run(scenario())
    assert got["anon"][0] == 401 and "Conseiller IA" in got["anon"][1]["error"]["message"] and got["bad"] == 401
    init = got["init"]["result"]
    assert init["protocolVersion"] == "2025-06-18" and init["serverInfo"]["name"] == "wowplanner"
    assert "Ne cite que des prix" in init["instructions"] and init["capabilities"]["tools"]
    assert got["notif"] == 202
    tools = {t["name"]: t for t in got["list"]["result"]["tools"]}
    assert set(tools) == {"etat_du_site", "chercher_objet", "prix_objet", "historique_prix", "mes_persos",
                          "inventaire", "metiers_rentables", "butin_donjon", "commerce_marchand", "recettes_guilde",
                          "ecarts_hdv", "objets_par_type", "tendances_marche", "recolte", "fiche_perso",
                          "sessions_farm", "hauts_faits", "exploration",
                          "relire_armurerie"}
    # Lecture seule, sauf la relecture de l'armurerie à la demande.
    assert [n for n, t in tools.items() if not t["annotations"]["readOnlyHint"]] == ["relire_armurerie"]
    price = got["call0"]["result"]
    assert not price["isError"] and price["structuredContent"]["nom"] == "Étoffe de lin"
    assert json.loads(price["content"][0]["text"])["prix_le_plus_bas"] == "30 pc"
    assert got["call1"]["result"]["isError"] and "introuvable" in got["call1"]["result"]["content"][0]["text"]
    assert not got["call2"]["result"]["isError"]
    limited = got["call3"]["result"]  # 4e appel avec une limite de 3 par heure
    assert limited["isError"] and "Trop de demandes" in limited["content"][0]["text"]
    assert got["unknown"]["error"]["code"] == -32601 and got["parse"] == 400 and got["get"] == 405
    assert "Conseiller IA" in got["page"] or "Discord" in got["page"]  # sans cookie : page de connexion
    assert got["wellknown"] == [(404, False), (404, False)]
    logged = [r.getMessage() for r in caplog.records]
    assert any("MCP refusé : pas d'en-tête Authorization" in m for m in logged)
    assert any("MCP refusé : jeton inconnu" in m for m in logged)
    assert any(m.startswith("MCP : initialize (membre 77") for m in logged)
    assert not any(TOKEN in m for m in logged)  # jamais le jeton dans les logs
    assert db.assistant_token(UID)["last_used_at"] is not None
    db.close()


# Grimoire du jeu actuel (C_SpellBook) : deux onglets, deux rangs de Boule de feu (seul le plus haut est gardé), un
# sort pas encore appris (ignoré) et un passif.
SPELLBOOK_API = r"""
Enum = { SpellBookSpellBank = { Player = 0 }, SpellBookItemType = { Spell = 1, FutureSpell = 2, Flyout = 3 } }
BOOK = {
  { name = "Général", items = { { 6603, "Attaque" } } },
  { name = "Feu", items = { { 133, "Boule de feu", "Rang 1" }, { 143, "Boule de feu", "Rang 2" },
    { 2136, "Trait de feu", "Rang 1", 2 }, { 11083, "Tir incendiaire", nil, 1, true } } },
}
local slots = {}
for _, tab in ipairs(BOOK) do
  tab.offset = #slots
  for _, it in ipairs(tab.items) do slots[#slots + 1] = it end
end
C_SpellBook = {
  GetNumSpellBookSkillLines = function() return #BOOK end,
  GetSpellBookSkillLineInfo = function(i)
    return { name = BOOK[i].name, itemIndexOffset = BOOK[i].offset, numSpellBookItems = #BOOK[i].items }
  end,
  GetSpellBookItemInfo = function(slot)
    local it = slots[slot]
    return { spellID = it[1], name = it[2], subName = it[3] or "", itemType = it[4] or 1, isPassive = it[5] or false }
  end,
}
"""


def test_character_sheet(tmp_path):
    """fiche_perso : caractéristiques, équipement et talents de l'armurerie, sorts du grimoire lu en jeu (addon →
    client → site)."""
    from zoneinfo import ZoneInfo

    from test_addon import client, lua_to_python, run_addon, to_lua
    from wowplanner import assistant
    from wowplanner.addon import parse_inventory

    db, now = seeded(tmp_path)
    ctx = assistant.Context(db, UID, 1, 2034, ZoneInfo("Europe/Paris"), now=now + 300)
    elwyn = db.get_characters(UID)[0]

    def run(name, **args):
        return assistant.plain(assistant.call(ctx, name, args))

    sheet = run("fiche_perso", perso="Elwyn")
    assert "pas encore lus" in sheet["sorts"]

    talents = [{"active": True, "specs": [
        {"spec_id": 8, "name": "Feu", "points": 31, "talents": [[1, "Impact", 5, "Vos sorts de feu étourdissent."],
                                                                  [2, "Combustion", 1, "Critique garanti."]]},
        {"spec_id": 237, "name": "Arcanes", "points": 20, "talents": [[3, "Concentration", 0, "…"]]}]}]
    stats = {"health": 3200, "intellect": 210, "spell_power": 420, "spell_crit": 8.25, "spell_hit": 16.0,
             "power": 5200, "power_name": "Mana"}
    equipment = [{"slot": "HEAD", "id": 16914, "name": "Couronne de Netherwind", "quality": "EPIC", "ilvl": 76,
                  "lines": [["type", "Tête · Tissu"], ["stat", "+16 Intelligence"], ["enchant", "+8 Puissance"],
                            ["flavor", "…"]]}]
    db.set_armory_look(elwyn.id, 60, None, None, talents, stats, equipment)
    db.conn.execute("UPDATE characters SET armory_synced_at = ? WHERE id = ?", (now, elwyn.id))
    db.conn.commit()

    # Le grimoire lu par l'addon, relu par le client, reçu par le site.
    lua = run_addon(None, SPELLBOOK_API)
    g = lua.globals()
    g.fire("ADDON_LOADED", "WowPlanner")
    g.fire("PLAYER_LOGIN")
    saved = "WowPlannerDB = " + to_lua(lua_to_python(g.WowPlannerDB)) + "\n"
    (sent,) = client.inventory_payload(client.parse_lua_assignments(saved))["characters"]
    assert [t["name"] for t in sent["spellbook"]["tabs"]] == ["Général", "Feu"]
    (game,) = parse_inventory({"characters": [sent]})
    db.store_game_spellbook(elwyn.id, game.spellbook)

    sheet = run("fiche_perso", perso="Elwyn")
    assert sheet["niveau"] == 60 and sheet["armurerie"]["il_y_a"] == "5 min"
    assert sheet["specialisation"]["nom"] == "Feu" and sheet["specialisation"]["toucher_au_cap"] is True
    assert sheet["specialisation"]["priorites_de_stats"][0] == "Toucher"
    stats = sheet["caracteristiques"]
    assert stats["Points de vie"] == 3200 and stats["Critique (sorts)"] == "8.25 %" and stats["Ressource (Mana)"] == 5200
    (head,) = sheet["equipement"]
    assert head["emplacement"] == "Tête" and head["niveau_objet"] == 76
    assert head["effets"] == ["+16 Intelligence", "+8 Puissance"]
    (group,) = sheet["talents"]
    fire, arcane = group["arbres"]
    assert fire["arbre"] == "Feu" and fire["points"] == 31 and [t["nom"] for t in fire["talents"]] == ["Impact", "Combustion"]
    assert "talents" not in arcane  # aucun talent choisi
    general, fire_tab = sheet["sorts"]
    assert fire_tab["onglet"] == "Feu"
    assert [(s["nom"], s.get("rang")) for s in fire_tab["sorts"]] == [("Boule de feu", "Rang 2"), ("Tir incendiaire", None)]
    assert fire_tab["sorts"][1]["passif"] is True and fire_tab["sorts"][0]["id"] == 143
    assert list(run("fiche_perso", perso="Elwyn", partie="talents")) == [
        "perso", "classe", "race", "niveau", "armurerie", "specialisation", "talents", "note"]
    with pytest.raises(assistant.ToolError, match="introuvable"):
        run("fiche_perso", perso="Grom")
    db.close()
