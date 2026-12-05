"""Journaux de combat du jeu (Logs/WoWCombatLog*.txt) : découpage en runs de donjon ou de raid.

Une ligne : « M/J HH:MM:SS.mmm  ÉVÉNEMENT,champ,champ,… » (deux espaces ; les clients récents écrivent aussi
l'année, « M/J/AAAA », et parfois un décalage horaire en fin d'heure). Les champs sont séparés par des virgules ; un
texte entre guillemets peut en contenir, et COMBATANT_INFO a des listes entre crochets et parenthèses.

Ce module ne lit que ce qui est stable d'une version du jeu à l'autre :
- ZONE_CHANGE,instanceID,"zone",difficultyID : entrée dans une zone (difficulté 0 : monde extérieur) ;
- ENCOUNTER_START,encounterID,"nom",difficultyID,taille[,instanceID] et
  ENCOUNTER_END,encounterID,"nom",difficultyID,taille,succès[,durée] : combats de boss ;
- COMBAT_LOG_VERSION,v,ADVANCED_LOG_ENABLED,0|1,BUILD_VERSION,x,PROJECT_ID,n : en tête de fichier ;
- pour tous les événements de combat, les 8 champs de base : GUID, nom, drapeaux et marques de la source puis de la
  cible. Les drapeaux disent si l'unité est un joueur (0x400) et s'il est dans le groupe du joueur qui enregistre
  (moi 0x1, groupe 0x2, raid 0x4) ;
- pour les événements SPELL_… et RANGE_…, juste après : numéro et nom du sort (relevés quand le groupe lance le sort
  ou le reçoit, pour que l'addon en lise le texte en jeu).

Les montants (dégâts, soins), les morts, les lancers et les effets de chaque section du run (combats de boss, paquets
de trash) : voir combatdetails.py, calé sur un vrai journal de Forever.

Un run : la suite des lignes passées dans une même instance de donjon ou de raid. Un aller-retour dehors (mort,
retour en fantôme) de moins de REENTRY_GAP ne coupe pas le run, sauf retour par l'entrée d'une autre aile (voir
WING_GAP). Un passage sans aucun combat n'est pas un run.

`analyze(path, …)` lit un fichier compressé (gzip) en continu, sans le charger en mémoire : prévu pour tourner dans
un processus à part (un gros journal prend plusieurs secondes).
"""
from __future__ import annotations

import gzip
import hashlib
import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .combatdetails import Details, advanced_end
from .dungeons import DUNGEONS, RAIDS

REENTRY_GAP = 30 * 60  # dehors moins longtemps que ça (mort, fantôme) : même run
# Retour dans l'instance par une entrée à plus de WING_GAP mètres de la première : autre aile, nouveau run (les ailes
# du Monastère écarlate ont toutes l'instance 189 ; leurs entrées sont à des centaines de mètres l'une de l'autre).
WING_GAP = 150
ENTRY_WINDOW = 60  # position d'entrée : la première du joueur dans la minute qui suit l'entrée
MAX_PENDING = 5000  # lignes gardées de côté au plus en attendant cette position
# Boss → aile, pour nommer le run (le jeu écrit « Monastère écarlate » pour toutes).
WING_BOSSES = {
    444: "Monastère écarlate : Cimetière", 445: "Monastère écarlate : Cimetière",
    2779: "Monastère écarlate : Cimetière",
    446: "Monastère écarlate : Bibliothèque", 447: "Monastère écarlate : Bibliothèque",
    448: "Monastère écarlate : Armurerie",
    449: "Monastère écarlate : Cathédrale", 450: "Monastère écarlate : Cathédrale",
}
MIN_RUN_SECONDS = 60  # plus court : simple passage dans l'instance
MAX_RUN_SPELLS = 3000  # sorts différents relevés par run (un raid en voit quelques centaines)
FLAG_GROUP = 0x7  # moi, groupe, raid
FLAG_PLAYER = 0x400
# Difficultés d'instance JcE (donjons et raids, toutes versions du jeu) ; 0 = monde extérieur.
RAID_DIFFICULTIES = {3, 4, 5, 6, 7, 9, 14, 15, 16, 17, 148, 151, 175, 176, 185, 186, 193, 215, 220, 226}
DUNGEON_DIFFICULTIES = {1, 2, 8, 23, 24, 40, 150, 173, 174, 192, 201, 205, 216}

LINE_RE = re.compile(
    r"^(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))? (\d{1,2}):(\d{2}):(\d{2})(?:\.(\d{1,4}))?(?:[+-]\d{1,2})?\s+(.*)$"
)


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", text.lower().replace("œ", "oe").translate(str.maketrans(
        "àâäéèêëîïôöùûüç", "aaaeeeeiioouuuc")))


# Nom de zone (français ou anglais, tel que le jeu l'écrit) → (nom français, « donjon » ou « raid »).
KNOWN_ZONES: dict[str, tuple[str, str]] = {}
for _d in DUNGEONS:
    KNOWN_ZONES[_norm(_d.name)] = KNOWN_ZONES[_norm(_d.english)] = (_d.name, "donjon")
for _r in RAIDS:
    KNOWN_ZONES[_norm(_r.name)] = KNOWN_ZONES[_norm(_r.english)] = (_r.name, "raid")


def zone_kind(name: str, difficulty: int) -> tuple[str, str] | None:
    """(nom affiché, « donjon » / « raid ») d'une zone d'instance JcE, None pour le reste (extérieur, champ de
    bataille…)."""
    known = KNOWN_ZONES.get(_norm(name))
    if known:
        return known
    if difficulty in RAID_DIFFICULTIES:
        return name, "raid"
    if difficulty in DUNGEON_DIFFICULTIES:
        return name, "donjon"
    return None


def split_fields(text: str) -> list[str]:
    """Champs d'une ligne : virgules hors guillemets et hors crochets ou parenthèses ; guillemets retirés."""
    out: list[str] = []
    buf: list[str] = []
    depth, quoted = 0, False
    for ch in text:
        if quoted:
            if ch == '"':
                quoted = False
            else:
                buf.append(ch)
        elif ch == '"':
            quoted = True
        elif ch in "[(":
            depth += 1
            buf.append(ch)
        elif ch in "])":
            depth -= 1
            buf.append(ch)
        elif ch == "," and depth <= 0:
            out.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    out.append("".join(buf))
    return out


def _int(value: str, default: int = 0) -> int:
    try:
        return int(value, 0) if value.startswith(("0x", "0X")) else int(value)
    except ValueError:
        return default


class Clock:
    """Heure d'une ligne → horodatage Unix. Le jeu écrit l'heure locale du PC qui enregistre, souvent sans l'année :
    le client envoie son décalage horaire (minutes à l'est d'UTC) et la date de modification du fichier, qui donne
    l'année (un journal de décembre relu en janvier reste en décembre)."""

    def __init__(self, tz_offset_min: int, file_mtime: float):
        self.offset = tz_offset_min * 60
        ref = datetime.fromtimestamp(file_mtime + self.offset, timezone.utc)
        self.ref_year, self.ref_month = ref.year, ref.month

    def parse(self, m: re.Match[str]) -> float:
        month, day = int(m.group(1)), int(m.group(2))
        year = int(m.group(3)) if m.group(3) else self.ref_year - (1 if month > self.ref_month else 0)
        if year < 100:
            year += 2000
        frac = m.group(7) or "0"
        local = datetime(year, month, day, int(m.group(4)), int(m.group(5)), int(m.group(6)), tzinfo=timezone.utc)
        return local.timestamp() + int(frac) / 10 ** len(frac) - self.offset


@dataclass
class Encounter:
    encounter_id: int
    name: str
    difficulty: int
    size: int
    start: float
    end: float | None = None
    success: bool | None = None

    def as_dict(self) -> dict[str, Any]:
        return {"id": self.encounter_id, "name": self.name, "difficulty": self.difficulty, "size": self.size,
                "start": round(self.start, 3), "end": round(self.end, 3) if self.end else None,
                "success": self.success}


@dataclass
class Run:
    instance_id: int
    zone: str
    kind: str
    difficulty: int
    start: float
    end: float
    lines: int = 0
    # GUID → nom (« Prénom-Royaume » tel que le jeu l'écrit) des joueurs du groupe vus pendant le run.
    players: dict[str, str] = field(default_factory=dict)
    encounters: list[Encounter] = field(default_factory=list)
    # Numéro → nom des sorts lancés ou reçus par le groupe.
    spells: dict[int, str] = field(default_factory=dict)
    details: Details | None = None
    entry: tuple[float, float] | None = None  # position du joueur qui enregistre à l'entrée (voir WING_GAP)

    def __post_init__(self) -> None:
        self.details = Details(self.players)

    def as_dict(self) -> dict[str, Any]:
        return {"instance_id": self.instance_id, "zone": self.zone, "kind": self.kind, "difficulty": self.difficulty,
                "start": round(self.start, 3), "end": round(self.end, 3), "lines": self.lines,
                "players": [{"guid": g, "name": n} for g, n in sorted(self.players.items(), key=lambda x: x[1])],
                "encounters": [e.as_dict() for e in self.encounters],
                "spells": {str(k): v for k, v in sorted(self.spells.items())},
                "details": self.details.result() if self.details is not None else None}


@dataclass
class Analysis:
    runs: list[Run] = field(default_factory=list)
    lines: int = 0
    unreadable: int = 0
    first: float | None = None
    last: float | None = None
    build: str = ""
    advanced: bool | None = None
    sha256: str = ""
    raw_size: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {"runs": [r.as_dict() for r in self.runs], "lines": self.lines, "unreadable": self.unreadable,
                "first": self.first, "last": self.last, "build": self.build, "advanced": self.advanced,
                "sha256": self.sha256, "raw_size": self.raw_size}


def _self_position(f: list[str]) -> tuple[str, tuple[float, float]] | None:
    """(GUID, (x, y)) du joueur qui enregistre, si la ligne a un bloc avancé à son sujet (drapeau « moi »)."""
    if len(f) < 9:
        return None
    i = 12 if f[0].startswith(("SPELL_", "RANGE_", "DAMAGE_")) else 9
    adv = advanced_end(f, i)
    if adv <= i:
        return None
    for guid, flags in ((f[1], f[3]), (f[5], f[7])):
        if guid == f[i] and guid.startswith("Player-") and _int(flags) & 0x1:
            try:
                return guid, (float(f[adv - 5]), float(f[adv - 4]))
            except ValueError:
                return None
    return None


def wing_name(run: Run) -> str | None:
    """Nom de l'aile d'après les boss affrontés (Monastère écarlate : toutes les ailes ont la même instance)."""
    wings = [WING_BOSSES[e.encounter_id] for e in run.encounters if e.encounter_id in WING_BOSSES]
    return max(set(wings), key=wings.count) if wings else None


def parse_lines(lines: Iterable[str], clock: Clock) -> Analysis:
    """Découpe une suite de lignes en runs (voir le haut du module)."""
    result = Analysis()
    run: Run | None = None
    outside_since: float | None = None  # sorti de l'instance du run en cours à cette heure (mort, fantôme…)
    encounter: Encounter | None = None
    # Retour dans l'instance du run : lignes gardées de côté jusqu'à la première position du joueur, qui dit s'il est
    # revenu par la même entrée (même run) ou par celle d'une autre aile (nouveau run).
    pending: list[tuple[float, list[str]]] | None = None
    pending_ts = 0.0

    def close() -> None:
        nonlocal run, encounter
        # Gardé s'il a duré, avec des joueurs, et qu'on s'y est battu (pas un simple aller-retour dans l'instance).
        if (run is not None and run.end - run.start >= MIN_RUN_SECONDS and run.players
                and (run.encounters or run.details is None or run.details.has_combat())):
            run.zone = wing_name(run) or run.zone
            result.runs.append(run)
        run, encounter = None, None

    def settle(pos: tuple[float, float] | None) -> None:
        """Fin de l'attente d'un retour dans l'instance : nouveau run si l'entrée est loin de la première."""
        nonlocal run, pending
        held, pending = pending or [], None
        if run is not None and pos is not None and run.entry is not None and math.dist(pos, run.entry) > WING_GAP:
            old = run
            close()
            run = Run(old.instance_id, old.zone, old.kind, old.difficulty, pending_ts, pending_ts)
            run.entry = pos
        for ts, f in held:
            handle(ts, f)

    def handle(ts: float, f: list[str]) -> None:
        nonlocal encounter
        event = f[0]
        if run is not None and outside_since is not None and ts - outside_since > REENTRY_GAP:
            close()
        if run is None:
            return
        if outside_since is None:
            run.end = ts
            run.lines += 1
        if run.entry is None and outside_since is None and ts - run.start < ENTRY_WINDOW:
            me = _self_position(f)
            if me is not None:
                run.entry = me[1]

        if event == "ENCOUNTER_START" and len(f) >= 5:
            encounter = Encounter(_int(f[1]), f[2], _int(f[3]), _int(f[4]), ts)
            run.encounters.append(encounter)
            run.details.boss_start(ts, f[2])
        elif event == "ENCOUNTER_END" and len(f) >= 6:
            eid = _int(f[1])
            target = encounter if encounter is not None and encounter.encounter_id == eid else None
            if target is None:  # fin sans début (journal lancé en plein combat)
                target = Encounter(eid, f[2], _int(f[3]), _int(f[4]), ts)
                run.encounters.append(target)
            target.end, target.success = ts, f[5] == "1"
            encounter = None
            run.details.boss_end(ts, f[2], f[5] == "1")
        elif len(f) >= 9 and outside_since is None:
            in_group = False
            for guid, name, flags in ((f[1], f[2], f[3]), (f[5], f[6], f[7])):
                if guid.startswith("Player-") and name and name != "nil":
                    bits = _int(flags)
                    if bits & FLAG_PLAYER and bits & FLAG_GROUP:
                        run.players.setdefault(guid, name)
                        in_group = True
            if in_group and len(f) >= 11 and event.startswith(("SPELL_", "RANGE_")):
                spell_id = _int(f[9])
                if spell_id > 0 and spell_id not in run.spells and len(run.spells) < MAX_RUN_SPELLS:
                    run.spells[spell_id] = f[10]
            run.details.line(ts, event, f)

    for raw in lines:
        m = LINE_RE.match(raw.rstrip("\r\n"))
        if m is None:
            if raw.strip():
                result.unreadable += 1
            continue
        result.lines += 1
        ts = clock.parse(m)
        if result.first is None:
            result.first = ts
        result.last = ts
        f = split_fields(m.group(8))
        event = f[0]

        if event == "COMBAT_LOG_VERSION":
            pairs = dict(zip(f[2::2], f[3::2]))
            result.build = pairs.get("BUILD_VERSION", result.build)
            if "ADVANCED_LOG_ENABLED" in pairs:
                result.advanced = pairs["ADVANCED_LOG_ENABLED"] == "1"
            continue
        if event == "ZONE_CHANGE" and len(f) >= 4:
            instance_id, zone, difficulty = _int(f[1]), f[2], _int(f[3])
            kind = zone_kind(zone, difficulty) if difficulty else None
            if run is not None and kind is not None and instance_id == run.instance_id:
                if outside_since is not None and run.entry is not None and ts - outside_since <= REENTRY_GAP:
                    if pending is None:
                        pending, pending_ts = [], ts
                outside_since = None  # retour dans la même instance
                continue
            if pending is not None:
                settle(None)
            if run is not None and outside_since is None:
                outside_since = ts
            if kind is not None:
                close()
                run = Run(instance_id, kind[0], kind[1], difficulty, ts, ts)
                outside_since = None
            continue

        if pending is not None:
            me = _self_position(f)
            if me is None and len(pending) < MAX_PENDING and ts - pending_ts < ENTRY_WINDOW:
                pending.append((ts, f))
                continue
            settle(me[1] if me is not None else None)
        handle(ts, f)
    if pending is not None:
        settle(None)
    close()
    return result


def analyze(path: str | Path, tz_offset_min: int, file_mtime: float) -> dict[str, Any]:
    """Analyse un journal compressé (gzip) ; renvoie un dict (pour passer d'un processus à l'autre), avec l'empreinte
    SHA-256 et la taille du fichier d'origine, pour vérifier qu'il est arrivé entier."""
    digest = hashlib.sha256()
    size = 0

    def lines() -> Iterable[str]:
        nonlocal size
        with gzip.open(path, "rb") as fh:
            for raw in fh:
                digest.update(raw)
                size += len(raw)
                yield raw.decode("utf-8", errors="replace")

    result = parse_lines(lines(), Clock(tz_offset_min, file_mtime))
    result.sha256, result.raw_size = digest.hexdigest(), size
    return result.as_dict()


def player_name(full: str) -> str:
    """Nom du perso tel que le site le connaît. Forever écrit « Prénom-Nom-Règles-Région » (« Hollie-Tétine-Normal-EU »
    → « Hollie Tétine ») ; ailleurs « Nom-Royaume » (« Elwyn-Forever » → « Elwyn »)."""
    parts = full.split("-")
    if len(parts) >= 3 and parts[-1].isalpha() and parts[-1].isupper() and len(parts[-1]) <= 3:
        parts = parts[:-2]  # règles du royaume (Normal…) et région (EU, US…)
    elif len(parts) == 2:
        parts = parts[:1]
    return " ".join(p for p in parts if p) or full
