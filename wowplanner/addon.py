"""Addon WoW « WowPlanner » et son client local (dossiers addon/ et client/ du dépôt).

Le jeu ne laisse aucun addon parler au réseau : le client local fait le lien.
- site → jeu : il télécharge les prix de l'HdV (/api/addon/prix) et les écrit dans Interface/AddOns/WowPlanner/
  Data.lua, lu par l'addon à la connexion ou au /reload ;
- jeu → site : il lit ce que l'addon a enregistré (WTF/…/SavedVariables/WowPlanner.lua : sacs, banque, argent,
  métiers, recettes) et l'envoie à /api/addon/inventaire.

Le client s'identifie par un jeton personnel créé sur la page « Addon WoW » du site (seule son empreinte est gardée).
Ce module : jetons et lecture des données envoyées par le client (sans base ni réseau, testable seul).
"""
from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass, field
from typing import Any

from .gamedata import PROFESSIONS
from .recipes import normalize

TOKEN_PREFIX = "wp_"
# Garde-fous sur ce qu'un client peut envoyer.
MAX_CHARACTERS = 60
MAX_ITEMS = 3000
MAX_RECIPES = 1500
MAX_COUNT = 10_000_000
MAX_SPELL_TABS, MAX_SPELLS = 20, 600
MAX_GEAR, MAX_GEAR_LINES = 250, 30  # pièces d'équipement par perso (portées + sacs + banque), lignes d'infobulle

# Noms des métiers dans les clients anglais (les noms français sont ceux de PROFESSIONS).
_ENGLISH = {
    "alchemy": "alchimie", "blacksmithing": "forge", "enchanting": "enchantement", "engineering": "ingenierie",
    "herbalism": "herboristerie", "leatherworking": "travail_cuir", "mining": "minage", "skinning": "depecage",
    "tailoring": "couture", "cooking": "cuisine", "first aid": "secourisme", "fishing": "peche",
}
_BY_NAME = {normalize(label): key for key, (label, _) in PROFESSIONS.items()} | _ENGLISH


def new_token() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.strip().encode()).hexdigest()


def profession_key(name: str) -> str | None:
    """« Dépeçage », « depecage » ou « Skinning » → « depecage » ; None pour les autres compétences (armes…)."""
    return _BY_NAME.get(normalize(name or "").strip())


class PayloadError(ValueError):
    """Données du client illisibles (message pour le client)."""


@dataclass
class GameRecipe:
    item: int | None  # objet fabriqué
    spell: int | None  # sort (enchantements : pas d'objet)
    name: str


@dataclass
class GameCharacter:
    name: str
    level: int | None = None
    money: int | None = None
    updated_at: int = 0
    bags: dict[int, int] = field(default_factory=dict)
    bank: dict[int, int] | None = None  # None : banque jamais ouverte avec l'addon
    bank_at: int | None = None
    professions: dict[str, int | None] | None = None  # clé de PROFESSIONS -> niveau ; None : pas relevés
    recipes: dict[str, list[GameRecipe]] | None = None  # clé de PROFESSIONS -> recettes ; None : jamais vues
    # Grimoire : {"ts", "tabs": [{"name", "spells": [[id, nom, rang, passif]]}]} ; None : pas encore lu.
    spellbook: dict[str, Any] | None = None
    # Équipement : {"ts", "worn", "bags", "bank" (None : pas relue)}, voir parse_gear ; None : pas encore lu.
    gear: dict[str, Any] | None = None
    # Hauts faits d'exploration lus en jeu (addon 1.20) : {"ts", "achievements": [{"id", "done", "date", "criteria":
    # [{"id", "asset", "name", "done"}]}]}, voir parse_exploration ; None : pas lus.
    exploration: dict[str, Any] | None = None
    mount_speed: tuple[float, int] | None = None  # (mètres par seconde sur sa monture, date de la mesure)


MAX_EXPLORE_ACHIEVEMENTS = 200
MAX_EXPLORE_CRITERIA = 60


def _int(value: Any, low: int = 0, high: int = MAX_COUNT) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = int(value)
    return value if low <= value <= high else None


def _counts(raw: Any) -> dict[int, int]:
    if not isinstance(raw, dict):
        return {}
    if len(raw) > MAX_ITEMS:
        raise PayloadError("Trop d'objets pour un même perso.")
    out: dict[int, int] = {}
    for key, value in raw.items():
        item, count = _int(int(key) if str(key).isdigit() else None, 1, 10_000_000), _int(value, 1)
        if item and count:
            out[item] = count
    return out


def parse_inventory(payload: Any) -> list[GameCharacter]:
    """Persos envoyés par le client : {"characters": [{"name", "level", "money", "updated_at", "bags": {id: n},
    "bank": {id: n} | null, "bank_at", "professions": {nom: niveau} | null, "recipes": {nom du métier:
    [{"item", "spell", "name"}]} | null}]}. Ce qui est mal formé est ignoré, le reste est gardé."""
    if not isinstance(payload, dict) or not isinstance(payload.get("characters"), list):
        raise PayloadError("Format inattendu : il manque la liste des persos.")
    entries = payload["characters"]
    if len(entries) > MAX_CHARACTERS:
        raise PayloadError("Trop de persos d'un coup.")
    found: list[GameCharacter] = []
    for raw in entries:
        if not isinstance(raw, dict) or not isinstance(raw.get("name"), str) or not raw["name"].strip():
            continue
        c = GameCharacter(
            name=raw["name"].strip()[:40], level=_int(raw.get("level"), 1, 100), money=_int(raw.get("money"), 0, 10**12),
            updated_at=_int(raw.get("updated_at"), 0, 2**40) or 0, bags=_counts(raw.get("bags")),
        )
        if isinstance(raw.get("bank"), dict):
            c.bank, c.bank_at = _counts(raw["bank"]), _int(raw.get("bank_at"), 0, 2**40)
        if isinstance(raw.get("professions"), dict):
            c.professions = {}
            for name, skill in raw["professions"].items():
                key = profession_key(str(name))
                if key:
                    c.professions[key] = _int(skill, 1, 1000)
        if isinstance(raw.get("recipes"), dict):
            c.recipes, total = {}, 0
            for name, items in raw["recipes"].items():
                key = profession_key(str(name))
                if not key or not isinstance(items, list):
                    continue
                total += len(items)
                if total > MAX_RECIPES:
                    raise PayloadError("Trop de recettes pour un même perso.")
                c.recipes[key] = [
                    GameRecipe(_int(r.get("item"), 1, 10_000_000), _int(r.get("spell"), 1, 10_000_000),
                               str(r.get("name") or "")[:120])
                    for r in items if isinstance(r, dict)
                ]
        c.spellbook = parse_spellbook(raw.get("spellbook"))
        c.gear = parse_gear(raw.get("gear"))
        c.exploration = parse_exploration(raw.get("exploration"))
        c.mount_speed = parse_mount_speed(raw.get("mount_speed"))
        found.append(c)
    return found


def parse_exploration(raw: Any) -> dict[str, Any] | None:
    """Hauts faits d'exploration lus en jeu : {"ts", "achievements": [{"id", "done", "date", "criteria": [{"id",
    "asset", "name", "done"}]}]}, bornés ; None si absent ou vide."""
    if not isinstance(raw, dict) or not isinstance(raw.get("achievements"), list):
        return None
    out = []
    for a in raw["achievements"][:MAX_EXPLORE_ACHIEVEMENTS]:
        aid = _int(a.get("id"), 1, 10_000_000) if isinstance(a, dict) else None
        if not aid:
            continue
        criteria = []
        for k in a.get("criteria") if isinstance(a.get("criteria"), list) else []:
            if not isinstance(k, dict):
                continue
            name = k.get("name").strip()[:80] if isinstance(k.get("name"), str) else ""
            cid, asset = _int(k.get("id"), 0, 10_000_000), _int(k.get("asset"), 0, 10_000_000)
            if cid or asset or name:
                criteria.append({"id": cid or 0, "asset": asset or 0, "name": name, "done": k.get("done") is True})
            if len(criteria) >= MAX_EXPLORE_CRITERIA:
                break
        out.append({"id": aid, "done": a.get("done") is True, "date": _int(a.get("date"), 1, 2**40),
                    "criteria": criteria})
    return {"ts": _int(raw.get("ts"), 0, 2**40) or 0, "achievements": out} if out else None


def parse_mount_speed(raw: Any) -> tuple[float, int] | None:
    """Vitesse mesurée en jeu sur sa monture : {"speed" (mètres par seconde), "ts"}."""
    if not isinstance(raw, dict) or isinstance(raw.get("speed"), bool) or not isinstance(raw.get("speed"), (int, float)):
        return None
    speed = float(raw["speed"])
    return (round(speed, 1), _int(raw.get("ts"), 0, 2**40) or 0) if 7.5 < speed <= 40 else None


def parse_spellbook(raw: Any) -> dict[str, Any] | None:
    """Grimoire envoyé par le client : {"ts", "tabs": [{"name", "spells": [{"id", "name", "rank", "passive"}]}]},
    réduit à {"ts", "tabs": [{"name", "spells": [[id, nom, rang, passif]]}]}. None si absent ou vide."""
    if not isinstance(raw, dict) or not isinstance(raw.get("tabs"), list):
        return None
    tabs, total = [], 0
    for tab in raw["tabs"][:MAX_SPELL_TABS]:
        if not isinstance(tab, dict) or not isinstance(tab.get("name"), str) or not isinstance(tab.get("spells"), list):
            continue
        spells = []
        for s in tab["spells"]:
            if total >= MAX_SPELLS:
                break
            spell_id = _int(s.get("id"), 1, 10_000_000) if isinstance(s, dict) else None
            if not spell_id or not isinstance(s.get("name"), str) or not s["name"].strip():
                continue
            rank = s.get("rank") if isinstance(s.get("rank"), str) else None
            spells.append([spell_id, s["name"].strip()[:80], (rank or "").strip()[:40] or None, bool(s.get("passive"))])
            total += 1
        if spells:
            tabs.append({"name": tab["name"].strip()[:60], "spells": spells})
    return {"ts": _int(raw.get("ts"), 0, 2**40) or 0, "tabs": tabs} if tabs else None


def parse_gear(raw: Any) -> dict[str, Any] | None:
    """Équipement envoyé par le client (1.13 et plus) : {"ts", "worn", "bags", "bank" | null}, chaque pièce {"id",
    "link", "name", "slot" (INVTYPE_…), "quality", "ilvl", "req_level", "class", "subclass", "worn_slot" (1 à 19),
    "bound", "trade_until" (heure absolue), "vendor", "lines", "stats" ({ITEM_MOD_…: valeur})}. Réduit aux champs
    reconnus et bornés ; "slot" devient le type d'emplacement de Blizzard (HEAD, TWOHWEAPON…)."""
    if not isinstance(raw, dict):
        return None
    total = 0

    def text(value: Any, size: int) -> str | None:
        return value.strip()[:size] or None if isinstance(value, str) else None

    def pieces(value: Any) -> list[dict[str, Any]]:
        nonlocal total
        out: list[dict[str, Any]] = []
        for g in value if isinstance(value, list) else []:
            item_id = _int(g.get("id"), 1, 10_000_000) if isinstance(g, dict) else None
            if not item_id or total >= MAX_GEAR:
                continue
            slot = text(g.get("slot"), 40) or ""
            slot = slot.removeprefix("INVTYPE_").replace("2HWEAPON", "TWOHWEAPON")
            lines = [t.strip()[:160] for t in g.get("lines") or [] if isinstance(t, str) and t.strip()]
            stats = g.get("stats") if isinstance(g.get("stats"), dict) else {}
            out.append({"id": item_id, "link": text(g.get("link"), 300), "name": text(g.get("name"), 120),
                        "slot": slot or None, "quality": _int(g.get("quality"), 0, 9),
                        "ilvl": _int(g.get("ilvl"), 0, 1000), "req_level": _int(g.get("req_level"), 1, 100),
                        "class": _int(g.get("class"), 0, 50), "subclass": _int(g.get("subclass"), 0, 50),
                        "worn_slot": _int(g.get("worn_slot"), 1, 19), "bound": g.get("bound") is True,
                        "trade_until": _int(g.get("trade_until"), 0, 2**40), "vendor": _int(g.get("vendor"), 0),
                        "lines": lines[:MAX_GEAR_LINES],
                        "stats": {str(k)[:60]: v for k, v in list(stats.items())[:40]
                                  if isinstance(v, (int, float)) and not isinstance(v, bool)} or None})
            total += 1
        return out

    if not any(isinstance(raw.get(k), list) for k in ("worn", "bags", "bank")):
        return None
    return {"ts": _int(raw.get("ts"), 0, 2**40) or 0, "worn": pieces(raw.get("worn")), "bags": pieces(raw.get("bags")),
            "bank": pieces(raw.get("bank")) if isinstance(raw.get("bank"), list) else None}


def match_recipes(seen: list[GameRecipe], known: list[Any]) -> tuple[set[int], int]:
    """Recettes du site (lignes id, name, name_en, crafted_item_id d'un même métier) qui correspondent à celles vues
    en jeu : par objet fabriqué, sinon par nom (français ou anglais). Renvoie (ids reconnus, nombre non reconnues)."""
    by_item: dict[int, list[int]] = {}
    by_name: dict[str, int] = {}
    for r in known:
        if r["crafted_item_id"]:
            by_item.setdefault(r["crafted_item_id"], []).append(r["id"])
        for name in (r["name"], r["name_en"]):
            if name:
                by_name.setdefault(normalize(name), r["id"])
    ids: set[int] = set()
    missing = 0
    for g in seen:
        hits = by_item.get(g.item or 0)
        if not hits and g.name and normalize(g.name) in by_name:
            hits = [by_name[normalize(g.name)]]
        if hits:
            ids.update(hits)
        else:
            missing += 1
    return ids, missing
