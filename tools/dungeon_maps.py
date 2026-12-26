"""Plans des donjons et raids d'origine pour l'onglet Carte des journaux de combat.

Le client de WoW Forever (comme Classic Era) n'a pas de plan de donjon. Ceux du jeu sont apparus avec Wrath : on les
prend dans les fichiers de Classic « progression » (branche wow_classic, où les donjons d'origine gardent leurs numéros
de carte ; les versions refaites ensuite ont d'autres numéros d'instance et sont écartées), publiés par wago.tools :
- tables UiMap (cartes, noms en français), UiMapAssignment (rectangle du monde couvert par chaque carte : c'est ce qui
  place les positions du journal sur l'image, comme le fait le jeu), UiMapXMapArt, UiMapArt, UiMapArtStyleLayer et
  UiMapArtTile (morceaux de 256 px de chaque image) ;
- les morceaux eux-mêmes (BLP), assemblés et enregistrés en WebP.

Sortie : wowplanner/static/maps/<carte>.webp et wowplanner/static/maps/maps.json
  {carte: {"name", "instance" (numéro de l'instance, celui de ZONE_CHANGE), "bounds": [x min, y min, x max, y max],
           "w", "h", "order"}}
et wowplanner/static/maps/grids.json : pour les instances à plusieurs étages, la clarté de chaque plan en petit
({carte: {"w", "h", "data": base64, un octet par case, 128 = clarté médiane du plan, +32 par écart interquartile}}).
Les salles d'un étage sont dessinées plus claires que le parchemin et que les autres étages en filigrane : le site
s'en sert pour deviner l'étage d'une position (webreplay.assign_floors), le journal de Forever ne le disant pas.

Usage (depuis la racine du dépôt) : python tools/dungeon_maps.py   (Pillow nécessaire, pas le site)
                                    python tools/dungeon_maps.py --grids   (refait seulement grids.json)
"""
from __future__ import annotations

import base64
import csv
import io
import json
import sys
import time
import urllib.request
from pathlib import Path

from PIL import Image, ImageFilter

BRANCH = "wow_classic"  # wow_classic_titan (Wrath, Chine) n'a pas les images des plans
OUT = Path(__file__).resolve().parents[1] / "wowplanner" / "static" / "maps"
DB2 = "https://wago.tools/db2/{}/csv?branch={}{}"
FILE = "https://wago.tools/api/casc/{}?download&branch={}"
HEADERS = {"User-Agent": "wowplanner-dungeon-maps"}
GRID_STEP = 8  # pixels du plan par case de la grille de clarté


def fetch(url: str) -> bytes:
    for attempt in range(4):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS), timeout=60) as r:
                return r.read()
        except OSError:
            if attempt == 3:
                raise
            time.sleep(2 * (attempt + 1))
    raise AssertionError


def table(name: str, locale: str = "") -> list[dict[str, str]]:
    data = fetch(DB2.format(name, BRANCH, f"&locale={locale}" if locale else "")).decode("utf-8")
    return list(csv.DictReader(io.StringIO(data)))


def main() -> None:
    maps = {int(m["ID"]): m for m in table("Map")}
    # Donjons (1) et raids (2) d'origine (ExpansionID 0), sauf leurs versions refaites (Monastère et Scholomance de
    # MoP : numéros 1000 et plus) ; Naxxramas (533) est rangé dans Wrath, qui l'a repris.
    instances = {i for i, m in maps.items()
                 if (m["InstanceType"] in ("1", "2") and m["ExpansionID"] == "0" and i < 1000) or i == 533}
    names = {int(u["ID"]): u for u in table("UiMap", "frFR")}
    bounds: dict[int, tuple[float, float, float, float, int]] = {}
    for a in table("UiMapAssignment"):
        ui, instance = int(a["UiMapID"]), int(a["MapID"])
        if instance not in instances or ui not in names or names[ui]["Type"] not in ("4", "6") or ui in bounds:
            continue
        if (a["UiMin_0"], a["UiMin_1"], a["UiMax_0"], a["UiMax_1"]) != ("0", "0", "1", "1"):
            continue
        x1, y1, x2, y2 = (float(a[k]) for k in ("Region_0", "Region_1", "Region_3", "Region_4"))
        if x2 > x1 and y2 > y1:  # vue d'ensemble sans rectangle du monde (Hache-tripes) : rien à y placer
            bounds[ui] = (x1, y1, x2, y2, instance)
    art = {int(x["UiMapID"]): int(x["UiMapArtID"]) for x in table("UiMapXMapArt") if x["PhaseID"] == "0"}
    style = {int(a["ID"]): int(a["UiMapArtStyleID"]) for a in table("UiMapArt")}
    layers = {int(s["UiMapArtStyleID"]): s for s in table("UiMapArtStyleLayer") if s["LayerIndex"] == "0"}
    tiles: dict[int, list[tuple[int, int, int]]] = {}
    for t in table("UiMapArtTile"):
        if t["LayerIndex"] == "0":
            tiles.setdefault(int(t["UiMapArtID"]), []).append((int(t["RowIndex"]), int(t["ColIndex"]), int(t["FileDataID"])))

    OUT.mkdir(parents=True, exist_ok=True)
    index: dict[str, dict] = {}
    order: dict[int, int] = {}
    for ui in sorted(bounds):
        x1, y1, x2, y2, instance = bounds[ui]
        art_id = art.get(ui)
        layer = layers.get(style.get(art_id, -1)) if art_id else None
        if not layer or art_id not in tiles:
            print(f"{ui} {names[ui]['Name_lang']} : pas d'image", flush=True)
            continue
        w, h, tw, th = (int(layer[k]) for k in ("LayerWidth", "LayerHeight", "TileWidth", "TileHeight"))
        if not (OUT / f"{ui}.webp").is_file():  # déjà là : gardé (relancer après l'avoir effacé pour le refaire)
            image = Image.new("RGB", (w, h))
            for row, col, fdid in tiles[art_id]:
                tile = Image.open(io.BytesIO(fetch(FILE.format(fdid, BRANCH)))).convert("RGB")
                image.paste(tile, (col * tw, row * th))
            image.save(OUT / f"{ui}.webp", quality=78, method=6)
        order[instance] = order.get(instance, 0) + 1
        index[str(ui)] = {"name": names[ui]["Name_lang"], "instance": instance, "bounds": [x1, y1, x2, y2],
                          "w": w, "h": h, "order": order[instance]}
        print(f"{ui} {names[ui]['Name_lang']} (instance {instance}) : {w}×{h}", flush=True)
    (OUT / "maps.json").write_text(json.dumps(index, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
                                   encoding="utf-8")
    print(f"{len(index)} plan(s) dans {OUT}")
    floor_grids()


def floor_grids() -> None:
    """grids.json : clarté de chaque plan des instances à plusieurs étages, adoucie et réduite (voir en tête)."""
    index = json.loads((OUT / "maps.json").read_text(encoding="utf-8"))
    count: dict[int, int] = {}
    for m in index.values():
        count[m["instance"]] = count.get(m["instance"], 0) + 1
    grids = {}
    for ui, m in sorted(index.items(), key=lambda kv: int(kv[0])):
        if count[m["instance"]] < 2 or not (OUT / f"{ui}.webp").is_file():
            continue
        image = Image.open(OUT / f"{ui}.webp").convert("L").filter(ImageFilter.GaussianBlur(4))
        small = image.reduce(GRID_STEP)
        pixels = lambda img: getattr(img, "get_flattened_data", img.getdata)()  # noqa: E731 (Pillow 12 et avant)
        values = sorted(pixels(image.reduce(2)))
        n = len(values)
        median, spread = values[n // 2], max(1, values[3 * n // 4] - values[n // 4])
        data = bytes(max(0, min(255, round(128 + 32 * (v - median) / spread))) for v in pixels(small))
        grids[ui] = {"w": small.width, "h": small.height, "data": base64.b64encode(data).decode("ascii")}
    (OUT / "grids.json").write_text(json.dumps(grids, sort_keys=True) + "\n", encoding="utf-8")
    print(f"{len(grids)} grille(s) de clarté dans {OUT / 'grids.json'}")


if __name__ == "__main__":
    sys.exit(floor_grids() if "--grids" in sys.argv else main())
