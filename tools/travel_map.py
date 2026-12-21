"""Carte des voyages de la page « Vols » : maîtres de vol, trajets, bateaux et zeppelins, lus dans les tables du client
de WoW Forever (branche wowf de wago.tools).

- TaxiNodes, TaxiPath, TaxiPathNode : position des maîtres de vol, liaisons et tracé exact de chaque vol (sa longueur
  donne une durée estimée, tant que personne ne l'a chronométré) ;
- les bateaux et zeppelins suivent aussi un TaxiPath, en boucle, avec un arrêt (Delay, en secondes) à chaque quai. La
  durée du cycle est calculée comme le font les émulateurs : 30 m/s, accélération de 1 m/s², premier et dernier points
  ignorés. C'est approximatif (quelques %) : les écrans de chargement ne sont pas comptés.

Le jeu ne dit pas quels transports sont en service, ni à quelle faction ils servent : c'est la table LINES.

Sortie : wowplanner/static/travel/azeroth.webp (Kalimdor à gauche, Royaumes de l'Est à droite) et travel.json.

Usage (depuis la racine du dépôt) : python tools/travel_map.py   (Pillow nécessaire, pas le site)
"""
from __future__ import annotations

import io
import json
import math
import sys
import time
from pathlib import Path

from PIL import Image

import dungeon_maps as dm

dm.BRANCH = "wowf"
dm.HEADERS = {"User-Agent": "Mozilla/5.0"}
OUT = Path(__file__).resolve().parents[1] / "wowplanner" / "static" / "travel"

# Continent (Map) -> (UiMap, première colonne gardée de l'image, décalage dans l'image finale)
PANELS = {1: (1414, 330, 0), 0: (1415, 300, 400)}
PANEL_W, TOP, HEIGHT = 400, 8, 652

# Maîtres de vol à écarter : druides seulement (Havrenuit), tours à capturer des Maleterres.
SKIPPED_NODES = {62, 63, 84, 85, 86, 87}

# Quais sans maître de vol : (nom, faction, maîtres de vol à portée de marche, position imposée sur l'image).
# Faction : 1 Alliance, 2 Horde, 3 les deux (comme TaxiNodes.Flags).
PORTS = {
    -1: ("La Côte oubliée, Féralas", 1, (), None),
    -2: ("Port Gentepression, Tanaris", 3, (39, 40), None),
    -3: ("Port de Poudremèche, rives Claires", 3, (3203, 3276), None),
    -4: ("Dalaran, montagnes d'Alterac", 1, (14,), None),
    -5: ("Plateau de Guette-ciel, Mulgore", 2, (22,), None),
    -6: ("Île de Zéphras", 3, (), (400, 432)),  # hors des deux continents : placée entre les deux
}

# Lignes en service : TaxiPath -> (type, faction, lieu de chaque arrêt dans l'ordre). Un lieu : maître(s) de vol voisin(s)
# du quai, ou un PORTS. (295, Menethil - Auberdine direct, est remplacée dans Forever par la boucle 11167.)
LINES = {
    241: ("bateau", 3, ((80,), (18, 19))),
    292: ("bateau", 1, ((7,), (32,))),
    293: ("bateau", 1, ((27,), (26,))),
    303: ("bateau", 1, ((41,), (-1,))),
    11167: ("bateau", 1, ((7,), (14,), (26,))),
    11391: ("bateau", 3, ((-2,), (-3,))),
    11616: ("bateau", 1, ((26,), (2,))),
    285: ("zeppelin", 2, ((20,), (23,))),
    301: ("zeppelin", 2, ((20,), (11,))),
    302: ("zeppelin", 2, ((23,), (11,))),
    11398: ("navire volant", 1, ((-4,), (-6,))),
    11457: ("navire volant", 2, ((-5,), (-6,))),
}
SPEED, ACCEL = 30.0, 1.0


def spline(points: list[tuple[float, ...]], steps: int = 16) -> list[list[tuple[float, ...]]]:
    """Courbe de Catmull-Rom passant par les points : un morceau par étape."""
    out = []
    for i in range(len(points) - 1):
        a, b, c, d = (points[max(0, min(len(points) - 1, j))] for j in (i - 1, i, i + 1, i + 2))
        out.append([tuple(
            0.5 * (2 * q + (r - p) * t + (2 * p - 5 * q + 4 * r - s) * t * t + (3 * q - p - 3 * r + s) * t ** 3)
            for p, q, r, s in zip(a, b, c, d)) for t in (k / steps for k in range(steps + 1))])
    return out


def length(piece: list[tuple[float, ...]]) -> float:
    return sum(math.dist(p, q) for p, q in zip(piece, piece[1:]))


def simplify(points: list[tuple[float, float]], tolerance: float) -> list[tuple[float, float]]:
    """Douglas-Peucker : le même tracé avec moins de points."""
    if len(points) < 3:
        return points
    (x1, y1), (x2, y2) = points[0], points[-1]
    base = math.hypot(x2 - x1, y2 - y1)
    far, index = 0.0, 0
    for i, (x, y) in enumerate(points[1:-1], 1):
        d = abs((x2 - x1) * (y1 - y) - (x1 - x) * (y2 - y1)) / base if base else math.hypot(x - x1, y - y1)
        if d > far:
            far, index = d, i
    if far <= tolerance:
        return [points[0], points[-1]]
    return simplify(points[:index + 1], tolerance)[:-1] + simplify(points[index:], tolerance)


def travel_time(yards: float) -> float:
    """Durée d'un arrêt au suivant : accélération, croisière, freinage."""
    if yards >= SPEED ** 2 / ACCEL:
        return yards / SPEED + SPEED / ACCEL
    return 2 * math.sqrt(yards / ACCEL)


def schedule(nodes: list[dict[str, str]]) -> tuple[list[dict], list[float]]:
    """(arrêts : continent, position, attente ; durée de la traversée depuis chaque arrêt vers le suivant)."""
    points = [(int(n["ContinentID"]), tuple(float(n[f"Loc_{k}"]) for k in range(3)), int(n["Flags"]), int(n["Delay"]))
              for n in nodes][1:-1]
    runs: list[list[int]] = [[0]]
    for i in range(1, len(points)):
        if points[i][0] != points[i - 1][0] or points[i - 1][2] & 1:  # changement de continent, téléportation
            runs.append([])
        runs[-1].append(i)
    steps = [0.0] * len(points)
    for run in runs:
        for i, piece in zip(run, spline([points[i][1] for i in run])):
            steps[i] = length(piece)
    at = [i for i, p in enumerate(points) if p[3]]
    stops = [{"continent": points[i][0], "pos": points[i][1], "wait": points[i][3]} for i in at]
    legs = [travel_time(sum(steps[i % len(points)] for i in range(a, b)))
            for a, b in zip(at, at[1:] + [at[0] + len(points)])]
    if len(stops) > 1 and stops[0]["continent"] == stops[-1]["continent"] \
            and math.dist(stops[0]["pos"], stops[-1]["pos"]) < 5:  # boucle qui finit au quai de départ
        stops[0]["wait"] += stops.pop()["wait"]
        legs.pop()
    return stops, legs


def main() -> None:
    regions = {}
    for a in dm.table("UiMapAssignment"):
        for continent, (ui, _, _) in PANELS.items():
            if int(a["UiMapID"]) == ui:
                regions[continent] = tuple(float(a[k]) for k in ("Region_0", "Region_1", "Region_3", "Region_4"))

    art = {int(x["UiMapID"]): x["UiMapArtID"] for x in dm.table("UiMapXMapArt") if x["PhaseID"] == "0"}
    tiles = dm.table("UiMapArtTile")
    sheet = Image.new("RGB", (PANEL_W * len(PANELS), HEIGHT))
    for ui, left, offset in PANELS.values():
        image = Image.new("RGB", (1002, 668))
        for t in tiles:
            if t["UiMapArtID"] == art[ui] and t["LayerIndex"] == "0":
                time.sleep(1)  # wago.tools limite le nombre de requêtes
                tile = Image.open(io.BytesIO(dm.fetch(dm.FILE.format(t["FileDataID"], dm.BRANCH)))).convert("RGB")
                image.paste(tile, (int(t["ColIndex"]) * 256, int(t["RowIndex"]) * 256))
        sheet.paste(image.crop((left, TOP, left + PANEL_W, TOP + HEIGHT)), (offset, 0))

    def pixel(continent: int, pos: tuple[float, ...]) -> tuple[float, float]:
        south, east, north, west = regions[continent]
        _, left, offset = PANELS[continent]
        return ((west - pos[1]) / (west - east) * 1002 - left + offset, (north - pos[0]) / (north - south) * 668 - TOP)

    english = {n["ID"]: n["Name_lang"] for n in dm.table("TaxiNodes")}
    nodes, places = {}, {}
    paths = [p for p in dm.table("TaxiPath")]
    linked = {int(p[k]) for p in paths for k in ("FromTaxiNode", "ToTaxiNode")}
    for n in dm.table("TaxiNodes", "frFR"):
        i, continent, faction = int(n["ID"]), int(n["ContinentID"]), int(n["Flags"]) & 3
        if continent not in PANELS or not faction or i in SKIPPED_NODES or i not in linked:
            continue
        pos = (float(n["Pos_0"]), float(n["Pos_1"]))
        x, y = pixel(continent, pos)
        places[i] = (continent, pos)
        nodes[i] = {"name": n["Name_lang"].replace("’", "'"), "en": english[n["ID"]], "faction": faction,
                    "continent": PANELS[continent][0], "x": round(x, 1), "y": round(y, 1)}

    steps: dict[int, list[dict[str, str]]] = {}
    for n in dm.table("TaxiPathNode"):
        steps.setdefault(int(n["PathID"]), []).append(n)
    for path in steps.values():
        path.sort(key=lambda n: int(n["NodeIndex"]))

    flights = []
    for p in paths:
        a, b, path = int(p["FromTaxiNode"]), int(p["ToTaxiNode"]), steps.get(int(p["ID"]), [])
        if a not in nodes or b not in nodes or len({n["ContinentID"] for n in path}) != 1:
            continue
        pieces = spline([tuple(float(n[f"Loc_{k}"]) for k in range(3)) for n in path])
        line = [pixel(places[a][0], q) for piece in pieces for q in piece[::4]]
        flights.append({"from": a, "to": b, "yards": round(sum(map(length, pieces))),
                        "line": [[round(x, 1), round(y, 1)] for x, y in simplify(line, 0.6)]})

    lines = []
    for path_id, (kind, faction, where) in LINES.items():
        stops, legs = schedule(steps[path_id])
        if len(stops) != len(where):
            raise SystemExit(f"{path_id} : {len(stops)} arrêts au lieu de {len(where)}")
        shown = []
        for stop, ids, leg in zip(stops, where, legs):
            pos = stop["pos"][:2]
            for i in ids:
                if i < 0 and i not in nodes:
                    name, port_faction, _, fixed = PORTS[i]
                    x, y = fixed or pixel(stop["continent"], pos)
                    places[i] = (stop["continent"], pos)
                    nodes[i] = {"name": name, "en": "", "faction": port_faction, "port": True,
                                "continent": PANELS[stop["continent"]][0] if stop["continent"] in PANELS else 0,
                                "x": round(x, 1), "y": round(y, 1)}
            yards = [round(math.dist(places[i][1], pos)) if places[i][0] == stop["continent"] else 0 for i in ids]
            if max(yards) > 1000:
                raise SystemExit(f"{path_id} : quai à {yards} m de {[nodes[i]['name'] for i in ids]}")
            shown.append({"nodes": list(ids), "yards": yards, "wait": stop["wait"], "leg": round(leg)})
        lines.append({"kind": kind, "faction": faction, "stops": shown,
                      "period": sum(s["wait"] + s["leg"] for s in shown)})
        print(kind, " → ".join(nodes[s["nodes"][0]]["name"] for s in shown), lines[-1]["period"], "s")

    walks = [{"a": port, "b": i, "yards": round(math.dist(places[port][1], places[i][1]))}
             for port, (_, _, near, _) in PORTS.items() for i in near]
    OUT.mkdir(parents=True, exist_ok=True)
    sheet.save(OUT / "azeroth.webp", quality=82, method=6)
    data = {"w": sheet.width, "h": sheet.height, "nodes": nodes, "flights": flights, "lines": lines, "walks": walks}
    (OUT / "travel.json").write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"{len(nodes)} lieux, {len(flights)} vols, {len(lines)} lignes, {len(walks)} marches dans {OUT}")


if __name__ == "__main__":
    sys.exit(main())
