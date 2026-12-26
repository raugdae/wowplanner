"""Hôtel des ventes de WoW Forever : agrégation des annonces, prix, base locale des objets (sans Discord ni web).

Chaque relecture (toutes les heures environ chez Blizzard) donne, par objet : le prix le plus bas, le prix médian
(pondéré par la quantité en vente), la quantité disponible et le nombre d'annonces. Ces relevés sont gardés heure
par heure pendant 7 jours, puis un par jour pendant 90 jours (voir Database.compact_auction_prices).

Ventes estimées : l'API ne donne pas les ventes, mais chaque annonce a un identifiant et un temps restant
(SHORT < 30 min, MEDIUM 30 min à 2 h, LONG 2 à 12 h, VERY_LONG 12 à 48 h). Une annonce LONG ou VERY_LONG qui a disparu
au relevé suivant (moins de 2 h plus tard) n'a pas pu expirer : elle a été achetée (ou, plus rarement, annulée). Les
annonces SHORT et MEDIUM qui disparaissent sont ignorées (expiration possible) : l'estimation est plutôt basse.
"""
from __future__ import annotations

import os
import re
import struct
from array import array
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .recipes import normalize

# Historique : un relevé par heure pendant 7 jours, puis un par jour, effacé après 90 jours.
HOURLY_DAYS = 7
KEEP_DAYS = 90
# Temps restant qui garantit qu'une annonce ne peut pas expirer avant le relevé suivant (au moins 2 h).
SURE_TIME_LEFT = frozenset({"LONG", "VERY_LONG"})
SALES_MAX_GAP = 2 * 3600  # au-delà, des annonces LONG ont pu expirer : pas d'estimation
# Commission prise sur une vente : HdV de faction, HdV neutre (Baie-du-Butin ; valeur de Classic, à vérifier sur Forever).
FACTION_CUT = 0.05
NEUTRAL_CUT = 0.15
_NEUTRAL_NAMES = ("flots noirs", "blackwater", "neutr")


def neutral_house(index: dict[str, Any], main: int) -> int | None:
    """L'hôtel des ventes neutre qui va avec `main`, d'après la liste de Blizzard (/data/wow/ruleset/n/auctions/) :
    les hôtels y sont rangés par famille (Alliance, Horde, Flots noirs), chaque famille dans le même ordre ; le neutre
    est celui qui a le même rang dans sa famille que `main` dans la sienne. None si on ne le trouve pas."""
    houses = [(h.get("id"), normalize(str(h.get("name") or ""))) for h in index.get("auctions") or []
              if isinstance(h, dict) and isinstance(h.get("id"), int)]
    names = dict(houses)
    if main not in names:
        return None
    family = sorted(i for i, n in houses if n == names[main])
    neutral = sorted(i for i, n in houses if any(k in n for k in _NEUTRAL_NAMES))
    rank = family.index(main)
    return neutral[rank] if rank < len(neutral) and neutral[rank] != main else None


# Relevés faits en jeu par l'addon (C_AuctionHouse.ReplicateItems) : hôtels acceptés (celui du site est celui de
# l'Alliance), âge maximal, nombre d'objets maximal.
INGAME_HOUSES = ("alliance", "neutral")
INGAME_MAX_AGE = 2 * 86400
INGAME_MAX_ITEMS = 50000
_SCAN_ENTRY = re.compile(r"(\d{1,7}):(\d{1,12}):(\d{1,7})")


@dataclass(frozen=True)
class IngameScan:
    house: str  # « alliance » ou « neutral » (Baie-du-Butin, Gadgetzan, Long-guet)
    ts: int
    character: str  # perso qui a fait le relevé (vérifié par le site, jamais gardé)
    items: dict[int, tuple[int, int]]  # objet → (prix le plus bas à l'unité, quantité en vente)


def parse_ingame_scans(raw: Any, now: int) -> list[IngameScan]:
    """Relevés de l'HdV envoyés par le client : [{"house", "ts", "char", "data": "objet:prix:quantité,…"}]. Les
    relevés illisibles, trop vieux, dans le futur ou d'un autre hôtel (la Horde) sont ignorés."""
    out = []
    for entry in raw if isinstance(raw, list) else []:
        if not isinstance(entry, dict) or entry.get("house") not in INGAME_HOUSES:
            continue
        try:
            ts = int(entry.get("ts") or 0)
        except (TypeError, ValueError):
            continue
        if not now - INGAME_MAX_AGE <= ts <= now + 300 or not isinstance(entry.get("data"), str):
            continue
        items: dict[int, tuple[int, int]] = {}
        for m in _SCAN_ENTRY.finditer(entry["data"]):
            item, price, qty = int(m[1]), int(m[2]), int(m[3])
            if item > 0 and price > 0 and qty > 0:
                items[item] = (price, qty)
            if len(items) >= INGAME_MAX_ITEMS:
                break
        if items:
            out.append(IngameScan(entry["house"], ts, str(entry.get("char") or "")[:40], items))
    return out


@dataclass(frozen=True)
class PricePoint:
    min_price: int  # en pièces de cuivre, à l'unité
    median_price: int
    quantity: int
    listings: int


def _weighted_median(prices: list[tuple[int, int]]) -> int:
    """Médiane de (prix, quantité) pondérée par la quantité."""
    prices = sorted(prices)
    total = sum(q for _, q in prices)
    half, seen = total / 2, 0
    for price, quantity in prices:
        seen += quantity
        if seen >= half:
            return price
    return prices[-1][0]


def aggregate(auctions: list[dict[str, Any]]) -> dict[int, PricePoint]:
    """Annonces brutes de l'API (objets uniques : « buyout » ; ressources : « unit_price ») → relevé par objet.
    Les annonces sans prix d'achat immédiat (enchère seule) sont ignorées."""
    by_item: dict[int, list[tuple[int, int]]] = {}
    for a in auctions:
        item_id = (a.get("item") or {}).get("id")
        quantity = a.get("quantity") or 1
        if not isinstance(item_id, int) or not isinstance(quantity, int) or quantity <= 0:
            continue
        unit = a.get("unit_price")
        if not isinstance(unit, int):
            buyout = a.get("buyout")
            if not isinstance(buyout, int) or buyout <= 0:
                continue
            unit = buyout // quantity
        by_item.setdefault(item_id, []).append((unit, quantity))
    return {
        item_id: PricePoint(min(p for p, _ in prices), _weighted_median(prices), sum(q for _, q in prices), len(prices))
        for item_id, prices in by_item.items()
    }


@dataclass(frozen=True)
class ListingState:
    """Annonces d'un relevé, compactes (quelques Mo pour 300 000 annonces), triées par identifiant."""
    ts: float  # date des données chez Blizzard
    ids: array
    items: array
    quantities: array
    sure: bytes  # 1 : l'annonce ne peut pas expirer avant le relevé suivant


def listing_state(auctions: list[dict[str, Any]], ts: float) -> ListingState:
    rows = []
    for a in auctions:
        auction_id, item_id, quantity = a.get("id"), (a.get("item") or {}).get("id"), a.get("quantity") or 1
        if isinstance(auction_id, int) and isinstance(item_id, int) and isinstance(quantity, int) and quantity > 0:
            rows.append((auction_id, item_id, quantity, a.get("time_left") in SURE_TIME_LEFT))
    rows.sort()
    return ListingState(
        ts, array("q", (r[0] for r in rows)), array("i", (r[1] for r in rows)), array("i", (r[2] for r in rows)),
        bytes(r[3] for r in rows),
    )


# Fichier du dernier relevé (data/ah_listing.bin) : en-tête (format, date, nombre d'annonces), puis les colonnes.
_LISTING_HEADER = struct.Struct("<4sdq")
_LISTING_MAGIC = b"AHL1"


def save_listing(state: ListingState, path: Path) -> None:
    """Écrit le relevé (quelques Mo) d'un coup : un fichier à moitié écrit n'est jamais relu."""
    tmp = path.with_suffix(".tmp")
    with open(tmp, "wb") as f:
        f.write(_LISTING_HEADER.pack(_LISTING_MAGIC, state.ts, len(state.ids)))
        for column in (state.ids, state.items, state.quantities):
            column.tofile(f)
        f.write(state.sure)
    os.replace(tmp, path)


def load_listing(path: Path) -> ListingState | None:
    """Relevé enregistré par save_listing ; None si absent ou illisible."""
    try:
        with open(path, "rb") as f:
            magic, ts, n = _LISTING_HEADER.unpack(f.read(_LISTING_HEADER.size))
            if magic != _LISTING_MAGIC or n < 0:
                return None
            ids, items, quantities = array("q"), array("i"), array("i")
            for column in (ids, items, quantities):
                column.fromfile(f, n)
            sure = f.read(n)
    except (OSError, EOFError, struct.error):
        return None
    return ListingState(ts, ids, items, quantities, sure) if len(sure) == n else None


def estimate_sales(before: ListingState, after: ListingState) -> dict[int, int]:
    """Quantités vendues par objet entre deux relevés : annonces sûres disparues, et ventes partielles (quantité
    d'une même annonce en baisse)."""
    sold: dict[int, int] = {}
    ids, j, n = after.ids, 0, len(after.ids)
    for i, auction_id in enumerate(before.ids):
        while j < n and ids[j] < auction_id:
            j += 1
        if j < n and ids[j] == auction_id:
            gone = before.quantities[i] - after.quantities[j]
        else:
            gone = before.quantities[i] if before.sure[i] else 0
        if gone > 0:
            item_id = before.items[i]
            sold[item_id] = sold.get(item_id, 0) + gone
    return sold


def money_parts(copper: int) -> tuple[int, int, int]:
    """1234567 → (123, 45, 67) : pièces d'or, d'argent, de cuivre."""
    copper = max(int(copper), 0)
    return copper // 10000, copper // 100 % 100, copper % 100


def money_text(copper: int) -> str:
    """1234567 → « 123 po 45 pa 67 pc » (sans les zéros de tête)."""
    gold, silver, cop = money_parts(copper)
    parts = []
    if gold:
        parts.append(f"{gold:,} po".replace(",", " "))
    if silver:
        parts.append(f"{silver} pa")
    if cop or not parts:
        parts.append(f"{cop} pc")
    return " ".join(parts)


@dataclass(frozen=True)
class ItemRecord:
    """Un objet de la base locale (recherche d'objets de l'API, données statiques de Forever)."""
    id: int
    name: str
    quality: str | None
    class_id: int | None
    class_name: str | None
    subclass_id: int | None
    subclass_name: str | None
    level: int | None
    required_level: int | None
    sell_price: int | None
    stackable: bool
    # Prix d'achat chez un marchand (pour `purchase_quantity` objets). Blizzard le donne aussi pour des objets
    # qu'aucun marchand ne vend : voir profit.VENDOR_REAGENTS.
    purchase_price: int | None = None
    purchase_quantity: int = 1
    name_en: str | None = None
    # D'où vient la fiche (voir ITEM_SOURCES) : Blizzard (Forever, sinon Classic), le jeu (addon), le nom anglais de
    # Blizzard faute de nom français, ou rien (fiche provisoire « Objet 123 », type d'après le client du jeu).
    source: str = "forever"

    @property
    def search(self) -> str:
        return "" if self.source == "aucun" else normalize(self.name)

    @property
    def search_en(self) -> str | None:
        return normalize(self.name_en) if self.name_en else None


# Sources des fiches du catalogue. Forever d'abord ; Classic (static-classic1x) a les objets que les données de Forever
# n'ont pas (2244 Lame Krol, 16685 Ceinture de magistère…) ; le nom lu en jeu passe avant un nom seulement anglais.
ITEM_SOURCES = ("forever", "classic", "jeu", "anglais", "aucun")
# Fiches redemandées à Blizzard chaque semaine (objets ajoutés plus tard à ses données).
UNSURE_SOURCES = ("jeu", "anglais", "aucun")
# Qualités des objets dans le jeu (Enum.ItemQuality) → noms de l'API.
QUALITY_TYPES = ("POOR", "COMMON", "UNCOMMON", "RARE", "EPIC", "LEGENDARY", "ARTIFACT", "HEIRLOOM")
# Types d'objets (ClassID du jeu), quand le catalogue n'a encore aucun objet du même type pour en donner le nom.
CLASS_NAMES = {0: "Consommable", 1: "Conteneur", 2: "Arme", 4: "Armure", 5: "Composant", 6: "Projectile",
               7: "Artisanat", 9: "Recette", 11: "Carquois", 12: "Quête", 13: "Clé", 15: "Divers"}


def _localized(value: Any, locale: str) -> str | None:
    if isinstance(value, dict):
        return value.get(locale) or value.get("en_US") or next((v for v in value.values() if isinstance(v, str)), None)
    return value if isinstance(value, str) else None


def parse_search_item(data: dict[str, Any], locale: str = "fr_FR", source: str = "forever") -> ItemRecord | None:
    """Un résultat de /data/wow/search/item (noms dans toutes les langues) → ItemRecord, None s'il est inutilisable.
    Sans nom dans la langue voulue, la fiche prend le nom anglais (source « anglais »)."""
    item_id = data.get("id")
    raw_name = data.get("name")
    name = _localized(raw_name, locale)
    if not isinstance(item_id, int) or not name:
        return None
    name_en = raw_name.get("en_US") if isinstance(raw_name, dict) else None
    if isinstance(raw_name, dict) and not raw_name.get(locale):
        source = "anglais"
    item_class = data.get("item_class") or {}
    subclass = data.get("item_subclass") or {}
    number = lambda v: v if isinstance(v, int) and not isinstance(v, bool) else None  # noqa: E731
    return ItemRecord(
        item_id, name, (data.get("quality") or {}).get("type"),
        number(item_class.get("id")), _localized(item_class.get("name"), locale),
        number(subclass.get("id")), _localized(subclass.get("name"), locale),
        number(data.get("level")), number(data.get("required_level")), number(data.get("sell_price")),
        bool(data.get("is_stackable")), number(data.get("purchase_price")), number(data.get("purchase_quantity")) or 1,
        name_en if isinstance(name_en, str) and name_en else None, source,
    )


def parse_item_detail(data: dict[str, Any], source: str = "forever") -> ItemRecord | None:
    """/data/wow/item/{id} (toutes les langues, ou celle demandée) → ItemRecord : objets absents de la recherche."""
    return parse_search_item(data, source=source)


def _kind_names(kind: tuple[int, int] | None,
                class_names: dict[tuple[int, int], tuple[str | None, str | None]]) -> tuple[Any, ...]:
    if kind is None:
        return None, None, None, None
    class_name, subclass_name = class_names.get(kind, (None, None))
    return kind[0], class_name or CLASS_NAMES.get(kind[0]), kind[1], subclass_name


def placeholder_item(item_id: int, kind: tuple[int, int] | None,
                     class_names: dict[tuple[int, int], tuple[str | None, str | None]]) -> ItemRecord:
    """Fiche provisoire d'un objet que personne ne sait nommer (ni Blizzard, ni le jeu) : trouvable par son numéro, le
    type lu dans le client du jeu (gameicons.item_kind) ; remplacée dès qu'un nom arrive."""
    class_id, class_name, subclass_id, subclass_name = _kind_names(kind, class_names)
    return ItemRecord(item_id, f"Objet {item_id}", None, class_id, class_name, subclass_id, subclass_name,
                      None, None, None, False, source="aucun")


def game_item(item_id: int, name: str, quality: int | None, kind: tuple[int, int] | None,
              class_names: dict[tuple[int, int], tuple[str | None, str | None]]) -> ItemRecord:
    """Fiche d'un objet nommé par le jeu (relevé de l'HdV ou équipement lu par l'addon)."""
    class_id, class_name, subclass_id, subclass_name = _kind_names(kind, class_names)
    q = QUALITY_TYPES[quality] if isinstance(quality, int) and 0 <= quality < len(QUALITY_TYPES) else None
    return ItemRecord(item_id, name, q, class_id, class_name, subclass_id, subclass_name,
                      None, None, None, False, source="jeu")


_NAME_ENTRY = re.compile(r"^(\d{1,7})\t([^\t\n]{1,120})\t(\d)$", re.M)


def parse_ingame_names(raw: Any, limit: int = INGAME_MAX_ITEMS) -> dict[int, tuple[str, int | None]]:
    """Noms des objets lus en jeu pendant un relevé de l'HdV (addon 1.18 et plus) : "objet\tnom\tqualité" par ligne,
    dans le champ « names » des relevés (tous les hôtels : un nom ne dépend pas de l'hôtel)."""
    out: dict[int, tuple[str, int | None]] = {}
    for entry in raw if isinstance(raw, list) else []:
        names = entry.get("names") if isinstance(entry, dict) else None
        for m in _NAME_ENTRY.finditer(names if isinstance(names, str) else ""):
            name = m[2].strip()
            if name and int(m[1]) > 0:
                out[int(m[1])] = (name, int(m[3]))
            if len(out) >= limit:
                return out
    return out
