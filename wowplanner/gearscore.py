"""Score d'une pièce d'équipement pour une spé, pour dire si une pièce fabricable est meilleure, équivalente ou moins
bonne que celle portée (« À lui fabriquer » de la fiche perso).

Méthode (un ordre de grandeur, pas une simulation) : chaque stat pèse
    poids du rang de la stat dans les priorités de la spé (gear.PRIORITIES, relues sur le guide stillsixty)
  × coût d'un point de cette stat sur un objet (1 point d'Agilité « coûte » autant que 2 de Puissance d'attaque).
Les stats absentes des priorités de la spé ne comptent pas. Ajustements :
- pourcentages convertis en score au niveau 60 (guide de Forever : 10 de toucher = 1 %, 14 de critique = 1 %,
  10 de hâte ou d'expertise = 1 %) ;
- toucher : 0 au-delà du cap (le perso l'a déjà) ;
- dégâts d'une école (« +11 Dégâts d'ombre ») : comme la puissance des sorts pour la spé qui lance surtout cette école
  (Ombre pour le prêtre ombre et le démoniste, Feu / Givre / Arcanes pour le mage selon sa spé…), moins pour une
  école secondaire, rien pour les autres ;
- soins : un tiers de leur valeur en dégâts pour une spé de dégâts (règle de Forever) ; pour un soigneur, la puissance
  des sorts soigne autant que les soins.
"""
from __future__ import annotations

from . import gear

# Poids selon le rang dans les priorités de la spé (au-delà : le dernier).
RANK_WEIGHTS = (1.0, 0.85, 0.7, 0.55, 0.45, 0.35, 0.3, 0.25)
# Coût d'un point de la stat sur un objet, en points de caractéristique principale (Force, Agilité, Endurance…).
BUDGET = {
    "spell_power": 0.85, "healing": 0.45, "attack_power": 0.5, "mp5": 2.0, "armor": 0.05, "block_value": 0.5,
    "weapon_dps": 4.0, "weapon_skill": 3.0,
}
# Score par point de pourcentage, au niveau 60.
RATING_PER_PCT = {"hit": 10, "crit": 14, "haste": 10, "expertise": 10}
# Écoles de magie des spés : part de la valeur de la puissance des sorts qu'apportent les dégâts de cette école.
SPEC_SCHOOLS: dict[str, dict[str, float]] = {
    "shadow": {"dmg_shadow": 1.0},
    "affliction": {"dmg_shadow": 1.0},
    "demonology": {"dmg_shadow": 1.0},
    "destruction": {"dmg_shadow": 1.0, "dmg_fire": 0.5},
    "fire": {"dmg_fire": 1.0},
    "frost": {"dmg_frost": 1.0},
    "arcane": {"dmg_arcane": 1.0},
    "balance": {"dmg_nature": 0.5, "dmg_arcane": 0.5},
    "elemental": {"dmg_nature": 1.0, "dmg_fire": 0.3},
    "ret": {"dmg_holy": 0.5},
}
# Spés de soins (le reste fait des dégâts ou tanke).
HEALERS = {"resto_druid", "holy_paladin", "discipline", "holy_priest", "resto_shaman"}
# Écart de score en dessous duquel deux pièces sont équivalentes : absolu, et part du score de la pièce portée.
EQUAL_POINTS, EQUAL_SHARE = 1.0, 0.03


def spec_weights(spec: str | None, hit_capped: bool = False) -> dict[str, float]:
    """Poids par point de chaque jeton (gear.TOKENS) pour la spé ; vide si la spé est inconnue."""
    if spec not in gear.PRIORITIES:
        return {}
    tokens = gear.PRIORITIES[spec][2]
    weights = {t: RANK_WEIGHTS[min(i, len(RANK_WEIGHTS) - 1)] * BUDGET.get(t, 1.0) for i, t in enumerate(tokens)}
    if hit_capped:
        weights["hit"] = 0.0
    spell = weights.get("spell_power", 0.0)
    if spec in HEALERS:
        heal = weights.get("healing", 0.0)
        weights["spell_power"] = max(spell, heal)  # la puissance des sorts soigne autant que les soins
    elif spell:
        weights["healing"] = max(weights.get("healing", 0.0), spell / 3)  # un tiers des soins en dégâts
        for school, share in SPEC_SCHOOLS.get(spec, {}).items():
            weights[school] = spell * share
    return weights


def piece_score(values: dict[str, float], weights: dict[str, float]) -> float:
    """Score d'une pièce (valeurs de gearcompare.priority_values) : pourcentages convertis en score."""
    total = 0.0
    for key, value in values.items():
        token, pct = key.rstrip("%"), key.endswith("%")
        total += weights.get(token, 0.0) * value * (RATING_PER_PCT.get(token, 0) if pct else 1)
    return total


def verdict(candidate: dict[str, float], worn: dict[str, float], weights: dict[str, float]) -> tuple[str, float]:
    """(« better », « equal » ou « worse », écart de score) d'une pièce face à celle portée. Sans poids (spé inconnue) :
    moins bonne seulement si elle ne gagne rien et perd quelque chose, meilleure dans le cas inverse, sinon « unknown »."""
    if not weights:
        keys = set(candidate) | set(worn)
        gains = any(candidate.get(k, 0) > worn.get(k, 0) for k in keys)
        losses = any(candidate.get(k, 0) < worn.get(k, 0) for k in keys)
        if losses and not gains:
            return "worse", 0.0
        if gains and not losses:
            return "better", 0.0
        return ("equal" if not gains and not losses else "unknown"), 0.0
    mine = piece_score(worn, weights)
    delta = round(piece_score(candidate, weights) - mine, 1)
    if abs(delta) <= max(EQUAL_POINTS, EQUAL_SHARE * abs(mine)):
        return "equal", delta
    return ("better" if delta > 0 else "worse"), delta
