"""Réputations des persos : lues dans l'armurerie (/reputations), gardées en base, onglet de la fiche perso et
outil mes_persos du conseiller IA."""
from __future__ import annotations

import asyncio

import pytest

# Format réel de l'armurerie de Forever (novembre 2026).
RAW = {"reputations": [
    {"faction": {"name": "Stormwind", "id": 72}, "standing": {"raw": 21507, "value": 507, "max": 21000, "tier": 6,
                                                               "name": "Révéré"}},
    {"faction": {"name": "Long-Guet", "id": 577}, "standing": {"raw": 528, "value": 528, "max": 3000, "tier": 3,
                                                                "name": "Neutre"}},
    {"faction": {"name": "La Voile sanglante", "id": 87}, "standing": {"raw": -6925, "value": 35075, "max": 36000,
                                                                        "tier": 0, "name": "Détesté"}},
    {"faction": {"name": "Darnassus", "id": 69}, "standing": {"value": 999, "max": 1000, "tier": 7}},
    {"faction": {"id": "x"}, "standing": {}},  # illisible : ignorée
]}


def test_reputations(tmp_path):
    aiohttp = pytest.importorskip("aiohttp")
    from zoneinfo import ZoneInfo

    from wowplanner import assistant
    from wowplanner.armory import CHARACTER_ENDPOINTS, ArmorySheet
    from wowplanner.db import Database
    from wowplanner.web import WebSite

    assert "/reputations" in CHARACTER_ENDPOINTS
    reps = ArmorySheet(profile={}, reputations=RAW).reputation_list
    assert [r["name"] for r in reps] == ["Stormwind", "Long-Guet", "La Voile sanglante", "Darnassus"]
    assert reps[0] == {"id": 72, "name": "Stormwind", "tier": 6, "rank": "Révéré", "value": 507, "max": 21000}
    assert ArmorySheet(profile={}).reputation_list is None

    db = Database(tmp_path / "t.db")
    c = db.add_character(1, "Hollie Tétine", "pretre", "humain")
    other = db.add_character(1, "Sans Armurerie", "mage", "humain")
    db.touch_member(42, 1)
    db.set_armory_look(c.id, 20, None, None, reputations=reps)
    db.set_armory_look(c.id, 20, None, None, reputations=None)  # ressource illisible : on garde les anciennes
    assert db.get_character(c.id).reputations == reps

    site = WebSite(db, lambda: 42)
    pages = {}

    async def scenario():
        await site.start("127.0.0.1", 0)
        port = next(iter(site._runner.sites))._server.sockets[0].getsockname()[1]
        async with aiohttp.ClientSession() as session:
            for key, cid in (("with", c.id), ("without", other.id)):
                async with session.get(f"http://127.0.0.1:{port}/perso/{cid}") as resp:
                    pages[key] = await resp.text()
        await site.stop()

    asyncio.run(scenario())
    page = pages["with"]
    assert "🏅 Réputation" in page and "Long-Guet" in page and "528 / 3000" in page
    # Du meilleur rang au pire : Exalté, Révéré, Neutre, Détesté ; pas de chiffres pour Exalté.
    order = [page.index(n) for n in ("Darnassus", "Stormwind", "Long-Guet", "La Voile sanglante")]
    assert order == sorted(order) and "999 / 1000" not in page
    assert "🏅" not in pages["without"]

    ctx = assistant.Context(db, 1, 42, 2034, ZoneInfo("Europe/Paris"))
    persos = assistant.plain(assistant.call(ctx, "mes_persos", {}))["persos"]
    hollie = next(p for p in persos if p["nom"] == "Hollie Tétine")
    assert hollie["reputations"]["Stormwind"] == "Révéré 507/21000" and hollie["reputations"]["Darnassus"] == "Exalté"
    assert "reputations" not in next(p for p in persos if p["nom"] == "Sans Armurerie")
    db.close()
