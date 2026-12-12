"""Durée des vols : l'addon chronomètre chaque vol pris chez un maître de vol (WowPlannerDB.flights, Flight.lua), le
client envoie ces durées, le site les met en commun pour la guilde (sans garder qui a volé) et les renvoie dans
Data.lua (bloc `flights`) : l'addon connaît alors les vols pris par n'importe quel membre. Page « Vols » du site."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

MAX_FLIGHTS = 1000
MAX_NAME = 80
MIN_SECONDS, MAX_SECONDS = 5, 3600
CONTINENTS = {1414: "Kalimdor", 1415: "Royaumes de l'Est"}


@dataclass(frozen=True)
class Flight:
    origin: str
    dest: str
    seconds: int
    length: float | None   # longueur du trajet sur la carte des vols (somme des étapes, coordonnées 0 à 1)
    continent: int
    samples: int
    noted_at: int          # date du dernier vol chronométré (horloge du jeu)


def parse_flights(raw: Any) -> list[Flight]:
    """Vols envoyés par le client : [{"from", "to", "s", "d", "c", "n", "t"}, …] ; le reste est ignoré."""
    if not isinstance(raw, list):
        return []
    out: list[Flight] = []
    for entry in raw[:MAX_FLIGHTS]:
        if not isinstance(entry, dict):
            continue
        try:
            origin, dest = str(entry["from"]).strip(), str(entry["to"]).strip()
            seconds = int(round(float(entry["s"])))
            length = float(entry["d"]) if entry.get("d") is not None else None
            continent = int(entry.get("c") or 0)
            samples, noted_at = max(int(entry.get("n") or 1), 1), int(entry.get("t") or 0)
        except (KeyError, TypeError, ValueError):
            continue
        if (not origin or not dest or origin == dest or len(origin) > MAX_NAME or len(dest) > MAX_NAME
                or not MIN_SECONDS <= seconds <= MAX_SECONDS):
            continue
        if length is not None and not 0 < length < 5:
            length = None
        out.append(Flight(origin, dest, seconds, length, continent, samples, noted_at))
    return out


def _lua_string(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ") + '"'


def lua_flights(rows: list[Any]) -> str:
    """Bloc `flights` de Data.lua : { ["départ>arrivée"] = {secondes, longueur, continent}, … } (vols de la guilde)."""
    parts = [f'[{_lua_string(r["origin"] + ">" + r["dest"])}]='
             f'{{{int(r["seconds"])},{float(r["length"] or 0):.4f},{int(r["continent"] or 0)}}}' for r in rows]
    return "flights = {" + ",".join(parts) + "},"


def duration(seconds: int) -> str:
    """« 2 min 05 », « 45 s »."""
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds} s"
    return f"{seconds // 60} min {seconds % 60:02d}"


def continent_name(continent: int) -> str:
    return CONTINENTS.get(int(continent or 0), "Autre")
