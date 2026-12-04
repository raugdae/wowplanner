"""Détails d'un run de journal de combat : dégâts, soins, dégâts subis, morts, lancers et effets, par section (combats
de boss, et paquets de trash entre deux).

Place des champs vérifiée sur un vrai journal de WoW Forever (BUILD_VERSION 1.60.1, COMBAT_LOG_VERSION 22, journal
avancé activé, décembre 2026) :
- après les 8 champs de base (source puis cible : GUID, nom, drapeaux, marques), les événements SPELL_…, RANGE_… et
  DAMAGE_SHIELD… ont le sort (numéro, nom, école) ; les SWING_… n'en ont pas ;
- journal avancé : un bloc d'infos d'unité (GUID, GUID du maître pour un familier, vie, vie max, puissance d'attaque,
  puissance des sorts, armure, …, ressource, x, y, carte, orientation, niveau). Il fait 19 champs sur Forever (17 sur
  le jeu actuel) : on le repère à sa forme (un GUID au début, « x, y, carte, orientation, niveau » à la fin) plutôt
  qu'à sa taille ;
- ENVIRONMENTAL_DAMAGE : le type (Falling, Fire, Lava…) vient après ce bloc ;
- dégâts : montant (dépassement compris), montant de base, dépassement (-1 : aucun), école, résisté, bloqué, absorbé,
  critique (1 ou nil), érafle, écrasant[, type de cible « ST » / « AOE »] ;
- soins : montant, montant de base, soins en trop, absorbé, critique ;
- une attaque au corps à corps arrive en SWING_DAMAGE, en SWING_DAMAGE_LANDED, ou les deux (même instant, même
  montant) : la seconde est alors ignorée.

Les montants comptés sont les dégâts réellement infligés (sans le dépassement) et les soins utiles (sans les soins en
trop). Les familiers comptent pour leur maître (GUID du maître dans le bloc avancé, ou SPELL_SUMMON).

Positions (onglet Carte, replay du run) : le bloc avancé donne x, y et la carte (numéro de carte de l'interface, un
par étage) de l'unité qu'il décrit. Elles sont relevées pour les joueurs du groupe et les monstres hostiles : au plus
une toutes les SAMPLE_GAP secondes tant que l'unité bouge peu, et dès qu'elle a bougé de SAMPLE_MOVE mètres.
"""
from __future__ import annotations

import re
from typing import Any

STEP = 5  # secondes par tranche de la timeline
TRASH_GAP = 20  # sans dégâts du groupe (infligés ou subis) plus longtemps : le paquet de trash suivant
PRE_PULL = 3  # lancers juste avant le premier coup : comptés dans le paquet
MAX_EVENTS = 1500  # lancers gardés par joueur et par section
MAX_INTERVALS = 4000  # périodes d'effet gardées par joueur
MELEE_ID, PET_MELEE_ID = 0, -1
FLAG_FRIENDLY = 0x10
SCHOOLS = {1: "physical", 2: "holy", 4: "fire", 8: "nature", 16: "frost", 32: "shadow", 64: "arcane"}
ENVIRONMENT = {"falling": "Chute", "drowning": "Noyade", "fatigue": "Épuisement", "fire": "Feu", "lava": "Lave",
               "slime": "Vase"}
DAMAGE_EVENTS = {"SWING_DAMAGE", "SWING_DAMAGE_LANDED", "RANGE_DAMAGE", "SPELL_DAMAGE", "SPELL_PERIODIC_DAMAGE",
                 "DAMAGE_SHIELD", "DAMAGE_SPLIT", "SPELL_BUILDING_DAMAGE", "ENVIRONMENTAL_DAMAGE"}
HEAL_EVENTS = {"SPELL_HEAL", "SPELL_PERIODIC_HEAL"}
FLAG_HOSTILE = 0x40
SAMPLE_GAP, SAMPLE_MOVE, SAMPLE_MIN = 4.0, 2.0, 0.5  # secondes, mètres, secondes entre deux positions gardées
MAX_PLAYER_POINTS, MAX_MOB_POINTS, MAX_MOBS = 6000, 400, 2000
# COMBATANT_INFO (Forever 1.60.1, au début de chaque combat de boss, journal avancé) : GUID, camp, force, agilité,
# endurance, intelligence, esprit, 16 champs à zéro, armure, spé du jeu, [talents (nœud, ?, rang)], (JcJ),
# [19 emplacements (objet, niveau d'objet, …)], [effets actifs : GUID de la source, sort, 1 …], …
COMBATANT_STATS = ("str", "agi", "sta", "int", "spi")
NO_ILVL_SLOTS = {3, 18}  # chemise, tabard : pas comptés dans le niveau d'objet
_TALENT = re.compile(r"\((\d+),(\d+),(\d+)\)")
_ITEM = re.compile(r"\((\d+),(\d+),\(")


def _int(value: str, default: int = 0) -> int:
    try:
        return int(value, 0) if value.startswith(("0x", "0X")) else int(value)
    except ValueError:
        return default


def _guid_like(value: str) -> bool:
    return value == "0000000000000000" or value.startswith(("Player-", "Creature-", "Pet-", "Vehicle-", "GameObject-"))


def _whole(value: str) -> bool:
    return value.lstrip("-").isdigit()


def advanced_end(f: list[str], i: int) -> int:
    """Indice du premier champ après le bloc avancé qui commence en i (i s'il n'y en a pas)."""
    if i >= len(f) or not _guid_like(f[i]):
        return i
    for j in range(i + 2, len(f) - 4):
        if ("." in f[j] and "." in f[j + 1] and "." in f[j + 3] and _whole(f[j + 2]) and _whole(f[j + 4])):
            return j + 5
    return i


def school_name(value: str) -> str:
    bits = _int(value)
    return SCHOOLS.get(bits, "physical" if not bits else next((n for b, n in SCHOOLS.items() if bits & b), ""))


class Details:
    """Accumule les détails d'un run, ligne après ligne (voir combatlog.parse_lines)."""

    def __init__(self, players: dict[str, str]):
        self.players = players  # GUID → nom des joueurs du groupe (rempli par combatlog au fil des lignes)
        self.segments: list[dict[str, Any]] = []
        self.boss: dict[str, Any] | None = None
        self.trash: dict[str, Any] | None = None
        self.trash_count = 0
        self.data: dict[str, dict[str, dict[str, Any]]] = {}  # section → genre → joueur → …
        self.timeline: dict[str, dict[str, dict[str, list[float]]]] = {"damage": {}, "healing": {}}
        self.deaths: list[dict[str, Any]] = []
        self.spell_info: dict[str, dict[str, Any]] = {}
        self.offensive: set[int] = set()  # sorts qui ont infligé des dégâts (offensifs, même s'ils soignent aussi)
        self.owners: dict[str, str] = {}  # familier → maître
        self.pending: dict[tuple[str, int], float] = {}  # incantation commencée : (joueur, sort) → heure
        self.last_cast: dict[tuple[str, int], tuple[float, list[Any], dict[str, Any]]] = {}
        self.open_effects: dict[tuple[str, str, int], tuple[float, list[Any], dict[str, Any]]] = {}
        self.recent_casts: list[tuple[float, str, list[Any], int]] = []  # avant le premier coup d'un paquet
        self.open_auras: dict[tuple[str, int], tuple[float, str]] = {}
        self.intervals: dict[str, list[tuple[int, str, float, float]]] = {}  # joueur → (sort, BUFF/DEBUFF, début, fin)
        self.applications: dict[tuple[str, int], int] = {}
        self.swings: dict[tuple[str, str, int], float] = {}
        self.last_hit: dict[str, tuple[float, str]] = {}  # joueur → (heure, qui l'a frappé en dernier)
        self.combatants: dict[str, dict[str, Any]] = {}  # joueur → talents, équipement, stats (COMBATANT_INFO)
        self.tracks: dict[str, dict[str, Any]] = {}  # joueur ou monstre → nom, positions, mort (onglet Carte)
        self.mobs = 0
        self.end = 0.0

    # ------------------------------------------------------------ sections

    def boss_start(self, ts: float, name: str) -> None:
        self.trash = None
        self.boss = self._new_segment("boss", name, ts)

    def boss_end(self, ts: float, name: str, success: bool) -> None:
        seg = self.boss
        if seg is None:  # fin sans début (journal lancé en plein combat) : pas de section
            return
        seg["end"], seg["success"] = max(seg["start"], ts), success
        self.boss = None

    def _new_segment(self, kind: str, name: str, ts: float) -> dict[str, Any]:
        seg = {"key": f"s{len(self.segments) + 1}", "kind": kind, "name": name, "start": ts, "end": ts,
               "success": None}
        self.segments.append(seg)
        self.data[seg["key"]] = {k: {} for k in ("damage", "healing", "casts", "taken", "events")}
        return seg

    def _segment(self, ts: float, fight: bool) -> dict[str, Any] | None:
        """Section de l'instant ts. `fight` : dégâts du groupe (infligés ou subis), qui ouvrent ou prolongent un
        paquet de trash ; le reste (lancers, soins) ne compte que dans une section en cours."""
        if self.boss is not None:
            self.boss["end"] = max(self.boss["end"], ts)
            return self.boss
        seg = self.trash
        if seg is not None and ts - seg["end"] <= TRASH_GAP:
            if fight:
                seg["end"] = max(seg["end"], ts)
            return seg
        if not fight:
            return None
        self.trash_count += 1
        seg = self._new_segment("trash", f"Trash {self.trash_count}", ts)
        self.trash = seg
        early = [c for c in self.recent_casts if ts - c[0] <= PRE_PULL]
        if early:
            seg["start"] = min(c[0] - c[3] for c in early)
            for cast_ts, guid, event, _ in early:
                self._add_event(seg, guid, event, cast_ts - event[2])
        self.recent_casts = []
        return seg

    # ------------------------------------------------------------ qui agit

    def _actor(self, guid: str, name: str) -> tuple[str | None, bool]:
        """(joueur du groupe à qui revient l'action, est-ce son familier ?)."""
        if guid in self.players:
            return guid, False
        owner = self.owners.get(guid)
        if owner and owner in self.players:
            return owner, True
        return None, False

    def _spell(self, spell_id: int, name: str, school: str, ally: bool = False) -> None:
        info = self.spell_info.setdefault(str(spell_id), {"name": name, "school": school})
        if ally:
            info["target"] = "ally"

    def _combatant(self, f: list[str]) -> None:
        """Talents, équipement, stats et effets d'un joueur au début d'un combat de boss (le plus récent est gardé) :
        ce que le jeu avait vraiment à ce moment-là, plus juste que l'armurerie lue plus tard."""
        start = next((i for i, x in enumerate(f) if x.startswith("[")), None)
        if start is None or start < 9 or not f[1].startswith("Player-"):
            return
        info: dict[str, Any] = {"nodes": [[int(n), int(r)] for n, _, r in _TALENT.findall(f[start]) if int(r) > 0]}
        stats = {k: _int(v) for k, v in zip(COMBATANT_STATS, f[3:8])}
        stats["armor"] = _int(f[start - 2])
        info["stats"] = stats
        if len(f) > start + 2 and f[start + 2].startswith("["):
            gear = [[slot, int(item), int(ilvl)] for slot, (item, ilvl) in enumerate(_ITEM.findall(f[start + 2]))
                    if int(item) > 0]
            info["gear"] = gear
            levels = [g[2] for g in gear if g[0] not in NO_ILVL_SLOTS and g[2] > 0]
            if levels:
                info["ilvl"] = round(sum(levels) / len(levels))
        if len(f) > start + 3 and f[start + 3].startswith("["):
            parts = f[start + 3].strip("[]").split(",")
            info["auras"] = sorted({_int(parts[i]) for i in range(1, len(parts), 3) if _int(parts[i]) > 0})
        self.combatants[f[1]] = info

    # ------------------------------------------------------------ lignes

    def line(self, ts: float, event: str, f: list[str]) -> None:
        self.end = ts
        if event == "COMBATANT_INFO":
            self._combatant(f)
            return
        src, src_name, dst, dst_name, dst_flags = f[1], f[2], f[5], f[6], _int(f[7])
        spelled = event.startswith(("SPELL_", "RANGE_", "DAMAGE_"))
        i = 12 if spelled else 9
        adv = advanced_end(f, i)
        if adv > i:
            self._position(ts, f, i, adv)
        if adv > i and f[i + 1] not in ("0000000000000000", "") and f[i].startswith(("Pet-", "Creature-")):
            self.owners[f[i]] = f[i + 1]
        if event == "SPELL_SUMMON" and src in self.players:
            self.owners[dst] = src
        if event in DAMAGE_EVENTS:
            self._damage(ts, event, f, src, src_name, dst, dst_name, dst_flags, spelled, adv)
        elif event in HEAL_EVENTS:
            self._heal(ts, f, src, src_name, adv)
        elif event == "SPELL_CAST_START" and src in self.players:
            self.pending[(src, _int(f[9]))] = ts
        elif event == "SPELL_CAST_SUCCESS" and src in self.players:
            self._cast(ts, f, src)
        elif event == "SPELL_CAST_FAILED" and src in self.players:
            started = self.pending.pop((src, _int(f[9])), None)
            if started is not None and ts - started < 15:
                seg = self._segment(ts, False)
                if seg is not None:
                    self._spell(_int(f[9]), f[10], school_name(f[11]))
                    self._add_event(seg, src, [0, _int(f[9]), round(ts - started, 2), 0, "interrupted"], started)
        elif event in ("SPELL_AURA_APPLIED", "SPELL_AURA_REFRESH", "SPELL_AURA_REMOVED") and len(f) >= 13:
            self._aura(ts, event, f, src, dst)
        elif event in ("UNIT_DIED", "UNIT_DESTROYED") and dst in self.tracks and dst not in self.players:
            self.tracks[dst]["died"] = ts
        elif event in ("UNIT_DIED", "UNIT_DESTROYED", "SPELL_INSTAKILL") and dst in self.players:
            # Dernier champ de UNIT_DIED à 1 : inconscient, pas mort (Feindre la mort du chasseur : il tire encore
            # la seconde d'après). Vu sur Forever 1.60.1 ; les vraies morts ont 0.
            if event == "UNIT_DIED" and len(f) >= 10 and f[9] == "1":
                return
            if event == "SPELL_INSTAKILL":
                self.last_hit[dst] = (ts, src_name)
            if not self.deaths or self.deaths[-1]["guid"] != dst or ts - self.deaths[-1]["ts"] > 2:
                hit = self.last_hit.get(dst)
                self.deaths.append({"guid": dst, "ts": round(ts, 3),
                                    "by": hit[1] if hit and ts - hit[0] < 15 else ""})
                self._segment(ts, True)

    def _position(self, ts: float, f: list[str], i: int, adv: int) -> None:
        """Position de l'unité du bloc avancé (joueur du groupe ou monstre hostile), échantillonnée."""
        who = f[i]
        player = who in self.players
        if not player:
            flags = _int(f[3]) if who == f[1] else _int(f[7]) if who == f[5] else 0
            if not who.startswith(("Creature-", "Vehicle-")) or not flags & FLAG_HOSTILE:
                return
        try:
            x, y, mapid = round(float(f[adv - 5]), 1), round(float(f[adv - 4]), 1), int(f[adv - 3])
        except ValueError:
            return
        unit = self.tracks.get(who)
        if unit is None:
            if not player:
                if self.mobs >= MAX_MOBS:
                    return
                self.mobs += 1
            name = f[2] if who == f[1] else f[6] if who == f[5] else self.players.get(who, "")
            unit = self.tracks[who] = {"name": name, "pts": [], "seen": None}
        pts, point = unit["pts"], (ts, x, y, mapid)
        if pts:
            lt, lx, ly, lm = pts[-1]
            moved = (x - lx) ** 2 + (y - ly) ** 2 >= SAMPLE_MOVE ** 2
            if mapid == lm and ts - lt < (SAMPLE_MIN if moved else SAMPLE_GAP):
                unit["seen"] = point
                return
            if len(pts) >= (MAX_PLAYER_POINTS if player else MAX_MOB_POINTS):
                return
            seen = unit["seen"]
            # Resté sur place jusqu'à la dernière fois qu'on l'a vu : ce point-là d'abord, pour que le replay ne
            # l'étale pas sur tout le trajet.
            if moved and seen is not None and seen[0] - lt > SAMPLE_MIN and seen[1:] == (lx, ly, lm):
                pts.append(seen)
        pts.append(point)
        unit["seen"] = None

    def _damage(self, ts: float, event: str, f: list[str], src: str, src_name: str, dst: str, dst_name: str,
                dst_flags: int, spelled: bool, adv: int) -> None:
        k = adv
        if event == "ENVIRONMENTAL_DAMAGE":
            env, k = f[k] if k < len(f) else "", k + 1
            spell_id, spell_name, school = 0, ENVIRONMENT.get(env.lower(), env), "physical"
            src_name = ENVIRONMENT.get(env.lower(), env) or "Environnement"
        elif spelled:
            spell_id, spell_name, school = _int(f[9]), f[10], school_name(f[11])
        else:
            spell_id, spell_name, school = MELEE_ID, "Attaque", "physical"
        if k + 7 >= len(f):
            return
        amount, overkill = _int(f[k]), _int(f[k + 2])
        dealt = max(0, amount - max(0, overkill))
        crit = f[k + 7] == "1"
        if event.startswith("SWING_"):  # SWING_DAMAGE puis SWING_DAMAGE_LANDED pour le même coup
            key = (src, dst, amount)
            seen = self.swings.get(key)
            if seen is not None and ts - seen <= 0.05:
                del self.swings[key]
                return
            if len(self.swings) > 2000:
                self.swings = {k2: t for k2, t in self.swings.items() if ts - t <= 1}
            self.swings[key] = ts
        actor, pet = self._actor(src, src_name)
        if actor is not None and not dst_flags & FLAG_FRIENDLY and dst not in self.players:
            seg = self._segment(ts, True)
            if pet:
                spell_id = PET_MELEE_ID if spell_id == MELEE_ID else spell_id
                spell_name = f"Familier : {spell_name}"
            self._spell(spell_id, spell_name, school)
            self.offensive.add(spell_id)
            self._add(seg, "damage", actor, spell_id, spell_name, dealt, crit, ts)
        if dst in self.players and src not in self.players:
            seg = self._segment(ts, True)
            self.last_hit[dst] = (ts, src_name or "?")
            rows = self.data[seg["key"]]["taken"].setdefault(dst, {})
            row = rows.setdefault((src_name or "?", spell_name), [src_name or "?", spell_name, 0, 0])
            row[2] += dealt
            row[3] += 1

    def _heal(self, ts: float, f: list[str], src: str, src_name: str, k: int) -> None:
        actor, pet = self._actor(src, src_name)
        if actor is None or k + 4 >= len(f):
            return
        seg = self._segment(ts, False)
        if seg is None:
            return
        spell_id, spell_name = _int(f[9]), f[10]
        if pet:
            spell_name = f"Familier : {spell_name}"
        useful = max(0, _int(f[k]) - max(0, _int(f[k + 2])))
        self._spell(spell_id, spell_name, school_name(f[11]), ally=True)
        self._add(seg, "healing", actor, spell_id, spell_name, useful, f[k + 4] == "1", ts)

    def _add(self, seg: dict[str, Any], kind: str, guid: str, spell_id: int, name: str, amount: int, crit: bool,
             ts: float) -> None:
        rows = self.data[seg["key"]][kind].setdefault(guid, {})
        row = rows.setdefault(spell_id, [spell_id, name, 0, 0, 0, 0])
        row[2] += amount
        row[3] += 1
        row[4] += crit
        row[5] = max(row[5], amount)
        if amount:
            series = self.timeline[kind].setdefault(guid, {}).setdefault(seg["key"], [])
            slot = max(0, int((ts - seg["start"]) // STEP))
            if slot >= len(series):
                series.extend([0] * (slot + 1 - len(series)))
            series[slot] += amount

    def _cast(self, ts: float, f: list[str], src: str) -> None:
        spell_id = _int(f[9])
        started = self.pending.pop((src, spell_id), None)
        cast = round(ts - started, 2) if started is not None and 0 < ts - started < 15 else 0
        self._spell(spell_id, f[10], school_name(f[11]))
        event = [0, spell_id, cast, 0, "ok"]
        seg = self._segment(ts, False)
        if seg is not None:
            self._add_event(seg, src, event, ts - cast)
        else:  # peut-être le premier sort d'un paquet : gardé quelques secondes
            self.recent_casts = [c for c in self.recent_casts if ts - c[0] <= PRE_PULL] + [(ts, src, event, cast)]
        self.last_cast[(src, spell_id)] = (ts, event, seg or {})

    def _add_event(self, seg: dict[str, Any], guid: str, event: list[Any], start: float) -> None:
        event[0] = round(max(0.0, start - seg["start"]), 2)
        events = self.data[seg["key"]]["events"].setdefault(guid, [])
        if len(events) < MAX_EVENTS:
            events.append(event)
            counts = self.data[seg["key"]]["casts"].setdefault(guid, {})
            if event[4] != "interrupted":
                row = counts.setdefault(event[1], [event[1], self.spell_info[str(event[1])]["name"], 0])
                row[2] += 1

    def _aura(self, ts: float, event: str, f: list[str], src: str, dst: str) -> None:
        spell_id, kind = _int(f[9]), f[12]
        if src in self.players and event == "SPELL_AURA_APPLIED":  # effet d'un sort lancé : sa durée
            last = self.last_cast.get((src, spell_id))
            if last is not None and ts - last[0] <= 1.0 and not last[1][3]:
                self.open_effects[(src, dst, spell_id)] = (ts, last[1], last[2])
        elif event == "SPELL_AURA_REMOVED":
            effect = self.open_effects.pop((src, dst, spell_id), None)
            if effect is not None:
                effect[1][3] = round(ts - effect[0], 2)
        if dst not in self.players:
            return
        self._spell(spell_id, f[10], school_name(f[11]), ally=kind == "BUFF")
        key = (dst, spell_id)
        if event == "SPELL_AURA_APPLIED":
            if key not in self.open_auras:
                self.open_auras[key] = (ts, kind)
            self.applications[key] = self.applications.get(key, 0) + 1
        elif event == "SPELL_AURA_REFRESH":
            if key not in self.open_auras:
                self.open_auras[key] = (ts, kind)
        else:
            start, kind = self.open_auras.pop(key, (None, kind))
            if start is None:  # posé avant le début du run
                start = self.segments[0]["start"] if self.segments else ts
                self.applications[key] = self.applications.get(key, 0) + 1
            self._interval(dst, spell_id, kind, start, ts)

    def _interval(self, guid: str, spell_id: int, kind: str, start: float, end: float) -> None:
        rows = self.intervals.setdefault(guid, [])
        if len(rows) < MAX_INTERVALS and end > start:
            rows.append((spell_id, kind, start, end))

    # ------------------------------------------------------------ résultat

    def _kept_segments(self) -> list[dict[str, Any]]:
        return [s for s in self.segments if s["end"] > s["start"] or s["kind"] == "boss"]

    def has_combat(self) -> bool:
        """Au moins un combat (paquet de trash ou boss) : sinon le run n'est qu'un passage dans l'instance."""
        return bool(self.segments)

    def result(self) -> dict[str, Any] | None:
        segments = self._kept_segments()
        if not segments:
            return None
        for (guid, spell_id), (start, kind) in list(self.open_auras.items()):
            self._interval(guid, spell_id, kind, start, self.end)
        for (_src, _dst, _sid), (start, event, _seg) in self.open_effects.items():
            event[3] = round(self.end - start, 2)
        # Type d'effet : affaiblissement, effet durable (au moins une minute en moyenne), ou effet bref (proc).
        lengths: dict[int, list[float]] = {}
        for rows in self.intervals.values():
            for spell_id, kind, start, end in rows:
                lengths.setdefault(spell_id, []).append(end - start)
        auras: dict[str, dict[str, list[list[Any]]]] = {s["key"]: {} for s in segments}
        spans: dict[str, dict[str, list[list[Any]]]] = {s["key"]: {} for s in segments}
        for guid, rows in self.intervals.items():
            for spell_id, raw_kind, start, end in rows:
                kind = "debuff" if raw_kind == "DEBUFF" else (
                    "buff" if sum(lengths[spell_id]) / len(lengths[spell_id]) >= 60 else "proc")
                for seg in segments:
                    s, e = max(start, seg["start"]), min(end, seg["end"])
                    if e <= s:
                        continue
                    spans[seg["key"]].setdefault(guid, []).append(
                        [spell_id, kind, round(s - seg["start"], 2), round(e - seg["start"], 2)])
                    mine = auras[seg["key"]].setdefault(guid, {})
                    row = mine.setdefault(spell_id, [spell_id, self.spell_info[str(spell_id)]["name"], kind, 0, 0])
                    row[3] += 1 if start >= seg["start"] else 0
                    row[4] += e - s
        for by_guid in auras.values():
            for rows in by_guid.values():
                for row in rows.values():
                    row[3] = max(1, row[3])
                    row[4] = round(row[4])
        for spell_id in self.offensive:  # Peste dévorante : dégâts, et un soin pour le lanceur
            info = self.spell_info.get(str(spell_id))
            if info and info.get("target") == "ally":
                info["target"] = "enemy"
        keys = {s["key"] for s in segments}
        out: dict[str, Any] = {
            "segments": [{**s, "start": round(s["start"], 3), "end": round(s["end"], 3)} for s in segments],
            "players": {g: c for g, c in self.combatants.items() if g in self.players}, "deaths": self.deaths, "spell_info": self.spell_info,
            "timeline": {"step": STEP, **{kind: {g: {k: v for k, v in by_seg.items() if k in keys}
                                                 for g, by_seg in per.items()} for kind, per in self.timeline.items()}},
            "auras": {k: {g: list(r.values()) for g, r in v.items()} for k, v in auras.items()},
            "aura_spans": spans,
        }
        for kind in ("damage", "healing", "casts", "taken"):
            out[kind] = {k: {g: list(r.values()) for g, r in self.data[k][kind].items()} for k in keys}
        out["events"] = {k: self.data[k]["events"] for k in keys}
        out["tracks"] = self._tracks(segments)
        return out

    def _tracks(self, segments: list[dict[str, Any]]) -> dict[str, Any] | None:
        """Positions pour le replay : {t0, units: {GUID: {name, kind (player, mob, boss), npc, pts: [[t, x, y,
        carte]], died}}}, heures en secondes depuis t0 (le premier point)."""
        units = {g: u for g, u in self.tracks.items() if u["pts"]}
        if not units:
            return None
        t0 = min(u["pts"][0][0] for u in units.values())
        bosses = {s["name"] for s in segments if s["kind"] == "boss"}
        out: dict[str, Any] = {}
        for guid, unit in units.items():
            kind = "player" if guid in self.players else "boss" if unit["name"] in bosses else "mob"
            row: dict[str, Any] = {"name": unit["name"], "kind": kind,
                                   "pts": [[round(t - t0, 1), x, y, m] for t, x, y, m in unit["pts"]]}
            if kind != "player":
                parts = guid.split("-")
                row["npc"] = _int(parts[5]) if len(parts) > 5 else 0
            if unit.get("died") is not None:
                row["died"] = round(unit["died"] - t0, 1)
            out[guid] = row
        return {"t0": round(t0, 3), "units": out}
