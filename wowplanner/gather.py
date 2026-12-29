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


# ---------------------------------------------------------------- butin des récoltes (taux des composants rares)
#
# L'addon note le butin de chaque récolte par nom de point (WowPlannerDB.gatherLoot : récoltes, et par objet la quantité
# totale et le nombre de récoltes où il est tombé). Le client envoie ces totaux (cumulés depuis le début, pour le
# compte) ; le site garde le dernier envoi de chaque membre et additionne ceux de toute la guilde.

MAX_LOOT_ENTRIES = 300
MAX_LOOT_ITEMS = 20


@dataclass(frozen=True)
class GatherLoot:
    name: str
    kind: str
    n: int                                  # récoltes suivies
    items: dict[int, tuple[int, int]]       # objet -> (quantité totale, récoltes où il est tombé)


def parse_gather_loot(raw: Any) -> list[GatherLoot]:
    """Butin envoyé par le client : [{"name", "kind", "n", "items": [{"id", "q", "h"}, …]}, …] ; le reste est ignoré."""
    if not isinstance(raw, list):
        return []
    out: list[GatherLoot] = []
    for entry in raw[:MAX_LOOT_ENTRIES]:
        if not isinstance(entry, dict):
            continue
        try:
            name, kind, n = str(entry["name"]).strip(), str(entry.get("kind") or ""), int(entry["n"])
            items = {}
            for item in (entry.get("items") or [])[:MAX_LOOT_ITEMS]:
                item_id, q, h = int(item["id"]), int(item["q"]), int(item["h"])
                if item_id > 0 and q > 0 and 0 < h <= n:
                    items[item_id] = (q, h)
        except (KeyError, TypeError, ValueError):
            continue
        if not name or len(name) > MAX_NAME or n <= 0 or not items:
            continue
        out.append(GatherLoot(name, kind if kind in KINDS else "", n, items))
    return out


@dataclass
class LootRates:
    name: str
    kind: str
    n: int
    main: int                                     # récolte principale (objet tombé le plus souvent)
    items: list[tuple[int, float, float]]         # (objet, quantité par récolte, taux), principale d'abord

    @property
    def unreliable(self) -> bool:
        return self.n < UNRELIABLE


def loot_rates(entries: list[GatherLoot], reference: dict[str, LootRates] | None = None) -> dict[str, LootRates]:
    """Additionne le butin de tous les membres, par nom de point, et calcule le taux de chaque objet. Avec reference
    (taux sur toutes les données) : même récolte principale, et les composants connus du point jamais tombés ici à
    0 %."""
    total: dict[str, dict[str, Any]] = {}
    for e in entries:
        t = total.setdefault(e.name, {"kind": e.kind, "n": 0, "items": {}})
        t["n"] += e.n
        t["kind"] = t["kind"] or e.kind
        for item_id, (q, h) in e.items.items():
            q0, h0 = t["items"].get(item_id, (0, 0))
            t["items"][item_id] = (q0 + q, h0 + h)
    out = {}
    for name, t in total.items():
        ref = (reference or {}).get(name)
        for item_id, _, _ in (ref.items if ref else ()):
            t["items"].setdefault(item_id, (0, 0))
        main = ref.main if ref else max(t["items"], key=lambda i: (t["items"][i][1], t["items"][i][0]))
        items = [(i, q / t["n"], min(h / t["n"], 1.0)) for i, (q, h) in t["items"].items()]
        items.sort(key=lambda x: (x[0] != main, -x[2]))
        out[name] = LootRates(name, t["kind"], t["n"], main, items)
    return out


# ---------------------------------------------------------------- récoltes datées (addon 1.19 ou plus)
#
# L'addon note aussi chaque récolte, avec sa date (WowPlannerDB.gatherLog : heure, point, type, carte, objets) ; le
# client envoie ce journal, le site le garde récolte par récolte (une récolte renvoyée n'est pas recomptée : clé
# membre + heure + point). Les totaux plus anciens, sans date (gatherLoot figé en gatherLootLegacy à la mise à jour de
# l'addon, ou envoyés par un vieil addon), restent à part : « période inconnue », comptés seulement dans « tout ».

MAX_HARVESTS = 5000          # par envoi
MIN_TS = 1_600_000_000       # 2020 : une date plus ancienne est une erreur
UNRELIABLE = 30              # moins de récoltes : moyenne peu fiable


@dataclass(frozen=True)
class Harvest:
    t: int                       # date de la récolte (horloge du jeu, secondes)
    name: str                    # point récolté (« Sang-royal »)
    kind: str
    map: int                     # carte de la zone (0 si inconnue)
    items: dict[int, int]        # objet -> quantité


def parse_gather_log(raw: Any, now: int) -> list[Harvest]:
    """Journal des récoltes envoyé par le client : [{"t", "name", "kind", "map", "items": {objet: quantité}}, …]."""
    if not isinstance(raw, list):
        return []
    out: list[Harvest] = []
    for entry in raw[-MAX_HARVESTS:]:
        if not isinstance(entry, dict):
            continue
        try:
            t, name = int(entry["t"]), str(entry["name"]).strip()
            kind, ui = str(entry.get("kind") or ""), int(entry.get("map") or 0)
            raw_items = entry.get("items") or {}
            pairs = raw_items.items() if isinstance(raw_items, dict) else ((i.get("id"), i.get("q")) for i in raw_items)
            items = {}
            for item_id, q in list(pairs)[:MAX_LOOT_ITEMS]:
                item_id, q = int(item_id), int(q)
                if item_id > 0 and q > 0:
                    items[item_id] = items.get(item_id, 0) + q
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
        if not name or len(name) > MAX_NAME or not items or not (MIN_TS < t <= now + 86400):
            continue
        out.append(Harvest(t, name, kind if kind in KINDS else "", max(ui, 0), items))
    return out


def harvest_totals(harvests: list[Harvest]) -> list[GatherLoot]:
    """Récoltes datées ramenées aux totaux par point (même forme que le butin sans date), pour loot_rates."""
    total: dict[str, dict[str, Any]] = {}
    for h in harvests:
        t = total.setdefault(h.name, {"kind": h.kind, "n": 0, "items": {}})
        t["n"] += 1
        t["kind"] = t["kind"] or h.kind
        for item_id, q in h.items.items():
            q0, n0 = t["items"].get(item_id, (0, 0))
            t["items"][item_id] = (q0 + q, n0 + 1)
    return [GatherLoot(name, t["kind"], t["n"], t["items"]) for name, t in total.items()]


# ---------------------------------------------------------------- périodes et patchs

@dataclass(frozen=True)
class Patch:
    label: str
    date: str                    # « AAAA-MM-JJ » (dès minuit, heure du serveur Discord) ou « AAAA-MM-JJ HH:MM »


# Patchs qui changent le butin des récoltes : le dernier sert de début de période par défaut. Pour en ajouter un, une
# ligne de plus (du plus ancien au plus récent).
PATCHES: tuple[Patch, ...] = (
    Patch("Butin des plantes +100 %", "2026-12-18"),
)

PERIODS = {"patch": "Depuis le patch", "7j": "7 derniers jours", "tout": "Tout", "dates": "Dates au choix"}


@dataclass(frozen=True)
class Period:
    key: str
    label: str
    start: int | None            # inclus
    end: int | None              # exclu
    undated: bool                # compte aussi les totaux sans date (« tout » seulement)

    def contains(self, t: int) -> bool:
        return (self.start is None or t >= self.start) and (self.end is None or t < self.end)

    def bounds(self, tz: Any) -> dict[str, str | None]:
        """Dates de début et de fin (incluse) au format AAAA-MM-JJ, pour l'affichage et le MCP."""
        from datetime import datetime, timedelta
        fmt = lambda ts: datetime.fromtimestamp(ts, tz).strftime("%Y-%m-%d") if ts else None  # noqa: E731
        last = None
        if self.end:
            last = (datetime.fromtimestamp(self.end, tz) - timedelta(seconds=1)).strftime("%Y-%m-%d")
        return {"depuis": fmt(self.start), "jusqua": last}


def patch_time(patch: Patch, tz: Any) -> int:
    from datetime import datetime
    fmt = "%Y-%m-%d %H:%M" if " " in patch.date.strip() else "%Y-%m-%d"
    return int(datetime.strptime(patch.date.strip(), fmt).replace(tzinfo=tz).timestamp())


def parse_day(text: str, tz: Any) -> int:
    """« AAAA-MM-JJ » -> minuit de ce jour (fuseau tz). ValueError si la date est invalide."""
    from datetime import datetime
    return int(datetime.strptime(text.strip(), "%Y-%m-%d").replace(tzinfo=tz).timestamp())


def make_period(key: str, tz: Any, now: int, since: str = "", until: str = "") -> Period:
    """Période choisie : « patch » (défaut : depuis le dernier patch de PATCHES), « 7j », « tout », ou des dates
    (since / until, AAAA-MM-JJ, until inclus ; l'une ou l'autre peut manquer). ValueError si une date est invalide."""
    if since or until:
        start = parse_day(since, tz) if since else None
        end = parse_day(until, tz) + 86400 if until else None
        if start is not None and end is not None and end <= start:
            raise ValueError("la date de fin est avant la date de début")
        return Period("dates", PERIODS["dates"], start, end, False)
    if key == "tout":
        return Period("tout", PERIODS["tout"], None, None, True)
    if key == "7j":
        return Period("7j", PERIODS["7j"], now - 7 * 86400, None, False)
    if not PATCHES:
        return Period("tout", PERIODS["tout"], None, None, True)
    patch = PATCHES[-1]
    return Period("patch", f"Depuis le patch du {patch.date[8:10]}/{patch.date[5:7]}/{patch.date[:4]} ({patch.label})",
                  patch_time(patch, tz), None, False)


def period_rates(harvests: list[Harvest], legacy: list[GatherLoot], period: Period) -> dict[str, LootRates]:
    """Butin par point sur une période : récoltes datées de la période (+ totaux sans date pour « tout »). La
    récolte principale et la liste des composants connus viennent de toutes les données, pour qu'un composant jamais
    tombé sur la période s'affiche à 0 %."""
    reference = loot_rates(harvest_totals(harvests) + legacy)
    chosen = [h for h in harvests if period.contains(h.t)]
    return loot_rates(harvest_totals(chosen) + (legacy if period.undated else []), reference)


def herb_rates(harvests: list[Harvest], legacy: list[GatherLoot], tz: Any, now: int) -> dict[str, LootRates]:
    """Taux des composants rares par herbe pour l'infobulle de l'addon : depuis le dernier patch quand il y a assez de
    récoltes (UNRELIABLE), sinon sur tout l'historique."""
    recent = period_rates(harvests, legacy, make_period("patch", tz, now))
    everything = period_rates(harvests, legacy, make_period("tout", tz, now))
    out = {}
    for name, rates in everything.items():
        if rates.kind and rates.kind != "herb":
            continue
        chosen = recent.get(name)
        out[name] = chosen if chosen is not None and not chosen.unreliable else rates
    return out


def lua_herb_rates(rates: dict[str, LootRates]) -> str:
    """Bloc `herbRates` de Data.lua : { ["Sang-royal"] = { n = récoltes, {objet, taux}, … } } (composants rares de la
    guilde, sans la récolte principale), lu par Herbs.lua pour l'infobulle des herbes."""
    parts = []
    for name, r in sorted(rates.items()):
        rare = [f"{{{i},{rate:.4f}}}" for i, _, rate in r.items if i != r.main]
        if r.n and rare:
            parts.append(f"[{_lua_string(name)}]={{n={r.n},{','.join(rare)}}}")
    return "herbRates = {" + ",".join(parts) + "},"


def before_after(harvests: list[Harvest], legacy: list[GatherLoot], cut: int
                 ) -> tuple[dict[str, LootRates], dict[str, LootRates]]:
    """Butin par point avant et après une date (un patch) : récoltes datées seulement, jamais les totaux sans date."""
    reference = loot_rates(harvest_totals(harvests) + legacy)
    before = loot_rates(harvest_totals([h for h in harvests if h.t < cut]), reference)
    after = loot_rates(harvest_totals([h for h in harvests if h.t >= cut]), reference)
    return before, after
