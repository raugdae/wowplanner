"""Hauts faits et exploration pour le Conseiller IA : état des sous-zones d'un perso (armurerie), itinéraire, outils
hauts_faits et exploration (seulement les persos du joueur connecté)."""
from __future__ import annotations

import json
import time
from zoneinfo import ZoneInfo

import pytest

from wowplanner import assistant, exploration

UID, OTHER = 77, 88
ALTERAC, WINTERSPRING = 1416, 1452     # cartes de zone (static/exploration.json)
ACH_ALTERAC, ACH_WINTER = 760, 857
EAST, KALIMDOR, AZEROTH = 42, 43, 46


def areas_of(zone: int) -> list[int]:
    return [int(k) for k, v in exploration.data()["areas"].items() if v["zone"] == zone]


def catalog() -> tuple[list[dict], list[dict]]:
    """Catalogue réduit, de la forme d'armory.parse_achievement : deux zones, leurs continents et Azeroth."""
    areas = exploration.data()["areas"]

    def zone(aid: int, name: str, zone_id: int, position: int) -> dict:
        kids = [{"id": c, "description": areas[str(c)]["name"], "amount": 1, "achievement_id": None,
                 "faction": None} for c in areas_of(zone_id)]
        return {"id": aid, "category_id": 14777 if zone_id == ALTERAC else 14778, "name": name,
                "description": None, "reward": None, "legacy": False, "series": 0, "position": position,
                "icon": None, "criteria": {"id": aid * 10, "description": None, "amount": 0, "operator": "AND",
                                           "children": kids}}

    def parent(aid: int, name: str, children: list[int], category: int) -> dict:
        return {"id": aid, "category_id": category, "name": name, "description": None,
                "reward": "Vous gagnez 1 point d'héritage.", "legacy": True, "series": 1, "position": 0,
                "icon": None, "criteria": {"id": aid * 10, "description": None, "amount": 0, "operator": "AND",
                                           "children": [{"id": aid * 100 + i, "description": None, "amount": 0,
                                                         "achievement_id": c, "faction": None}
                                                        for i, c in enumerate(children)]}}

    categories = [{"id": 97, "name": "Exploration", "parent_id": None, "position": 1},
                  {"id": 14777, "name": "Royaumes de l'Est", "parent_id": 97, "position": 1},
                  {"id": 14778, "name": "Kalimdor", "parent_id": 97, "position": 2}]
    achievements = [
        parent(AZEROTH, "Exploration d'Azeroth", [EAST, KALIMDOR], 97),
        parent(EAST, "Exploration des royaumes de l'Est", [ACH_ALTERAC], 97),
        parent(KALIMDOR, "Exploration de Kalimdor", [ACH_WINTER], 97),
        zone(ACH_ALTERAC, "Exploration des montagnes d'Alterac", ALTERAC, 1),
        zone(ACH_WINTER, "Exploration du Berceau-de-l'Hiver", WINTERSPRING, 2),
    ]
    return categories, achievements


def seeded(tmp_path):
    from wowplanner.db import Database

    db = Database(tmp_path / "t.db")
    for uid, name, race in ((UID, "Elwyn", "humain"), (UID, "Sansdonnee", "humain"), (OTHER, "Grom", "orc")):
        db.conn.execute("INSERT INTO characters (user_id, name, wow_class, race, created_at) VALUES (?, ?, 'mage', ?, 0)",
                        (uid, name, race))
    db.conn.commit()
    db.replace_achievement_catalog(*catalog())
    elwyn = next(c for c in db.get_characters(UID) if c.name == "Elwyn")
    grom = db.get_characters(OTHER)[0]
    db.conn.execute("UPDATE characters SET level = 50, armory_synced_at = ? WHERE id = ?", (int(time.time()), elwyn.id))
    db.conn.commit()
    winter = areas_of(WINTERSPRING)
    sync(db, elwyn.id, winter)
    db.replace_character_achievements(grom.id, [{"id": ACH_WINTER, "completed_at": 1790000000, "done": True}])
    return db, elwyn, winter


def sync(db, character_id: int, winter: list[int]) -> None:
    """Synchro de l'armurerie : Alterac terminé, Berceau-de-l'Hiver avec deux sous-zones sur toutes."""
    db.replace_character_achievements(character_id, [
        {"id": ACH_ALTERAC, "completed_at": 1795000000, "done": True, "amount": 0, "children": []},
        {"id": ACH_WINTER, "completed_at": None, "done": False, "amount": 0,
         "children": [[winter[0], 1, True], [winter[1], 1, True], [winter[2], 0, False]]},
    ])


def ctx(db):
    return assistant.Context(db, UID, 1, 2034, ZoneInfo("Europe/Paris"))


def test_generated_data():
    """static/exploration.json (tools/exploration_map.py) : sous-zones placées sur leur carte, avec leur niveau."""
    data = exploration.data()
    assert len(data["areas"]) > 500 and len(data["zones"]) > 40
    for a in data["areas"].values():
        assert 0 <= a["x"] <= 100 and 0 <= a["y"] <= 100 and str(a["zone"]) in data["zones"]
    assert {m["faction"] for m in data["flight_masters"]} >= {1, 2}
    assert data["zones"][str(ALTERAC)]["name"] == "Montagnes d'Alterac"


def test_zone_states(tmp_path):
    db, elwyn, winter = seeded(tmp_path)
    _, achievements = db.achievement_catalog()
    rows = [r for r in db.member_achievements(UID) if r["character_id"] == elwyn.id]
    zones = {z.achievement_id: z for z in exploration.zone_states(achievements, rows)}
    assert set(zones) == {ACH_ALTERAC, ACH_WINTER}  # les continents (critères = hauts faits) ne sont pas des zones
    alterac, winter_zone = zones[ACH_ALTERAC], zones[ACH_WINTER]
    # Zone terminée : toutes ses sous-zones découvertes, même sans le détail des critères.
    assert alterac.complete and alterac.found == len(alterac.subzones) == len(areas_of(ALTERAC))
    # Zone partielle : les deux critères remplis seulement.
    assert not winter_zone.complete and winter_zone.found == 2
    assert {s.criterion for s in winter_zone.missing} == set(winter[2:])
    assert winter_zone.continent == "Kalimdor" and winter_zone.name == "Berceau-de-l'Hiver"


def test_route_visits_everything_once():
    points = [exploration.SubZone(c, a["name"], "Z", "Kalimdor", a["level"], a["x"], a["y"], a["wx"], a["wy"])
              for c, a in ((int(k), v) for k, v in exploration.data()["areas"].items())
              if exploration.data()["zones"][str(a["zone"])]["continent"] == "Kalimdor"]
    route = exploration.plan_route(points, faction=2)
    seen = [s.criterion for leg in route.legs for s in leg.subzones]
    assert sorted(seen) == sorted(p.criterion for p in points)
    start = next(m for m in exploration.data()["flight_masters"] if m["name"] == route.start)
    naive = exploration._length((start["wx"], start["wy"]), exploration._nearest_path((start["wx"], start["wy"]), points))
    assert route.yards <= naive + 1  # le décroisement ne rallonge jamais
    assert exploration.plan_route([], faction=1) is None


def test_exploration_tool(tmp_path):
    db, elwyn, winter = seeded(tmp_path)
    out = assistant.call(ctx(db), "exploration", {"perso": "elwyn"})
    total = out["total"]
    assert total["zones"] == 2 and total["zones_terminees"] == 1
    assert total["sous_zones_decouvertes"] == len(areas_of(ALTERAC)) + 2
    assert out["sources"]["armurerie"]["il_y_a"] == "0 min" and out["faction"] == "Alliance"
    assert out["sources"]["addon"].startswith("pas encore")
    # Manquants seulement (défaut) : la zone terminée n'est pas listée.
    assert [z["zone"] for z in out["zones"]] == ["Berceau-de-l'Hiver"]
    zone = out["zones"][0]
    assert zone["decouvertes"] == f"2 / {len(winter)}" and len(zone["manquantes"]) == len(winter) - 2
    assert all("coord" in s for s in zone["manquantes"])
    # Itinéraire : chaque sous-zone manquante une fois, sur Kalimdor, depuis un maître de vol de l'Alliance.
    route = out["itineraire"][0]
    assert route["continent"] == "Kalimdor" and route["sous_zones"] == len(winter) - 2
    names = [s["nom"] for leg in route["etapes"] for s in leg["sous_zones"]]
    assert sorted(names) == sorted(s["nom"] for s in zone["manquantes"])
    alliance = {m["name"] for m in exploration.data()["flight_masters"] if m["faction"] & 1}
    assert route["depart"] in alliance and route["vitesse"] == "monture 60 %"  # niveau 50, rien de mesuré
    # Tout montrer : la zone terminée aussi, avec ses sous-zones découvertes.
    full = assistant.call(ctx(db), "exploration", {"perso": "Elwyn", "manquants_seulement": False,
                                                   "itineraire": False})
    assert {z["zone"] for z in full["zones"]} == {"Berceau-de-l'Hiver", "Montagnes d'Alterac"}
    assert "itineraire" not in full
    done = next(z for z in full["zones"] if z["terminee"])
    assert done["obtenu_le"] and "manquantes" not in done and len(done["decouvertes_liste"]) == len(areas_of(ALTERAC))
    # Filtres : zone, continent, départ, niveau maximum.
    east = assistant.call(ctx(db), "exploration", {"perso": "Elwyn", "continent": "Royaumes de l'Est"})
    assert east["zones"] == [] and "itineraire" not in east
    start = assistant.call(ctx(db), "exploration", {"perso": "Elwyn", "zone": "berceau", "depart": "Long-guet"})
    assert "Long-guet" in start["itineraire"][0]["depart"]
    low = assistant.call(ctx(db), "exploration", {"perso": "Elwyn", "zone": "berceau", "niveau_max": 1})
    assert len(low["laissees_de_cote"]) == len(winter) - 2 and "itineraire" not in low
    with pytest.raises(assistant.ToolError):
        assistant.call(ctx(db), "exploration", {"perso": "Elwyn", "zone": "Atlantide"})


def test_exploration_without_data(tmp_path):
    db, _, _ = seeded(tmp_path)
    out = assistant.call(ctx(db), "exploration", {"perso": "Sansdonnee", "itineraire": False})
    assert "note_donnees" in out and out["sources"]["armurerie"] == "jamais synchronisé avec l'armurerie"
    assert out["total"]["sous_zones_decouvertes"] == 0 and out["total"]["zones_terminees"] == 0
    assert len(out["zones"]) == 2


def test_double_sync_is_stable(tmp_path):
    db, elwyn, winter = seeded(tmp_path)
    first = assistant.call(ctx(db), "exploration", {"perso": "Elwyn"})
    sync(db, elwyn.id, winter)
    sync(db, elwyn.id, winter)
    again = assistant.call(ctx(db), "exploration", {"perso": "Elwyn"})
    assert again["total"] == first["total"] and again["zones"] == first["zones"]
    count = db.conn.execute("SELECT COUNT(*) FROM character_achievements WHERE character_id = ?",
                            (elwyn.id,)).fetchone()[0]
    assert count == 2


def test_other_players_character_refused(tmp_path):
    db, _, _ = seeded(tmp_path)
    for tool in ("exploration", "hauts_faits"):
        with pytest.raises(assistant.ToolError, match="introuvable parmi les tiens"):
            assistant.call(ctx(db), tool, {"perso": "Grom"})
    # Sans perso, hauts_faits ne lit que les persos du joueur connecté : rien de Grom.
    out = assistant.call(ctx(db), "hauts_faits", {"etat": "termines"})
    assert [p["perso"] for p in out["persos"]] == ["Elwyn", "Sansdonnee"]
    assert all(h.get("perso") != "Grom" for h in out["hauts_faits"])


def test_achievements_tool(tmp_path):
    db, _, winter = seeded(tmp_path)
    out = assistant.call(ctx(db), "hauts_faits", {})
    # Les étapes (continents, puis chaque zone) restent dans leur parent.
    assert [h["nom"] for h in out["hauts_faits"]] == ["Exploration d'Azeroth"]
    azeroth = out["hauts_faits"][0]
    assert azeroth["etat"] == "en_cours" and azeroth["avancee"] == "1 / 2"  # zones finies / toutes
    # Par catégorie : les étapes aussi, en cours d'abord et terminés à la fin.
    listed = assistant.call(ctx(db), "hauts_faits", {"categorie": "exploration"})["hauts_faits"]
    assert len(listed) == 5 and listed[-1]["etat"] == "termine" and listed[0]["etat"] == "en_cours"
    # Points d'héritage : seulement les hauts faits que l'armurerie dit obtenus (aucun des trois ici).
    assert out["points_heritage"] == 0 and out["points_heritage_possibles"] == 3
    # Recherche : les étapes aussi, avec les critères manquants.
    found = assistant.call(ctx(db), "hauts_faits", {"recherche": "berceau"})
    winter_line = next(h for h in found["hauts_faits"] if h["id"] == ACH_WINTER)
    assert winter_line["avancee"] == f"2 / {len(winter)}" and winter_line["etape_de"] == "Exploration de Kalimdor"
    assert len(winter_line["criteres_manquants"]) == min(15, len(winter) - 2)
    # Détail d'un haut fait.
    detail = assistant.call(ctx(db), "hauts_faits", {"haut_fait": str(ACH_WINTER)})["hauts_faits"][0]
    assert sum(1 for c in detail["criteres"] if c["fait"]) == 2
    parent = assistant.call(ctx(db), "hauts_faits", {"haut_fait": "Exploration de Kalimdor"})["hauts_faits"][0]
    assert parent["etapes"] == [{"id": ACH_WINTER, "nom": "Exploration du Berceau-de-l'Hiver", "etat": "en_cours"}]
    assert assistant.call(ctx(db), "hauts_faits", {"etat": "a_faire"})["hauts_faits"] == []
    with pytest.raises(assistant.ToolError):
        assistant.call(ctx(db), "hauts_faits", {"etat": "bof"})
    assert json.dumps(out, ensure_ascii=False)  # sérialisable pour le protocole MCP


# ------------------------------------------------------------------ relevé de l'addon (1.20) et sources réunies


def addon_payload(winter: list[int], ts: int, **extra) -> dict:
    """Envoi du client pour Elwyn : Berceau-de-l'Hiver vu en jeu, critères reconnus de trois façons."""
    areas = exploration.data()["areas"]
    third, fifth, sixth = (areas[str(c)] for c in (winter[2], winter[4], winter[5]))
    criteria = [
        {"id": winter[3], "asset": 0, "name": "", "done": True},             # numéro de l'armurerie
        {"id": 7, "asset": fifth["ov"], "name": "", "done": True},            # index seul + calque de carte
        {"id": 5, "asset": 0, "name": sixth["name"].upper(), "done": True},  # nom seul (casse différente)
        {"id": third["cr"], "asset": 0, "name": "", "done": False},           # pas encore découverte
        {"id": 1, "asset": 0, "name": "", "done": True},                      # index sans rien d'autre : ignoré
    ]
    return {"characters": [{"name": "Elwyn", "exploration": {"ts": ts, "achievements": [
        {"id": ACH_WINTER, "done": False, "date": None, "criteria": criteria}]}, **extra}]}


def store(db, payload) -> None:
    from wowplanner.addon import parse_inventory

    for game in parse_inventory(payload):
        character = next(c for c in db.get_characters(UID) if c.name == game.name)
        db.store_game_exploration(character.id, game.exploration, game.mount_speed)


def test_parse_exploration_payload():
    from wowplanner.addon import parse_exploration, parse_mount_speed

    assert parse_exploration(None) is None and parse_exploration({"achievements": "x"}) is None
    got = parse_exploration({"ts": 5, "achievements": [{"id": 9, "done": True, "date": 100, "criteria": [
        {"id": 3, "asset": 4, "name": " Lac ", "done": True}, "x", {"done": True}]}, {"id": "?"}]})
    assert got == {"ts": 5, "achievements": [{"id": 9, "done": True, "date": 100, "criteria": [
        {"id": 3, "asset": 4, "name": "Lac", "done": True}]}]}
    assert parse_mount_speed({"speed": 14.04, "ts": 3}) == (14.0, 3)
    assert parse_mount_speed({"speed": 7.0}) is None and parse_mount_speed({"speed": True}) is None


def test_sources_are_combined(tmp_path):
    db, elwyn, winter = seeded(tmp_path)
    now = int(time.time())
    store(db, addon_payload(winter, now))
    out = assistant.call(ctx(db), "exploration", {"perso": "Elwyn", "zone": "berceau", "manquants_seulement": False,
                                                  "itineraire": False})
    assert out["sources"]["addon"]["il_y_a"] == "0 min"
    zone = out["zones"][0]
    found = {d["nom"]: d["source"] for d in zone["decouvertes_liste"]}
    names = {c: exploration.data()["areas"][str(c)]["name"] for c in winter}
    # Deux sous-zones de l'armurerie, trois de l'addon (numéro, calque, nom) : cinq découvertes.
    assert zone["decouvertes"] == f"5 / {len(winter)}"
    assert found[names[winter[0]]] == found[names[winter[1]]] == "armurerie"
    assert found[names[winter[3]]] == found[names[winter[4]]] == found[names[winter[5]]] == "addon"
    assert names[winter[2]] not in found
    # Une sous-zone découverte des deux côtés : « les deux ».
    payload = addon_payload(winter, now + 60)
    payload["characters"][0]["exploration"]["achievements"][0]["criteria"].append(
        {"id": winter[0], "asset": 0, "name": "", "done": True})
    store(db, payload)
    again = assistant.call(ctx(db), "exploration", {"perso": "Elwyn", "zone": "berceau", "manquants_seulement": False,
                                                    "itineraire": False})
    assert {d["nom"]: d["source"] for d in again["zones"][0]["decouvertes_liste"]}[names[winter[0]]] == "les deux"
    # Haut fait obtenu en jeu, pas encore dans l'armurerie : zone terminée selon l'addon.
    done = addon_payload(winter, now + 120)
    done["characters"][0]["exploration"]["achievements"][0].update(done=True, date=now)
    store(db, done)
    finished = assistant.call(ctx(db), "exploration", {"perso": "Elwyn", "itineraire": False})
    assert finished["total"]["zones_terminees"] == 2 and finished["zones"] == []


def test_addon_double_send_and_old_send(tmp_path):
    db, elwyn, winter = seeded(tmp_path)
    now = int(time.time())
    store(db, addon_payload(winter, now))
    first = assistant.call(ctx(db), "exploration", {"perso": "Elwyn"})
    store(db, addon_payload(winter, now))  # même fichier renvoyé
    assert assistant.call(ctx(db), "exploration", {"perso": "Elwyn"}) == first
    old = addon_payload(winter, now - 3600)  # relevé plus ancien (autre client) : ignoré
    old["characters"][0]["exploration"]["achievements"][0]["criteria"] = []
    store(db, old)
    assert assistant.call(ctx(db), "exploration", {"perso": "Elwyn"})["total"] == first["total"]
    count = db.conn.execute("SELECT COUNT(*) FROM game_exploration").fetchone()[0]
    assert count == 1


def test_mount_speed(tmp_path):
    assert exploration.travel_speed(50, 14.0) == (14.0, 100)
    assert exploration.travel_speed(50, 14.4)[1] == 100        # carotte au bout d'un bâton : toujours 100 %
    assert exploration.travel_speed(50, 11.2)[1] == 60
    assert exploration.travel_speed(50, None) == (exploration.MOUNT, 60)
    assert exploration.travel_speed(20, None) == (exploration.WALK, 0)
    assert exploration.travel_speed(50, 14.0, forced_pct=0) == (exploration.WALK, 0)
    db, elwyn, winter = seeded(tmp_path)
    slow = assistant.call(ctx(db), "exploration", {"perso": "Elwyn", "zone": "berceau"})["itineraire"][0]
    store(db, {"characters": [{"name": "Elwyn", "mount_speed": {"speed": 14.0, "ts": int(time.time())}}]})
    fast = assistant.call(ctx(db), "exploration", {"perso": "Elwyn", "zone": "berceau"})["itineraire"][0]
    assert fast["vitesse"] == "monture 100 %" and fast["duree_estimee_min"] < slow["duree_estimee_min"]
    forced = assistant.call(ctx(db), "exploration", {"perso": "Elwyn", "zone": "berceau", "vitesse_monture": 60})
    assert forced["itineraire"][0]["vitesse"] == "monture 60 %"


def test_refresh_armory_tool(tmp_path):
    import asyncio

    db, elwyn, _ = seeded(tmp_path)
    calls = []

    async def refresh(user_id, character_id):
        calls.append((user_id, character_id))
        return True, "🔄 **Elwyn** relu."

    out = asyncio.run(assistant.call_async(ctx(db), "relire_armurerie", {"perso": "Elwyn"}, refresh))
    assert out["relu"] and out["message"] == "🔄 Elwyn relu." and calls == [(UID, elwyn.id)]
    with pytest.raises(assistant.ToolError, match="introuvable parmi les tiens"):
        asyncio.run(assistant.call_async(ctx(db), "relire_armurerie", {"perso": "Grom"}, refresh))
    assert len(calls) == 1
    with pytest.raises(assistant.ToolError):
        assistant.call(ctx(db), "relire_armurerie", {"perso": "Elwyn"})  # pas de bot derrière
    definition = assistant.TOOLS_BY_NAME["relire_armurerie"].definition()
    assert definition["annotations"]["readOnlyHint"] is False
    assert assistant.TOOLS_BY_NAME["exploration"].definition()["annotations"]["readOnlyHint"] is True


def test_refresh_armory_cooldown(tmp_path):
    """Pont site → bot : au plus une relecture par perso toutes les 10 minutes, seulement ses persos."""
    import asyncio
    from types import SimpleNamespace

    from wowplanner.cogs import webbridge
    from wowplanner.webmember import ActionError

    db, elwyn, _ = seeded(tmp_path)
    grom = db.get_characters(OTHER)[0]
    synced = []

    class FakeArmory:
        available = True

        async def sync(self, character, max_age):
            synced.append((character.id, max_age))
            return SimpleNamespace(found=True)

    bridge = webbridge.WebBridge.__new__(webbridge.WebBridge)
    bridge.db, bridge._armory_refreshed = db, {}
    bridge.bot = SimpleNamespace(get_cog=lambda name: FakeArmory() if name == "ArmoryCog" else None)
    ok, _ = asyncio.run(bridge.refresh_armory(UID, elwyn.id))
    assert ok and synced == [(elwyn.id, 0)]
    ok, text = asyncio.run(bridge.refresh_armory(UID, elwyn.id))
    assert not ok and "réessaie dans" in text and len(synced) == 1
    with pytest.raises(ActionError):
        asyncio.run(bridge.refresh_armory(UID, grom.id))
    bridge._armory_refreshed[elwyn.id] -= webbridge.ARMORY_REFRESH_SECONDS
    assert asyncio.run(bridge.refresh_armory(UID, elwyn.id))[0] and len(synced) == 2
