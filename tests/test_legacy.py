"""Hauts faits d'héritage de WoW Forever : catalogue et hauts faits des persos (armurerie), base, regroupement par
membre et onglet « Héritage » de la fiche perso."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from wowplanner.armory import (
    CHARACTER_ENDPOINTS, ArmorySheet, parse_achievement, parse_achievement_category, parse_character_achievements,
)

FIXTURE = json.loads((Path(__file__).parent / "legacy_catalog.json").read_text(encoding="utf-8"))

# /profile/wow/character/{slug}/achievements, forme réelle (réduite) : noms en anglais, critères sans description.
HOLLIE = {"total_quantity": 3, "total_points": 0, "achievements": [
    {"id": 62046, "achievement": {"name": "Master of Alterac Valley", "id": 62046},
     "criteria": {"id": 221565, "amount": 0, "is_completed": False,
                  "child_criteria": [{"id": 221567, "amount": 1042, "is_completed": False}]}},
    {"id": 62000, "achievement": {"name": "Novice Priest", "id": 62000},
     "criteria": {"id": 221479, "is_completed": True}, "completed_timestamp": 1794762600000},
    {"id": 62012, "achievement": {"name": "Journeyman Alchemist", "id": 62012},
     "criteria": {"id": 221503, "is_completed": True,
                  "child_criteria": [{"id": 221504, "amount": 300, "is_completed": True}]},
     "completed_timestamp": 1794674340000},
    {"id": 857, "achievement": {"name": "Explore Winterspring", "id": 857},
     "criteria": {"id": 121728, "is_completed": False, "child_criteria": [
         {"id": 121729, "amount": 1, "is_completed": True}, {"id": 121730, "amount": 1, "is_completed": True},
         {"id": 121731, "amount": 0, "is_completed": False}]}},
    {"achievement": {"name": "?"}},  # illisible : ignoré
]}


def catalog():
    achievements = [parse_achievement(a) for a in FIXTURE["achievements"]]
    categories = [parse_achievement_category(c) for c in FIXTURE["categories"]]
    for a in achievements:
        a["icon"] = f"https://render.worldofwarcraft.com/eu/icons/56/{a['id']}.jpg"
    return categories, achievements


def test_parse_catalog():
    categories, achievements = catalog()
    by_id = {a["id"]: a for a in achievements}
    rep = by_id[62046]
    assert rep["name"] == "Maîtrise de la vallée d’Alterac" and rep["category_id"] == 15598
    assert rep["legacy"] and rep["series"] == 1 and rep["reward"].startswith("Vous gagnez 1")
    assert rep["criteria"]["operator"] == "COMPLETE_AT_LEAST" and rep["criteria"]["amount"] == 1
    assert [(c["id"], c["amount"], c["faction"]) for c in rep["criteria"]["children"]] == [
        (221566, 42000, "HORDE"), (221567, 42000, "ALLIANCE")]
    assert by_id[63984]["series"] == 2 and by_id[62000]["series"] == 1
    # Exploration de zone : pas de récompense, étape d'un autre haut fait.
    assert not by_id[857]["legacy"] and by_id[857]["series"] == 0
    assert by_id[62041]["criteria"]["children"] == []
    assert parse_achievement({"id": 1}) is None and parse_achievement({}) is None
    cats = {c["id"]: c for c in categories}
    assert cats[15568] == {"id": 15568, "name": "Classes", "parent_id": None, "position": 3}
    assert cats[15581]["parent_id"] == 15568
    assert parse_achievement_category({"name": "x"}) is None


def test_parse_character():
    assert "/achievements" in CHARACTER_ENDPOINTS
    got = ArmorySheet(profile={}, achievements=HOLLIE).achievement_list
    assert ArmorySheet(profile={}).achievement_list is None
    assert [a["id"] for a in got] == [62046, 62000, 62012, 857]
    assert got[0] == {"id": 62046, "completed_at": None, "done": False, "amount": 0,
                      "children": [[221567, 1042, False]]}
    assert got[1]["completed_at"] == 1794762600 and got[1]["done"] and got[1]["children"] == []
    assert parse_character_achievements({}) == []


def test_progress():
    from wowplanner.weblegacy import achievement_progress

    by_id = {a["id"]: a for a in catalog()[1]}
    mine = {a["id"]: a for a in parse_character_achievements(HOLLIE)}
    # Réputation : le meilleur des deux critères (Horde ou Alliance), en points de réputation.
    assert achievement_progress(by_id[62046], mine[62046]) == (1042, 42000)
    # Exploration : sous-zones découvertes sur le total du catalogue (4 ici).
    assert achievement_progress(by_id[857], mine[857]) == (2, 4)
    # Métier : points atteints (plafonnés) sur points visés.
    assert achievement_progress(by_id[62012], {"children": [[221504, 120, False]]}) == (120, 150)
    assert achievement_progress(by_id[62012], {"children": [[221504, 300, True]]}) == (150, 150)
    assert achievement_progress(by_id[62041], {"amount": 0, "children": []}) is None


def test_member_grouping_and_tab(tmp_path):
    from wowplanner.db import Database
    from wowplanner.weblegacy import legacy_html, legacy_points, merge_member_achievements

    db = Database(tmp_path / "t.db")
    categories, achievements = catalog()
    db.replace_achievement_catalog(categories, achievements)
    assert db.achievement_catalog_age() is not None
    cats, achs = db.achievement_catalog()
    assert [c["id"] for c in cats][:2] == [15587, 15597]  # par ordre d'affichage
    assert next(a for a in achs if a["id"] == 62046)["criteria"]["children"][1]["faction"] == "ALLIANCE"

    hollie = db.add_character(1, "Hollie Tétine", "pretre", "humain")
    alt = db.add_character(1, "Grom Alt", "guerrier", "orc")
    other = db.add_character(2, "Autre Membre", "mage", "humain")
    db.replace_character_achievements(hollie.id, parse_character_achievements(HOLLIE))
    # Le second perso a le même haut fait de prêtre plus tôt, et l'alchimie à la même date (compte) sans critères.
    db.replace_character_achievements(alt.id, [
        {"id": 62000, "completed_at": 1790000000, "done": False, "amount": 0, "children": []},
        {"id": 62012, "completed_at": 1794674340, "done": False, "amount": 0, "children": []},
        {"id": 857, "completed_at": None, "done": False, "amount": 0,
         "children": [[121729, 1, True], [121730, 1, True], [121731, 1, True]]},
    ])
    db.replace_character_achievements(other.id, [{"id": 62041, "completed_at": 1790000000, "done": True}])

    rows = db.member_achievements(1)
    assert {r["character_name"] for r in rows} == {"Hollie Tétine", "Grom Alt"}
    catalog_map = {a["id"]: a for a in achs}
    merged = merge_member_achievements(rows, catalog_map)
    assert merged[62000]["character_name"] == "Grom Alt" and merged[62000]["completed_at"] == 1790000000
    # Même date : le perso qui a rempli les critères.
    assert merged[62012]["character_name"] == "Hollie Tétine"
    # En cours : le perso le plus avancé.
    assert merged[857]["character_name"] == "Grom Alt" and merged[857]["progress"] == (3, 4)
    assert 62041 not in merged  # haut fait d'un autre membre
    assert legacy_points(merged, catalog_map) == 2  # prêtre + alchimie (l'exploration de zone ne compte pas)

    points, html = legacy_html([hollie, alt], rows, cats, achs)
    assert points == 2
    assert "Maîtrise de la vallée d’Alterac" in html and "1042 / 42000" in html
    assert "Grom Alt" in html and "Hollie Tétine" in html and "pas commencé" in html  # Rang 3
    # Le membre n'a rien dans la série 2 : son doublon vide n'est pas montré.
    assert html.count("Prêtre novice") == 1 and "série 2" not in html
    assert "<details" in html  # catégorie d'étapes (Kalimdor) repliée
    # Seulement la série 2 (Hardcore) : seule montrée ; dans les deux séries (64015 et 64020 se valident avec leur
    # jumeau de la série 1) : la série 1 seule, sans compter deux fois.
    db.replace_character_achievements(other.id, [{"id": 63984, "completed_at": 1790000000, "done": True}])
    _, only2 = legacy_html([other], db.member_achievements(2), cats, achs)
    assert only2.count("Prêtre novice") == 1 and "Rang" not in only2 and "série 2" not in only2
    db.replace_character_achievements(other.id, [{"id": 63984, "completed_at": 1790000000, "done": True},
                                                 {"id": 62041, "completed_at": 1790000000, "done": True}])
    points, both = legacy_html([other], db.member_achievements(2), cats, achs)
    assert both.count("Prêtre novice") == 1 and "série 2" not in both and points == 1
    # Rien à montrer : pas d'onglet.
    assert legacy_html([], [], cats, achs) == (0, "")
    assert legacy_html([hollie], rows, [], []) == (0, "")
    # Perso supprimé : ses hauts faits partent avec lui.
    db.delete_character(2, other.id)
    assert db.member_achievements(2) == []
    db.close()


def test_character_page_tab(tmp_path):
    aiohttp = pytest.importorskip("aiohttp")
    from wowplanner.db import Database
    from wowplanner.web import WebSite

    db = Database(tmp_path / "t.db")
    db.replace_achievement_catalog(*catalog())
    c = db.add_character(1, "Hollie Tétine", "pretre", "humain")
    alt = db.add_character(1, "Grom Alt", "guerrier", "orc")
    lonely = db.add_character(3, "Sans Hauts Faits", "mage", "humain")
    for user in (1, 3):
        db.touch_member(42, user)
    db.replace_character_achievements(c.id, parse_character_achievements(HOLLIE))
    site = WebSite(db, lambda: 42)
    pages = {}

    async def scenario():
        await site.start("127.0.0.1", 0)
        port = next(iter(site._runner.sites))._server.sockets[0].getsockname()[1]
        async with aiohttp.ClientSession() as session:
            for key, cid in (("main", c.id), ("alt", alt.id), ("lonely", lonely.id)):
                async with session.get(f"http://127.0.0.1:{port}/perso/{cid}") as resp:
                    pages[key] = await resp.text()
        await site.stop()

    asyncio.run(scenario())
    assert '🏆 Héritage<span class="n">2</span>' in pages["main"]
    assert "Maîtrise de la vallée d’Alterac" in pages["main"]
    # Fiche de l'autre perso du même membre : mêmes hauts faits (compte), et le perso sans données est signalé.
    assert '🏆 Héritage<span class="n">2</span>' in pages["alt"] and "Pas encore lus" in pages["alt"]
    assert "🏆 Héritage" not in pages["lonely"]
    db.close()


def test_nested_tiles(tmp_path):
    """Un haut fait fait d'autres hauts faits (Exploration de Kalimdor → chaque zone) : la zone est dans la tuile
    dépliable du parent, plus dans sa catégorie ; une zone se déplie sur ses sous-zones cochées."""
    from wowplanner.db import Database
    from wowplanner.weblegacy import legacy_html, nested_ids

    db = Database(tmp_path / "t.db")
    categories, achievements = catalog()
    zone = next(a for a in achievements if a["id"] == 857)
    parent = {"id": 62355, "category_id": 15596, "name": "Exploration de Kalimdor", "description": "", "reward": "",
              "legacy": False, "series": 0, "position": 0, "icon": None,
              "criteria": {"id": 1, "description": "", "amount": 0, "operator": "AND",
                           "children": [{"id": 2, "description": "Berceau", "amount": 1, "achievement_id": 857,
                                         "faction": None}]}}
    assert nested_ids([parent, zone]) == {857}
    db.replace_achievement_catalog(categories, [*achievements, parent])
    hollie = db.add_character(1, "Hollie Tétine", "pretre", "humain")
    db.replace_character_achievements(hollie.id, parse_character_achievements(HOLLIE))
    _, html = legacy_html([hollie], db.member_achievements(1), *db.achievement_catalog())
    assert html.count("Exploration du Berceau-de-l") == 1  # seulement dans la tuile du parent
    start = html.index("Exploration de Kalimdor")
    assert html.index("Exploration du Berceau-de-l") > start and 'class="lg-more"' in html[start - 200:start]
    sub = [k["description"] for k in zone["criteria"]["children"]]
    crit = html[html.index('<ul class="lg-crit">', start):]
    assert all(s in crit for s in sub) and crit.count("✓") == 2 and crit.count("○") == len(sub) - 2
    # Le parent, dont l'armurerie ne dit rien, prend la progression de ses étapes (zone commencée : 0 / 1).
    parent_tile = html[start:html.index('<div class="lg-kids">', start)]
    assert "0 / 1" in parent_tile and "pas commencé" not in parent_tile
    db.close()


def test_sort_by_progress():
    """Le moins avancé d'abord, terminés à la fin, l'ordre du jeu à égalité ; critères non remplis avant les remplis."""
    from wowplanner.weblegacy import _criteria_list, sort_by_progress

    items = [{"id": i, "criteria": {}} for i in (1, 2, 3, 4, 5)]
    merged = {1: {"completed_at": 1}, 2: {"progress": (13.0, 15.0)}, 3: {"progress": (1.0, 3.0)},
              5: {"progress": (6.0, 16.0)}}
    assert [a["id"] for a in sort_by_progress(items, {}, merged)] == [4, 3, 5, 2, 1]
    a = {"criteria": {"children": [{"id": 1, "description": "Fait", "amount": 1},
                                   {"id": 2, "description": "Rep", "amount": 100},
                                   {"id": 3, "description": "Rien", "amount": 1}]}}
    html = _criteria_list(a, None, {1: (1.0, True), 2: (50.0, False)})
    assert html.index("Rien") < html.index("Rep") < html.index("Fait")
