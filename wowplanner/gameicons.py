"""Icônes des sorts et des objets de WoW Forever, d'après les tables de son client (tools/game_icons.py) : plus justes
que celles de l'API du jeu actuel, qui n'a ni les talents d'origine ni certaines versions des sorts."""
from __future__ import annotations

import functools
import gzip
import json
from pathlib import Path
from typing import Any

DATA = Path(__file__).with_name("forever_icons.json.gz")
ICON = "https://render.worldofwarcraft.com/eu/icons/56/{}.jpg"
# Attaques blanches : faites avec l'arme portée (emplacements de COMBATANT_INFO, voir combatdetails._combatant).
MAIN_HAND, RANGED = 15, 17
WEAPON_SPELLS = {0: MAIN_HAND, 75: RANGED, 3018: RANGED, 5019: RANGED, 2764: RANGED}  # attaque, tirs, lancer


@functools.cache
def _data() -> dict[str, dict[int, int]]:
    if not DATA.is_file():
        return {"spells": {}, "items": {}, "kinds": {}}
    raw = json.loads(gzip.decompress(DATA.read_bytes()))
    return {kind: {int(k): int(v) for k, v in raw.get(kind, {}).items()} for kind in ("spells", "items", "kinds")}


def spell_icon(spell_id: int) -> str | None:
    file_id = _data()["spells"].get(int(spell_id))
    return ICON.format(file_id) if file_id else None


def item_icon(item_id: int) -> str | None:
    file_id = _data()["items"].get(int(item_id))
    return ICON.format(file_id) if file_id else None


def item_kind(item_id: int) -> tuple[int, int] | None:
    """(type, sous-type) d'un objet d'après le client du jeu : utile pour ceux que l'API de Blizzard ne connaît pas."""
    kind = _data()["kinds"].get(int(item_id))
    return divmod(kind, 100) if kind is not None else None


def weapon_icons(info: dict[str, Any]) -> dict[int, str]:
    """Icônes de l'attaque et des tirs d'un joueur : celles de ses armes (équipement lu dans le journal)."""
    gear = {slot: item for slot, item, *_ in info.get("gear") or []}
    out = {}
    for spell_id, slot in WEAPON_SPELLS.items():
        url = item_icon(gear[slot]) if slot in gear else None
        if url:
            out[spell_id] = url
    return out
