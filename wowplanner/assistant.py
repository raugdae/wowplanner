"""Assistant IA : les outils que le serveur MCP du site (webassistant.py) met à disposition de l'IA d'un membre.

Chaque membre branche sa propre IA (Claude, ou un autre assistant compatible MCP) sur https://<site>/mcp avec un jeton
personnel : les questions passent par son abonnement, le site ne fait que répondre aux outils, en lecture seule, avec
les données qu'il a déjà (prix de l'HdV, ventes estimées, recettes, persos et inventaire du membre, butin des boss).
Chaque réponse porte la date de ses données (« releve ») : l'IA doit la citer et ne jamais inventer de prix.

Les prix sont donnés en texte (« 12 po 34 pa 5 pc ») et en pièces de cuivre (champs « _pc ») pour les calculs.
"""
from __future__ import annotations

import statistics
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, tzinfo
from typing import Any, Callable

from .auctions import money_text
from .db import Character, Database
from .gamedata import PROFESSIONS, REPUTATION_TIERS, profession_label
from .profit import AH_CUT, GATHERING, best_channel, gathering_rows, raw_unit, recipe_profits
from .quests import GROUPS, merge_loot, wiki_loot
from .recipes import normalize

# Consignes envoyées à l'IA à la connexion (champ « instructions » du protocole MCP) : à calibrer avec l'usage.
INSTRUCTIONS = """Tu es branché sur WoW Planner, le site d'une guilde de World of Warcraft: Forever (version classique
du jeu, niveau maximum 60). Tu aides le joueur à décider quoi farmer, crafter, vendre ou garder pour gagner de l'or.

Règles :
- Ne cite que des prix, ventes et objets renvoyés par les outils de WoW Planner : jamais de prix de mémoire ni d'un
  autre jeu ou serveur. Si un outil ne renvoie rien, dis-le.
- Donne toujours la date du relevé (champ « releve ») des prix que tu utilises ; au-delà de quelques heures, préviens
  que les prix ont pu bouger.
- Monnaie : 1 po (pièce d'or) = 100 pa (argent) = 10 000 pc (cuivre). L'hôtel des ventes prend 5 % de commission sur
  une vente (déjà déduite dans les champs « net »).
- Les ventes estimées viennent des annonces disparues entre deux relevés : c'est un ordre de grandeur, plutôt bas.
- Réponds en français, avec des chiffres concrets et une recommandation claire.
- Pour parler de l'évolution d'un cours, utilise historique_prix (jusqu'à 90 jours) : appuie-toi sur les chiffres
  (tendance, creux et pics, jours de la semaine, stock en vente, ventes) et présente toute projection comme une
  hypothèse, pas une certitude.
- Commence par etat_du_site si tu as besoin de savoir de quand datent les données, et par mes_persos pour connaître
  les persos, métiers et niveaux du joueur."""

MAX_LIST = 40


@dataclass
class Context:
    """Ce dont les outils ont besoin : la base, le membre qui demande, le serveur Discord, l'HdV et le fuseau."""
    db: Database
    user_id: int
    guild_id: int | None
    house: int
    tz: tzinfo
    now: int = 0

    def __post_init__(self) -> None:
        self.now = self.now or int(time.time())


class ToolError(Exception):
    """Erreur à renvoyer à l'IA (paramètre invalide, perso inconnu…), pas une panne."""


@dataclass(frozen=True)
class Tool:
    name: str
    title: str
    description: str
    schema: dict[str, Any]
    run: Callable[[Context, dict[str, Any]], dict[str, Any]]

    def definition(self) -> dict[str, Any]:
        return {
            "name": self.name, "title": self.title, "description": self.description, "inputSchema": self.schema,
            "annotations": {"title": self.title, "readOnlyHint": True, "openWorldHint": False},
        }


# ============================================================ outils communs


def _when(ctx: Context, ts: int | None) -> dict[str, Any] | None:
    if not ts:
        return None
    minutes = max(0, (ctx.now - ts) // 60)
    ago = f"{minutes} min" if minutes < 120 else (f"{minutes // 60} h" if minutes < 48 * 60 else f"{minutes // 1440} jours")
    return {"date": datetime.fromtimestamp(ts, ctx.tz).strftime("%d/%m/%Y %H:%M"), "il_y_a": ago}


def _money(copper: int | None) -> str | None:
    return None if copper is None else money_text(int(copper))


def _net(row: Any) -> int | None:
    return int(row["min_price"] * (1 - AH_CUT)) if row is not None and row["min_price"] else None


def _text(args: dict[str, Any], key: str, required: bool = True, size: int = 80) -> str:
    value = args.get(key)
    if value is None or str(value).strip() == "":
        if required:
            raise ToolError(f"Paramètre « {key} » manquant.")
        return ""
    return str(value).strip()[:size]


def _int(args: dict[str, Any], key: str, default: int, low: int, high: int) -> int:
    value = args.get(key, default)
    try:
        return max(low, min(high, int(value)))
    except (TypeError, ValueError):
        raise ToolError(f"Paramètre « {key} » : nombre attendu.") from None


def _my_character(ctx: Context, name: str) -> Character:
    """Perso du membre d'après son nom (sans accents ni majuscules, ou le premier mot du nom)."""
    characters = ctx.db.get_characters(ctx.user_id)
    wanted = normalize(name)
    for c in characters:
        if normalize(c.name) == wanted:
            return c
    first = [c for c in characters if c.name.split() and normalize(c.name.split()[0]) == wanted]
    if len(first) == 1:
        return first[0]
    names = ", ".join(c.name for c in characters) or "aucun"
    raise ToolError(f"Perso « {name} » introuvable parmi les tiens ({names}).")


def _item_line(ctx: Context, row: Any, sold24: int | None = None) -> dict[str, Any]:
    line = {
        "id": row["id"] if "id" in row.keys() else row["item_id"], "nom": row["name"],
        "qualite": row["quality"] if "quality" in row.keys() else None,
        "prix_hdv": _money(row["min_price"]), "prix_hdv_pc": row["min_price"],
        "net_hdv": _money(_net(row)), "marchand": _money(row["sell_price"] or None),
        "en_vente": row["quantity"], "meilleure_vente": best_channel(row),
    }
    if sold24 is not None:
        line["ventes_24h"] = sold24
    return {k: v for k, v in line.items() if v is not None}


# ============================================================ outils


def site_status(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    db = ctx.db
    mine = []
    for c in db.get_characters(ctx.user_id):
        meta, items = db.game_inventory(c.id)
        mine.append({"perso": c.name, "addon": _when(ctx, meta["updated_at"]) if meta else None,
                     "banque": _when(ctx, meta["bank_at"]) if meta else None})
    return {
        "hdv": {"numero": ctx.house or None, "releve": _when(ctx, db.ah_snapshot_time()),
                "frequence": "un relevé toutes les 20 minutes environ (quand l'API de Blizzard en publie un nouveau)",
                "objets_en_vente": db.conn.execute("SELECT COUNT(*) FROM ah_latest").fetchone()[0]},
        "tes_donnees_de_jeu": mine,
        "note": "Inventaire, argent et recettes viennent de l'addon WoW Planner : à jour à la dernière déconnexion ou "
                "au dernier /reload du perso.",
    }


def search_item(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    query = normalize(_text(args, "nom", size=60))
    limit = _int(args, "limite", 10, 1, 25)
    rows = ctx.db.search_items(query, limit)
    sold = ctx.db.ah_sold_since([r["id"] for r in rows], ctx.now - 86400)
    return {
        "releve": _when(ctx, ctx.db.ah_snapshot_time()),
        "objets": [_item_line(ctx, r, sold.get(r["id"], 0)) for r in rows],
        "note": None if rows else "Aucun objet de ce nom dans le catalogue du site.",
    }


def item_price(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    item_id = _int(args, "objet_id", 0, 0, 10_000_000)
    row = ctx.db.ah_item(item_id)
    if row is None:
        raise ToolError(f"Objet {item_id} inconnu du site : cherche-le d'abord avec chercher_objet.")
    history = ctx.db.ah_history(item_id, ctx.now - 7 * 86400)
    mins = [h[1] for h in history if h[1]]
    day_ago = next((h[1] for h in reversed(history) if h[0] <= ctx.now - 86400), None)
    sold24 = ctx.db.ah_sold_since([item_id], ctx.now - 86400).get(item_id, 0)
    sold7 = ctx.db.ah_sold_since([item_id], ctx.now - 7 * 86400).get(item_id, 0)
    result = {
        "id": item_id, "nom": row["name"], "qualite": row["quality"], "type": row["subclass_name"] or row["class_name"],
        "niveau_requis": row["required_level"], "releve": _when(ctx, row["ts"]),
        "en_vente": row["min_price"] is not None,
        "prix_le_plus_bas": _money(row["min_price"]), "prix_le_plus_bas_pc": row["min_price"],
        "prix_median": _money(row["median_price"]), "net_apres_commission": _money(_net(row)),
        "quantite_en_vente": row["quantity"], "annonces": row["listings"],
        "il_y_a_24h": _money(day_ago),
        "tendance_24h_pct": round((row["min_price"] - day_ago) / day_ago * 100) if row["min_price"] and day_ago else None,
        "sur_7_jours": {"plus_bas": _money(min(mins)), "plus_haut": _money(max(mins)),
                        "moyenne": _money(sum(mins) // len(mins))} if mins else None,
        "ventes_estimees": {"24h": sold24, "7_jours": sold7},
        "prix_marchand": _money(row["sell_price"] or None),
        "meilleure_vente": best_channel(row),
    }
    return {k: v for k, v in result.items() if v is not None}


WEEKDAYS = ("lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche")


def _pct(new: float | None, old: float | None) -> int | None:
    return round((new - old) / old * 100) if new is not None and old else None


def _slope_pct(points: list[tuple[float, float]]) -> int | None:
    """Pente de la droite des moindres carrés, en % de la moyenne par semaine (points : (jour, prix))."""
    if len(points) < 3:
        return None
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    var = sum((x - mx) ** 2 for x in xs)
    if not var or not my:
        return None
    slope = sum((x - mx) * (y - my) for x, y in points) / var
    return round(slope * 7 / my * 100)


HOURLY_DAYS = 7  # le site garde un relevé par heure 7 jours (db.compact_ah_prices), puis un par jour


def _hour_profile(ctx: Context, item_id: int, neutral: bool) -> dict[str, Any] | None:
    """Heure par heure de la journée, sur les relevés horaires des 7 derniers jours : prix le plus bas comparé à la
    moyenne, ventes estimées par heure et stock en vente (moyennes sur les jours relevés)."""
    db = ctx.db
    since = ctx.now - HOURLY_DAYS * 86400  # tout ce qui est plus récent est encore heure par heure
    rows = (db.ah_neutral_history if neutral else db.ah_history)(item_id, since)
    if len(rows) < 48:
        return None
    prices: dict[int, list[int]] = defaultdict(list)
    stock: dict[int, list[int]] = defaultdict(list)
    for ts, low, _median, qty, _listings in rows:
        hour = datetime.fromtimestamp(ts, ctx.tz).hour
        prices[hour].append(low)
        stock[hour].append(qty)
    sold: dict[int, list[int]] = defaultdict(list)
    for ts, n, hours in ([] if neutral else db.ah_sales_history(item_id, since)):
        if hours == 1:
            sold[datetime.fromtimestamp(ts, ctx.tz).hour].append(n)
    ref = statistics.mean(r[1] for r in rows)
    return {
        "colonnes": ["heure", "prix_vs_moyenne_pct", "ventes_par_heure", "quantite", "jours_releves"],
        "lignes": [[f"{h:02d}h", _pct(statistics.mean(prices[h]), ref),
                    round(statistics.mean(sold[h]), 1) if sold[h] else None,
                    round(statistics.mean(stock[h])), len(prices[h])] for h in sorted(prices)],
    }


def _item_history(ctx: Context, item_id: int, days: int, neutral: bool, hourly: bool) -> dict[str, Any]:
    db = ctx.db
    row = db.ah_item(item_id)
    if row is None:
        raise ToolError(f"Objet {item_id} inconnu du site : cherche-le d'abord avec chercher_objet.")
    since = ctx.now - days * 86400
    history = (db.ah_neutral_history if neutral else db.ah_history)(item_id, since)
    sales = [] if neutral else db.ah_sales_history(item_id, since)
    def bucket(ts: int) -> str:
        d = datetime.fromtimestamp(ts, ctx.tz)
        return d.strftime("%d/%m %Hh") if hourly else d.strftime("%d/%m/%Y")

    groups: dict[str, dict[str, Any]] = {}
    for ts, low, median, qty, listings in history:
        g = groups.setdefault(bucket(ts), {"ts": ts, "min": [], "med": [], "qty": [], "lst": [], "sold": 0, "h": 0})
        g["min"].append(low)
        g["med"].append(median)
        g["qty"].append(qty)
        g["lst"].append(listings)
    for ts, sold, hours in sales:
        g = groups.setdefault(bucket(ts), {"ts": ts, "min": [], "med": [], "qty": [], "lst": [], "sold": 0, "h": 0})
        g["sold"] += sold
        g["h"] += hours
    lines = []
    for key, g in sorted(groups.items(), key=lambda kv: kv[1]["ts"]):
        lines.append([key, min(g["min"]) if g["min"] else None,
                      round(statistics.mean(g["med"])) if g["med"] else None,
                      round(statistics.mean(g["qty"])) if g["qty"] else None,
                      round(statistics.mean(g["lst"])) if g["lst"] else None,
                      g["sold"] if g["h"] else None])
    priced = [(g["ts"], min(g["min"])) for g in groups.values() if g["min"]]
    priced.sort()
    out: dict[str, Any] = {
        "id": item_id, "nom": row["name"], "hotel": "neutre" if neutral else "principal",
        "periode_jours": days, "pas": "heure" if hourly else "jour",
    }
    if not priced:
        out["note"] = "Aucun relevé de prix sur la période (objet absent de l'HdV)."
        return out
    lows = [p for _, p in priced]
    current = (db.ah_neutral(item_id) if neutral else row)
    current_low = current["min_price"] if current is not None else None
    avg = round(statistics.mean(lows))
    low_at = min(priced, key=lambda p: p[1])
    high_at = max(priced, key=lambda p: p[1])
    third = max(1, len(lows) // 3)
    first_avg, last_avg = statistics.mean(lows[:third]), statistics.mean(lows[-third:])
    qty = [ln[3] for ln in lines if ln[3] is not None]
    qthird = max(1, len(qty) // 3)
    sold = [ln[5] for ln in lines if ln[5] is not None]
    out["resume"] = {k: v for k, v in {
        "prix_actuel": _money(current_low), "prix_actuel_pc": current_low,
        "moyenne": _money(avg), "moyenne_pc": avg,
        "ecart_actuel_vs_moyenne_pct": _pct(current_low, avg),
        "plus_bas": f"{_money(low_at[1])} le {bucket(low_at[0])}",
        "plus_haut": f"{_money(high_at[1])} le {bucket(high_at[0])}",
        "evolution_debut_fin_pct": _pct(last_avg, first_avg),
        "pente_par_semaine_pct": _slope_pct([(ts / 86400, p) for ts, p in priced]),
        "volatilite_pct": round(statistics.pstdev(lows) / avg * 100) if avg else None,
        "stock_evolution_pct": _pct(statistics.mean(qty[-qthird:]), statistics.mean(qty[:qthird])) if qty else None,
        "ventes_estimees_total": sum(sold) if sold else None,
        "ventes_estimees_par_jour": round(sum(sold) / days, 1) if sold else None,
    }.items() if v is not None}
    # Jour de la semaine (≥ 14 jours de données journalières) : prix le plus bas moyen comparé à la moyenne.
    if not hourly and days >= 14:
        by_day: dict[int, list[int]] = defaultdict(list)
        for ts, p in priced:
            by_day[datetime.fromtimestamp(ts, ctx.tz).weekday()].append(p)
        if len(by_day) == 7:
            out["par_jour_de_semaine_pct"] = {WEEKDAYS[d]: _pct(statistics.mean(v), avg) for d, v in sorted(by_day.items())}
    profile = _hour_profile(ctx, item_id, neutral)
    if profile:
        out["par_heure_de_la_journee_7j"] = profile
    out["colonnes"] = ["periode", "plus_bas_pc", "median_pc", "quantite", "annonces", "ventes_estimees"]
    out["lignes"] = lines
    return out


def price_history(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    ids = args.get("objets_ids")
    if isinstance(ids, (int, str)):
        ids = [ids]
    if not isinstance(ids, list) or not ids:
        raise ToolError("Paramètre « objets_ids » manquant : liste d'identifiants (voir chercher_objet).")
    try:
        ids = list(dict.fromkeys(int(i) for i in ids))
    except (TypeError, ValueError):
        raise ToolError("Paramètre « objets_ids » : identifiants numériques attendus.") from None
    if len(ids) > 6:
        raise ToolError("Au plus 6 objets à la fois.")
    days = _int(args, "jours", 30, 1, 90)
    hotel = normalize(_text(args, "hotel", required=False) or "principal")
    if hotel not in ("principal", "neutre"):
        raise ToolError("Paramètre « hotel » : « principal » ou « neutre ».")
    neutral = hotel == "neutre"
    step = normalize(_text(args, "pas", required=False) or "auto")
    if step not in ("auto", "heure", "jour"):
        raise ToolError("Paramètre « pas » : « auto », « heure » ou « jour ».")
    if step == "heure" and days > HOURLY_DAYS:
        raise ToolError(f"Pas « heure » : {HOURLY_DAYS} jours au plus (le site ne garde l'heure que {HOURLY_DAYS} "
                        "jours, puis un relevé par jour).")
    hourly = step == "heure" or (step == "auto" and days <= 2)
    return {
        "releve": _when(ctx, ctx.db.ah_neutral_snapshot_time() if neutral else ctx.db.ah_snapshot_time()),
        "objets": [_item_history(ctx, i, days, neutral, hourly) for i in ids],
        "note": "Une ligne par heure (pas « heure », jusqu'à 7 jours ; par défaut pour 2 jours ou moins) ou par jour : "
                "plus bas prix de la période, moyenne des médianes, quantité et annonces en vente (moyennes), ventes "
                "estimées (hôtel principal seulement). Le site garde un relevé par heure 7 jours, puis un par jour, 90 "
                "jours au plus. Les « _pct » comparent à la moyenne de la période ; pente_par_semaine_pct : tendance "
                "linéaire. par_heure_de_la_journee_7j : chaque heure de la journée moyennée sur les 7 derniers jours "
                "(prix, ventes par heure, stock), pour voir quand ça se vend et quand c'est moins cher.",
    }


def _rep_text(r: dict[str, Any]) -> str:
    """« Honoré 1200/12000 » (rang et progression dans le rang, lus dans l'armurerie)."""
    tier = r.get("tier")
    rank = REPUTATION_TIERS[tier][0] if isinstance(tier, int) and 0 <= tier < 8 else (r.get("rank") or "?")
    if isinstance(r.get("value"), int) and isinstance(r.get("max"), int) and tier != 7:
        return f"{rank} {r['value']}/{r['max']}"
    return rank


def my_characters(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    out = []
    for c in ctx.db.get_characters(ctx.user_id):
        meta, items = ctx.db.game_inventory(c.id)
        out.append({k: v for k, v in {
            "nom": c.name, "classe": c.wow_class, "race": c.race, "niveau": c.level,
            "metiers": {profession_label(p): s for p, s in sorted(c.professions.items())},
            "argent": _money(meta["money"]) if meta and meta["money"] is not None else None,
            "objets_vus_par_l_addon": len(items) if meta else None,
            "addon": _when(ctx, meta["updated_at"]) if meta else None,
            "reputations": {r["name"]: _rep_text(r) for r in c.reputations or [] if r.get("name")} or None,
        }.items() if v is not None})
    return {"persos": out, "note": None if out else "Aucun perso déclaré sur le site (page Mes persos)."}


def inventory(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    character = _my_character(ctx, _text(args, "perso"))
    limit = _int(args, "limite", 25, 1, MAX_LIST)
    meta, items = ctx.db.game_inventory(character.id)
    if meta is None:
        raise ToolError(f"Rien reçu de l'addon pour {character.name} : installe l'addon et le client WoW Planner.")
    rows = ctx.db.ah_items_map(set(items))
    sold = ctx.db.ah_sold_since(list(items), ctx.now - 86400)
    lines = []
    for item_id, qty in items.items():
        row = rows.get(item_id)
        if row is None:
            lines.append({"id": item_id, "quantite": qty, "note": "objet inconnu du catalogue"})
            continue
        unit = raw_unit(row)
        line = _item_line(ctx, row, sold.get(item_id, 0))
        line.update(quantite=qty, valeur_totale=_money(unit * qty), valeur_totale_pc=unit * qty)
        lines.append(line)
    lines.sort(key=lambda x: -(x.get("valeur_totale_pc") or 0))
    total = sum(x.get("valeur_totale_pc") or 0 for x in lines)
    return {
        "perso": character.name, "addon": _when(ctx, meta["updated_at"]),
        "banque": _when(ctx, meta["bank_at"]) if meta["bank_at"] else "jamais ouverte avec l'addon",
        "argent": _money(meta["money"]) if meta["money"] is not None else None,
        "releve_hdv": _when(ctx, ctx.db.ah_snapshot_time()),
        "valeur_totale_des_objets": _money(total),
        "objets": lines[:limit], "objets_non_montres": max(0, len(lines) - limit),
        "note": "valeur_totale : meilleure vente à l'unité (HdV net de commission ou marchand) × quantité.",
    }


def _profession_key(name: str) -> str | None:
    wanted = normalize(name)
    for key, (label, _) in PROFESSIONS.items():
        if wanted in (normalize(key), normalize(label)):
            return key
    return None


def professions_profit(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    character = _my_character(ctx, _text(args, "perso"))
    only = _text(args, "metier", required=False)
    key_only = _profession_key(only) if only else None
    if only and key_only is None:
        raise ToolError(f"Métier « {only} » inconnu ({', '.join(label for label, _ in PROFESSIONS.values())}).")
    limit = _int(args, "limite", 12, 1, 25)
    db = ctx.db
    known = db.character_recipe_ids(character.id)
    out = []
    for key, skill in sorted(character.professions.items()):
        if key_only and key != key_only:
            continue
        entry: dict[str, Any] = {"metier": profession_label(key), "niveau": skill}
        if key in GATHERING:
            subclass, skills, label = GATHERING[key]
            rows = [r for r, required, ok in gathering_rows(db.ah_tradeskill_on_sale(subclass), skills, skill) if ok]
            sold = db.ah_sold_since([r["item_id"] for r in rows], ctx.now - 86400)
            entry["recolte"] = [
                {**_item_line(ctx, r, sold.get(r["item_id"], 0)), "niveau_requis": skills.get(r["item_id"])}
                for r in rows[:limit]
            ]
        recipes = [r for r in db.guild_recipes(ctx.guild_id, key) if r.id in known] if ctx.guild_id else []
        if recipes:
            ids = {r.crafted_item_id for r in recipes if r.crafted_item_id}
            ids |= {x[2] for r in recipes for x in r.reagents or [] if x[2]}
            results, _ = recipe_profits(recipes, db.ah_items_map(ids))
            sold = db.ah_sold_since([r.product_id for r in results], ctx.now - 86400)
            entry["fabrication"] = [{k: v for k, v in {
                "recette": r.name, "objet_id": r.product_id, "vente_hdv_nette": _money(r.revenue),
                "cout_composants": _money(r.cost), "benefice": _money(r.profit), "benefice_pc": r.profit,
                "marge_pct": round(r.margin) if r.margin is not None else None,
                "composants_sans_prix": r.missing or None, "revente_marchand": _money(r.vendor_value),
                "en_vente": r.available, "ventes_24h": sold.get(r.product_id, 0),
                "composants": [f"{x.quantity}× {x.name}" + (f" ({_money(x.total)}, {x.source})" if x.total else "")
                               for x in r.reagents],
            }.items() if v is not None} for r in results[:limit]]
        out.append(entry)
    return {"perso": character.name, "releve_hdv": _when(ctx, db.ah_snapshot_time()), "metiers": out,
            "note": "Fabrication : recettes connues du perso, la plus rentable d'abord (vente au prix le plus bas, "
                    "commission déduite, moins les composants au prix de l'HdV ou du marchand). Récolte : ressources "
                    "récoltables à son niveau, la plus chère d'abord."}


def dungeon_loot(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    wanted = normalize(_text(args, "donjon"))
    group = next((g for g in GROUPS if normalize(g.name) == wanted), None) or next(
        (g for g in GROUPS if wanted in normalize(g.name)), None)
    if group is None:
        raise ToolError("Donjon inconnu. Donjons : " + ", ".join(g.name for g in GROUPS))
    loot = merge_loot(ctx.db.boss_loot_by_source(), wiki_loot()).get(group.name, {})
    ids = {i for entry in loot.values() for kind in ("c", "w", "j") for i in entry.get(kind, [])}
    rows = ctx.db.ah_items_map(ids)
    sold = ctx.db.ah_sold_since(list(ids), ctx.now - 86400)
    labels = {"c": "vu en jeu par la guilde", "w": "d'après warcraft.wiki.gg", "j": "d'après le journal du jeu actuel"}
    bosses = []
    for boss, entry in loot.items():
        items = []
        for kind in ("c", "w", "j"):
            for item_id in entry.get(kind, []):
                row = rows.get(item_id)
                line = _item_line(ctx, row, sold.get(item_id, 0)) if row is not None else {"id": item_id}
                line["source"] = labels[kind]
                items.append(line)
        bosses.append({"boss": boss, "butin": items})
    return {
        "donjon": group.name, "niveaux": f"{group.low}-{group.high}", "raid": group.raid,
        "releve_hdv": _when(ctx, ctx.db.ah_snapshot_time()), "boss": bosses,
        "note": "Butin « d'après » le wiki ou le journal : à confirmer en jeu. La plupart des objets de boss sont liés "
                "quand ramassés : sans prix HdV, ils ne se revendent qu'au marchand.",
    }


def _schema(properties: dict[str, Any] | None = None, required: list[str] | None = None) -> dict[str, Any]:
    return {"type": "object", "properties": properties or {}, "required": required or [], "additionalProperties": False}


PERSO = {"type": "string", "description": "Nom du perso du joueur (voir mes_persos)."}
TOOLS: list[Tool] = [
    Tool("etat_du_site", "État des données",
         "Date du dernier relevé de l'hôtel des ventes et des données de jeu de tes persos (addon). À appeler pour "
         "savoir de quand datent les prix.", _schema(), site_status),
    Tool("chercher_objet", "Chercher un objet",
         "Cherche des objets par leur nom (français, un bout suffit, sans accents) : identifiant, prix le plus bas à "
         "l'HdV, prix marchand, quantité en vente, ventes estimées sur 24 h.",
         _schema({"nom": {"type": "string", "description": "Nom ou bout de nom, ex. « étoffe de soie »."},
                  "limite": {"type": "integer", "minimum": 1, "maximum": 25}}, ["nom"]), search_item),
    Tool("prix_objet", "Prix et tendance d'un objet",
         "Prix d'un objet à l'HdV (le plus bas, médian, net de commission), il y a 24 h, plus bas / plus haut / "
         "moyenne sur 7 jours, ventes estimées sur 24 h et 7 jours, prix marchand et meilleure façon de le vendre.",
         _schema({"objet_id": {"type": "integer", "description": "Identifiant (voir chercher_objet)."}}, ["objet_id"]),
         item_price),
    Tool("historique_prix", "Historique des prix",
         "Historique de l'HdV pour 1 à 6 objets, jusqu'à 90 jours : série (plus bas prix, médiane, quantité en vente, "
         "annonces, ventes estimées) par heure ou par jour, et un résumé (moyenne, plus bas / plus haut et leur date, "
         "évolution, pente par semaine, volatilité, évolution du stock, prix selon le jour de la semaine) et, heure "
         "par heure de la journée sur les 7 derniers jours, prix, ventes et stock moyens. "
         "Pour discuter de l'évolution du cours d'un composant et du bon moment pour acheter ou vendre.",
         _schema({"objets_ids": {"type": "array", "items": {"type": "integer"}, "minItems": 1, "maxItems": 6,
                                 "description": "Identifiants des objets (voir chercher_objet)."},
                  "jours": {"type": "integer", "minimum": 1, "maximum": 90,
                            "description": "Période en jours (30 par défaut)."},
                  "pas": {"type": "string", "enum": ["auto", "heure", "jour"],
                          "description": "Un point par heure (7 jours au plus) ou par jour ; auto (défaut) : par "
                                         "heure jusqu'à 2 jours, par jour au-delà."},
                  "hotel": {"type": "string", "enum": ["principal", "neutre"],
                            "description": "Hôtel des ventes : principal (défaut) ou neutre (Baie-du-Butin)."}},
                 ["objets_ids"]), price_history),
    Tool("mes_persos", "Mes persos",
         "Les persos du joueur : classe, race, niveau, métiers et leur niveau, réputations (rang et progression), argent "
         "et date des données de l'addon.",
         _schema(), my_characters),
    Tool("inventaire", "Inventaire d'un perso",
         "Sacs et banque d'un perso du joueur (vus par l'addon), les objets les plus précieux d'abord : quantité, "
         "prix HdV, prix marchand, meilleure vente et valeur totale.",
         _schema({"perso": PERSO, "limite": {"type": "integer", "minimum": 1, "maximum": MAX_LIST}}, ["perso"]),
         inventory),
    Tool("metiers_rentables", "Rentabilité des métiers",
         "Pour un perso du joueur : ses recettes les plus rentables (bénéfice face au coût des composants) et, pour "
         "la récolte, les ressources de son niveau les plus chères à l'HdV, avec les ventes estimées.",
         _schema({"perso": PERSO, "metier": {"type": "string", "description": "Optionnel : un seul métier."},
                  "limite": {"type": "integer", "minimum": 1, "maximum": 25}}, ["perso"]), professions_profit),
    Tool("butin_donjon", "Butin des boss d'un donjon",
         "Butin des boss d'un donjon ou raid (vu en jeu par la guilde, ou d'après le wiki / le journal du jeu actuel) "
         "avec le prix HdV des objets qui se vendent : pour choisir quoi farmer.",
         _schema({"donjon": {"type": "string", "description": "Nom du donjon, ex. « Profondeurs de Rochenoire »."}},
                 ["donjon"]), dungeon_loot),
]
TOOLS_BY_NAME = {t.name: t for t in TOOLS}


def call(ctx: Context, name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Exécute un outil. ToolError pour une erreur à montrer à l'IA ; KeyError si l'outil n'existe pas."""
    tool = TOOLS_BY_NAME[name]
    if not isinstance(args, dict):
        raise ToolError("Paramètres invalides.")
    return tool.run(ctx, args)


def plain(value: Any) -> Any:
    """Retire les champs vides des réponses (moins de tokens pour l'IA)."""
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items() if v is not None and v != [] and v != {}}
    if isinstance(value, list):
        return [plain(v) for v in value]
    return value
