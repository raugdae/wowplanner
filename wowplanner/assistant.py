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
from typing import Any, Awaitable, Callable

from .auctions import money_text
from .db import Character, Database
from .gamedata import PROFESSIONS, REPUTATION_TIERS, profession_label
from . import gearcompare, proficiency
from .gear import PRIORITIES, SLOT_LABELS, TOKENS, detect_spec, spec_view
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
- Pour les analyses croisées : prix_objet dit aussi où l'objet sert (recettes de la guilde, commissions et caisses
  du commerce, hôtel neutre) ; commerce_marchand, recettes_guilde, ecarts_hdv, objets_par_type, tendances_marche et
  recolte couvrent le reste. N'hésite pas à enchaîner plusieurs outils.
- Pour parler de l'évolution d'un cours, utilise historique_prix (jusqu'à 90 jours) : appuie-toi sur les chiffres
  (tendance, creux et pics, jours de la semaine, stock en vente, ventes) et présente toute projection comme une
  hypothèse, pas une certitude.
- fiche_perso donne les caractéristiques, l'équipement, les talents et les sorts d'un perso : utile pour conseiller
  équipement, talents ou rotation.
- Pour trier le butin d'équipement (garder, équiper, échanger au groupe, vendre), utilise inventaire avec categorie
  « equipement » : stats lues en jeu et écart brut avec la pièce portée. Juge toi-même avec la spé et ses priorités
  (fiche_perso) ; ne te fie pas au niveau d'objet seul. Rappelle la fin d'échange quand une pièce est encore échangeable.
- recolte donne le butin moyen par récolte depuis le dernier patch par défaut : dis toujours la période et le nombre de
  récoltes (champ « periode ») et signale les moyennes peu fiables. Pour comparer les tournées du joueur (zone, durée,
  po/h), utilise sessions_farm ; préfère les po/h de la zone (valeur totale / durée totale) à une session isolée.
- hauts_faits donne l'état des hauts faits (critères manquants, les plus avancés d'abord) ; exploration donne les
  sous-zones à découvrir d'un perso et un itinéraire : suis l'ordre proposé, rappelle les sous-zones trop hautes pour
  son niveau et précise que l'état date de la dernière synchro avec l'armurerie.
- relire_armurerie relit un perso dans l'armurerie tout de suite (au plus toutes les 10 min) : propose-le quand des
  données de l'armurerie semblent en retard, en rappelant que Blizzard ne la met à jour qu'après une déconnexion.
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
    # Outil qui agit (relire_armurerie) : exécuté par call_async avec la fonction du bot qui relit l'armurerie.
    run_async: Callable[[Context, dict[str, Any], Any], Awaitable[dict[str, Any]]] | None = None

    def definition(self) -> dict[str, Any]:
        return {
            "name": self.name, "title": self.title, "description": self.description, "inputSchema": self.schema,
            "annotations": {"title": self.title, "readOnlyHint": self.run_async is None,
                            "openWorldHint": self.run_async is not None},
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
        "nom_anglais": row["name_en"] if "name_en" in row.keys() and row["name_en"] != row["name"] else None,
        "qualite": row["quality"] if "quality" in row.keys() else None,
        "prix_hdv": _money(row["min_price"]), "prix_hdv_pc": row["min_price"],
        "net_hdv": _money(_net(row)), "marchand": _money(row["sell_price"] or None),
        "en_vente": row["quantity"], "meilleure_vente": best_channel(row),
    }
    if sold24 is not None:
        line["ventes_24h"] = sold24
    return {k: v for k, v in line.items() if v is not None}


# ============================================================ outils


def _unnamed(db: Any) -> dict[str, Any] | int:
    """Objets en vente que ni Blizzard ni l'addon n'ont encore nommés (fiche provisoire « Objet <numéro> »)."""
    count, examples = db.ah_unnamed_on_sale()
    if not count:
        return 0
    return {"nombre": count, "exemples": examples,
            "note": "Trouvables par leur numéro ; nommés dès qu'un relevé de l'HdV fait en jeu (addon 1.18 et plus) "
                    "arrive sur le site."}


def site_status(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    db = ctx.db
    mine = []
    for c in db.get_characters(ctx.user_id):
        meta, items = db.game_inventory(c.id)
        mine.append({"perso": c.name, "addon": _when(ctx, meta["updated_at"]) if meta else None,
                     "banque": _when(ctx, meta["bank_at"]) if meta else None})
    def setting(key: str) -> int | None:
        value = db.get_setting(key)
        return int(value) if value and value.isdigit() else None

    return {
        "hdv": {"numero": ctx.house or None, "releve": _when(ctx, db.ah_snapshot_time()),
                "donnees_blizzard": _when(ctx, setting("ah_data_stamp")),
                "derniere_verification": _when(ctx, setting("ah_checked_at")),
                "frequence": "Blizzard publie de nouvelles données environ une fois par heure ; le site vérifie toutes "
                             "les 20 minutes, donc un relevé arrive jusqu'à 20 min après sa publication. « releve » "
                             "est rangé à l'heure pile (données de 12:14 : relevé de 12:00) ; donnees_blizzard donne "
                             "l'heure exacte.",
                "objets_en_vente": db.conn.execute("SELECT COUNT(*) FROM ah_latest").fetchone()[0],
                "objets_sans_nom": _unnamed(db)},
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
        "note": None if rows else "Aucun objet de ce nom ou de ce numéro dans le catalogue du site.",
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
    result.update(_item_links(ctx, item_id))
    return {k: v for k, v in result.items() if v is not None}


def _item_links(ctx: Context, item_id: int) -> dict[str, Any]:
    """Ce que le site sait d'autre sur un objet : hôtel neutre, relevé en jeu, recettes de la guilde, commerce."""
    from . import commerce

    db = ctx.db
    out: dict[str, Any] = {}
    neutral = db.ah_neutral(item_id)
    if neutral is not None:
        out["hdv_neutre"] = {"prix_le_plus_bas": _money(neutral["min_price"]), "quantite": neutral["quantity"],
                             "releve": _when(ctx, neutral["ts"])}
    ingame = db.ah_ingame(item_id)
    if ingame:
        out["vu_en_jeu_par_l_addon"] = {("neutre" if h == "neutral" else "principal"): {
            "prix_le_plus_bas": _money(r["min_price"]), "quantite": r["quantity"], "releve": _when(ctx, r["ts"])}
            for h, r in ingame.items()}
    if ctx.guild_id is not None:
        recipes = db.guild_recipes(ctx.guild_id)
        makers = [r for r in recipes if r.crafted_item_id == item_id]
        uses = [r for r in recipes if any(x[2] == item_id for x in r.reagents or [])]
        if makers:
            out["fabrique_par_la_guilde"] = [{"recette": r.name, "fabricants": r.crafters,
                                              "composants": [f"{q}× {n}" for q, n, _ in r.reagents or []]}
                                             for r in makers]
        if uses:
            out["composant_de"] = sorted({r.name for r in uses})[:20]
    writs = [w for w in db.commerce_writs() if w.get("target_id") == item_id]
    crates = [c for c in commerce.CRATES if any(i == item_id for _, i in c.options)]
    if writs or crates or item_id in {c.id for c in commerce.CRATES} or item_id in commerce.SEALED_WRITS:
        out["commerce_marchand"] = {k: v for k, v in {
            "demande_par_commissions": [f"{w['name']} ({w.get('rank')}, {w.get('target_qty') or 1} demandé(s))"
                                        for w in writs] or None,
            "lot_de_caisses": [f"{c.name} : {next(q for q, i in c.options if i == item_id)} pour {c.favor} Faveurs"
                               for c in crates] or None,
        }.items() if v is not None} or "objet du commerce (voir commerce_marchand)"
    return out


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


# Caractéristiques de l'armurerie (gear.parse_stats) : libellé, et « % » pour les pourcentages.
STAT_LABELS = {
    "health": ("Points de vie", ""), "power": ("Ressource", ""), "strength": ("Force", ""),
    "agility": ("Agilité", ""), "stamina": ("Endurance", ""), "intellect": ("Intelligence", ""),
    "spirit": ("Esprit", ""), "armor": ("Armure", ""), "attack_power": ("Puissance d'attaque", ""),
    "ranged_attack_power": ("Puissance d'attaque à distance", ""), "spell_power": ("Puissance des sorts", ""),
    "spell_healing": ("Puissance des soins", ""), "melee_crit": ("Critique (mêlée)", "%"),
    "spell_crit": ("Critique (sorts)", "%"), "ranged_crit": ("Critique (distance)", "%"),
    "melee_hit": ("Toucher (mêlée)", "%"), "spell_hit": ("Toucher (sorts)", "%"),
    "ranged_hit": ("Toucher (distance)", "%"), "melee_haste": ("Hâte (mêlée)", "%"),
    "spell_haste": ("Hâte (sorts)", "%"), "ranged_haste": ("Hâte (distance)", "%"), "dodge": ("Esquive", "%"),
    "parry": ("Parade", "%"), "block": ("Blocage", "%"), "defense": ("Défense", ""),
    "mana_regen": ("Mana / 5 s (hors combat)", ""), "mana_regen_combat": ("Mana / 5 s (en combat)", ""),
    "expertise": ("Expertise", ""), "main_hand_dps": ("DPS de l'arme (main droite)", ""),
}
SHEET_PARTS = ("stats", "equipement", "talents", "sorts")


def character_sheet(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    character = _my_character(ctx, _text(args, "perso"))
    wanted = args.get("partie") or "tout"
    if wanted != "tout" and wanted not in SHEET_PARTS:
        raise ToolError("partie : tout, " + ", ".join(SHEET_PARTS) + ".")
    parts = SHEET_PARTS if wanted == "tout" else (wanted,)
    c = character
    out: dict[str, Any] = {"perso": c.name, "classe": c.wow_class, "race": c.race, "niveau": c.level,
                           "armurerie": _when(ctx, c.armory_synced_at) or "jamais synchronisé avec l'armurerie"}
    spec = detect_spec(c.talents, c.preferred_role, c.equipment)
    if spec in PRIORITIES:
        name, _, tokens = PRIORITIES[spec]
        view = spec_view(spec, c.stats)
        out["specialisation"] = {
            "nom": name, "priorites_de_stats": [TOKENS[t][0] for t in tokens if t in TOKENS],
            "toucher_au_cap": bool(view.get("capped")),
        }
    if "stats" in parts:
        stats = c.stats or {}
        out["caracteristiques"] = {
            label + (f" ({stats['power_name']})" if key == "power" and stats.get("power_name") else ""):
                (f"{stats[key]:.2f} %" if unit else (int(stats[key]) if float(stats[key]).is_integer() else stats[key]))
            for key, (label, unit) in STAT_LABELS.items() if isinstance(stats.get(key), (int, float))
        } or None
    if "equipement" in parts:
        out["equipement"] = [{
            "emplacement": SLOT_LABELS.get(i.get("slot"), i.get("slot")), "objet": i.get("name"), "id": i.get("id"),
            "niveau_objet": i.get("ilvl"), "qualite": i.get("quality"),
            "effets": [text for kind, text in i.get("lines") or [] if kind in ("stat", "effect", "enchant", "set",
                                                                              "weapon", "armor")] or None,
        } for i in c.equipment or []] or None
    if "talents" in parts:
        groups = []
        for g in c.talents or []:
            specs = [{"arbre": s.get("name"), "points": s.get("points") or 0,
                      "talents": [{"nom": t[1], "rang": t[2], "effet": t[3]} for t in s.get("talents") or []
                                  if len(t) >= 4 and t[2]] or None}
                     for s in g.get("specs") or []]
            groups.append({"actif": bool(g.get("active")), "arbres": specs})
        out["talents"] = groups or None
    if "sorts" in parts:
        book = ctx.db.game_spellbook(c.id)
        if book is None:
            out["sorts"] = "pas encore lus : addon 1.16 ou plus et client WoW Planner 1.12 ou plus, puis connexion."
        else:
            read_at, tabs = book
            texts = ctx.db.spell_descriptions({s[0] for t in tabs for s in t.get("spells") or []})
            out["sorts_lus_en_jeu"] = _when(ctx, read_at)
            out["sorts"] = [{"onglet": t.get("name"), "sorts": [
                {"nom": s[1], "rang": s[2], "passif": True if s[3] else None, "id": s[0],
                 "effet": texts[s[0]][0] if s[0] in texts else None}
                for s in t.get("spells") or []]} for t in tabs]
    out["note"] = ("Caractéristiques, équipement et talents : armurerie Blizzard (date dans « armurerie ») ; "
                   "sorts : grimoire lu en jeu par l'addon (un rang par sort, le plus haut). "
                   "priorites_de_stats : ordre indicatif pour la spé détectée.")
    return out


# Catégories du filtre de l'outil inventaire : classe d'objet du catalogue (Blizzard) ou de l'addon.
INVENTORY_CATEGORIES = {"equipement": (2, 4), "consommables": (0,), "artisanat": (7,), "recettes": (9,),
                        "quetes": (12,), "autres": None}


def _item_class(row: Any, piece: dict[str, Any] | None) -> int | None:
    if piece and isinstance(piece.get("class"), int):
        return piece["class"]
    return row["class_id"] if row is not None and "class_id" in row.keys() else None


def _worn_pieces(ctx: Context, character: Character, gear: tuple | None) -> tuple[dict[str, Any], str]:
    """Pièces portées par emplacement de la fiche → (nom, (stats, effets)) ; lues en jeu par l'addon si on les a,
    sinon celles de l'armurerie. Renvoie aussi la source."""
    if gear and gear[2].get("worn"):
        worn = {}
        for p in gear[2]["worn"]:
            slot = gearcompare.WORN_SLOTS.get(p.get("worn_slot") or 0)
            if slot:
                worn[slot] = (p.get("name") or f"objet n° {p['id']}", gearcompare.piece_stats(p.get("lines") or [],
                                                                                                p.get("stats")))
        return worn, f"lu en jeu par l'addon ({_when(ctx, gear[0])['date']})"
    worn = {}
    for i in character.equipment or []:
        lines = [text for kind, text in i.get("lines") or [] if kind in ("stat", "effect", "enchant", "weapon",
                                                                         "armor")]
        worn[i.get("slot")] = (i.get("name"), gearcompare.piece_stats(lines))
    when = _when(ctx, character.armory_synced_at)
    return worn, f"armurerie Blizzard ({when['date']})" if when else "inconnu (ni addon ni armurerie)"


def _gear_line(ctx: Context, character: Character, piece: dict[str, Any], where: str, row: Any,
               worn: dict[str, Any]) -> dict[str, Any]:
    """Une pièce d'équipement des sacs ou de la banque, avec l'écart brut face à la pièce portée."""
    slot_type = piece.get("slot")
    kind_item = {"class": piece.get("class"), "subclass": piece.get("subclass"), "slot": slot_type,
                 "req_level": piece.get("req_level")}
    kind = proficiency.item_kind(kind_item)
    usable_from = proficiency.usable_from(character.wow_class, kind_item)
    if kind is None and slot_type in proficiency.EQUIP_SLOTS:  # bijou, cou, dos… : portables par tous
        usable_from = max(1, piece.get("req_level") or 1)
    quality = piece.get("quality")
    stats = gearcompare.piece_stats(piece.get("lines") or [], piece.get("stats"))
    until = piece.get("trade_until")
    line: dict[str, Any] = {
        "nom": piece.get("name") or (row["name"] if row is not None and row["name"] else f"objet n° {piece['id']}"),
        "id": piece["id"], "ou": where,
        "qualite": gearcompare.QUALITIES[quality] if isinstance(quality, int) and quality < len(gearcompare.QUALITIES)
        else None,
        "emplacement": gearcompare.SLOT_TYPE_LABELS.get(slot_type or "", slot_type),
        "type": proficiency.kind_label(kind) if kind else None,
        "niveau_requis": piece.get("req_level"), "niveau_objet": piece.get("ilvl"),
        "effets": gearcompare.shown_lines(piece.get("lines") or []) or None,
        "liee": bool(piece.get("bound")),
        "echangeable_jusqua": _when(ctx, until)["date"] if until and until > ctx.now else None,
        "portable": usable_from is not None and (not character.level or usable_from <= character.level),
    }
    if usable_from is None:
        line["portable_note"] = f"un {character.wow_class} ne peut pas porter ce type d'objet"
    elif character.level and usable_from > character.level:
        line["portable_note"] = f"à partir du niveau {usable_from}"
    if row is not None and row["min_price"] and not piece.get("bound"):
        line.update(prix_hdv=_money(row["min_price"]), net_hdv=_money(_net(row)), en_vente=row["quantity"])
    vendor = piece.get("vendor") or (row["sell_price"] if row is not None else None)
    if vendor:
        line["marchand"] = _money(vendor)
    comparisons = []
    for slot in gearcompare.worn_slots(slot_type):
        if slot in worn:
            name, worn_stats = worn[slot]
            comparisons.append({"face_a": name, "emplacement": gearcompare.slot_label(slot),
                                **gearcompare.compare(stats, worn_stats)})
        elif worn:
            comparisons.append({"face_a": None, "emplacement": gearcompare.slot_label(slot),
                                "note": "emplacement vide : tout est en plus"})
    line["comparaison"] = comparisons or None
    return {k: v for k, v in line.items() if v is not None}


def _gear_inventory(ctx: Context, character: Character, items: dict[int, int], gear: tuple | None,
                    rows: dict[int, Any]) -> tuple[list[dict[str, Any]], str]:
    worn, source = _worn_pieces(ctx, character, gear)
    lines = []
    seen: set[int] = set()
    data = gear[2] if gear else {}
    for where, key in (("sacs", "bags"), ("banque", "bank")):
        for piece in data.get(key) or []:
            seen.add(piece["id"])
            lines.append(_gear_line(ctx, character, piece, where, rows.get(piece["id"]), worn))
    # Pièces sans fiche de l'addon (addon plus ancien que 1.17) : ce que dit le catalogue.
    for item_id, qty in items.items():
        row = rows.get(item_id)
        if item_id in seen or row is None or row["class_id"] not in (2, 4):
            continue
        line = _item_line(ctx, row)
        line.update(quantite=qty, note="pas de fiche lue en jeu (addon 1.17 ou plus) : ni stats ni comparaison")
        lines.append(line)
    order = {s: i for i, s in enumerate(proficiency.SLOT_ORDER)}
    def rank(x: dict[str, Any]) -> tuple:
        slot_type = next((p.get("slot") for k in ("bags", "bank") for p in data.get(k) or [] if p["id"] == x["id"]),
                         None)
        first = (gearcompare.worn_slots(slot_type) or ("",))[0]
        return (x.get("ou") != "sacs", order.get(first, 99), x.get("nom") or "")
    lines.sort(key=rank)
    return lines, source


def inventory(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    character = _my_character(ctx, _text(args, "perso"))
    limit = _int(args, "limite", 25, 1, MAX_LIST)
    offset = _int(args, "decalage", 0, 0, 100_000)
    category = args.get("categorie") or "tout"
    if category != "tout" and category not in INVENTORY_CATEGORIES:
        raise ToolError("categorie : tout, " + ", ".join(INVENTORY_CATEGORIES) + ".")
    meta, items = ctx.db.game_inventory(character.id)
    if meta is None:
        raise ToolError(f"Rien reçu de l'addon pour {character.name} : installe l'addon et le client WoW Planner.")
    gear = ctx.db.game_gear(character.id)
    pieces = {p["id"]: p for k in ("worn", "bags", "bank") for p in (gear[2].get(k) or [] if gear else [])}
    rows = ctx.db.ah_items_map(set(items) | set(pieces))
    out: dict[str, Any] = {
        "perso": character.name, "addon": _when(ctx, meta["updated_at"]),
        "banque": _when(ctx, meta["bank_at"]) if meta["bank_at"] else "jamais ouverte avec l'addon",
        "argent": _money(meta["money"]) if meta["money"] is not None else None,
        "releve_hdv": _when(ctx, ctx.db.ah_snapshot_time()),
    }
    if category == "equipement":
        lines, source = _gear_inventory(ctx, character, items, gear, rows)
        out.update(categorie=category, equipement_porte=source)
        if gear is None:
            out["avertissement"] = ("Aucune fiche d'équipement reçue : il faut l'addon 1.17 et le client 1.13 (ou "
                                    "plus), puis se connecter en jeu (et ouvrir la banque pour ses pièces).")
        note = ("Pièces des sacs et de la banque. effets : stats et effets lus dans l'infobulle en jeu. comparaison : "
                "écart brut (pièce − pièce portée au même emplacement ; bagues et bijoux : face aux deux), sans "
                "dire laquelle est la meilleure : à juger avec la spé (fiche_perso, priorites_de_stats). portable : "
                "la classe peut-elle la porter à son niveau. prix_hdv seulement si la pièce n'est pas liée.")
    else:
        sold = ctx.db.ah_sold_since(list(items), ctx.now - 86400)
        wanted = INVENTORY_CATEGORIES.get(category, ()) if category != "tout" else None
        known_classes = {c for v in INVENTORY_CATEGORIES.values() if v for c in v}
        lines = []
        for item_id, qty in items.items():
            row, piece = rows.get(item_id), pieces.get(item_id)
            if wanted is not None or category == "autres":
                cls = _item_class(row, piece)
                if category == "autres" and cls in known_classes:
                    continue
                if wanted and cls not in wanted:
                    continue
            if row is None:
                line = {"id": item_id, "quantite": qty, "note": "objet inconnu du catalogue"}
                if piece and piece.get("name"):
                    line = {"id": item_id, "nom": piece["name"], "quantite": qty,
                            "note": "absent du catalogue de l'HdV : nom lu en jeu"}
                    if piece.get("vendor"):
                        line.update(marchand=_money(piece["vendor"]),
                                    valeur_totale=_money(piece["vendor"] * qty), valeur_totale_pc=piece["vendor"] * qty)
                lines.append(line)
                continue
            unit = raw_unit(row)
            line = _item_line(ctx, row, sold.get(item_id, 0))
            if not row["name"] and piece and piece.get("name"):
                line["nom"] = piece["name"]
            line.update(quantite=qty, valeur_totale=_money(unit * qty), valeur_totale_pc=unit * qty)
            lines.append(line)
        lines.sort(key=lambda x: -(x.get("valeur_totale_pc") or 0))
        total = sum(x.get("valeur_totale_pc") or 0 for x in lines)
        out["valeur_totale_des_objets"] = _money(total)
        if category != "tout":
            out["categorie"] = category
        note = "valeur_totale : meilleure vente à l'unité (HdV net de commission ou marchand) × quantité."
    shown = lines[offset:offset + limit]
    rest = max(0, len(lines) - offset - len(shown))
    out.update(objets=shown, objets_non_montres=rest)
    if "decalage" in args or category != "tout":
        out["decalage"] = offset
        if rest:
            out["decalage_suivant"] = offset + len(shown)
    out["note"] = note
    return out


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


# ============================================================ outils du marché et de la guilde (analyses croisées)

# Taille de chaque palier de réputation (Détesté … Exalté), pour le reste à faire jusqu'à Exalté.
TIER_SIZES = (36000, 3000, 3000, 3000, 6000, 12000, 21000, 999)


def _rep_left(rep: dict[str, Any] | None) -> dict[str, Any] | None:
    """Palier actuel, progression et réputation restante jusqu'au palier suivant et jusqu'à Exalté."""
    if not rep:
        return None
    tier = rep.get("tier")
    if not isinstance(tier, int) or not 0 <= tier < 8:
        return {"rang": rep.get("rank") or "?"}
    value = rep.get("value") if isinstance(rep.get("value"), int) else 0
    top = rep.get("max") if isinstance(rep.get("max"), int) else TIER_SIZES[tier]
    if tier == 7:
        return {"rang": REPUTATION_TIERS[7][0], "reste_jusqu_a_exalte": 0}
    left = max(0, top - value)
    return {"rang": REPUTATION_TIERS[tier][0], "progression": f"{value}/{top}",
            "reste_palier_suivant": left, "palier_suivant": REPUTATION_TIERS[tier + 1][0],
            "reste_jusqu_a_exalte": left + sum(TIER_SIZES[tier + 1:7])}


def _guild_recipes_by_item(ctx: Context) -> dict[int, Any]:
    """Objet fabriqué → recette connue d'au moins un perso de la guilde (avec ses fabricants)."""
    out: dict[int, Any] = {}
    if ctx.guild_id is None:
        return out
    for r in ctx.db.guild_recipes(ctx.guild_id):
        if r.crafted_item_id and r.reagents and r.crafted_item_id not in out:
            out[r.crafted_item_id] = r
    return out


def _per_point(value: float | None) -> str | None:
    return None if value is None else _money(round(value))


def commerce_reputation(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    from . import commerce

    rank = normalize(_text(args, "rang", required=False))
    if rank and rank not in commerce.RANKS:
        raise ToolError("Paramètre « rang » : compagnon, expert ou artisan.")
    limit = _int(args, "limite", 15, 1, MAX_LIST)
    db = ctx.db
    writs = db.commerce_writs()
    recipes = _guild_recipes_by_item(ctx)
    items = db.ah_items_map(commerce.item_ids(writs, recipes))
    c = commerce.compute(writs, items, recipes)
    name = lambda i: (items[i]["name"] if i in items else f"objet {i}") if i else None  # noqa: E731

    ways = []
    for w in c.best_writs(5):
        ways.append({"voie": f"Commission : {w.name.split(':', 1)[-1].strip()} ({w.rank})", "reputation": w.rep,
                     "cout": _money(w.total), "po_par_point": _per_point(w.per_rep), "_k": w.per_rep,
                     "limite": "une fois par jour par commission"})
    if c.receipt_per_rep is not None and c.empty_crate is not None:
        ways.append({"voie": f"Faux reçu + caisse vide ({c.empty_crate.crate.name})", "reputation": commerce.RECEIPT_REP,
                     "cout": _money(c.receipt_total), "po_par_point": _per_point(c.receipt_per_rep),
                     "_k": c.receipt_per_rep, "limite": "à partir d'Amical, sans limite"})
    for r in ("compagnon", "expert", "artisan"):
        per = c.sealed_per_rep(r)
        if per is not None:
            ways.append({"voie": f"Commission scellée ({r}), coût moyen", "reputation": commerce.RANKS[r][1],
                         "cout": _money(round(c.sealed_total(r))), "po_par_point": _per_point(per), "_k": per,
                         "limite": "commission au hasard du rang"})
    ways.sort(key=lambda w: w.pop("_k"))

    writ_lines = []
    for w in c.writs:
        if rank and w.rank != rank:
            continue
        writ_lines.append({k: v for k, v in {
            "commission": w.name, "commission_id": w.item_id, "rang": w.rank, "reputation": w.rep,
            "prix_commission": _money(w.writ_price), "objet_demande": name(w.target_id), "objet_id": w.target_id,
            "quantite": w.target_qty, "quantite_relevee_en_jeu": w.qty_seen,
            "objet_achete_hdv": _money(w.target.buy), "objet_fabrique": _money(w.target.craft),
            "fabricants_guilde": w.target.crafters or None, "moins_cher": w.target.source,
            "cout_total": _money(w.total), "cout_total_pc": w.total, "po_par_point": _per_point(w.per_rep),
        }.items() if v is not None})
    writ_lines.sort(key=lambda x: (x.get("cout_total_pc") is None, (x.get("cout_total_pc") or 0) / x["reputation"]))

    crates = []
    for o in sorted(c.crates, key=lambda o: (o.per_favor is None, o.per_favor or 0)):
        if rank and o.crate.rank != rank:
            continue
        crates.append({k: v for k, v in {
            "caisse": o.crate.name, "caisse_id": o.crate.id, "rang": o.crate.rank, "niveau": o.crate.level,
            "faveurs": o.crate.favor, "caisse_vide": _money(o.price),
            "lots_possibles": [f"{q} × {name(i)}" for q, i in o.crate.options],
            "lot_le_moins_cher": f"{o.bundle[0]} × {name(o.bundle[1])} ({_money(o.bundle_cost)})" if o.bundle else None,
            "total": _money(o.total), "prix_par_faveur": _per_point(o.per_favor),
        }.items() if v is not None})

    mine = []
    for ch in db.get_characters(ctx.user_id):
        rep = commerce.standing(ch.reputations)
        mine.append({"perso": ch.name, "faction": commerce.FACTIONS.get(rep.get("id")) if rep else None,
                     "reputation": _rep_left(rep) or "pas encore (apparaît après la première remise)"})
    return {
        "releve_hdv": _when(ctx, db.ah_snapshot_time()),
        "tes_persos": mine,
        "voies_les_moins_cheres": ways[:limit],
        "faveur_marchande": {"prix": _per_point(c.favor),
                             "caisse_la_plus_rentable": c.favor_crate.crate.name if c.favor_crate else None},
        "commissions": writ_lines[:limit], "commissions_non_montrees": max(0, len(writ_lines) - limit),
        "caisses": crates[:limit],
        "regles": {
            "factions": "Administration commerciale d'Azeroth (Alliance), Transports logistiques Durotar (Horde)",
            "commissions": "Une quête par commission et par jour : compagnon 75, expert 125, artisan 200 de "
                           "réputation. Pas besoin du métier, l'objet demandé s'achète aussi. Les scellées donnent une "
                           "commission au hasard de leur rang.",
            "caisses": "Remplies d'un des lots, rendues contre des Faveurs marchandes (pas de réputation). Faveurs "
                       "par caisse : d'après les guides, à confirmer en jeu.",
            "faux_recu": f"{commerce.RECEIPT_FAVOR} Faveurs, à partir d'Amical : posé sur une caisse vide, "
                         f"{commerce.RECEIPT_REP} de réputation.",
            "plume_de_faussaire": "15 Faveurs (Honoré) : change une commission pour une autre du même rang.",
            "etiquette_d_envoi": f"Une seule fois : {commerce.LABEL_QUEST_REP} de réputation et "
                                 f"{commerce.LABEL_QUEST_FAVOR} Faveurs.",
            "paliers": "Neutre 3000, Amical 6000, Honoré 12000, Révéré 21000 points, puis Exalté.",
        },
        "note": "Coûts aux prix actuels de l'HdV (objet acheté, ou fabriqué par la guilde si moins cher). Pour "
                "l'évolution d'un prix (commission, objet, caisse), utilise historique_prix avec son identifiant.",
    }


def guild_recipes(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    if ctx.guild_id is None:
        raise ToolError("Serveur Discord de la guilde inconnu : recettes indisponibles.")
    wanted = normalize(_text(args, "recherche", required=False))
    only = _text(args, "metier", required=False)
    key_only = _profession_key(only) if only else None
    if only and key_only is None:
        raise ToolError(f"Métier « {only} » inconnu ({', '.join(label for label, _ in PROFESSIONS.values())}).")
    limit = _int(args, "limite", 15, 1, MAX_LIST)
    db = ctx.db
    found = []
    for key in PROFESSIONS:
        if key_only and key != key_only:
            continue
        for r in db.guild_recipes(ctx.guild_id, key):
            if wanted and wanted not in normalize(r.name) and not any(wanted in normalize(x[1]) for x in r.reagents or []):
                continue
            found.append((key, r))
    ids = {r.crafted_item_id for _, r in found if r.crafted_item_id}
    ids |= {x[2] for _, r in found for x in r.reagents or [] if x[2]}
    items = db.ah_items_map(ids)
    by_id = {r.id: (key, r) for key, r in found}
    results, _ = recipe_profits([r for _, r in found], items)
    sold = db.ah_sold_since([p.product_id for p in results], ctx.now - 86400)
    lines = []
    for p in results:
        key, r = by_id[p.recipe_id]
        lines.append({k: v for k, v in {
            "recette": p.name, "metier": profession_label(key), "objet_id": p.product_id,
            "fabricants": r.crafters, "vente_hdv_nette": _money(p.revenue), "cout_composants": _money(p.cost),
            "benefice": _money(p.profit), "benefice_pc": p.profit,
            "marge_pct": round(p.margin) if p.margin is not None else None,
            "composants_sans_prix": p.missing or None, "en_vente": p.available, "ventes_24h": sold.get(p.product_id, 0),
            "composants": [f"{x.quantity}× {x.name}" + (f" ({_money(x.total)}, {x.source})" if x.total else "")
                           for x in p.reagents],
        }.items() if v is not None})
    no_item = [r.name for _, r in found if not r.crafted_item_id]
    return {"releve_hdv": _when(ctx, db.ah_snapshot_time()), "recettes": lines[:limit],
            "recettes_non_montrees": max(0, len(lines) - limit),
            "sans_objet": no_item[:limit] or None,
            "note": "Recettes connues d'au moins un perso de la guilde, la plus rentable d'abord. « recherche » cherche "
                    "dans le nom de la recette et dans ses composants. sans_objet : enchantements et autres recettes "
                    "qui ne fabriquent rien à vendre."}


def house_gaps(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    from .auctions import FACTION_CUT, NEUTRAL_CUT

    direction = normalize(_text(args, "sens", required=False) or "acheter au neutre")
    if direction not in ("acheter au neutre", "acheter au principal"):
        raise ToolError("Paramètre « sens » : « acheter au neutre » ou « acheter au principal ».")
    buy_neutral = direction == "acheter au neutre"
    min_gain = _int(args, "gain_min_pc", 1000, 1, 10_000_000)
    limit = _int(args, "limite", 15, 1, MAX_LIST)
    rows = [r for r in ctx.db.ah_gaps(buy_neutral, (FACTION_CUT, NEUTRAL_CUT), min_gain, 500) if r["sell_quantity"] >= 3]
    return {
        "releve_principal": _when(ctx, ctx.db.ah_snapshot_time()),
        "releve_neutre": _when(ctx, ctx.db.ah_neutral_snapshot_time()),
        "sens": "acheter au neutre, revendre au principal" if buy_neutral else "acheter au principal, revendre au neutre",
        "objets": [{k: v for k, v in {
            "id": r["item_id"], "nom": r["name"], "type": r["subclass_name"] or r["class_name"],
            "achat": _money(r["buy_price"]), "en_vente_achat": r["buy_quantity"],
            "revente": _money(r["sell_price"]), "en_vente_revente": r["sell_quantity"],
            "gain_unitaire_net": _money(r["gain"]), "ventes_24h_principal": r["sold"],
        }.items() if v is not None} for r in rows[:limit]],
        "note": f"Au prix le plus bas de chaque côté, commission de l'hôtel où l'on revend déduite (principal "
                f"{FACTION_CUT:.0%}, neutre {NEUTRAL_CUT:.0%}). Seulement les objets avec au moins 3 en vente côté "
                "revente (sinon le prix est souvent une annonce isolée).",
    }


def item_types(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    wanted = normalize(_text(args, "type", required=False))
    sort = _text(args, "tri", required=False) or "prix"
    sorts = {"prix": "-prix", "prix_croissant": "prix", "quantite": "quantite", "annonces": "annonces", "nom": "nom"}
    if sort not in sorts:
        raise ToolError("Paramètre « tri » : " + ", ".join(sorts) + ".")
    limit = _int(args, "limite", 25, 1, MAX_LIST)
    classes = ctx.db.ah_classes()
    if not wanted:
        return {"types": [{"type": name, "sous_types": {s[1]: s[2] for s in subs}} for _, name, subs in classes],
                "note": "Nombre d'objets en vente par type et sous-type. Rappelle l'outil avec « type » (un type ou "
                        "un sous-type, ex. « Tissu », « Herbe », « Potion »)."}
    class_id = subclass_id = None
    label = None
    for cid, name, subs in classes:
        for sid, sname, _ in subs:
            if normalize(sname) == wanted:
                class_id, subclass_id, label = cid, sid, f"{name} · {sname}"
    if label is None:
        for cid, name, _ in classes:
            if normalize(name) == wanted:
                class_id, label = cid, name
    if label is None:
        raise ToolError(f"Type « {wanted} » inconnu : appelle objets_par_type sans paramètre pour la liste.")
    rows, total = ctx.db.ah_listing(class_id=class_id, subclass_id=subclass_id, sort=sorts[sort], limit=limit)
    sold = ctx.db.ah_sold_since([r["item_id"] for r in rows], ctx.now - 86400)
    lines = []
    for r in rows:
        line = _item_line(ctx, r, sold.get(r["item_id"], 0))
        line["tendance_24h_pct"] = (round((r["min_price"] - r["min_price_24h"]) / r["min_price_24h"] * 100)
                                    if r["min_price"] and r["min_price_24h"] else None)
        lines.append({k: v for k, v in line.items() if v is not None})
    return {"releve": _when(ctx, ctx.db.ah_snapshot_time()), "type": label, "objets_en_vente": total,
            "objets": lines, "objets_non_montres": max(0, total - len(lines))}


def market_movers(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    days = _int(args, "jours", 7, 1, 30)
    direction = normalize(_text(args, "sens", required=False) or "hausse")
    if direction not in ("hausse", "baisse"):
        raise ToolError("Paramètre « sens » : hausse ou baisse.")
    min_sales = _int(args, "ventes_min", 5, 0, 100_000)
    limit = _int(args, "limite", 20, 1, MAX_LIST)
    wanted = normalize(_text(args, "type", required=False))
    since = ctx.now - days * 86400
    rows = ctx.db.conn.execute(
        """SELECT l.item_id, i.name, i.quality, i.class_name, i.subclass_name, i.sell_price, l.min_price,
                  l.median_price, l.quantity, l.listings, h.ref, h.n, COALESCE(s.sold, 0) AS sold
           FROM ah_latest l JOIN ah_items i ON i.id = l.item_id
           JOIN (SELECT item_id, AVG(min_price) AS ref, COUNT(*) AS n FROM ah_prices WHERE ts >= ? AND ts < ?
                 GROUP BY item_id) h ON h.item_id = l.item_id
           LEFT JOIN (SELECT item_id, SUM(sold) AS sold FROM ah_sales WHERE ts >= ? GROUP BY item_id) s
             ON s.item_id = l.item_id
           WHERE h.n >= 3 AND COALESCE(s.sold, 0) >= ?""",
        (since, ctx.now - 3 * 3600, since, min_sales),
    ).fetchall()
    out = []
    for r in rows:
        if wanted and wanted not in (normalize(r["subclass_name"] or ""), normalize(r["class_name"] or "")):
            continue
        pct = (r["min_price"] - r["ref"]) / r["ref"] * 100 if r["ref"] else None
        if pct is None or (pct <= 0 if direction == "hausse" else pct >= 0):
            continue
        out.append((pct, r))
    out.sort(key=lambda x: -abs(x[0]))
    return {
        "releve": _when(ctx, ctx.db.ah_snapshot_time()), "periode_jours": days, "sens": direction,
        "objets": [{k: v for k, v in {
            "id": r["item_id"], "nom": r["name"], "type": r["subclass_name"] or r["class_name"],
            "prix_actuel": _money(r["min_price"]), "moyenne_periode": _money(round(r["ref"])),
            "ecart_pct": round(pct), "en_vente": r["quantity"], "ventes_estimees_periode": r["sold"],
        }.items() if v is not None} for pct, r in out[:limit]],
        "note": "Prix le plus bas actuel comparé à sa moyenne sur la période (hors 3 dernières heures), objets "
                "vendus au moins « ventes_min » fois sur la période. Détail d'un objet : historique_prix.",
    }


def _period(ctx: Context, args: dict[str, Any], default: str = "patch") -> Any:
    """Période des paramètres depuis / jusqua (AAAA-MM-JJ) ou periode (patch, 7j, tout) : gather.Period."""
    from .gather import make_period

    key = _text(args, "periode", required=False, size=10).lower() or default
    try:
        return make_period(key, ctx.tz, ctx.now, _text(args, "depuis", required=False, size=10),
                           _text(args, "jusqua", required=False, size=10))
    except ValueError as exc:
        raise ToolError(f"Date invalide ({exc}) : format AAAA-MM-JJ attendu.") from None


def _loot_block(ctx: Context, r: Any, loot_items: dict[int, Any]) -> dict[str, Any]:
    def item_name(item_id: int) -> str:
        row = loot_items.get(item_id)
        return row["name"] if row is not None else f"objet {item_id}"
    value = sum(raw_unit(loot_items.get(i)) * per for i, per, _ in r.items)
    main = next((per for i, per, _ in r.items if i == r.main), 0.0)
    return {
        "recoltes_suivies": r.n, "peu_fiable": r.unreliable,
        "principal": {"objet": item_name(r.main), "par_recolte": round(main, 2)},
        "composants_rares": [{"objet": item_name(i), "id": i, "taux_pct": round(rate * 100, 1),
                              "par_recolte": round(per, 2), "prix_unitaire_net": _money(raw_unit(loot_items.get(i)))}
                             for i, per, rate in r.items if i != r.main],
        "valeur_par_recolte": _money(int(value)), "valeur_par_recolte_pc": int(value),
    }


def gathering(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    from .gather import (KINDS, PATCHES, before_after, harvest_totals, item_names, loot_rates, map_name, patch_time,
                         period_rates)

    wanted = normalize(_text(args, "ressource", required=False))
    zone = normalize(_text(args, "zone", required=False))
    limit = _int(args, "limite", 25, 1, MAX_LIST)
    period = _period(ctx, args)
    harvests, legacy = ctx.db.gather_harvests(), ctx.db.gather_loot()
    every = loot_rates(harvest_totals(harvests) + legacy)  # toutes les données : composants connus de chaque point
    rates = period_rates(harvests, legacy, period)
    loot_items = ctx.db.ah_items_map({i for r in every.values() for i, _, _ in r.items})
    # Recherche aussi par objet obtenu : « Lichen » trouve les points où le Lichen à volants est déjà tombé.
    by_loot = {name for name, r in every.items()
               if wanted and any(wanted in normalize(loot_items[i]["name"] or "") for i, _, _ in r.items if i in loot_items)}
    rows = ctx.db.gather_summary()
    by_res: dict[tuple[str, str], list[Any]] = defaultdict(list)
    for r in rows:
        if wanted and wanted not in normalize(r["name"]) and r["name"] not in by_loot:
            continue
        if zone and zone not in normalize(map_name(r["map"])):
            continue
        by_res[(r["name"], r["kind"])].append(r)
    names = {n for (name, kind) in by_res for n in item_names(name, kind)}
    items = ctx.db.ah_items_by_name(names)
    ids = {row["id"] for row in items.values()}
    prices = ctx.db.ah_items_map(ids)
    sold = ctx.db.ah_sold_since(list(ids), ctx.now - 86400)
    cut = patch_time(PATCHES[-1], ctx.tz) if PATCHES else None
    split = before_after(harvests, legacy, cut) if cut is not None and wanted else None
    out = []
    for (name, kind), zone_rows in by_res.items():
        loot = []
        for n in item_names(name, kind):
            row = items.get(n.lower())
            if row is not None and row["id"] in prices:
                loot.append(_item_line(ctx, prices[row["id"]], sold.get(row["id"], 0)))
        zone_rows.sort(key=lambda r: -r["nodes"])
        out.append({"point": name, "genre": KINDS.get(kind, kind), "points_releves": sum(r["nodes"] for r in zone_rows),
                    "zones": [{"zone": map_name(r["map"]), "points": r["nodes"], "recoltes": r["hits"],
                               "dernier_releve": _when(ctx, r["last_ts"])} for r in zone_rows[:10]],
                    "objet_recolte": loot or None})
        if name in by_loot and wanted not in normalize(name):
            out[-1]["trouve_par"] = "objet obtenu sur ce point"
        r = rates.get(name)
        if r is not None:
            out[-1]["butin_par_recolte"] = _loot_block(ctx, r, loot_items)
        elif name in every:
            out[-1]["butin_par_recolte"] = {"recoltes_suivies": 0, "note": "aucune récolte suivie sur la période"}
        if split is not None and name in every:
            before, after = split[0].get(name), split[1].get(name)
            out[-1]["avant_apres_patch"] = {
                "patch": PATCHES[-1].label, "date": PATCHES[-1].date,
                "avant": _loot_block(ctx, before, loot_items) if before else {"recoltes_suivies": 0},
                "apres": _loot_block(ctx, after, loot_items) if after else {"recoltes_suivies": 0},
            }
    out.sort(key=lambda x: -x["points_releves"])
    dated = sum(1 for h in harvests if period.contains(h.t))
    undated = sum(e.n for e in legacy)
    return {"periode": {"nom": period.label, **period.bounds(ctx.tz), "recoltes_datees": dated,
                        "recoltes_sans_date": undated if period.undated else 0,
                        "recoltes_sans_date_exclues": 0 if period.undated else undated},
            "ressources": out[:limit], "ressources_non_montrees": max(0, len(out) - limit),
            "note": "Points de récolte relevés en jeu par l'addon des membres (herbes, filons, coffres), mis en commun ; "
                    "le nombre de points dit surtout où la guilde est passée. Prix : objet récolté à l'HdV. "
                    "butin_par_recolte : moyenne sur les récoltes suivies par l'addon de toute la guilde pendant la "
                    "période (par défaut depuis le dernier patch) : récolte principale par récolte, composants rares "
                    "avec leur taux en % des récoltes (0 % : connu sur ce point mais pas tombé sur la période), valeur "
                    "de tout le butin d'une récolte au meilleur prix de vente ; peu_fiable sous 30 récoltes. Les "
                    "anciens totaux sans date (addon 1.18 ou moins) ne comptent que pour periode « tout ». "
                    "avant_apres_patch (avec « ressource ») : mêmes moyennes avant et après le patch, récoltes datées "
                    "seulement."}


def farm_sessions(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    from .farm import FarmSession, current_valuations, frozen_from_json, per_hour, zone_summary
    from .gather import parse_day

    who = normalize(_text(args, "perso", required=False))
    zone = normalize(_text(args, "zone", required=False))
    sort = _text(args, "tri", required=False, size=10).lower() or "date"
    if sort not in ("date", "po_heure", "valeur"):
        raise ToolError("Paramètre « tri » : date, po_heure ou valeur.")
    limit = _int(args, "limite", 20, 1, MAX_LIST)
    wanted_id = _text(args, "session_id", required=False)
    try:
        since, until = _text(args, "depuis", required=False, size=10), _text(args, "jusqua", required=False, size=10)
        start = parse_day(since, ctx.tz) if since else None
        end = parse_day(until, ctx.tz) + 86400 if until else None
    except ValueError:
        raise ToolError("Date invalide : format AAAA-MM-JJ attendu.") from None
    entries = []
    for row in ctx.db.farm_sessions(ctx.user_id, start, end):  # les sessions du joueur connecté, seulement
        try:
            entries.append((FarmSession.from_row(row), frozen_from_json(row["frozen_data"])))
        except (ValueError, KeyError, TypeError):
            continue
    if who:
        mine = {normalize(c.name) for c in ctx.db.get_characters(ctx.user_id)} | {normalize(s.character) for s, _ in entries}
        if not any(who == m or m.startswith(who) for m in mine):
            raise ToolError("Perso inconnu : ce n'est pas un de tes persos (voir mes_persos).")
        entries = [e for e in entries if normalize(e[0].character).startswith(who)]
    if zone:
        entries = [e for e in entries if any(zone in normalize(z[1]) for z in e[0].zones)]
    if wanted_id:
        entries = [e for e in entries if e[0].id == wanted_id]
        if not entries:
            raise ToolError("Session introuvable parmi les tiennes.")
    current = current_valuations(ctx.db, [s for s, _ in entries])
    rows = ctx.db.ah_items_map({i for s, _ in entries for i in s.items})

    def name(s: FarmSession, item_id: int) -> str:
        row = rows.get(item_id)
        return (row["name"] if row is not None and row["name"] else None) or s.names.get(item_id) or f"objet {item_id}"

    def line(s: FarmSession, frozen: Any, detail: bool) -> dict[str, Any]:
        now_v = current[s.id]
        fixed_hour = per_hour(frozen.value, s.active) if frozen else None
        now_hour = now_v.per_hour(s.active)
        loot = [{"objet": name(s, i), "id": i, "quantite": q, "valeur_actuelle": _money(q * u)}
                for i, q, u in now_v.lines]
        unpriced = sorted({name(s, i) for i, _ in now_v.unpriced} | ({name(s, i) for i, _ in frozen.unpriced}
                                                                     if frozen else set()))
        out = {
            "session_id": s.id, "perso": s.character, "nom": s.note, "debut": _when(ctx, s.start),
            "fin": _when(ctx, s.stop), "en_cours": s.running, "duree_active_min": s.active // 60,
            "peu_fiable": s.short, "approximative": s.approx or None,
            "zones": [{"zone": z[1], "minutes": z[2] // 60} for z in s.zones],
            "recoltes": s.harvests, "or_ramasse": _money(s.money) if s.money else None,
            "butin_principal": loot if detail else loot[:5],
            "valeur_figee": _money(frozen.value) if frozen else None, "valeur_figee_pc": frozen.value if frozen else None,
            "po_heure_figee": _money(fixed_hour), "po_heure_figee_pc": fixed_hour,
            "releve_fige": _when(ctx, frozen.price_ts) if frozen else None,
            "valeur_actuelle": _money(now_v.value), "valeur_actuelle_pc": now_v.value,
            "po_heure_actuelle": _money(now_hour), "po_heure_actuelle_pc": now_hour,
            "releve_actuel": _when(ctx, now_v.price_ts), "objets_sans_prix": unpriced or None,
        }
        if detail:
            out["recoltes_par_point"] = dict(sorted(s.nodes.items(), key=lambda kv: -kv[1])) or None
            if s.addon_value is not None:
                out["affiche_en_jeu"] = {"valeur": _money(s.addon_value), "po_heure": _money(s.addon_per_hour),
                                         "prix_du": _when(ctx, s.addon_price_ts)}
        return {k: v for k, v in out.items() if v is not None}

    def fixed_or_now(s: FarmSession, frozen: Any) -> int:
        return frozen.value if frozen else current[s.id].value

    if sort == "valeur":
        entries.sort(key=lambda e: -fixed_or_now(*e))
    elif sort == "po_heure":
        entries.sort(key=lambda e: -(per_hour(fixed_or_now(*e), e[0].active) or -1))
    fixed_zones = zone_summary([(s, fixed_or_now(s, f)) for s, f in entries])
    now_zones = {z.zone: z for z in zone_summary([(s, current[s.id].value) for s, _ in entries])}
    return {
        "sessions": [line(s, f, bool(wanted_id)) for s, f in entries[:limit]],
        "sessions_non_montrees": max(0, len(entries) - limit),
        "par_zone": [{"zone": z.zone, "sessions": z.sessions, "duree_totale_min": z.active // 60,
                      "valeur_totale": _money(z.value), "po_heure": _money(z.per_hour), "po_heure_pc": z.per_hour,
                      "po_heure_prix_actuels": _money(now_zones[z.zone].per_hour), "peu_fiable": z.unreliable}
                     for z in fixed_zones],
        "note": "Sessions de farm notées en jeu par l'addon (les tiennes seulement). Valeur : objets ramassés pendant "
                "la session au meilleur prix de vente (HdV moins 5 % ou marchand) + or ramassé ; figée = relevé de "
                "l'HdV le plus proche de la fin (releve_fige), actuelle = dernier relevé. Durée active : sans le temps "
                "hors ligne ni les pauses de plus de 10 min. po_heure = valeur / durée active ; par_zone : valeur "
                "totale / durée totale des sessions de la zone principale (prix figés, ou actuels pour une session en "
                "cours). peu_fiable : session de moins de 15 min, ou zone de moins de 3 sessions. objets_sans_prix : "
                "non comptés dans la valeur.",
    }


# ============================================================ hauts faits et exploration

ACHIEVEMENT_STATES = ("tous", "en_cours", "a_faire", "termines")
NO_CATALOG = ("Catalogue des hauts faits pas encore lu (il vient de l'armurerie Blizzard, à la synchro de nuit) : "
              "réessaie plus tard.")


def _done_date(ctx: Context, ts: int | None) -> str | None:
    return datetime.fromtimestamp(ts, ctx.tz).strftime("%d/%m/%Y") if ts else None


def achievements(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    from .weblegacy import (achievement_state, legacy_points, member_criteria, merge_member_achievements, nested_ids,
                            shown_series)

    categories, catalog_list = ctx.db.achievement_catalog()
    if not catalog_list:
        raise ToolError(NO_CATALOG)
    state_wanted = _text(args, "etat", required=False, size=10).lower() or "tous"
    if state_wanted not in ACHIEVEMENT_STATES:
        raise ToolError("Paramètre « etat » : " + ", ".join(ACHIEVEMENT_STATES) + ".")
    limit = _int(args, "limite", 20, 1, MAX_LIST)
    offset = _int(args, "decalage", 0, 0, 10_000)
    rows = ctx.db.member_achievements(ctx.user_id)  # persos du joueur connecté seulement
    who = _text(args, "perso", required=False)
    if who:
        character = _my_character(ctx, who)
        rows = [r for r in rows if r["character_id"] == character.id]
        characters = [character]
    else:
        characters = ctx.db.get_characters(ctx.user_id)
    catalog = {a["id"]: a for a in catalog_list}
    merged = merge_member_achievements(rows, catalog)
    criteria = member_criteria(rows)
    series = shown_series(merged, catalog)
    visible = [a for a in catalog_list if not a.get("series") or a["series"] in series]
    parents = {k["achievement_id"]: a["name"] for a in visible
               for k in (a.get("criteria") or {}).get("children") or [] if k.get("achievement_id")}
    cats = {c["id"]: c for c in categories}

    def category(a: dict[str, Any]) -> str:
        names, cid, seen = [], a.get("category_id"), set()
        while cid in cats and cid not in seen:
            seen.add(cid)
            names.append(cats[cid].get("name") or "?")
            cid = cats[cid].get("parent_id")
        return " > ".join(reversed(names)) or "Autres"

    def state(a: dict[str, Any]) -> tuple[str, dict[str, Any] | None]:
        m = achievement_state(a, catalog, merged)
        if m and "completed_at" in m:
            return "termine", m
        return ("en_cours" if m else "a_faire"), m

    def criteria_of(a: dict[str, Any], finished: bool) -> list[dict[str, Any]]:
        mine = criteria.get(a["id"]) or {}
        out = []
        for k in (a.get("criteria") or {}).get("children") or []:
            sub = catalog.get(k.get("achievement_id"))
            if sub is not None:
                done = "completed_at" in (merged.get(sub["id"]) or {})
                name = sub["name"]
            else:
                amount, done = mine.get(k["id"], (0.0, False))
                name = k.get("description") or "?"
            entry = {"nom": name, "fait": finished or done}
            target = k.get("amount") or 0
            if target > 1 and not entry["fait"]:
                entry["avancee"] = f"{int(min(mine.get(k['id'], (0.0, False))[0], target))} / {int(target)}"
            if k.get("faction"):
                entry["faction"] = "Horde" if k["faction"] == "HORDE" else "Alliance"
            out.append(entry)
        return out

    def line(a: dict[str, Any], detail: bool) -> dict[str, Any]:
        st, m = state(a)
        out: dict[str, Any] = {"id": a["id"], "nom": a["name"], "categorie": category(a), "etat": st,
                               "description": a.get("description"), "recompense": a.get("reward"),
                               "heritage": bool(a.get("legacy")), "etape_de": parents.get(a["id"])}
        if m and "character_name" in m:
            out["perso"] = m["character_name"]
        if st == "termine":
            out["obtenu_le"] = _done_date(ctx, m["completed_at"])
        elif m and m.get("progress"):
            done, target = m["progress"]
            out["avancee"] = f"{int(done)} / {int(target)}"
            out["pourcentage"] = round(100 * done / target) if target else 0
        crit = criteria_of(a, st == "termine")
        if detail:
            out["criteres"] = crit or None
            kids = [catalog[k["achievement_id"]] for k in (a.get("criteria") or {}).get("children") or []
                    if k.get("achievement_id") in catalog]
            if kids:
                out["etapes"] = [{"id": k["id"], "nom": k["name"], "etat": state(k)[0]} for k in kids]
        elif st != "termine":
            missing = [c["nom"] + (f" ({c['avancee']})" if c.get("avancee") else "") for c in crit if not c["fait"]]
            if missing and len(crit) > 1:
                out["criteres_manquants"] = missing[:15]
                if len(missing) > 15:
                    out["criteres_manquants_non_montres"] = len(missing) - 15
        return {k: v for k, v in out.items() if v is not None}

    base: dict[str, Any] = {
        "persos": [{"perso": c.name, "armurerie": _when(ctx, c.armory_synced_at) or "jamais synchronisé"}
                   for c in characters],
        "points_heritage": legacy_points({aid: m for aid, m in merged.items()
                                          if aid in catalog and (not catalog[aid].get("series")
                                                                 or catalog[aid]["series"] in series)}, catalog),
        "points_heritage_possibles": sum(1 for a in visible if a.get("legacy")),
    }
    if not rows:
        base["note"] = ("Aucun haut fait lu pour " + ("ce perso" if who else "tes persos") + " dans l'armurerie "
                        "(perso jamais synchronisé, ou pas encore de haut fait).")
    wanted = _text(args, "haut_fait", required=False)
    if wanted:
        key = normalize(wanted)
        found = [a for a in visible if str(a["id"]) == wanted.strip() or normalize(a["name"]) == key] or \
                [a for a in visible if key in normalize(a["name"])]
        if not found:
            raise ToolError(f"Haut fait « {wanted} » introuvable (voir la liste sans haut_fait, ou recherche).")
        return {**base, "hauts_faits": [line(a, True) for a in found[:5]]}
    items = visible
    if not args.get("categorie") and not args.get("recherche"):
        inside = nested_ids(visible)  # les étapes (exploration de chaque zone…) sont dans leur parent
        items = [a for a in items if a["id"] not in inside]
    cat = normalize(_text(args, "categorie", required=False))
    if cat:
        items = [a for a in items if cat in normalize(category(a))]
    text = normalize(_text(args, "recherche", required=False))
    if text:
        items = [a for a in items if text in normalize(" ".join(
            [a["name"], a.get("description") or ""] +
            [k.get("description") or "" for k in (a.get("criteria") or {}).get("children") or []]))]
    summary: dict[str, list[int]] = {}
    for a in items:
        root = category(a).split(" > ")[0]
        got = summary.setdefault(root, [0, 0])
        got[0] += state(a)[0] == "termine"
        got[1] += 1
    if state_wanted != "tous":
        items = [a for a in items if state(a)[0] == state_wanted]

    def order(a: dict[str, Any]) -> tuple[int, float]:
        st, m = state(a)
        if st == "termine":
            return 2, -float((m or {}).get("completed_at") or 0)
        if st == "en_cours":
            done, target = (m or {}).get("progress") or (0.0, 0.0)
            return 0, -(done / target if target else 0.0)
        return 1, 0.0

    items = sorted(items, key=order)
    return {
        **base,
        "par_categorie": [{"categorie": k, "obtenus": v[0], "total": v[1]} for k, v in summary.items()],
        "hauts_faits": [line(a, False) for a in items[offset:offset + limit]],
        "hauts_faits_non_montres": max(0, len(items) - offset - limit),
        "decalage_suivant": offset + limit if len(items) > offset + limit else None,
        "note": "Lus dans l'armurerie Blizzard à la dernière synchro de chaque perso (date dans persos). Sans perso : "
                "tous les persos du joueur réunis (chaque haut fait compté une fois, avec le perso le plus avancé ; "
                "les hauts faits d'héritage valent pour tout le compte). Ordre : en cours (les plus avancés "
                "d'abord), à faire, puis terminés. Les étapes d'un haut fait (exploration de chaque zone…) sont "
                "listées avec haut_fait, categorie ou recherche ; pour l'exploration et un itinéraire, utiliser "
                "l'outil exploration.",
    }


def _continent(value: str) -> str | None:
    key = normalize(value)
    if not key:
        return None
    if "kalim" in key:
        return "Kalimdor"
    if "est" in key.split() or "royaume" in key or "eastern" in key:
        return "Royaumes de l'Est"
    raise ToolError("Paramètre « continent » : Royaumes de l'Est ou Kalimdor.")


def exploration_tool(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    from .exploration import (ADDON, ARMORY, DANGER, MAX_ROUTE, data, nearest_master, plan_route, travel_minutes,
                              travel_speed, zone_states)
    from .travel import faction_of

    character = _my_character(ctx, _text(args, "perso"))
    _, catalog_list = ctx.db.achievement_catalog()
    if not catalog_list:
        raise ToolError(NO_CATALOG)
    rows = [r for r in ctx.db.member_achievements(ctx.user_id) if r["character_id"] == character.id]
    game = ctx.db.game_exploration(character.id)
    zones = zone_states(catalog_list, rows, game["achievements"])
    level = character.level
    forced = args.get("vitesse_monture")
    if forced is not None:
        forced = _int(args, "vitesse_monture", 60, 0, 310)
    speed, mount_pct = travel_speed(level, game["mount_speed"], forced)
    faction = faction_of([character.race])
    missing_only = args.get("manquants_seulement", True) is not False
    continent = _continent(_text(args, "continent", required=False))
    zone_key = normalize(_text(args, "zone", required=False))
    max_level = args.get("niveau_max")
    if max_level is not None:
        max_level = _int(args, "niveau_max", 60, 1, 70)

    def counts(items: list[Any]) -> dict[str, Any]:
        found, total = sum(z.found for z in items), sum(len(z.subzones) for z in items)
        return {"sous_zones_decouvertes": found, "sous_zones": total,
                "pourcentage": round(100 * found / total) if total else 0,
                "zones_terminees": sum(1 for z in items if z.complete), "zones": len(items)}

    def too_high(s: Any) -> bool:
        return bool(level and s.level and s.level > level + DANGER)

    def spot(s: Any) -> dict[str, Any]:
        out = {"nom": s.name, "coord": f"{s.x:.0f}, {s.y:.0f}", "niveau": s.level or None,
               "trop_haut": too_high(s) or None}
        return {k: v for k, v in out.items() if v is not None}

    out: dict[str, Any] = {
        "perso": character.name, "niveau": level,
        "faction": "Horde" if faction == 2 else "Alliance",
        "sources": {
            ARMORY: _when(ctx, character.armory_synced_at) or "jamais synchronisé avec l'armurerie",
            ADDON: _when(ctx, game["read_at"]) or "pas encore de relevé (addon 1.20 et client 1.16 ou plus)",
        },
        "total": counts(zones),
        "par_continent": [{"continent": c, **counts([z for z in zones if z.continent == c])}
                          for c in sorted({z.continent for z in zones})],
    }
    if not rows and not game["achievements"]:
        out["note_donnees"] = ("Aucun haut fait d'exploration lu pour ce perso, ni dans l'armurerie ni par l'addon : "
                               "tout est compté comme à découvrir.")
    chosen = [z for z in zones if (not continent or z.continent == continent)
              and (not zone_key or zone_key in normalize(z.name) or zone_key in normalize(z.achievement))]
    if zone_key and not chosen:
        raise ToolError(f"Zone « {args.get('zone')} » inconnue. Zones : " + ", ".join(sorted({z.name for z in zones})))
    shown = [z for z in chosen if not (missing_only and z.complete)]
    shown.sort(key=lambda z: (z.complete, z.found / len(z.subzones) if z.subzones else 1, z.levels))
    out["zones"] = []
    for z in shown:
        entry: dict[str, Any] = {
            "zone": z.name, "continent": z.continent, "haut_fait": z.achievement, "haut_fait_id": z.achievement_id,
            "niveaux": f"{z.levels[0]}-{z.levels[1]}" if z.levels[1] else None,
            "decouvertes": f"{z.found} / {len(z.subzones)}", "terminee": z.complete,
            "obtenu_le": _done_date(ctx, z.completed_at),
            "manquantes": [spot(s) for s in z.missing] or None,
        }
        if not missing_only:
            entry["decouvertes_liste"] = [{"nom": s.name, "source": _source(s.sources)}
                                          for s in z.subzones if s.done] or None
        if z.complete:
            entry["terminee_selon"] = _source(z.completed_by) if z.completed_by else "toutes les sous-zones"
        out["zones"].append({k: v for k, v in entry.items() if v is not None})

    want_route = args.get("itineraire", True) is not False
    todo = [s for z in chosen for s in z.missing]
    skipped = [s for s in todo if max_level is not None and s.level and s.level > max_level]
    todo = [s for s in todo if s not in skipped]
    if want_route and todo:
        if not (continent or zone_key) and len(todo) > 120:
            out["itineraire"] = ("Trop de sous-zones pour un seul itinéraire : préciser continent ou zone.")
        else:
            start_name = _text(args, "depart", required=False)
            routes = []
            for c in sorted({s.continent for s in todo}):
                points = [s for s in todo if s.continent == c]
                start = None
                if start_name:
                    start = _start_point(start_name, c, faction, zones, data())
                    if start is None and len({s.continent for s in todo}) == 1:
                        raise ToolError(f"Départ « {start_name} » inconnu sur ce continent : nom d'un maître de vol, "
                                        "d'une zone ou d'une sous-zone.")
                route = plan_route(points, faction, start)
                if route is None:
                    continue
                legs = []
                for leg in route.legs:
                    item: dict[str, Any] = {"zone": leg.zone, "sous_zones": [spot(s) for s in leg.subzones],
                                            "distance_m": round(leg.yards)}
                    if leg.flight_master:
                        item["vol_conseille_jusqu_a"] = leg.flight_master
                    legs.append(item)
                first = route.legs[0].subzones[0]
                near = nearest_master(faction, c, (first.wx, first.wy))
                routes.append({
                    "continent": c, "depart": route.start, "sous_zones": sum(len(leg.subzones) for leg in route.legs),
                    "distance_totale_m": round(route.yards),
                    "duree_estimee_min": travel_minutes(route.yards, speed),
                    "vitesse": f"monture {mount_pct} %" if mount_pct else "à pied",
                    "maitre_de_vol_le_plus_proche_du_debut": near[0]["name"] if near else None,
                    "etapes": legs,
                })
            out["itineraire"] = routes or None
            if len(todo) > MAX_ROUTE:
                out["itineraire_tronque"] = True
    if skipped:
        out["laissees_de_cote"] = [{"zone": s.zone, **spot(s)} for s in skipped]
    out["note"] = (
        "État des sous-zones : armurerie Blizzard (mise à jour par Blizzard après une déconnexion, parfois des "
        "heures plus tard ; relire_armurerie la relit) et relevé de l'addon (envoyé par le client à chaque synchro), "
        "réunis : une sous-zone découverte dans l'une est découverte ; dates dans sources, source de chaque "
        "découverte dans decouvertes_liste (manquants_seulement faux). coord : position approximative du centre de la sous-zone sur la "
        "carte de sa zone (comme /way x y) ; une grande sous-zone se découvre souvent dès son bord. niveau : niveau "
        f"de la sous-zone ; trop_haut : plus de {DANGER} niveaux au-dessus du perso. Itinéraire : ordre conseillé "
        "(plus court chemin approché, à vol d'oiseau, sans le relief, les murs ni les monstres), par continent, une "
        "étape par zone traversée ; vol_conseille_jusqu_a : maître de vol à rejoindre avant une étape lointaine. "
        "duree_estimee_min : trajet seul, à la vitesse de la monture mesurée en jeu par l'addon (sinon 60 % dès le "
        "niveau 40, à pied avant ; vitesse_monture pour l'imposer).")
    return out


def _source(sources: set[str]) -> str:
    return "les deux" if len(sources) > 1 else next(iter(sources), "")


def _start_point(name: str, continent: str, faction: int, zones: list[Any],
                 game: dict[str, Any]) -> tuple[str, tuple[float, float]] | None:
    """Départ d'un itinéraire : maître de vol, sous-zone ou zone (centre de ses sous-zones) du continent."""
    key = normalize(name)
    for m in game["flight_masters"]:
        if m["continent"] == continent and m["faction"] & faction and key in normalize(m["name"]):
            return m["name"], (float(m["wx"]), float(m["wy"]))
    for z in zones:
        if z.continent != continent:
            continue
        for s in z.subzones:
            if normalize(s.name) == key:
                return s.name, (s.wx, s.wy)
        if key in normalize(z.name) and z.subzones:
            return z.name, (sum(s.wx for s in z.subzones) / len(z.subzones),
                            sum(s.wy for s in z.subzones) / len(z.subzones))
    return None


# Relecture de l'armurerie à la demande : (membre, perso) -> (relu ?, message), voir cogs/webbridge.refresh_armory.
Refresher = Callable[[int, int], Awaitable[tuple[bool, str]]]


def _refresh_unavailable(ctx: Context, args: dict[str, Any]) -> dict[str, Any]:
    raise ToolError("Relecture de l'armurerie indisponible ici.")


async def refresh_armory(ctx: Context, args: dict[str, Any], refresh: Refresher | None) -> dict[str, Any]:
    character = _my_character(ctx, _text(args, "perso"))  # un perso du joueur connecté, seulement
    if refresh is None:
        raise ToolError("Relecture de l'armurerie indisponible pour l'instant (bot arrêté ou armurerie absente).")
    ok, text = await refresh(ctx.user_id, character.id)
    fresh = ctx.db.get_character(character.id) or character
    return {"perso": character.name, "relu": ok, "message": text.replace("**", ""),
            "armurerie": _when(ctx, fresh.armory_synced_at),
            "note": "Blizzard ne met à jour l'armurerie qu'après une déconnexion du jeu, parfois avec des heures de "
                    "retard : une relecture ne voit que ce que Blizzard a déjà publié. Pour l'exploration du jour, le "
                    "relevé de l'addon (envoyé par le client) est plus frais. Au plus une relecture toutes les 10 min "
                    "par perso."}


def _schema(properties: dict[str, Any] | None = None, required: list[str] | None = None) -> dict[str, Any]:
    return {"type": "object", "properties": properties or {}, "required": required or [], "additionalProperties": False}


PERSO = {"type": "string", "description": "Nom du perso du joueur (voir mes_persos)."}
TOOLS: list[Tool] = [
    Tool("etat_du_site", "État des données",
         "Date du dernier relevé de l'hôtel des ventes et des données de jeu de tes persos (addon). À appeler pour "
         "savoir de quand datent les prix.", _schema(), site_status),
    Tool("chercher_objet", "Chercher un objet",
         "Cherche des objets par leur nom (français ou anglais, un bout suffit, sans accents) ou leur numéro : "
         "identifiant, prix le plus bas à l'HdV, prix marchand, quantité en vente, ventes estimées sur 24 h. Un objet "
         "que personne n'a encore nommé s'appelle « Objet <numéro> » (nom lu en jeu au prochain relevé de l'addon).",
         _schema({"nom": {"type": "string",
                          "description": "Nom ou bout de nom, ex. « étoffe de soie », « krol blade », ou numéro, ex. "
                                         "« 2244 »."},
                  "limite": {"type": "integer", "minimum": 1, "maximum": 25}}, ["nom"]), search_item),
    Tool("prix_objet", "Prix et tendance d'un objet",
         "Prix d'un objet à l'HdV (le plus bas, médian, net de commission), il y a 24 h, plus bas / plus haut / "
         "moyenne sur 7 jours, ventes estimées sur 24 h et 7 jours, prix marchand et meilleure façon de le vendre ; "
         "aussi son prix à l'hôtel neutre et vu en jeu, qui le fabrique dans la guilde, dans quelles recettes il sert, "
         "et s'il est demandé par le commerce marchand (commissions, caisses).",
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
    Tool("fiche_perso", "Fiche d'un perso",
         "Fiche d'un perso du joueur : caractéristiques (vie, force, toucher, critique, puissance des sorts…), "
         "équipement porté (niveau d'objet, stats et enchantements), talents (arbres, points, talents choisis et "
         "leur effet), spé détectée et priorités de stats, et sorts appris (grimoire lu en jeu, par onglet, avec "
         "leur texte quand il est connu).",
         _schema({"perso": PERSO,
                  "partie": {"type": "string", "enum": ["tout", *SHEET_PARTS],
                             "description": "Optionnel : une seule partie de la fiche (tout par défaut)."}},
                 ["perso"]), character_sheet),
    Tool("inventaire", "Inventaire d'un perso",
         "Sacs et banque d'un perso du joueur (vus par l'addon), les objets les plus précieux d'abord : quantité, "
         "prix HdV, prix marchand, meilleure vente et valeur totale. Liste limitée (limite, 40 au plus) : "
         "objets_non_montres dit ce qui reste, à lire avec decalage. Pour trier le butin d'équipement (garder, "
         "équiper, échanger ou vendre une pièce), utiliser categorie « equipement » : chaque pièce des sacs et de "
         "la banque avec ses stats et effets lus en jeu, liée ou non, fin d'échange avec le groupe, prix, si la "
         "classe peut la porter, et l'écart brut avec la pièce portée au même emplacement (comparaison). Les "
         "pièces liées valent 0 à l'HdV : sans ce filtre, elles se retrouvent en fin de liste.",
         _schema({"perso": PERSO, "limite": {"type": "integer", "minimum": 1, "maximum": MAX_LIST},
                  "categorie": {"type": "string", "enum": ["tout", *INVENTORY_CATEGORIES],
                                "description": "Optionnel (tout par défaut). equipement : pièces avec stats et "
                                               "comparaison ; consommables, artisanat, recettes, quetes, autres."},
                  "decalage": {"type": "integer", "minimum": 0,
                               "description": "Optionnel : nombre d'objets à sauter (pagination ; "
                                              "decalage_suivant donne la valeur pour la page d'après)."}},
                 ["perso"]),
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
    Tool("commerce_marchand", "Réputation Commerce (marchands)",
         "Réputation Administration commerciale d'Azeroth / Transports logistiques Durotar : réputation de tes persos "
         "et reste jusqu'à Exalté, voies les moins chères en or par point (commissions d'artisan, faux reçu + caisse "
         "vide, commissions scellées), chaque commission (objet demandé, quantité, acheté ou fabriqué par la guilde, "
         "coût), les caisses détournées (lots, Faveurs, prix d'une Faveur) et les règles.",
         _schema({"rang": {"type": "string", "enum": ["compagnon", "expert", "artisan"],
                           "description": "Optionnel : un seul rang de commissions et de caisses."},
                  "limite": {"type": "integer", "minimum": 1, "maximum": MAX_LIST}}), commerce_reputation),
    Tool("recettes_guilde", "Recettes de la guilde",
         "Recettes connues des persos de la guilde (tous les membres) : qui sait les faire, composants et leur prix, "
         "vente nette, bénéfice, ventes 24 h. Recherche dans le nom de la recette ou de ses composants.",
         _schema({"recherche": {"type": "string", "description": "Nom (ou bout) d'une recette ou d'un composant."},
                  "metier": {"type": "string", "description": "Optionnel : un seul métier."},
                  "limite": {"type": "integer", "minimum": 1, "maximum": MAX_LIST}}), guild_recipes),
    Tool("ecarts_hdv", "Écarts entre hôtels des ventes",
         "Objets à acheter sur un hôtel des ventes et revendre sur l'autre (principal ↔ neutre), le gain net à "
         "l'unité le plus fort d'abord, commission déduite.",
         _schema({"sens": {"type": "string", "enum": ["acheter au neutre", "acheter au principal"]},
                  "gain_min_pc": {"type": "integer", "minimum": 1, "description": "Gain net minimum en pc (1000 = 10 pa)."},
                  "limite": {"type": "integer", "minimum": 1, "maximum": MAX_LIST}}), house_gaps),
    Tool("objets_par_type", "Objets par type",
         "Sans paramètre : les types et sous-types d'objets en vente. Avec « type » (ex. Tissu, Herbe, Métal et pierre, "
         "Potion) : tous les objets de ce type, prix, tendance 24 h, quantité et ventes 24 h.",
         _schema({"type": {"type": "string"},
                  "tri": {"type": "string", "enum": ["prix", "prix_croissant", "quantite", "annonces", "nom"]},
                  "limite": {"type": "integer", "minimum": 1, "maximum": MAX_LIST}}), item_types),
    Tool("tendances_marche", "Plus fortes hausses et baisses",
         "Objets dont le prix le plus bas actuel s'écarte le plus de sa moyenne sur 1 à 30 jours (hausse ou baisse), "
         "parmi ceux qui se vendent, optionnellement d'un seul type.",
         _schema({"jours": {"type": "integer", "minimum": 1, "maximum": 30},
                  "sens": {"type": "string", "enum": ["hausse", "baisse"]},
                  "ventes_min": {"type": "integer", "minimum": 0, "description": "Ventes estimées minimum (défaut 5)."},
                  "type": {"type": "string", "description": "Optionnel : type ou sous-type (ex. Herbe)."},
                  "limite": {"type": "integer", "minimum": 1, "maximum": MAX_LIST}}), market_movers),
    Tool("recolte", "Points de récolte",
         "Herbes, filons et coffres relevés par la guilde : zones où les trouver (nombre de points), prix HdV de ce "
         "qu'ils donnent, et butin moyen par récolte sur une période (récolte principale, taux et quantité des "
         "composants rares, valeur d'une récolte, nombre de récoltes suivies) d'après le butin noté en jeu. Par "
         "défaut depuis le dernier patch du butin (18/12/2026 : butin des plantes +100 %) ; « depuis » / « jusqua » "
         "pour d'autres dates, periode « tout » pour tout l'historique. Renvoie la période utilisée et son nombre de "
         "récoltes. « ressource » cherche le nom du point ou un objet obtenu (« Lichen » trouve Sang-royal et "
         "Étouffante) et ajoute la comparaison avant / après le patch.",
         _schema({"ressource": {"type": "string", "description": "Nom (ou bout) d'un point ou d'un objet obtenu : "
                                "ex. « Fleur de feu », « mithril », « Lichen »."},
                  "zone": {"type": "string", "description": "Nom (ou bout) d'une zone, ex. « Gangrebois »."},
                  "depuis": {"type": "string", "description": "Optionnel : début de la période, AAAA-MM-JJ (inclus)."},
                  "jusqua": {"type": "string", "description": "Optionnel : fin de la période, AAAA-MM-JJ (incluse)."},
                  "periode": {"type": "string", "enum": ["patch", "7j", "tout"],
                              "description": "Sans dates : patch (défaut, depuis le dernier patch), 7j ou tout."},
                  "limite": {"type": "integer", "minimum": 1, "maximum": MAX_LIST}}), gathering),
    Tool("sessions_farm", "Mes sessions de farm",
         "Sessions de farm du joueur connecté (et de ses persos seulement), notées en jeu par l'addon : dates, durée "
         "active, zones traversées, récoltes, butin principal, or ramassé, valeur et po/h au relevé de l'HdV le plus "
         "proche de la fin (figés) et aux prix actuels, date des relevés, session en cours ou non. Avec un résumé "
         "par zone (nombre de sessions, durée totale, po/h = valeur totale / durée totale) pour comparer ses "
         "tournées. session_id : détail complet d'une session (tout le butin, récoltes par point, valeur affichée "
         "en jeu).",
         _schema({"perso": PERSO,
                  "zone": {"type": "string", "description": "Nom (ou bout) d'une zone traversée, ex. « Gangrebois »."},
                  "depuis": {"type": "string", "description": "Sessions commencées ce jour ou après (AAAA-MM-JJ)."},
                  "jusqua": {"type": "string", "description": "Sessions commencées ce jour ou avant (AAAA-MM-JJ)."},
                  "tri": {"type": "string", "enum": ["date", "po_heure", "valeur"],
                          "description": "Ordre : date (défaut, la plus récente d'abord), po_heure ou valeur."},
                  "limite": {"type": "integer", "minimum": 1, "maximum": MAX_LIST},
                  "session_id": {"type": "string", "description": "Optionnel : détail de cette session."}}),
         farm_sessions),
    Tool("hauts_faits", "Hauts faits",
         "Hauts faits de WoW Forever des persos du joueur (lus dans l'armurerie Blizzard) : points d'héritage, "
         "avancée par catégorie et, pour chaque haut fait, état (terminé, en cours, à faire), date d'obtention, "
         "avancée et critères manquants (boss, donjons, réputations, métiers, sous-zones…). Les plus avancés "
         "d'abord : pour savoir quoi finir. haut_fait : détail d'un haut fait (tous ses critères et étapes). Pour "
         "l'exploration des zones et un itinéraire, préférer l'outil exploration.",
         _schema({"perso": {"type": "string", "description": "Optionnel : un seul perso du joueur (sinon tous ses "
                                                              "persos réunis)."},
                  "etat": {"type": "string", "enum": list(ACHIEVEMENT_STATES),
                           "description": "Optionnel : tous (défaut), en_cours, a_faire ou termines."},
                  "categorie": {"type": "string", "description": "Optionnel : catégorie (ou bout), ex. « Donjons », "
                                                                 "« Exploration », « Artisanat »."},
                  "recherche": {"type": "string", "description": "Optionnel : mot du nom, de la description ou "
                                                                 "d'un critère, ex. « Onyxia »."},
                  "haut_fait": {"type": "string", "description": "Optionnel : nom ou id d'un haut fait, pour son "
                                                                 "détail."},
                  "limite": {"type": "integer", "minimum": 1, "maximum": MAX_LIST},
                  "decalage": {"type": "integer", "minimum": 0, "description": "Optionnel : pagination "
                                                                               "(decalage_suivant)."}}),
         achievements),
    Tool("exploration", "Exploration des zones",
         "Hauts faits d'exploration d'un perso du joueur (armurerie et relevé de l'addon réunis, date de chaque "
         "source) : sous-zones découvertes et manquantes, par continent et par zone (niveau de chaque sous-zone, coordonnées sur la carte comme /way), date de la synchro, et un "
         "itinéraire conseillé pour découvrir ce qui manque (ordre des sous-zones, étapes par zone, maîtres de vol "
         "à rejoindre, distance et durée estimées). Sans continent ni zone, l'itinéraire n'est calculé que s'il "
         "reste peu de sous-zones.",
         _schema({"perso": PERSO,
                  "continent": {"type": "string", "enum": ["Royaumes de l'Est", "Kalimdor"],
                                "description": "Optionnel : un seul continent."},
                  "zone": {"type": "string", "description": "Optionnel : une zone (ou bout de nom), ex. « Tanaris »."},
                  "manquants_seulement": {"type": "boolean", "description": "Vrai par défaut : seulement les zones "
                                          "non terminées et leurs sous-zones manquantes ; faux : tout, avec les "
                                          "sous-zones découvertes."},
                  "itineraire": {"type": "boolean", "description": "Vrai par défaut : proposer un itinéraire."},
                  "depart": {"type": "string", "description": "Optionnel : point de départ de l'itinéraire (maître "
                                                              "de vol, zone ou sous-zone), sinon le maître de vol "
                                                              "qui donne le trajet le plus court."},
                  "niveau_max": {"type": "integer", "minimum": 1, "maximum": 70,
                                 "description": "Optionnel : laisser de côté les sous-zones d'un niveau supérieur."},
                  "vitesse_monture": {"type": "integer", "minimum": 0, "maximum": 310,
                                      "description": "Optionnel : bonus de vitesse de la monture en % (0 à pied, 60, "
                                                     "100) ; sinon celui mesuré en jeu par l'addon."}},
                 ["perso"]),
         exploration_tool),
    Tool("relire_armurerie", "Relire un perso dans l'armurerie",
         "Relit tout de suite un perso du joueur dans l'armurerie Blizzard (hauts faits, exploration, métiers, "
         "équipement, talents), au lieu d'attendre la synchro de nuit. Au plus une fois toutes les 10 minutes par "
         "perso. Blizzard ne met à jour l'armurerie qu'après une déconnexion du jeu, parfois avec des heures de "
         "retard.",
         _schema({"perso": PERSO}, ["perso"]), _refresh_unavailable, run_async=refresh_armory),
]
TOOLS_BY_NAME = {t.name: t for t in TOOLS}


def call(ctx: Context, name: str, args: dict[str, Any]) -> dict[str, Any]:
    """Exécute un outil. ToolError pour une erreur à montrer à l'IA ; KeyError si l'outil n'existe pas."""
    tool = TOOLS_BY_NAME[name]
    if not isinstance(args, dict):
        raise ToolError("Paramètres invalides.")
    return tool.run(ctx, args)


async def call_async(ctx: Context, name: str, args: dict[str, Any], refresh: Refresher | None = None) -> dict[str, Any]:
    """Comme call, et exécute aussi les outils qui agissent (run_async)."""
    tool = TOOLS_BY_NAME[name]
    if not isinstance(args, dict):
        raise ToolError("Paramètres invalides.")
    if tool.run_async is not None:
        return await tool.run_async(ctx, args, refresh)
    return tool.run(ctx, args)


def plain(value: Any) -> Any:
    """Retire les champs vides des réponses (moins de tokens pour l'IA)."""
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items() if v is not None and v != [] and v != {}}
    if isinstance(value, list):
        return [plain(v) for v in value]
    return value
