"""Réputation « Administration commerciale d'Azeroth » (Alliance) / « Transports logistiques Durotar » (Horde) :
quelle remise rapporte le plus de réputation pour le moins d'or, aux prix de l'hôtel des ventes.

Ce que dit l'API Blizzard (namespace static-forever, vérifié le 03/12/2026) :
- **Commissions d'artisan** (« Commission d'artisan : kilt coloré », objets 264xxx, vendues à l'HdV) : rang dans le
  champ `name_description` de l'objet (Compagnon, Expert, Artisan) ; chaque commission lance une quête journalière
  (zone de quêtes 16941 « Artisanat ») qui donne 75 / 125 / 200 de réputation, aux deux factions. La quête ne dit pas
  quel objet apporter ni combien : l'objet est retrouvé par son nom (WRIT_TARGETS pour ceux que le nom ne suffit pas à
  trouver), la quantité est relevée en jeu par l'addon (1 tant qu'elle n'a pas été vue).
- **Commissions scellées** (compagnon, expert, artisan) : une commission au hasard du même rang.
- **Caisses détournées** (« Caisse détournée : minerai d'expert ») : à remplir d'un des lots écrits dans leur
  description (CRATES, vérifié contre l'API : le guide d'où vient la table avait trois erreurs), puis à rendre au
  représentant de sa faction pour de la Faveur marchande (monnaie 3402) : pas de réputation. Les Faveurs gagnées par
  caisse ne sont pas dans l'API (valeurs des guides, à confirmer en jeu).
- **Faux reçu de livraison** (15 Faveurs, à partir d'Amical) : posé sur une caisse vide, elle rapporte 50 de
  réputation. Avec des caisses vides à quelques pièces, souvent la voie la moins chère.

Ce module : les données fixes et les calculs (sans base ni réseau, testable seul).
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

from .profit import reagent_price

FACTIONS = {2586: "Administration commerciale d'Azeroth", 2587: "Transports logistiques Durotar"}
FACTION_SIDES = {2586: "alliance", 2587: "horde"}
WRIT_AREA = 16941  # zone de quêtes « Artisanat » de l'API : les quêtes des commissions
FAVOR_CURRENCY = 3402

# Rang d'une commission (texte de l'objet) → (clé, réputation de sa quête si l'API ne la donne pas).
RANKS = {"compagnon": ("compagnon", 75), "expert": ("expert", 125), "artisan": ("artisan", 200)}
RANK_LABELS = {"apprenti": "Apprenti", "compagnon": "Compagnon", "expert": "Expert", "artisan": "Artisan"}
RANK_ORDER = ("apprenti", "compagnon", "expert", "artisan")
SEALED_WRITS = {262888: "compagnon", 262889: "expert", 262890: "artisan"}
WRIT_PREFIX = "Commission d’artisan"

RECEIPT_ITEM = 262902  # Faux reçu de livraison
RECEIPT_FAVOR = 15
RECEIPT_REP = 50
RECEIPT_STANDING = 4  # Amical (paliers de l'armurerie : 0 Détesté … 4 Amical … 7 Exalté)
QUILL_ITEM = 262896  # Plume de faussaire (15 Faveurs, Honoré) : change une commission pour une autre du même rang
LABEL_QUEST_REP, LABEL_QUEST_FAVOR = 2000, 50  # « Étiquette d'envoi » : une seule fois


@dataclass(frozen=True)
class Crate:
    id: int
    name: str
    rank: str  # apprenti, compagnon, expert, artisan
    level: int  # niveau pour l'ouvrir
    favor: int  # Faveurs marchandes à la remise (guides)
    options: tuple[tuple[int, int], ...]  # lots possibles : (quantité, objet)


def _crate(cid: int, name: str, rank: str, level: int, favor: int, *options: tuple[int, int]) -> Crate:
    return Crate(cid, name, rank, level, favor, tuple(options))


# Caisses détournées : contenu lu dans la description de l'objet (API), Faveurs d'après les guides (caisses de
# matières premières : 5 / 10 / 15 / 20 selon le rang ; caisses d'objets travaillés, vertes : le double).
CRATES: tuple[Crate, ...] = (
    _crate(248682, "Plantes d'apprenti", "apprenti", 10, 5, (20, 2447), (20, 765), (10, 2449), (10, 785), (10, 2450)),
    _crate(248683, "Minerai d'apprenti", "apprenti", 10, 5, (20, 2770), (20, 2771)),
    _crate(248684, "Textiles d'apprenti", "apprenti", 10, 5, (40, 2589), (20, 2318)),
    _crate(248685, "Curiosités d'apprenti", "apprenti", 10, 5, (20, 10940), (4, 10939), (6, 10978), (2, 11084)),
    _crate(248702, "Étoffes d'apprenti", "apprenti", 10, 10, (2, 4231), (20, 2996)),
    _crate(248703, "Lingots d'apprenti", "apprenti", 10, 10, (20, 2840), (20, 3576), (10, 2841)),
    _crate(248704, "Composants d'apprenti", "apprenti", 10, 10, (16, 4359), (16, 4361), (4, 4363)),
    _crate(248686, "Plantes de compagnon", "compagnon", 10, 10, (10, 3820), (10, 2453), (10, 3355), (10, 3369),
           (10, 3356)),
    _crate(248687, "Minerai de compagnon", "compagnon", 10, 10, (10, 2775), (20, 2772)),
    _crate(248688, "Textiles de compagnon", "compagnon", 10, 10, (20, 2592), (40, 4306), (20, 2319)),
    _crate(248689, "Curiosités de compagnon", "compagnon", 10, 10, (20, 11083), (4, 11082), (6, 11138), (2, 11139)),
    _crate(248705, "Étoffes de compagnon", "compagnon", 10, 20, (6, 2997), (10, 4305), (2, 4233)),
    _crate(248706, "Lingots de compagnon", "compagnon", 10, 20, (10, 2842), (20, 3575)),
    _crate(248707, "Composants de compagnon", "compagnon", 10, 20, (8, 4371), (7, 4375), (4, 4382), (45, 10558)),
    _crate(248690, "Plantes terreuses d'expert", "expert", 20, 15, (20, 3357), (10, 3818), (10, 3821), (10, 3358)),
    _crate(248691, "Plantes à fleurs d'expert", "expert", 20, 15, (10, 3819), (10, 4625), (20, 8831), (10, 8836)),
    _crate(248692, "Minerai d'expert", "expert", 20, 15, (10, 2776), (20, 3858)),
    _crate(248693, "Textiles d'expert", "expert", 20, 15, (40, 4338), (20, 4234)),
    _crate(248694, "Curiosités d'expert", "expert", 20, 15, (20, 11137), (4, 11135), (6, 11177), (2, 11178)),
    _crate(248708, "Étoffes d'expert", "expert", 20, 30, (8, 4339), (2, 4236)),
    _crate(248709, "Lingots d'expert", "expert", 20, 30, (20, 3860), (15, 3859), (10, 3577)),
    # « armatures en mithril » dans la description : l'objet 10561 (Mithril Casing), « Caisse en mithril » en français.
    _crate(248710, "Composants d'expert", "expert", 20, 30, (8, 4387), (5, 10559), (12, 10560), (5, 10561)),
    _crate(248695, "Plantes terreuses d'artisan", "artisan", 35, 20, (10, 13464), (20, 8838), (10, 8839), (10, 8845),
           (10, 8846)),
    _crate(248696, "Plantes à fleurs d'artisan", "artisan", 35, 20, (20, 13463), (20, 13465), (20, 13466),
           (20, 13467)),
    _crate(248697, "Minerai d'artisan", "artisan", 35, 20, (10, 7911), (20, 10620), (20, 11370)),
    _crate(248698, "Textiles d'artisan", "artisan", 35, 20, (40, 14047), (20, 4304), (20, 8170)),
    _crate(248699, "Curiosités d'artisan", "artisan", 35, 20, (20, 11176), (4, 11175), (6, 14343), (2, 14344)),
    _crate(248711, "Étoffes d'artisan", "artisan", 35, 40, (8, 14048), (2, 8172)),
    _crate(248712, "Lingots d'artisan", "artisan", 35, 40, (2, 11371), (10, 6037), (20, 12359)),
    _crate(248713, "Composants d'artisan", "artisan", 35, 40, (5, 15994), (5, 18631), (2, 16000)),
)
CRATES_BY_ID = {c.id: c for c in CRATES}

# Commissions dont l'objet demandé ne se retrouve pas par son nom (traduction différente, ou deux objets du même nom :
# l'objet d'origine plutôt que sa copie de la Saison de la découverte). Vérifié dans l'API le 03/12/2026.
WRIT_TARGETS = {
    264013: 3385,  # potion de mana inférieure
    264015: 5634,  # potion de libre action
    264016: 3390,  # élixir d'Agilité inférieure → Elixir d'Agilité inférieur
    264020: 5540,  # dague à manche de perles → Dague à perles
    264031: 4383,  # carabine vise-lune
    264039: 5958,  # pantalon raffiné en cuir → Pantalon élégant en cuir
    264065: 9061,  # carburant de fusée gobelin → Carburant de fusée des gobelins
    264073: 3853,  # épée large en acier lunaire → Epée d'acier lunaire
    264078: 9366,  # gantelets en écailles dorées
    264133: 7947,  # coutelas d'ébène → Kriss d'ébène
    264138: 18587,  # défibrillateur gobelin XL → Défibrillateurs gobelins XL
    264149: 15080,  # heaume en écailles de scorpide épaisses → Casque en écailles de scorpide épaisses
}


def norm(text: str | None) -> str:
    """Nom comparable : sans accents, apostrophes ni majuscules (« Élixir d’Agilité » = « elixir d agilite »)."""
    text = unicodedata.normalize("NFKD", (text or "").replace("’", "'").replace("œ", "oe").lower())
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def writ_wanted(name: str) -> str | None:
    """« Commission d’artisan : kilt coloré » → « kilt coloré » ; None pour une commission scellée."""
    if not name.startswith(WRIT_PREFIX) or ":" not in name:
        return None
    return name.split(":", 1)[1].strip() or None


def rank_key(text: str | None) -> str | None:
    """« Compagnon » (texte de l'objet) → « compagnon »."""
    key = norm(text)
    return key if key in RANKS else None


def find_target(writ_id: int, name: str, names: dict[str, list[int]]) -> int | None:
    """Objet demandé par une commission : WRIT_TARGETS, sinon l'objet du même nom (le plus petit identifiant :
    l'objet d'origine plutôt qu'une copie récente). `names` : nom normalisé → identifiants."""
    if writ_id in WRIT_TARGETS:
        return WRIT_TARGETS[writ_id]
    wanted = writ_wanted(name)
    ids = [i for i in names.get(norm(wanted), []) if i != writ_id] if wanted else []
    return min(ids) if ids else None


def parse_writ(item: dict[str, Any], quest: dict[str, Any] | None) -> dict[str, Any] | None:
    """Objet commission (API /data/wow/item) et sa quête (/data/wow/quest) → {item_id, quest_id, name, rank, rep,
    daily} ; None si ce n'est pas une commission d'artisan."""
    preview = item.get("preview_item") or {}
    name = item.get("name")
    name = name.get("fr_FR") if isinstance(name, dict) else name
    if not isinstance(name, str) or writ_wanted(name) is None:
        return None
    rank = rank_key((preview.get("name_description") or {}).get("display_string"))
    quest_id = ((preview.get("item_starts_quest") or {}).get("quest") or {}).get("id")
    rep = None
    for r in ((quest or {}).get("rewards") or {}).get("reputations") or []:
        if (r.get("reward") or {}).get("id") in FACTIONS and isinstance(r.get("value"), int):
            rep = max(rep or 0, r["value"])
    if rep is None and rank:
        rep = RANKS[rank][1]
    return {"item_id": int(item["id"]), "quest_id": quest_id if isinstance(quest_id, int) else None, "name": name,
            "rank": rank, "rep": rep, "daily": bool((quest or {}).get("is_daily", True))}


# ------------------------------------------------------------------ calculs


@dataclass
class Cost:
    """Coût d'un objet : acheté à l'HdV ou fabriqué (composants au prix de l'HdV ou du marchand)."""
    unit: int | None
    source: str | None  # "hdv" | "fabrication" | None
    buy: int | None = None  # prix le plus bas à l'HdV
    craft: int | None = None  # coût des composants pour un exemplaire
    crafters: list[str] = field(default_factory=list)  # persos de la guilde qui savent le fabriquer


def item_cost(item_id: int | None, items: dict[int, Any], recipes: dict[int, Any] | None = None) -> Cost:
    """Le moins cher entre l'acheter à l'HdV et le fabriquer (recette connue de la guilde, tous composants au prix
    connu). `recipes` : objet fabriqué → recette (db.GuildRecipe)."""
    row = items.get(item_id) if item_id is not None else None
    buy = row["min_price"] if row is not None and row["min_price"] else None
    craft, crafters = None, []
    recipe = (recipes or {}).get(item_id) if item_id is not None else None
    if recipe is not None and recipe.reagents:
        total, ok = 0, True
        for quantity, _, reagent in recipe.reagents:
            unit, _ = reagent_price(reagent, items)
            if unit is None:
                ok = False
                break
            total += unit * quantity
        if ok:
            craft = int(total / (recipe.crafted_quantity or 1.0))
        crafters = list(recipe.crafters)
    options = [(v, s) for v, s in ((buy, "hdv"), (craft, "fabrication")) if v is not None]
    unit, source = min(options) if options else (None, None)
    return Cost(unit, source, buy, craft, crafters)


@dataclass
class WritOption:
    item_id: int  # la commission
    name: str
    rank: str | None
    rep: int
    writ_price: int | None  # commission à l'HdV
    target_id: int | None
    target_qty: int
    qty_seen: bool  # quantité relevée en jeu (sinon 1, supposé)
    target: Cost
    quest_id: int | None = None

    @property
    def total(self) -> int | None:
        if self.writ_price is None or self.target.unit is None:
            return None
        return self.writ_price + self.target.unit * self.target_qty

    @property
    def per_rep(self) -> float | None:
        return None if self.total is None or not self.rep else self.total / self.rep


@dataclass
class CrateOption:
    crate: Crate
    price: int | None  # caisse vide à l'HdV
    bundle: tuple[int, int] | None  # lot le moins cher (quantité, objet)
    bundle_cost: int | None

    @property
    def total(self) -> int | None:
        return None if self.price is None or self.bundle_cost is None else self.price + self.bundle_cost

    @property
    def per_favor(self) -> float | None:
        return None if self.total is None else self.total / self.crate.favor


@dataclass
class Commerce:
    writs: list[WritOption]
    crates: list[CrateOption]
    favor: float | None  # prix d'une Faveur marchande (caisse la plus rentable à remplir)
    favor_crate: CrateOption | None
    empty_crate: CrateOption | None  # caisse vide la moins chère (pour le faux reçu)
    sealed: dict[str, tuple[int | None, float | None]]  # rang → (prix de la scellée, coût moyen de l'objet)

    @property
    def receipt_total(self) -> int | None:
        """Coût de 50 de réputation par le faux reçu : caisse vide + 15 Faveurs."""
        if self.empty_crate is None or self.empty_crate.price is None or self.favor is None:
            return None
        return int(self.empty_crate.price + RECEIPT_FAVOR * self.favor)

    @property
    def receipt_per_rep(self) -> float | None:
        return None if self.receipt_total is None else self.receipt_total / RECEIPT_REP

    def sealed_total(self, rank: str) -> float | None:
        """Coût moyen d'une commission scellée : son prix + le coût moyen des objets demandés par ce rang."""
        price, average = self.sealed.get(rank, (None, None))
        return None if price is None or average is None else price + average

    def sealed_per_rep(self, rank: str) -> float | None:
        total = self.sealed_total(rank)
        return None if total is None else total / RANKS[rank][1]

    def best_writs(self, limit: int = 10) -> list[WritOption]:
        return sorted((w for w in self.writs if w.per_rep is not None), key=lambda w: w.per_rep)[:limit]


def compute(writs: list[dict[str, Any]], items: dict[int, Any], recipes: dict[int, Any] | None = None) -> Commerce:
    """Tout le calcul. `writs` : lignes de commerce_writs (item_id, name, rank, rep, target_id, target_qty,
    qty_seen) ; `items` : catalogue avec prix (db.ah_items_map) contenant commissions, caisses, objets demandés et
    composants ; `recipes` : objet fabriqué → recette connue de la guilde."""
    def price(item_id: int) -> int | None:
        row = items.get(item_id)
        return row["min_price"] if row is not None and row["min_price"] else None

    options = []
    for w in writs:
        if not w.get("rep"):
            continue
        options.append(WritOption(
            w["item_id"], w["name"], w.get("rank"), int(w["rep"]), price(w["item_id"]), w.get("target_id"),
            max(int(w.get("target_qty") or 1), 1), bool(w.get("qty_seen")), item_cost(w.get("target_id"), items, recipes),
            w.get("quest_id"),
        ))
    options.sort(key=lambda o: (o.per_rep is None, o.per_rep or 0))

    crates = []
    for c in CRATES:
        best: tuple[int, tuple[int, int]] | None = None
        for qty, item in c.options:
            unit, _ = reagent_price(item, items)
            if unit is not None and (best is None or unit * qty < best[0]):
                best = (unit * qty, (qty, item))
        crates.append(CrateOption(c, price(c.id), best[1] if best else None, best[0] if best else None))
    priced = [c for c in crates if c.per_favor is not None]
    favor_crate = min(priced, key=lambda c: c.per_favor) if priced else None
    empties = [c for c in crates if c.price is not None]
    empty_crate = min(empties, key=lambda c: c.price) if empties else None

    sealed: dict[str, tuple[int | None, float | None]] = {}
    for sealed_id, rank in SEALED_WRITS.items():
        costs = [o.target.unit * o.target_qty for o in options if o.rank == rank and o.target.unit is not None]
        sealed[rank] = (price(sealed_id), sum(costs) / len(costs) if costs else None)
    return Commerce(options, crates, favor_crate.per_favor if favor_crate else None, favor_crate, empty_crate, sealed)


def item_ids(writs: list[dict[str, Any]], recipes: dict[int, Any] | None = None) -> set[int]:
    """Tous les objets dont le calcul a besoin du prix."""
    ids = {RECEIPT_ITEM, QUILL_ITEM, *SEALED_WRITS}
    for c in CRATES:
        ids.add(c.id)
        ids.update(item for _, item in c.options)
    for w in writs:
        ids.add(w["item_id"])
        if w.get("target_id"):
            ids.add(w["target_id"])
            recipe = (recipes or {}).get(w["target_id"])
            if recipe is not None and recipe.reagents:
                ids.update(r[2] for r in recipe.reagents if isinstance(r[2], int))
    return ids


def standing(reputations: list[dict[str, Any]] | None) -> dict[str, Any] | None:
    """Réputation d'un perso avec la faction (celle de son camp), depuis ses réputations de l'armurerie."""
    for r in reputations or []:
        if r.get("id") in FACTIONS:
            return r
    return None


# ------------------------------------------------------------------ relevés de l'addon


MAX_WRIT_REPORTS = 400


def parse_writ_reports(raw: Any) -> list[tuple[int, int | None, str | None, int]]:
    """Objets demandés par les commissions, relevés en jeu par l'addon : entrées de « hunt.quests » qui portent un
    champ « need » = [{"item": id, "name": "…", "qty": n}]. → (quête, objet, nom, quantité)."""
    if not isinstance(raw, dict) or not isinstance(raw.get("quests"), list):
        return []
    out = []
    for entry in raw["quests"][:5000]:
        if not isinstance(entry, dict) or not isinstance(entry.get("need"), list) or not entry["need"]:
            continue
        qid = entry.get("id")
        need = entry["need"][0]
        if not isinstance(qid, int) or not isinstance(need, dict) or len(entry["need"]) != 1:
            continue
        item = need.get("item") if isinstance(need.get("item"), int) and 0 < need["item"] < 10_000_000 else None
        name = str(need.get("name"))[:120] if need.get("name") else None
        qty = need.get("qty")
        if not isinstance(qty, int) or not 1 <= qty <= 1000 or (item is None and name is None):
            continue
        out.append((qid, item, name, qty))
        if len(out) >= MAX_WRIT_REPORTS:
            break
    return out


# ------------------------------------------------------------------ Data.lua


def lua_commerce(c: Commerce) -> str:
    """Bloc « commerce » de Data.lua : pour l'onglet Commerce et les infobulles de l'addon.
    w = { [commission] = {rang, réputation, objet, quantité, coût total (pc), source "h"/"f", prix commission,
    quête} },
    c = { [caisse] = {Faveurs, coût total, objet du lot, quantité} }, fav = prix d'une Faveur,
    rec = {coût des 50 de réputation du reçu, caisse vide la moins chère},
    s = { [scellée] = {rang, réputation, coût moyen} } (rang : indice dans RANK_ORDER, 0 = apprenti)."""
    def num(value: float | int | None) -> str:
        return "nil" if value is None else str(int(round(value)))

    lines = ["commerce = {", "w = {"]
    for w in c.writs:
        src = {"hdv": '"h"', "fabrication": '"f"'}.get(w.target.source or "", "nil")
        lines.append(f"[{w.item_id}]={{{RANK_ORDER.index(w.rank) if w.rank else 0},{w.rep},{num(w.target_id)},"
                     f"{w.target_qty},{num(w.total)},{src},{num(w.writ_price)},{num(w.quest_id)}}},")
    lines.append("},")
    lines.append("c = {")
    for o in c.crates:
        qty, item = o.bundle if o.bundle else (None, None)
        lines.append(f"[{o.crate.id}]={{{o.crate.favor},{num(o.total)},{num(item)},{num(qty)}}},")
    lines.append("},")
    lines.append(f"fav = {num(c.favor)},")
    lines.append(f"rec = {{{num(c.receipt_total)},{num(c.empty_crate.crate.id if c.empty_crate else None)}}},")
    lines.append("s = {" + "".join(
        f"[{sid}]={{{RANK_ORDER.index(rank)},{RANKS[rank][1]},{num(c.sealed_total(rank))}}},"
        for sid, rank in SEALED_WRITS.items()) + "},")
    lines.append("},")
    return "\n".join(lines)
