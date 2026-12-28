"""Pièces d'équipement lues en jeu par l'addon (infobulle) ou dans l'armurerie : stats chiffrées et comparaison.

Les lignes d'infobulle (« +5 Esprit », « Équipé : Augmente de 1 % vos chances de toucher… ») deviennent des stats
nommées avec leur valeur, pour donner l'écart brut entre une pièce des sacs et celle portée au même emplacement.
Rien ici ne décide quelle pièce est la meilleure : ça dépend de la spé (le Conseiller IA juge avec les priorités).
Une ligne d'effet qu'on ne sait pas chiffrer est gardée telle quelle (effets en plus / en moins).
"""
from __future__ import annotations

import re
from typing import Any

from . import proficiency
from .gear import SLOT_LABELS, line_tokens
from .recipes import normalize

QUALITIES = ("POOR", "COMMON", "UNCOMMON", "RARE", "EPIC", "LEGENDARY", "ARTIFACT", "HEIRLOOM")
# Emplacement porté du jeu (GetInventoryItemLink, 1 à 19) → emplacement de la fiche (gear.SLOT_LABELS).
WORN_SLOTS = {1: "HEAD", 2: "NECK", 3: "SHOULDER", 4: "SHIRT", 5: "CHEST", 6: "WAIST", 7: "LEGS", 8: "FEET",
              9: "WRIST", 10: "HANDS", 11: "FINGER_1", 12: "FINGER_2", 13: "TRINKET_1", 14: "TRINKET_2", 15: "BACK",
              16: "MAIN_HAND", 17: "OFF_HAND", 18: "RANGED", 19: "TABARD"}
# Type d'emplacement de l'objet (inventory_type, sans INVTYPE_) → libellé.
SLOT_TYPE_LABELS = {
    "HEAD": "Tête", "NECK": "Cou", "SHOULDER": "Épaules", "CLOAK": "Dos", "CHEST": "Torse", "ROBE": "Torse",
    "BODY": "Chemise", "TABARD": "Tabard", "WRIST": "Poignets", "HAND": "Mains", "WAIST": "Taille", "LEGS": "Jambes",
    "FEET": "Pieds", "FINGER": "Doigt", "TRINKET": "Bijou", "WEAPON": "Une main", "TWOHWEAPON": "Deux mains",
    "WEAPONMAINHAND": "Main droite", "WEAPONOFFHAND": "Main gauche", "SHIELD": "Main gauche (bouclier)",
    "HOLDABLE": "Tenu en main gauche", "RANGED": "À distance", "RANGEDRIGHT": "À distance", "THROWN": "Armes de jet",
    "RELIC": "Relique",
}

_BASE = {"endurance": "Endurance", "intelligence": "Intelligence", "esprit": "Esprit", "force": "Force",
         "agilité": "Agilité", "agilite": "Agilité", "armure": "Armure",
         "stamina": "Endurance", "intellect": "Intelligence", "spirit": "Esprit", "strength": "Force",
         "agility": "Agilité", "armor": "Armure"}
# Ligne de dégâts d'une école (line_stats) → jeton de gear.TOKENS.
SCHOOL_TOKENS = {"Dégâts Ombre": "dmg_shadow", "Dégâts Feu": "dmg_fire", "Dégâts Givre": "dmg_frost",
                 "Dégâts Arcanes": "dmg_arcane", "Dégâts Nature": "dmg_nature", "Dégâts Sacré": "dmg_holy"}
_SCHOOLS = {"feu": "Feu", "givre": "Givre", "ombre": "Ombre", "nature": "Nature", "arcanes": "Arcanes",
            "sacré": "Sacré", "sacre": "Sacré"}
# Stats de C_Item.GetItemStats (secours quand l'infobulle n'a rien donné).
_API_STATS = {"ITEM_MOD_STAMINA_SHORT": "Endurance", "ITEM_MOD_INTELLECT_SHORT": "Intelligence",
              "ITEM_MOD_SPIRIT_SHORT": "Esprit", "ITEM_MOD_STRENGTH_SHORT": "Force",
              "ITEM_MOD_AGILITY_SHORT": "Agilité", "RESISTANCE0_NAME": "Armure",
              "RESISTANCE2_NAME": "Résistance Feu", "RESISTANCE3_NAME": "Résistance Nature",
              "RESISTANCE4_NAME": "Résistance Givre", "RESISTANCE5_NAME": "Résistance Ombre",
              "RESISTANCE6_NAME": "Résistance Arcanes", "ITEM_MOD_ATTACK_POWER_SHORT": "Puissance d'attaque",
              "ITEM_MOD_SPELL_POWER_SHORT": "Dégâts et soins des sorts", "ITEM_MOD_MANA_REGENERATION_SHORT": "Mana / 5 s"}

_NUM = r"(\d+(?:[.,]\d+)?)"
_EQUIP = [  # (motif sur la ligne en minuscules, sans « équipé : », stat ; {0} : école de magie)
    (r"augmente de " + _NUM + r" ?% vos chances de toucher (?:avec |grâce aux? )?(?:les |vos |des )?sorts",
     "Toucher des sorts (%)"),
    (r"augmente de " + _NUM + r" ?% vos chances de toucher", "Toucher (%)"),
    (r"augmente de " + _NUM + r" ?% vos chances d'infliger un coup critique (?:avec |grâce aux? )?(?:les |vos |des )?"
     r"sorts", "Critique des sorts (%)"),
    (r"augmente de " + _NUM + r" ?% vos chances d'infliger un coup critique", "Critique (%)"),
    (r"augmente (?:de " + _NUM + r" ?% )?vos chances d'esquiver(?: une attaque)?(?: de " + _NUM + r" ?%)?", "Esquive (%)"),
    (r"augmente (?:de " + _NUM + r" ?% )?vos chances de parer(?: une attaque)?(?: de " + _NUM + r" ?%)?", "Parade (%)"),
    (r"augmente (?:de " + _NUM + r" ?% )?vos chances de bloquer(?: les attaques)?(?: avec un bouclier)?(?: de " + _NUM
     + r" ?%)?", "Blocage (%)"),
    (r"augmente les dégâts et les soins prodigués par les sorts et effets magiques de (?:\D* )?" + _NUM,
     "Dégâts et soins des sorts"),
    (r"augmente les soins prodigués par les sorts et effets de (?:\D* )?" + _NUM, "Soins"),
    (r"augmente les dégâts infligés par les sorts et effets (?:d'|de |du |des )(\w+) de (?:\D* )?" + _NUM,
     "Dégâts {0}"),
    (r"rend " + _NUM + r" points? de mana toutes les 5 sec", "Mana / 5 s"),
    (r"rend " + _NUM + r" points? de vie toutes les 5 sec", "Vie / 5 s"),
    (r"\+" + _NUM + r" à la puissance d'attaque à distance", "Puissance d'attaque à distance"),
    (r"\+" + _NUM + r" à la puissance d'attaque", "Puissance d'attaque"),
    (r"(?:augmente (?:votre score de |la )?défense de|défense augmentée de) \+?" + _NUM, "Défense"),
]


def _number(text: str) -> float:
    value = float(text.replace(",", "."))
    return int(value) if value.is_integer() else value


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("\u00a0", " ").replace("\u202f", " ")).strip()


def line_stats(text: str) -> dict[str, float] | None:
    """Stats chiffrées d'une ligne d'infobulle, None si ce n'est pas une ligne de stat qu'on sait lire."""
    line = _clean(text)
    low = line.lower()
    m = re.match(r"^([+-]\d+) (?:à la |aux |à l'|a la )?(.+?)\.?$", low)
    if m:
        value, what = int(m.group(1)), m.group(2).strip()
        if what in _BASE:
            return {_BASE[what]: value}
        r = re.match(r"^résistances? (?:au |à l'|à la |aux |de |d')?(\w+)", what)
        if r and r.group(1) in _SCHOOLS:
            return {f"Résistance {_SCHOOLS[r.group(1)]}": value}
        if what.startswith(("toutes les résistances", "à toutes les résistances")):
            return {f"Résistance {s}": value for s in ("Feu", "Givre", "Ombre", "Nature", "Arcanes")}
        if what.startswith("puissance d'attaque"):
            return {"Puissance d'attaque": value}
        d = re.match(r"^dégâts (?:d'|de |du |des )(\w+)$", what.replace("’", "'"))
        if d and d.group(1) in _SCHOOLS:  # Forever : « +11 Dégâts d’ombre »
            return {f"Dégâts {_SCHOOLS[d.group(1)]}": value}
        return None
    m = re.match(r"^(?:armure ?: ?(\d+)|(\d+) armure)$", low)
    if m:
        return {"Armure": int(m.group(1) or m.group(2))}
    m = re.search(r"\(" + _NUM + r" dégâts par seconde\)", low)
    if m:
        return {"DPS de l'arme": _number(m.group(1))}
    if low.startswith(("équipé :", "équipé:", "equip:")):
        effect = low.split(":", 1)[1].strip()
        for pattern, label in _EQUIP:
            m = re.match(pattern, effect)
            if not m:
                continue
            groups = [g for g in m.groups() if g is not None]
            if "{0}" in label:
                school = _SCHOOLS.get(groups[0])
                if school is None:
                    return None
                return {label.format(school): _number(groups[-1])}
            return {label: _number(groups[-1])} if groups else None
    return None


def is_effect_line(text: str) -> bool:
    """Ligne d'effet à montrer telle quelle (Équipé, Utiliser, Chance quand vous touchez, ensemble)."""
    low = _clean(text).lower()
    return low.startswith(("équipé", "utiliser", "chances quand", "chance quand", "equip", "use:", "(")) or \
        bool(re.match(r"^\(\d+\) ensemble", low))


def piece_stats(lines: list[str], api: dict[str, float] | None = None) -> tuple[dict[str, float], list[str]]:
    """(stats chiffrées additionnées, effets qu'on ne sait pas chiffrer) d'une pièce."""
    stats: dict[str, float] = {}
    others: list[str] = []
    for text in lines:
        found = line_stats(text)
        if found:
            for k, v in found.items():
                stats[k] = stats.get(k, 0) + v
        elif is_effect_line(text) and not re.match(r"^\(\d+\)", _clean(text)):
            others.append(_clean(text))
    if not stats and api:
        for key, value in api.items():
            if key in _API_STATS and isinstance(value, (int, float)):
                stats[_API_STATS[key]] = stats.get(_API_STATS[key], 0) + value
    return stats, others


def shown_lines(lines: list[str]) -> list[str]:
    """Lignes « stats et effets » au format de fiche_perso (sans liaison, type, durabilité, niveau requis…)."""
    return [_clean(t) for t in lines if line_stats(t) or is_effect_line(t)]


def compare(candidate: tuple[dict[str, float], list[str]], worn: tuple[dict[str, float], list[str]]) -> dict[str, Any]:
    """Écart brut candidat − porté, stat par stat (les deux côtés), et les effets non chiffrés de chaque côté."""
    (cs, ce), (ws, we) = candidate, worn
    gaps = []
    for key in list(cs) + [k for k in ws if k not in cs]:
        delta = cs.get(key, 0) - ws.get(key, 0)
        if delta:
            gaps.append({"stat": key, "ecart": round(delta, 2) if isinstance(delta, float) else delta})
    return {"ecarts": gaps or None,
            "effets_en_plus": [e for e in ce if e not in we] or None,
            "effets_en_moins": [e for e in we if e not in ce] or None}


def priority_values(lines: list[str]) -> dict[str, float]:
    """Valeur apportée par une pièce pour chaque jeton de priorité de gear.TOKENS (« +17 Puissance des sorts » →
    spell_power 17, « +14 Score de crit. » → crit 14). Les pourcentages (« Augmente de 1 % vos chances de
    toucher… ») vont sous une clé à part, suffixée par « % » (ex. « hit% »), pour ne pas les additionner aux scores.
    Les lignes sans jeton (« +11 Dégâts d’ombre », « +2 Pénétration des sorts ») sont ignorées."""

    out: dict[str, float] = {}
    for text in lines:
        line = _clean(text)
        found = line_stats(line) or {}
        m = re.match(r"^([+-])" + _NUM + r" ", line)
        pct = any(k.endswith("(%)") for k in found)
        if m:
            value = _number(m.group(2)) * (-1 if m.group(1) == "-" else 1)
        elif found:
            value = next(iter(found.values()))
        else:
            continue
        tokens = set(line_tokens(line))
        norm = normalize(line)
        if re.search(r"\bcrit\b", norm):  # « Score de crit. » de Forever
            tokens.add("crit")
        if "Dégâts et soins des sorts" in found:
            # Ancienne ligne de Classic : la puissance des sorts de Forever (soigne autant, voir gearscore).
            tokens = (tokens - {"healing"}) | {"spell_power"}
        school = next((SCHOOL_TOKENS[k] for k in found if k in SCHOOL_TOKENS), None)
        if school:
            tokens, value = {school}, next(v for k, v in found.items() if k in SCHOOL_TOKENS)
        if "DPS de l'arme" in found:
            tokens, value = {"weapon_dps"}, found["DPS de l'arme"]
        if "Armure" in found:
            tokens = {"armor"}
        for token in tokens:
            key = token + ("%" if pct else "")
            out[key] = out.get(key, 0) + value
    return out


def worn_slots(slot_type: str | None) -> tuple[str, ...]:
    """Emplacements portés auxquels comparer une pièce de ce type (bagues et bijoux : les deux)."""
    return proficiency.EQUIP_SLOTS.get(slot_type or "", ())


def slot_label(slot: str) -> str:
    return SLOT_LABELS.get(slot, slot)
