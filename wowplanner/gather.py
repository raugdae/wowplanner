"""Points de récolte de la guilde (herbes, filons, coffres) : relevés par l'addon (Gather.lua, WowPlannerDB.nodes),
envoyés par le client avec l'inventaire, mis en commun sur le site (page Récolte) et redonnés à l'addon (bloc
`nodes` de Data.lua) pour que chacun voie aussi les points trouvés par les autres.

Positions : de 0 à 1 sur la carte de la zone (numéro UiMap, celui de C_Map.GetBestMapForUnit en jeu). Les cartes des
zones (images et taille dans le monde) viennent de tools/zone_maps.py (static/zones/zones.json) ; les plans des
donjons (static/maps/maps.json) servent pour les noms des cartes d'instance.

Rien de personnel n'est gardé : ni le perso ni le membre qui a relevé le point.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

STATIC = Path(__file__).resolve().parent / "static"
ZONES_DIR = STATIC / "zones"
KINDS = {"herb": "Herbes", "mine": "Minerais", "chest": "Coffres"}
KIND_ICONS = {"herb": "🌿", "mine": "⛏️", "chest": "🧰"}
LUA_KINDS = {"herb": "h", "mine": "m", "chest": "c"}
MERGE_YARDS = 15.0
MERGE_MAP = 0.004          # sans taille connue de la carte : distance en unités de carte
MAX_NODES = 5000           # par envoi
MAX_NAME = 80


@dataclass(frozen=True)
class Node:
    map: int
    x: float
    y: float
    name: str
    kind: str
    t: int


@lru_cache(maxsize=1)
def zones() -> dict[int, dict[str, Any]]:
    """Cartes des zones extérieures : numéro -> {"name", "w", "h", "yards": [largeur, hauteur], "continent"}."""
    try:
        raw = json.loads((ZONES_DIR / "zones.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {int(k): v for k, v in raw.items()}


@lru_cache(maxsize=1)
def _dungeon_names() -> dict[int, str]:
    try:
        raw = json.loads((STATIC / "maps" / "maps.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {int(k): v["name"] for k, v in raw.items()}


def map_name(ui: int) -> str:
    zone = zones().get(ui)
    if zone:
        return zone["name"]
    return _dungeon_names().get(ui) or f"Carte n° {ui}"


def yards(ui: int) -> tuple[float, float] | None:
    zone = zones().get(ui)
    if zone and zone.get("yards"):
        w, h = zone["yards"]
        return float(w), float(h)
    return None


def close(ui: int, ax: float, ay: float, bx: float, by: float) -> bool:
    """Deux relevés du même point ? À moins de 15 mètres (ou d'un écart de carte équivalent si sa taille est
    inconnue)."""
    size = yards(ui)
    if size:
        return math.hypot((ax - bx) * size[0], (ay - by) * size[1]) <= MERGE_YARDS
    return math.hypot(ax - bx, ay - by) <= MERGE_MAP


def parse_nodes(raw: Any) -> list[Node]:
    """Points envoyés par le client : [{"map", "x", "y", "name", "kind", "t"}, …] ; le reste est ignoré."""
    if not isinstance(raw, list):
        return []
    out: list[Node] = []
    for entry in raw[:MAX_NODES]:
        if not isinstance(entry, dict):
            continue
        try:
            ui, x, y = int(entry["map"]), float(entry["x"]), float(entry["y"])
            name, kind, t = str(entry["name"]).strip(), str(entry["kind"]), int(entry.get("t") or 0)
        except (KeyError, TypeError, ValueError):
            continue
        if ui <= 0 or not (0 < x < 1 and 0 < y < 1) or kind not in KINDS or not name or len(name) > MAX_NAME:
            continue
        out.append(Node(ui, round(x, 4), round(y, 4), name, kind, t))
    return out


METALS = ("vrai-argent", "sombrefer", "mithril", "thorium", "cuivre", "étain", "argent", "fer", "or",
          "copper", "tin", "silver", "iron", "gold", "truesilver", "dark iron")


def item_names(name: str, kind: str) -> list[str]:
    """Noms possibles de l'objet récolté sur un point, pour son icône : une herbe porte le nom de la plante
    (« Feuillargent ») ; un filon donne son minerai (« Filon de cuivre », « Petite veine de thorium » → « Minerai de
    cuivre », « Minerai de thorium »). Le nom du point lui-même est essayé en premier."""
    out = [name]
    if kind == "mine":
        low = name.lower()
        for metal in METALS:
            if re.search(r"(?:^|[\s'’-])" + re.escape(metal) + "$", low):
                elided = metal[0] in "aeiouéè"
                out += [f"Minerai {'d' + chr(39) if elided else 'de '}{metal}", f"{metal.title()} Ore"]
                break
    return out


def _lua_string(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ") + '"'


def lua_nodes(rows: list[Any]) -> str:
    """Bloc `nodes` de Data.lua : { [carte] = { {x, y, "nom", "h|m|c"}, … } } (points de la guilde)."""
    by_map: dict[int, list[str]] = {}
    for r in rows:
        by_map.setdefault(int(r["map"]), []).append(
            f'{{{r["x"]:.4f},{r["y"]:.4f},{_lua_string(r["name"])},"{LUA_KINDS[r["kind"]]}"}}')
    parts = [f"[{ui}]={{{','.join(items)}}}" for ui, items in sorted(by_map.items())]
    return "nodes = {" + ",".join(parts) + "},"
