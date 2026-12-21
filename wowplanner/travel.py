"""Carte des voyages (page « Vols ») : maîtres de vol, vols, bateaux et zeppelins de static/travel/travel.json (tiré
des fichiers du jeu par tools/travel_map.py), complétés par les vols chronométrés de la guilde (flights.py).

Un vol jamais chronométré a une durée estimée : longueur de son tracé ÷ vitesse. La vitesse est mesurée sur les vols
directs déjà chronométrés, ou TAXI_SPEED tant qu'il y en a trop peu."""
from __future__ import annotations

import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path
from statistics import median
from typing import Any

TRAVEL_DIR = Path(__file__).parent / "static" / "travel"
TAXI_SPEED = 32.0   # mètres (yards) par seconde
MIN_MEASURED = 3    # vols directs chronométrés à partir desquels leur vitesse remplace TAXI_SPEED
HORDE = {"orc", "mort_vivant", "tauren", "troll"}
ALLIANCE = {"humain", "nain", "gnome", "elfe_nuit"}


@lru_cache(maxsize=1)
def travel() -> dict[str, Any]:
    return json.loads((TRAVEL_DIR / "travel.json").read_text(encoding="utf-8"))


def _key(name: str) -> str:
    text = unicodedata.normalize("NFKD", name)
    return re.sub(r"[^a-z0-9]+", " ", "".join(c for c in text if not unicodedata.combining(c)).lower()).strip()


@lru_cache(maxsize=1)
def _ids_by_name() -> dict[str, list[int]]:
    """Nom en jeu (français ou anglais) → maîtres de vol : un par faction dans les villes neutres."""
    out: dict[str, list[int]] = {}
    for i, node in travel()["nodes"].items():
        for name in {_key(node["name"]), _key(node["en"])} - {""}:
            out.setdefault(name, []).append(int(i))
    return out


def map_data(rows: list[Any]) -> dict[str, Any]:
    """Données de la carte ; `rows` : vols chronométrés (Database.flights()). Vols : [départ, arrivée, secondes,
    chronométré ?, tracé] ; recorded : durées exactes, avec ou sans étapes, {"départ>arrivée": secondes}."""
    data, ids = travel(), _ids_by_name()
    recorded: dict[str, int] = {}
    for r in rows:
        for a in ids.get(_key(r["origin"]), ()):
            for b in ids.get(_key(r["dest"]), ()):
                if a != b:
                    recorded[f"{a}>{b}"] = int(r["seconds"])
    speeds = [f["yards"] / recorded[k] for f in data["flights"] if (k := f'{f["from"]}>{f["to"]}') in recorded]
    speed = median(speeds) if len(speeds) >= MIN_MEASURED else TAXI_SPEED
    flights = []
    for f in data["flights"]:
        known = recorded.get(f'{f["from"]}>{f["to"]}')
        flights.append([f["from"], f["to"], known or round(f["yards"] / speed), int(known is not None), f["line"]])
    return {"nodes": data["nodes"], "flights": flights, "recorded": recorded, "lines": data["lines"],
            "walks": data["walks"]}


def faction_of(races: list[str]) -> int:
    """Faction affichée d'abord : celle de la plupart des persos du visiteur (1 Alliance, 2 Horde)."""
    return 2 if sum(r in HORDE for r in races) > sum(r in ALLIANCE for r in races) else 1
