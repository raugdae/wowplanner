"""Quêtes de donjon : liste officielle (API Blizzard) complétée par la « chasse au trésor » de la guilde (addon).

- **Blizzard** (namespace static-forever) : les quêtes rangées par zone, dont les zones de donjon ; pour chaque quête,
  titre français, texte, récompenses, parfois la faction. Pas de niveau, ni de donneur, ni de suite de quêtes.
- **L'addon** relève en jeu ce qui manque, quand un PNJ propose une quête : son donneur et la position du joueur
  (le waypoint), le niveau de la quête, le plus bas niveau de joueur à qui elle a été proposée, et les suites (rendre
  une quête puis se voir proposer la suivante par le même PNJ). Le client l'envoie avec l'inventaire ; le site
  fusionne les relevés de toute la guilde.

Rien n'est repris d'une base tierce : la liste vient de Blizzard, le reste est observé par les membres.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from . import dungeons

# Zones de quêtes de l'API Blizzard -> donjons (slugs du site). Certaines zones couvrent plusieurs ailes (Monastère
# écarlate, Hache-Tripes, Stratholme, Pic de Rochenoire) : leurs quêtes sont communes à ces ailes.
GROUPS_SPEC: tuple[tuple[str, tuple[str, ...], tuple[int, ...]], ...] = (
    ("Gouffre de Ragefeu", ("ragefire-chasm",), (2437,)),
    ("La Salle des Thanes", ("hall-of-thanes",), (16919,)),
    ("Ruines de Lordaeron", ("ruins-of-lordaeron",), (16611,)),
    ("Cavernes des lamentations", ("wailing-caverns",), (718,)),
    ("Les Mortemines", ("the-deadmines",), (1581,)),
    ("Donjon d'Ombrecroc", ("shadowfang-keep",), (209, 236)),
    ("Profondeurs de Brassenoire", ("blackfathom-deeps",), (719,)),
    ("La Prison", ("the-stockade",), (717,)),
    ("Site de fouilles des Paluns", ("excavation-site-wetlands",), (16732,)),
    ("Cité de Dalaran", ("city-of-dalaran",), (16544, 16560)),  # pas 279 : la ville (dons de tissu, Kirin Tor)
    ("Gnomeregan", ("gnomeregan",), (133, 721)),
    ("Kraal de Tranchebauge", ("razorfen-kraul",), (1717,)),
    ("Monastère écarlate", ("scarlet-monastery-graveyard", "scarlet-monastery-library", "scarlet-monastery-armory",
                            "scarlet-monastery-cathedral"), (796,)),
    ("La Cité engloutie", ("the-drowned-city",), (16550,)),
    ("Souilles de Tranchebauge", ("razorfen-downs",), (722,)),
    ("Bastion de Krol'dok", ("kroldok-stronghold",), (16842,)),
    ("Uldaman", ("uldaman",), (1517,)),
    ("Zul'Farrak", ("zulfarrak",), (1176,)),
    ("Maraudon", ("maraudon",), (2100,)),
    ("Prison d'Alcaz", ("alcaz-prison",), (16620, 2079)),
    ("Le temple englouti", ("sunken-temple",), (1417, 1477)),
    ("Profondeurs de Rochenoire", ("blackrock-depths",), (1584,)),
    ("Hache-Tripes", ("dire-maul-east", "dire-maul-north", "dire-maul-west"), (2557,)),
    ("Repaire des Noiregueules", ("blackmaw-hold",), (16554,)),
    ("Pic de Rochenoire", ("lower-blackrock-spire", "upper-blackrock-spire"), (1583,)),
    ("Scholomance", ("scholomance",), (2057,)),
    ("Terrasse du Façonneur", ("shapers-terrace",), (16985,)),
    ("Stratholme", ("stratholme-main-gate", "stratholme-service-gate"), (2017,)),
    ("Sommet d'Hyjal", ("hyjal-summit",), (16597,)),
    ("Repaire d'Onyxia", ("onyxias-lair",), (2159,)),
    ("Cœur du Magma", ("molten-core",), (2717,)),
)

# Garde-fous sur ce que le client envoie.
MAX_SIGHTINGS = 5000
MAX_LINKS = 5000
MAX_QUEST_ID = 10_000_000


@dataclass(frozen=True)
class QuestGroup:
    key: str  # slug du premier donjon du groupe
    name: str
    slugs: tuple[str, ...]
    areas: tuple[int, ...]
    low: int
    high: int
    raid: bool
    side: str | None = None  # « alliance » / « horde » : entrée en territoire d'une faction


def _build_groups() -> tuple[QuestGroup, ...]:
    by_slug = {d.slug: d for d in dungeons.DUNGEONS}
    raids = {r.slug for r in dungeons.RAIDS}
    groups = []
    for name, slugs, areas in GROUPS_SPEC:
        found = [by_slug[s] for s in slugs if s in by_slug]
        raid = all(s in raids for s in slugs)
        if not found and not raid:
            continue  # donjon retiré de la liste du site
        low = min((d.low for d in found), default=dungeons.RAID_LEVEL)
        high = max((d.high for d in found), default=dungeons.RAID_LEVEL)
        sides = {d.side for d in found}
        side = sides.pop() if len(sides) == 1 else None
        groups.append(QuestGroup(slugs[0], name, slugs, areas, low, high, raid, side))
    return tuple(sorted(groups, key=lambda g: (g.raid, g.low, g.high, g.name)))


GROUPS: tuple[QuestGroup, ...] = _build_groups()
AREAS: dict[int, QuestGroup] = {area: g for g in GROUPS for area in g.areas}


def group_of_slug(slug: str) -> QuestGroup | None:
    return next((g for g in GROUPS if slug in g.slugs), None)


# Aile(s) de chaque quête des donjons à ailes : Blizzard range toutes les ailes dans une seule zone. Classées à la main
# d'après l'endroit où se trouvent les boss, objets ou donneurs de la quête. Une quête absente de cette table (objets
# ramassés partout, quête pas encore classée, nouveauté) est montrée dans toutes les ailes, à part.
_WINGS_SPEC: dict[str, dict[str, tuple[int, ...]]] = {
    "scarlet-monastery-": {
        "graveyard": (1051,),  # Vorrel Sengutz
        "library": (1048, 1049, 1050, 1053, 1160),  # Doan, Loksey, livres ; 1048 et 1053 vont jusqu'à la cathédrale
        "armory": (1048, 1053),  # Hérode
        "cathedral": (1048, 1053),  # Mograine, Blanchetête
    },
    "dire-maul-": {
        "north": (1193, 1318, 7703, 5518, 5519, 5525, 7429, 5528, 90627),  # Gordok, roi, Knot, Mizzle
        "east": (7441, 7488, 7489, 7492, 7494, 8967, 8990),  # Pusillin, Lethtendris, Isalien
        "west": (7461, 7462, 7877, 7463, 7481, 7482, 7508, 84556, 8948, 8949, 8950, 97269, 98830),  # Athenaeum, prince
    },
    "": {  # Pic de Rochenoire : slugs complets
        "lower-blackrock-spire": (4701, 4724, 4742, 4743, 4764, 4765, 4766, 4768, 4769, 4788, 4862, 4866, 4867, 4903,
                                  4981, 4982, 4983, 5001, 5002, 5081, 5089, 7761),
        "upper-blackrock-spire": (4729, 4734, 4735, 4907, 4974, 85883, 5047, 5102, 5160, 6502, 6602, 8966, 8989, 8995),
    },
    "stratholme-": {  # porte principale : côté écarlate ; entrée de service : côté du baron
        "main-gate": (5122, 5214, 5243, 5251, 5262, 5282, 5848, 8968, 8991),
        "service-gate": (5125, 5213, 5263, 5463, 6163, 8945),
    },
}
WINGS: dict[int, frozenset[str]] = {}
for _prefix, _wings in _WINGS_SPEC.items():
    for _wing, _ids in _wings.items():
        for _qid in _ids:
            WINGS[_qid] = WINGS.get(_qid, frozenset()) | {_prefix + _wing}


def in_wing(qid: int, slug: str) -> bool | None:
    """La quête est-elle dans cette aile ? None : quête commune à toutes les ailes (ou pas encore classée)."""
    wings = WINGS.get(qid)
    return None if wings is None else slug in wings


# Quêtes de travail laissées dans les données de Blizzard (titres « INUTILISÉ », « <TXT> … », « zzOLD… »).
_PLACEHOLDER = ("inutilis", "unused", "<", "zzold", "[deprecated", "test ")


# Quêtes de raid qui ne rapportent que de la réputation mais sont de vraies quêtes (au niveau 60, plus d'XP) : gardées.
KEEP_REP_ONLY = frozenset({93314, 99600, 99602})  # Sommet d'Hyjal


def listed(q: dict[str, Any], group: QuestGroup, qid: int | None = None) -> bool:
    """La quête a-t-elle sa place dans la liste du donjon ? Pas les quêtes de travail jamais finies, ni, pour un
    donjon, les quêtes de type « Raid » rangées dans la même zone (Gnomeregan a sa version raid)."""
    title = str(q.get("title") or "").strip()
    if not title and not q.get("npc_name"):
        return False
    if title.lower().startswith(_PLACEHOLDER) or "inutilisé" in title.lower():
        return False
    if q.get("rep_only") and qid not in KEEP_REP_ONLY:  # dons à une faction (Confrérie du thorium…) : pas du donjon
        return False
    return group.raid or q.get("kind") != "Raid"


def group_quest_ids(quests: dict[int, dict[str, Any]], group: QuestGroup,
                    places: dict[int, set[str]] | None = None) -> list[int]:
    """Quêtes d'un donjon : celles de ses zones Blizzard (filtrées par listed) et celles que des membres ont vues
    avancer dedans (places : quête -> donjons, relevé de l'addon)."""
    ids = {qid for qid, q in quests.items() if q.get("area_id") in group.areas and listed(q, group, qid)}
    for qid, groups in (places or {}).items():
        q = quests.get(qid)
        if group.name in groups and q and q.get("title") and listed({**q, "kind": None}, group, qid):
            ids.add(qid)
    return sorted(ids)


def group_of_instance(name: Any) -> QuestGroup | None:
    """Donjon d'après le nom d'instance du jeu (GetInstanceInfo, français ou anglais ; aile ou donjon entier)."""
    key = title_key(name)
    if not key:
        return None
    for g in GROUPS:
        if title_key(g.name) == key:
            return g
    for d in [*dungeons.DUNGEONS, *dungeons.RAIDS]:
        if key in (title_key(d.name), title_key(d.english)) or title_key(d.name).startswith(key + " :"):
            return group_of_slug(d.slug)
    return None


INTRO_SHARE = 0.20  # une quête qui rapporte moins de 20 % de l'XP médiane du donjon : « va parler à… »
REPEAT_IDS = 3  # même titre sous 3 identifiants ou plus : échange répétable (les machines de Gnomeregan…)


def title_key(title: Any) -> str:
    """Titre comparable : casse, apostrophes et espaces insécables (« Garona : … ») ignorés."""
    text = str(title or "").replace("’", "'").replace("\u00a0", " ").replace("\u202f", " ")
    return " ".join(text.lower().split())


def roles(quests: dict[int, dict[str, Any]], ids: Iterable[int]) -> dict[int, str]:
    """Rôle des quêtes d'un donjon qui ne sont pas des quêtes à part entière : « intro » (quête d'introduction qui
    envoie vers le donneur, peu d'expérience) ou « repeat » (échange répétable). Les autres n'y sont pas."""
    ids = list(ids)
    count: dict[str, int] = {}
    for qid in ids:
        title = title_key(quests.get(qid, {}).get("title"))
        if title:
            count[title] = count.get(title, 0) + 1
    # Médiane plutôt que maximum : à Hache-Tripes, deux quêtes à 20 000 XP feraient passer les livres pour des intros.
    xps = sorted(int(quests[qid]["xp"]) for qid in ids if qid in quests and quests[qid].get("xp"))
    median = xps[len(xps) // 2] if xps else 0
    out: dict[int, str] = {}
    for qid in ids:
        q = quests.get(qid, {})
        title = title_key(q.get("title"))
        if title and count[title] >= REPEAT_IDS:
            out[qid] = "repeat"
        elif q.get("xp") and median and int(q["xp"]) < median * INTRO_SHARE:
            out[qid] = "intro"
        elif not q.get("xp") and q.get("kind") not in ("Donjon", "Élite", "Raid"):  # ni type ni expérience : étape
            out[qid] = "intro"
    return out


# ============================================================ API Blizzard


def parse_blizzard_quest(data: Any) -> dict[str, Any] | None:
    """Réponse de /data/wow/quest/{id} → ligne de la table quests (None si illisible)."""
    if not isinstance(data, dict) or not isinstance(data.get("id"), int):
        return None
    area = data.get("area") if isinstance(data.get("area"), dict) else {}
    kind = data.get("type") if isinstance(data.get("type"), dict) else {}
    faction = ((data.get("requirements") or {}).get("faction") or {}).get("type")
    rewards = data.get("rewards") if isinstance(data.get("rewards"), dict) else {}
    items: list[list[Any]] = []

    def collect(node: Any) -> None:  # objets en récompense, au choix ou non, où qu'ils soient rangés
        if isinstance(node, dict):
            item = node.get("item")
            if isinstance(item, dict) and isinstance(item.get("id"), int):
                items.append([item["id"], str(item.get("name") or "")])
                return
            for value in node.values():
                collect(value)
        elif isinstance(node, list):
            for value in node:
                collect(value)

    collect(rewards.get("items"))
    money = rewards.get("money")
    return {
        "id": data["id"], "title": str(data.get("title") or "")[:200] or None,
        "area_id": area.get("id") if isinstance(area.get("id"), int) else None,
        "kind": str(kind.get("name") or "")[:60] or None,
        "faction": {"ALLIANCE": "alliance", "HORDE": "horde"}.get(str(faction or "").upper()),
        "description": str(data.get("description") or "")[:4000] or None,
        "xp": rewards.get("experience") if isinstance(rewards.get("experience"), int) else None,
        "money": money.get("value") if isinstance(money, dict) and isinstance(money.get("value"), int) else None,
        "items": json.dumps(items, ensure_ascii=False) if items else None,
        "prereqs": prerequisites(data),
        "rep_only": int(bool(rewards.get("reputations")) and not rewards.get("experience")
                        and not (isinstance(money, dict) and money.get("value")) and not items),
    }


def prerequisites(data: dict[str, Any]) -> list[int]:
    """Quêtes à finir avant celle-ci, quand Blizzard les donne (requirements.quests, rare) : des suites gratuites."""
    found: list[int] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            target = node.get("target")
            if isinstance(target, dict) and isinstance(target.get("id"), int) and target["id"] not in found:
                found.append(target["id"])
            for child in node.get("conditions") or []:
                walk(child)

    requirements = data.get("requirements") if isinstance(data.get("requirements"), dict) else {}
    walk(requirements.get("quests"))
    return found


# ============================================================ chasse au trésor (addon)


@dataclass
class Sighting:
    """Une quête proposée par un PNJ (ou un objet), vue en jeu par un membre."""
    quest_id: int
    title: str | None = None
    npc_id: int | None = None
    npc_name: str | None = None
    source: str = "npc"  # « npc », « object » (affiche, rocher…) ou « item » (objet du sac)
    map_id: int | None = None
    zone: str | None = None
    x: float | None = None  # 0-1 sur la carte map_id
    y: float | None = None
    quest_level: int | None = None
    player_level: int | None = None
    faction: str | None = None  # « alliance » / « horde » : faction du joueur qui l'a vue
    character: str | None = None
    seen_at: int = 0


def _int(value: Any, low: int, high: int) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = int(value)
    return value if low <= value <= high else None


def _coord(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1:
        return None
    return round(float(value), 4)


def _text(value: Any, size: int) -> str | None:
    return value.strip()[:size] or None if isinstance(value, str) else None


def parse_hunt(raw: Any) -> tuple[list[Sighting], list[tuple[int, int]]]:
    """Relevés envoyés par le client : {"quests": [{"id", "title", "npc", "npcId", "kind", "map", "zone", "x", "y",
    "level", "plevel", "faction", "by", "at"}], "links": [[précédente, suivante]]}. Ce qui est mal formé est ignoré."""
    if not isinstance(raw, dict):
        return [], []
    sightings: list[Sighting] = []
    entries = raw.get("quests") if isinstance(raw.get("quests"), list) else []
    for entry in entries[:MAX_SIGHTINGS]:
        if not isinstance(entry, dict):
            continue
        qid = _int(entry.get("id"), 1, MAX_QUEST_ID)
        if not qid:
            continue
        x, y = _coord(entry.get("x")), _coord(entry.get("y"))
        map_id = _int(entry.get("map"), 1, 100_000)
        if x is None or y is None or map_id is None:
            x = y = map_id = None
        kind = entry.get("kind") if entry.get("kind") in ("npc", "object", "item") else "npc"
        faction = str(entry.get("faction") or "").lower()
        sightings.append(Sighting(
            quest_id=qid, title=_text(entry.get("title"), 200), npc_id=_int(entry.get("npcId"), 1, MAX_QUEST_ID),
            npc_name=_text(entry.get("npc"), 80), source=kind, map_id=map_id, zone=_text(entry.get("zone"), 80),
            x=x, y=y, quest_level=_int(entry.get("level"), 1, 100), player_level=_int(entry.get("plevel"), 1, 100),
            faction=faction if faction in ("alliance", "horde") else None, character=_text(entry.get("by"), 40),
            seen_at=_int(entry.get("at"), 0, 2**40) or 0,
        ))
    links: list[tuple[int, int]] = []
    pairs = raw.get("links") if isinstance(raw.get("links"), list) else []
    for pair in pairs[:MAX_LINKS]:
        if isinstance(pair, list) and len(pair) == 2:
            prev, nxt = _int(pair[0], 1, MAX_QUEST_ID), _int(pair[1], 1, MAX_QUEST_ID)
            if prev and nxt and prev != nxt:
                links.append((prev, nxt))
    return sightings, links


MAX_LOOT = 2000

# Journal des rencontres du jeu actuel (namespace « static ») : instances classiques jamais refaites -> donjon. Les
# donjons refaits plus tard (Mortemines, Ombrecroc, Scholomance, Monastère, Gouffre de Ragefeu) n'y sont pas : leur
# butin y est celui de la version moderne.
JOURNAL_NAMES = {
    "Profondeurs de Brassenoire": "Profondeurs de Brassenoire", "Profondeurs de Rochenoire": "Profondeurs de Rochenoire",
    "Hache-Tripes – Grands jardins": "Hache-Tripes", "Hache-Tripes – Communs gordok": "Hache-Tripes",
    "Hache-Tripes – Quartier de Crochebois": "Hache-Tripes", "Gnomeregan": "Gnomeregan",
    "Bas du pic Rochenoire": "Pic de Rochenoire", "Maraudon": "Maraudon",
    "Souilles de Tranchebauge": "Souilles de Tranchebauge", "Kraal de Tranchebauge": "Kraal de Tranchebauge",
    "Stratholme – Grande porte": "Stratholme", "Stratholme – Entrée de service": "Stratholme", "La Prison": "La Prison",
    "Le temple d’Atal’Hakkar": "Le temple englouti", "Uldaman": "Uldaman",
    "Cavernes des Lamentations": "Cavernes des lamentations", "Zul’Farrak": "Zul'Farrak", "Cœur du Magma": "Cœur du Magma",
}
JOURNAL_MAX_ITEM = 25_000  # au-delà : objets ajoutés après le jeu classique (Remix, Marcheurs du temps…)
WIKI_LOOT = Path(__file__).with_name("loot_wiki.json")


def journal_group(name: Any) -> str | None:
    key = title_key(name)
    return next((group for journal, group in JOURNAL_NAMES.items() if title_key(journal) == key), None)


def wiki_loot() -> dict[str, dict[str, list[int]]]:
    """Butin d'après warcraft.wiki.gg (CC BY-SA 4.0, voir tools/wiki_loot.py) : donjon -> boss -> objets."""
    try:
        return json.loads(WIKI_LOOT.read_text(encoding="utf-8")).get("dungeons") or {}
    except (OSError, ValueError):
        return {}


def merge_loot(by_source: dict[str, dict[str, dict[str, list[int]]]],
               wiki: dict[str, dict[str, list[int]]] | None = None) -> dict[str, dict[str, dict[str, list[int]]]]:
    """Butin de toutes les sources : donjon -> boss -> {"c": vu en jeu ou journal Forever, "w": wiki, "j": journal du
    jeu actuel}. Un objet n'apparaît que dans la source la plus sûre ; les boss sont rapprochés par leur nom."""
    out: dict[str, dict[str, dict[str, list[int]]]] = {}
    names: dict[tuple[str, str], str] = {}

    def add(group: str, boss: str, kind: str, items: list[int]) -> None:
        key = (group, title_key(boss))
        display = names.setdefault(key, boss)
        entry = out.setdefault(group, {}).setdefault(display, {"c": [], "w": [], "j": []})
        known = set(entry["c"]) | set(entry["w"]) | set(entry["j"])
        entry[kind].extend(i for i in items if i not in known)

    for group, bosses in (wiki or {}).items():  # noms du guide (français) d'abord : ce sont ceux de l'addon
        for boss in bosses:
            names.setdefault((group, title_key(boss)), boss)
    for source, kind in (("hunt", "c"), ("blizzard", "c")):
        for group, bosses in by_source.get(source, {}).items():
            for boss, items in bosses.items():
                add(group, boss, kind, items)
    for group, bosses in (wiki or {}).items():
        for boss, items in bosses.items():
            add(group, boss, "w", items)
    for group, bosses in by_source.get("journal", {}).items():
        for boss, items in bosses.items():
            add(group, boss, "j", items)
    for group, bosses in out.items():  # un objet vu en jeu ne reste pas « d'après le wiki » chez un autre boss du même nom
        for entry in bosses.values():
            entry["w"] = [i for i in entry["w"] if i not in entry["c"]]
            entry["j"] = [i for i in entry["j"] if i not in entry["c"] and i not in entry["w"]]
    return out


def parse_places(raw: Any) -> list[tuple[int, str]]:
    """Quêtes vues avancer dans un donjon : champ « inst » (nom d'instance du jeu) des relevés de quêtes. Les noms
    d'instance inconnus sont ignorés."""
    if not isinstance(raw, dict) or not isinstance(raw.get("quests"), list):
        return []
    out: list[tuple[int, str]] = []
    for entry in raw["quests"][:MAX_SIGHTINGS]:
        if isinstance(entry, dict) and entry.get("inst"):
            qid = _int(entry.get("id"), 1, MAX_QUEST_ID)
            group = group_of_instance(_text(entry.get("inst"), 80))
            if qid and group:
                out.append((qid, group.name))
    return out


def parse_loot(raw: Any) -> list[tuple[str, str, int, str | None]]:
    """Chasse au butin : {"loot": [{"inst", "boss", "items": [id…], "by"}]} -> (donjon, boss, objet, perso)."""
    if not isinstance(raw, dict) or not isinstance(raw.get("loot"), list):
        return []
    out: list[tuple[str, str, int, str | None]] = []
    for entry in raw["loot"][:MAX_LOOT]:
        if not isinstance(entry, dict) or not isinstance(entry.get("items"), list):
            continue
        group = group_of_instance(_text(entry.get("inst"), 80))
        boss = _text(entry.get("boss"), 80)
        if not group or not boss:
            continue
        for item in entry["items"][:40]:
            item_id = _int(item, 1, MAX_QUEST_ID)
            if item_id:
                out.append((group.name, boss, item_id, _text(entry.get("by"), 40)))
    return out


# ============================================================ suites de quêtes


def chain_ids(start: Iterable[int], links: Iterable[tuple[int, int]]) -> set[int]:
    """Les quêtes de départ et tout ce qui les précède ou les suit (suites de quêtes complètes)."""
    before: dict[int, set[int]] = {}
    after: dict[int, set[int]] = {}
    for prev, nxt in links:
        after.setdefault(prev, set()).add(nxt)
        before.setdefault(nxt, set()).add(prev)
    seen = set(start)
    todo = list(seen)
    while todo:
        qid = todo.pop()
        for other in before.get(qid, set()) | after.get(qid, set()):
            if other not in seen:
                seen.add(other)
                todo.append(other)
    return seen


def ordered_chain(qid: int, links: Iterable[tuple[int, int]]) -> list[int]:
    """Suite de quêtes autour de qid, de la première à la dernière (ordre des étapes ; une quête n'apparaît
    qu'une fois, même si la suite a des branches)."""
    links = list(links)
    family = chain_ids([qid], links)
    before: dict[int, set[int]] = {}
    for prev, nxt in links:
        if prev in family and nxt in family:
            before.setdefault(nxt, set()).add(prev)
    order: list[int] = []
    placed: set[int] = set()
    remaining = set(family)
    while remaining:
        ready = sorted(q for q in remaining if not (before.get(q, set()) & remaining))
        if not ready:  # boucle (données incohérentes) : on place le reste tel quel
            ready = sorted(remaining)
        for q in ready:
            order.append(q)
            placed.add(q)
        remaining -= set(ready)
    return order


# ============================================================ Data.lua (prix + quêtes pour l'addon)


def lua_string(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\r", "") + '"'


def lua_gaps(buy_here: list[Any], buy_neutral: list[Any]) -> str:
    """Bloc « gaps » de Data.lua : les meilleurs écarts entre l'HdV de l'Alliance et Baie-du-Butin (Database.ah_gaps),
    a = acheter à l'Alliance pour revendre au neutre, n = l'inverse : {objet, achat, revente, gain à l'unité, nom}."""
    def rows(found: list[Any]) -> str:
        return ",".join(f"{{{int(r['item_id'])},{int(r['buy_price'])},{int(r['sell_price'])},{int(r['gain'])},"
                        f"{lua_string(str(r['name']))}}}" for r in found)
    return f"gaps = {{ a = {{{rows(buy_here)}}}, n = {{{rows(buy_neutral)}}} }},"


def lua_data(prices: dict[str, Any], quests: dict[int, dict[str, Any]], links: list[tuple[int, int]],
             places: dict[int, set[str]] | None = None, loot: dict[str, dict[str, list[int]]] | None = None,
             spells: list[int] | None = None, commerce: str | None = None, gaps: str | None = None,
             vendor: dict[int, int] | None = None, nodes: str | None = None, flights: str | None = None,
             herbs: str | None = None) -> str:
    """Data.lua complet de l'addon : prix de l'HdV (même format qu'avant) et quêtes de donjon.

    quests : id -> {"title", "area_id", "faction", "quest_level", "min_level", "npc_name", "zone", "map_id", "x", "y",
    "source"} (voir Database.quest_rows). spells : sorts vus dans les journaux de combat dont l'addon doit lire le
    texte en jeu (/wp sorts)."""
    lines = [
        "-- Écrit par le client WoW Planner (prix de l'hôtel des ventes, quêtes de donjon) : ne pas modifier.",
        f"WowPlannerData = {{ ts = {int(prices.get('ts') or 0)}, generated = {int(prices.get('generated') or 0)}, items = {{",
    ]
    for row in prices.get("items") or []:
        item, low, median, sold = (int(v) for v in row[:4])
        neutral = int(row[4]) if len(row) > 4 and row[4] else 0  # plus bas à l'HdV neutre (Baie-du-Butin)
        lines.append(f"[{item}]={{{low},{median},{sold}{f',{neutral}' if neutral else ''}}},")
    lines.append("},")

    lines.append("dungeons = {")
    shown: set[int] = set()
    role: dict[int, str] = {}
    for g in GROUPS:
        ids = group_quest_ids(quests, g, places)
        shown.update(ids)
        role.update(roles(quests, ids))
        side = f",side={lua_string(g.side[0].upper())}" if g.side else ""
        lines.append(
            f"{{n={lua_string(g.name)},lo={g.low},hi={g.high},raid={'true' if g.raid else 'false'}{side},"
            f"q={{{','.join(map(str, ids))}}}}},"
        )
    lines.append("},")

    family = chain_ids(shown, links)
    before: dict[int, list[int]] = {}
    after: dict[int, list[int]] = {}
    for prev, nxt in links:
        if prev in family and nxt in family:
            after.setdefault(prev, []).append(nxt)
            before.setdefault(nxt, []).append(prev)
    lines.append("quests = {")
    found = 0
    for qid in sorted(family):
        q = quests.get(qid) or {}
        fields = []
        if q.get("title"):
            fields.append(f"t={lua_string(q['title'])}")
        for key, lua in (("quest_level", "lvl"), ("min_level", "min"), ("map_id", "map")):
            if q.get(key):
                fields.append(f"{lua}={int(q[key])}")
        if q.get("faction") in ("alliance", "horde"):
            fields.append(f"fac={lua_string(q['faction'][0].upper())}")
        seen = "".join(f[0].upper() for f in ("alliance", "horde") if f in (q.get("factions") or []))
        if seen:  # factions des joueurs à qui elle a été proposée (doublons Alliance / Horde d'un même titre)
            fields.append(f"sf={lua_string(seen)}")
        for key, lua in (("npc_name", "npc"), ("zone", "zone"), ("source", "src")):
            if q.get(key):
                fields.append(f"{lua}={lua_string(str(q[key]))}")
        if q.get("x") is not None and q.get("y") is not None:
            fields.append(f"x={float(q['x']):.4f},y={float(q['y']):.4f}")
        if qid in WINGS:  # aile(s) d'un donjon à ailes (sinon : commune à toutes)
            fields.append("w={" + ",".join(lua_string(w) for w in sorted(WINGS[qid])) + "}")
        if role.get(qid):  # « i » quête d'introduction, « r » échange répétable
            fields.append(f"r={lua_string(role[qid][0])}")
        if q.get("npc_name") or q.get("x") is not None:
            found += qid in shown
        if before.get(qid):
            fields.append(f"prev={{{','.join(map(str, sorted(before[qid])))}}}")
        if after.get(qid):
            fields.append(f"next={{{','.join(map(str, sorted(after[qid])))}}}")
        lines.append(f"[{qid}]={{{','.join(fields)}}},")
    lines.append("},")
    lines.append("loot = {")  # donjon -> boss -> {objets vus en jeu…, w = {wiki}, j = {journal du jeu actuel}}
    for group, bosses in sorted((loot or {}).items()):
        parts = []
        for boss, entry in sorted(bosses.items()):
            if isinstance(entry, list):  # liste simple : objets vus en jeu
                entry = {"c": entry}
            fields = [",".join(map(str, entry.get("c") or []))]
            fields += [f"{key}={{{','.join(map(str, entry[key]))}}}" for key in ("w", "j") if entry.get(key)]
            parts.append(f"[{lua_string(boss)}]={{{','.join(f for f in fields if f)}}}")
        lines.append(f"[{lua_string(group)}]={{{','.join(parts)}}},")
    lines.append("},")
    lines.append(f"spells = {{{','.join(str(int(i)) for i in spells or [])}}},")
    if commerce:  # bloc déjà prêt (commerce.lua_commerce)
        lines.append(commerce)
    if gaps:  # bloc déjà prêt (lua_gaps)
        lines.append(gaps)
    if nodes:  # points de récolte de la guilde (gather.lua_nodes : Gather.lua les affiche avec ceux du compte)
        lines.append(nodes)
    if flights:  # durée des vols de la guilde (flights.lua_flights : Flight.lua s'en sert après les vols du compte)
        lines.append(flights)
    if herbs:  # composants rares par herbe (gather.lua_herb_rates : infobulle des herbes, Herbs.lua)
        lines.append(herbs)
    if vendor:  # composants vendus par les marchands : prix d'achat à l'unité (fenêtre Métiers de l'addon)
        lines.append("vendor = {" + ",".join(f"[{int(k)}]={int(v)}" for k, v in sorted(vendor.items())) + "},")
    lines.append(f"found = {found}, total = {len(shown)} }}")
    return "\n".join(lines) + "\n"
