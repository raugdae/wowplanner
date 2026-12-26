"""Cartes des zones extérieures pour la page Récolte du site (points de récolte relevés par l'addon).

Mêmes sources que tools/dungeon_maps.py (wago.tools), mais branche wowf : les fichiers du client de WoW Forever
lui-même, avec ses zones ajoutées (Mont Hyjal, Rives Claires…) et les mêmes numéros de carte (UiMap) que l'addon lit en
jeu (C_Map.GetBestMapForUnit). La position d'un point (0 à 1 sur la carte) se place donc directement sur l'image.

Image : le fond de la carte (UiMapArtTile), puis tous ses calques de régions explorées (WorldMapOverlay et
WorldMapOverlayTile, morceaux de 256 px posés à OffsetX / OffsetY) : sans eux, une carte Classic est vide (aspect
« pas encore exploré »).

Sortie : wowplanner/static/zones/<carte>.webp et wowplanner/static/zones/zones.json
  {carte: {"name", "w", "h", "yards": [largeur, hauteur] (taille dans le monde : fusion des points proches),
           "continent": "Kalimdor" | "Royaumes de l'Est"}}

Usage (depuis la racine du dépôt) : python tools/zone_maps.py   (Pillow nécessaire, pas le site)
"""
from __future__ import annotations

import io
import json
import sys
from pathlib import Path

from PIL import Image

import dungeon_maps as dm

dm.BRANCH = "wowf"  # WoW Forever (wow_classic_era n'a pas ses nouvelles zones)
OUT = Path(__file__).resolve().parents[1] / "wowplanner" / "static" / "zones"
CONTINENTS = {1414: "Kalimdor", 1415: "Royaumes de l'Est"}


def main() -> None:
    names = {int(u["ID"]): u for u in dm.table("UiMap", "frFR")}
    zones = {i: u for i, u in names.items() if u["Type"] == "3" and int(u["ParentUiMapID"] or 0) in CONTINENTS}
    yards: dict[int, tuple[float, float]] = {}
    for a in dm.table("UiMapAssignment"):
        ui = int(a["UiMapID"])
        if ui not in zones or ui in yards:
            continue
        if (a["UiMin_0"], a["UiMin_1"], a["UiMax_0"], a["UiMax_1"]) != ("0", "0", "1", "1"):
            continue
        x1, y1, x2, y2 = (float(a[k]) for k in ("Region_0", "Region_1", "Region_3", "Region_4"))
        # x du monde : vers le nord (hauteur de la carte), y : vers l'ouest (largeur).
        yards[ui] = (abs(y2 - y1), abs(x2 - x1))
    art = {int(x["UiMapID"]): int(x["UiMapArtID"]) for x in dm.table("UiMapXMapArt") if x["PhaseID"] == "0"}
    style = {int(a["ID"]): int(a["UiMapArtStyleID"]) for a in dm.table("UiMapArt")}
    layers = {int(s["UiMapArtStyleID"]): s for s in dm.table("UiMapArtStyleLayer") if s["LayerIndex"] == "0"}
    tiles: dict[int, list[tuple[int, int, int]]] = {}
    for t in dm.table("UiMapArtTile"):
        if t["LayerIndex"] == "0":
            tiles.setdefault(int(t["UiMapArtID"]), []).append((int(t["RowIndex"]), int(t["ColIndex"]),
                                                                 int(t["FileDataID"])))

    overlays: dict[int, list[dict[str, str]]] = {}
    for o in dm.table("WorldMapOverlay"):
        overlays.setdefault(int(o["UiMapArtID"]), []).append(o)
    overlay_tiles: dict[int, list[tuple[int, int, int]]] = {}
    for t in dm.table("WorldMapOverlayTile"):
        if t["LayerIndex"] == "0":
            overlay_tiles.setdefault(int(t["WorldMapOverlayID"]), []).append(
                (int(t["RowIndex"]), int(t["ColIndex"]), int(t["FileDataID"])))

    OUT.mkdir(parents=True, exist_ok=True)
    index: dict[str, dict] = {}
    for ui in sorted(zones):
        art_id = art.get(ui)
        layer = layers.get(style.get(art_id, -1)) if art_id else None
        name = zones[ui]["Name_lang"]
        if not layer or art_id not in tiles or ui not in yards:
            print(f"{ui} {name} : pas d'image ou pas de taille", flush=True)
            continue
        w, h, tw, th = (int(layer[k]) for k in ("LayerWidth", "LayerHeight", "TileWidth", "TileHeight"))
        if not (OUT / f"{ui}.webp").is_file():  # déjà là : gardé (relancer après l'avoir effacé pour le refaire)
            image = Image.new("RGBA", (w, h))
            for row, col, fdid in tiles[art_id]:
                tile = Image.open(io.BytesIO(dm.fetch(dm.FILE.format(fdid, dm.BRANCH)))).convert("RGBA")
                image.paste(tile, (col * tw, row * th))
            for o in overlays.get(art_id, []):
                ow, oh, ox, oy = (int(o[k]) for k in ("TextureWidth", "TextureHeight", "OffsetX", "OffsetY"))
                for row, col, fdid in overlay_tiles.get(int(o["ID"]), []):
                    tile = Image.open(io.BytesIO(dm.fetch(dm.FILE.format(fdid, dm.BRANCH)))).convert("RGBA")
                    # Le dernier morceau d'une ligne ou d'une colonne ne sert qu'en partie (texture de 256 px).
                    tile = tile.crop((0, 0, min(256, ow - col * 256), min(256, oh - row * 256)))
                    sheet = Image.new("RGBA", image.size)
                    sheet.paste(tile, (ox + col * 256, oy + row * 256))
                    image = Image.alpha_composite(image, sheet)
            image.convert("RGB").save(OUT / f"{ui}.webp", quality=78, method=6)
        index[str(ui)] = {"name": name, "w": w, "h": h, "yards": [round(v, 1) for v in yards[ui]],
                          "continent": CONTINENTS[int(zones[ui]["ParentUiMapID"])]}
        print(f"{ui} {name} : {w}×{h}", flush=True)
    (OUT / "zones.json").write_text(json.dumps(index, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
                                    encoding="utf-8")
    print(f"{len(index)} carte(s) dans {OUT}")


if __name__ == "__main__":
    sys.exit(main())
