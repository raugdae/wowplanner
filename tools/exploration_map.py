"""Données des hauts faits d'exploration, lues dans les tables du client de WoW Forever (branche wowf de wago.tools) :
où se trouve chaque sous-zone à découvrir, pour que l'outil « exploration » du Conseiller IA propose un itinéraire.

- CriteriaTree → Criteria de type 43 (explorer une zone) : son Asset est un WorldMapOverlay, le morceau de carte
  dévoilé. Le numéro du CriteriaTree est celui des critères de l'armurerie Blizzard (child_criteria) : la jointure
  avec les hauts faits des persos se fait sur lui ;
- WorldMapOverlay : rectangle de la sous-zone sur la carte de sa zone (1002 × 668 pixels) et zones du jeu (AreaTable)
  qu'il couvre, avec leur niveau (ExplorationLevel) ;
- UiMapXMapArt / UiMap / UiMapAssignment : la carte de zone du calque, son nom et sa place dans le monde, pour avoir
  des distances en mètres (yards) entre sous-zones de zones différentes d'un même continent ;
- TaxiNodes : les maîtres de vol (position, faction), pour dire où se poser.

La position d'une sous-zone est le centre de son rectangle : un ordre de grandeur (une grande sous-zone se découvre
souvent dès son bord).

Sortie : wowplanner/static/exploration.json. Usage (depuis la racine du dépôt) : python tools/exploration_map.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import dungeon_maps as dm

dm.BRANCH = "wowf"
dm.HEADERS = {"User-Agent": "Mozilla/5.0"}
OUT = Path(__file__).resolve().parents[1] / "wowplanner" / "static" / "exploration.json"
CONTINENTS = {0: "Royaumes de l'Est", 1: "Kalimdor"}
MAP_W, MAP_H = 1002.0, 668.0
EXPLORE_AREA = "43"
# Maîtres de vol à écarter, comme pour la carte des vols (tools/travel_map.py) : druides seulement, tours des Maleterres.
SKIPPED_NODES = {62, 63, 84, 85, 86, 87}


def clean(text: str) -> str:
    return text.replace("’", "'").strip()


def main() -> None:
    criteria = {r["ID"]: r for r in dm.table("Criteria")}
    overlays = {r["ID"]: r for r in dm.table("WorldMapOverlay")}
    areas = {r["ID"]: r for r in dm.table("AreaTable", "frFR")}
    art_map = {r["UiMapArtID"]: r["UiMapID"] for r in dm.table("UiMapXMapArt") if r["PhaseID"] == "0"}
    ui_names = {r["ID"]: clean(r["Name_lang"]) for r in dm.table("UiMap", "frFR")}

    # Place de chaque carte de zone dans le monde : l'affectation qui couvre le plus de la carte.
    places: dict[str, tuple[int, tuple[float, ...], tuple[float, ...]]] = {}
    map_of_area: dict[str, str] = {}
    for a in dm.table("UiMapAssignment"):
        if int(a["MapID"]) not in CONTINENTS:
            continue
        if a["AreaID"] != "0":
            map_of_area.setdefault(a["AreaID"], a["UiMapID"])
        ui = (float(a["UiMin_0"]), float(a["UiMin_1"]), float(a["UiMax_0"]), float(a["UiMax_1"]))
        size = (ui[2] - ui[0]) * (ui[3] - ui[1])
        old = places.get(a["UiMapID"])
        if old is None or size > (old[1][2] - old[1][0]) * (old[1][3] - old[1][1]):
            region = tuple(float(a[f"Region_{k}"]) for k in (0, 1, 3, 4))  # sud, est, nord, ouest
            places[a["UiMapID"]] = (int(a["MapID"]), ui, region)

    def zone_map(overlay: dict[str, str]) -> str | None:
        """Carte de zone d'un calque. Forever a refait l'image de plusieurs cartes (nouveaux UiMapArt) sans changer
        les calques : à défaut de UiMapXMapArt, la zone du jeu de la sous-zone (en remontant ParentAreaID)."""
        if overlay["UiMapArtID"] in art_map:
            return art_map[overlay["UiMapArtID"]]
        area, seen = overlay.get("AreaID_0"), set()
        while area in areas and area not in seen:
            if area in map_of_area:
                return map_of_area[area]
            seen.add(area)
            area = areas[area]["ParentAreaID"]
        return None

    def world(uimap: str, x: float, y: float) -> tuple[int, int] | None:
        """(X, Y) du jeu d'un point de la carte (x, y entre 0 et 1) ; X vers le nord, Y vers l'ouest."""
        if uimap not in places:
            return None
        _, (u0, v0, u1, v1), (south, east, north, west) = places[uimap]
        fx, fy = (x - u0) / (u1 - u0), (y - v0) / (v1 - v0)
        return round(north - fy * (north - south)), round(west - fx * (west - east))

    zones: dict[str, dict] = {}
    out_areas: dict[str, dict] = {}
    for node in dm.table("CriteriaTree", "frFR"):
        c = criteria.get(node["CriteriaID"])
        if c is None or c["Type"] != EXPLORE_AREA:
            continue
        o = overlays.get(c["Asset"])
        uimap = zone_map(o) if o else None
        if o is None or uimap is None or uimap not in places:
            print(f"critère {node['ID']} ({node['Description_lang']}) : pas de carte", file=sys.stderr)
            continue
        left, right = float(o["HitRectLeft"]), float(o["HitRectRight"])
        top, bottom = float(o["HitRectTop"]), float(o["HitRectBottom"])
        if right <= left or bottom <= top:
            left, top = float(o["OffsetX"]), float(o["OffsetY"])
            right, bottom = left + float(o["TextureWidth"]), top + float(o["TextureHeight"])
        x, y = min(1.0, (left + right) / 2 / MAP_W), min(1.0, (top + bottom) / 2 / MAP_H)
        wx, wy = world(uimap, x, y)
        covered = [areas[o[f"AreaID_{k}"]] for k in range(4) if o.get(f"AreaID_{k}", "0") in areas]
        level = max((int(a["ExplorationLevel"]) for a in covered), default=0)
        name = clean(node["Description_lang"]) or (clean(covered[0]["AreaName_lang"]) if covered else "?")
        # cr / ov : numéros du critère (Criteria) et du calque, pour reconnaître la sous-zone dans le relevé de
        # l'addon (GetAchievementCriteriaInfo donne criteriaID et assetID) si son numéro n'est pas celui du CriteriaTree.
        out_areas[node["ID"]] = {"name": name, "zone": int(uimap), "level": level,
                                 "cr": int(c["ID"]), "ov": int(c["Asset"]),
                                 "x": round(100 * x, 1), "y": round(100 * y, 1), "wx": wx, "wy": wy}
        zone = zones.setdefault(uimap, {"name": ui_names.get(uimap, uimap),
                                        "continent": CONTINENTS[places[uimap][0]], "levels": [level, level]})
        if level:
            low, high = zone["levels"]
            zone["levels"] = [min(low, level) if low else level, max(high, level)]

    linked = {r[k] for r in dm.table("TaxiPath") for k in ("FromTaxiNode", "ToTaxiNode")}
    masters = []
    for n in dm.table("TaxiNodes", "frFR"):
        continent, faction = int(n["ContinentID"]), int(n["Flags"]) & 3
        if continent not in CONTINENTS or not faction or int(n["ID"]) in SKIPPED_NODES or n["ID"] not in linked:
            continue
        masters.append({"id": int(n["ID"]), "name": clean(n["Name_lang"]), "faction": faction,
                        "continent": CONTINENTS[continent],
                        "wx": round(float(n["Pos_0"])), "wy": round(float(n["Pos_1"]))})

    data = {
        "_source": "Tables du client de WoW Forever (wago.tools, branche wowf) : tools/exploration_map.py",
        "zones": {k: zones[k] for k in sorted(zones, key=int)},
        "areas": {k: out_areas[k] for k in sorted(out_areas, key=int)},
        "flight_masters": sorted(masters, key=lambda m: m["id"]),
    }
    OUT.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"{len(out_areas)} sous-zones, {len(zones)} zones, {len(masters)} maîtres de vol : {OUT}")


if __name__ == "__main__":
    main()
