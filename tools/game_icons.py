"""Icônes des sorts et des objets de WoW Forever, lues dans les tables de son client (branche wowf de wago.tools) :
SpellMisc (SpellID → SpellIconFileDataID) et Item (ID → IconFileDataID).

Blizzard n'a pas les médias des sorts de Forever (ni de Classic) dans son API, et celle du jeu actuel n'a ni les
talents d'origine (Connexion spirituelle…) ni certaines versions des sorts (Peste dévorante 19277…). Le numéro de
fichier de l'icône suffit : c'est celui des adresses du serveur d'icônes de Blizzard (…/icons/56/<numéro>.jpg).

Sortie : wowplanner/forever_icons.json.gz  {"spells": {id: fichier}, "items": {id: fichier}}
Usage (depuis la racine du dépôt) : python tools/game_icons.py
"""
from __future__ import annotations

import csv
import gzip
import io
import json
import urllib.request
from pathlib import Path

BRANCH = "wowf"
OUT = Path(__file__).resolve().parents[1] / "wowplanner" / "forever_icons.json.gz"
DB2 = "https://wago.tools/db2/{}/csv?branch={}"


def table(name: str) -> list[dict[str, str]]:
    request = urllib.request.Request(DB2.format(name, BRANCH), headers={"User-Agent": "wowplanner-game-icons"})
    with urllib.request.urlopen(request, timeout=120) as r:
        return list(csv.DictReader(io.StringIO(r.read().decode("utf-8"))))


def main() -> None:
    spells: dict[int, int] = {}
    for row in sorted(table("SpellMisc"), key=lambda r: int(r["DifficultyID"] or 0)):  # difficulté 0 d'abord
        spell, icon = int(row["SpellID"]), int(row["SpellIconFileDataID"] or 0)
        if icon and spell not in spells:
            spells[spell] = icon
    items = {int(r["ID"]): int(r["IconFileDataID"]) for r in table("Item") if int(r["IconFileDataID"] or 0)}
    data = {"spells": {str(k): v for k, v in sorted(spells.items())}, "items": {str(k): v for k, v in sorted(items.items())}}
    OUT.write_bytes(gzip.compress(json.dumps(data, separators=(",", ":")).encode("utf-8"), mtime=0))
    print(f"{len(spells)} sorts, {len(items)} objets : {OUT} ({OUT.stat().st_size // 1024} Ko)")


if __name__ == "__main__":
    main()
