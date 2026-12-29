"""Hauts faits d'exploration d'un perso et itinéraire pour découvrir ce qui manque (outil « exploration » du
Conseiller IA).

L'état vient de deux sources, réunies (une sous-zone découverte dans l'une est découverte) :
- l'armurerie Blizzard (hauts faits du perso, relus à chaque synchro : db.character_achievements) : pour chaque haut
  fait « Exploration de <zone> », chaque critère est une sous-zone, remplie ou non. Blizzard ne la met à jour qu'après
  une déconnexion du jeu, parfois avec des heures de retard ;
- le relevé de l'addon (addon 1.20, db.game_exploration), envoyé par le client à chaque synchro : à jour en jeu. Ses
  critères sont reconnus par le numéro de l'armurerie (CriteriaTree), celui de Criteria, celui du calque de carte
  (assetID) ou, à défaut, par leur nom.
La découverte des sous-zones est propre à chaque perso (contrairement aux hauts faits d'héritage, partagés sur le
compte).

La position des sous-zones vient des tables du jeu (static/exploration.json, généré par tools/exploration_map.py) :
coordonnées sur la carte de la zone (comme /way) et dans le monde (en mètres, pour les distances). Les hauts faits
d'exploration sont reconnus à leurs critères (présents dans ce fichier) : aucun numéro de haut fait écrit en dur."""
from __future__ import annotations

import json
import math
import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

DATA = Path(__file__).parent / "static" / "exploration.json"
WALK, MOUNT = 7.0, 11.2       # vitesse à pied et sur une monture à 60 % (mètres par seconde)
MOUNT_LEVEL = 40              # niveau de la première monture
DANGER = 3                    # sous-zone signalée quand son niveau dépasse celui du perso d'autant
ARMORY, ADDON = "armurerie", "addon"
FLY_FROM = 1500               # au-delà de cette distance (m) jusqu'à l'étape suivante, on conseille le maître de vol
MAX_ROUTE = 300               # sous-zones au plus dans un itinéraire (un continent entier en compte moins)


@lru_cache(maxsize=1)
def data() -> dict[str, Any]:
    return json.loads(DATA.read_text(encoding="utf-8"))


@dataclass
class SubZone:
    criterion: int
    name: str
    zone: str
    continent: str
    level: int
    x: float
    y: float
    wx: float
    wy: float
    sources: set[str] = field(default_factory=set)  # ARMORY, ADDON : qui la dit découverte

    @property
    def done(self) -> bool:
        return bool(self.sources)


@dataclass
class ZoneState:
    achievement_id: int
    achievement: str
    name: str
    continent: str
    levels: tuple[int, int]
    completed_at: int | None
    subzones: list[SubZone] = field(default_factory=list)
    completed_by: set[str] = field(default_factory=set)

    @property
    def found(self) -> int:
        return sum(1 for s in self.subzones if s.done)

    @property
    def missing(self) -> list[SubZone]:
        return [s for s in self.subzones if not s.done]

    @property
    def complete(self) -> bool:
        return bool(self.completed_by) or not self.missing


def _key(text: str | None) -> str:
    text = unicodedata.normalize("NFKD", (text or "").replace("’", "'"))
    return re.sub(r"[^a-z0-9]+", " ", "".join(c for c in text if not unicodedata.combining(c)).lower()).strip()


def _addon_done(entry: dict[str, Any], kids: list[dict[str, Any]], areas: dict[str, Any]) -> set[int]:
    """Critères (numéros de l'armurerie) qu'un haut fait du relevé de l'addon dit remplis : reconnus par numéro de
    CriteriaTree, de Criteria, de calque (assetID), ou par le nom de la sous-zone."""
    by_number: dict[int, int] = {}
    by_asset: dict[int, int] = {}
    by_name: dict[str, int] = {}
    for k in kids:
        p = areas[str(k["id"])]
        by_number[k["id"]] = k["id"]
        if p.get("cr"):
            by_number.setdefault(p["cr"], k["id"])
        if p.get("ov"):
            by_asset[p["ov"]] = k["id"]
        for name in (k.get("description"), p["name"]):
            if name:
                by_name.setdefault(_key(name), k["id"])
    done = set()
    for c in entry.get("criteria") or []:
        if not c.get("done"):
            continue
        number = c.get("id") or 0  # l'addon met l'index du critère quand le jeu ne donne pas son numéro
        hit = (by_number.get(number) if number >= 100 else None) or by_asset.get(c.get("asset") or 0) or by_name.get(_key(c.get("name")))
        if hit:
            done.add(hit)
    return done


def zone_states(achievements: list[dict[str, Any]], rows: list[dict[str, Any]],
                addon: list[dict[str, Any]] | None = None) -> list[ZoneState]:
    """Zones à explorer d'un perso : `achievements` = catalogue (db.achievement_catalog), `rows` = ses hauts faits
    dans l'armurerie (lignes de db.member_achievements de ce perso), `addon` = hauts faits d'exploration du relevé de
    l'addon (db.game_exploration). Un haut fait d'exploration de zone est un haut fait dont les critères sont des
    sous-zones connues ; obtenu (dans l'une ou l'autre source), toutes ses sous-zones comptent comme découvertes
    (l'armurerie ne détaille pas toujours les critères d'un haut fait obtenu)."""
    areas, zones = data()["areas"], data()["zones"]
    mine = {r["achievement_id"]: r for r in rows}
    game = {a["id"]: a for a in addon or [] if isinstance(a, dict) and a.get("id")}
    out = []
    for a in achievements:
        kids = [k for k in (a.get("criteria") or {}).get("children") or [] if str(k["id"]) in areas]
        if not kids:
            continue
        row = mine.get(a["id"]) or {}
        entry = game.get(a["id"]) or {}
        completed = row.get("completed_at") or entry.get("date") or None
        by: set[str] = set()
        if row.get("completed_at"):
            by.add(ARMORY)
        if entry.get("done"):
            by.add(ADDON)
        if by and completed is None:
            completed = 0
        armory_done = {c[0] for c in (row.get("progress") or {}).get("children") or []
                       if isinstance(c, (list, tuple)) and len(c) >= 3 and c[2]}
        addon_done = _addon_done(entry, kids, areas) if entry else set()
        first = areas[str(kids[0]["id"])]
        zone = zones.get(str(first["zone"])) or {}
        state = ZoneState(a["id"], a["name"], zone.get("name") or a["name"], zone.get("continent") or "?",
                          tuple(zone.get("levels") or (0, 0)), completed if by else None, completed_by=by)
        for k in kids:
            p = areas[str(k["id"])]
            sources = set(by)
            if k["id"] in armory_done:
                sources.add(ARMORY)
            if k["id"] in addon_done:
                sources.add(ADDON)
            state.subzones.append(SubZone(
                k["id"], k.get("description") or p["name"], state.name, state.continent, p["level"],
                p["x"], p["y"], p["wx"], p["wy"], sources=sources))
        out.append(state)
    out.sort(key=lambda z: (z.continent, z.levels, z.name))
    return out


# ------------------------------------------------------------------ itinéraire


def _dist(a: tuple[float, float], b: tuple[float, float]) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _pos(s: SubZone) -> tuple[float, float]:
    return s.wx, s.wy


def _length(start: tuple[float, float] | None, path: list[SubZone]) -> float:
    points = ([start] if start else []) + [_pos(s) for s in path]
    return sum(_dist(p, q) for p, q in zip(points, points[1:]))


def _nearest_path(start: tuple[float, float], points: list[SubZone]) -> list[SubZone]:
    left, path, here = list(points), [], start
    while left:
        best = min(left, key=lambda s: _dist(here, _pos(s)))
        left.remove(best)
        path.append(best)
        here = _pos(best)
    return path


def _two_opt(start: tuple[float, float], path: list[SubZone]) -> list[SubZone]:
    """Améliore un chemin ouvert (départ fixé, arrivée libre) en décroisant ses segments ; nombre de passes borné
    pour rester rapide sur un continent entier."""
    passes = max(2, min(30, 600_000 // max(1, len(path) ** 2)))
    pts = [start] + [_pos(s) for s in path]
    order = list(range(len(path)))
    for _ in range(passes):
        better = False
        for i in range(len(order) - 1):
            a = pts[0] if i == 0 else pts[order[i - 1] + 1]
            b = pts[order[i] + 1]
            for j in range(i + 1, len(order)):
                c = pts[order[j] + 1]
                d = pts[order[j + 1] + 1] if j + 1 < len(order) else None
                old = _dist(a, b) + (_dist(c, d) if d else 0)
                new = _dist(a, c) + (_dist(b, d) if d else 0)
                if new < old - 0.5:
                    order[i:j + 1] = reversed(order[i:j + 1])
                    b = pts[order[i] + 1]
                    better = True
        if not better:
            break
    return [path[k] for k in order]


@dataclass
class Leg:
    zone: str
    subzones: list[SubZone]
    yards: float
    flight_master: dict[str, Any] | None = None


@dataclass
class Route:
    continent: str
    start: str
    legs: list[Leg]
    yards: float


def flight_masters(faction: int, continent: str) -> list[dict[str, Any]]:
    """Maîtres de vol du continent utilisables par la faction (1 Alliance, 2 Horde)."""
    return [m for m in data()["flight_masters"] if m["continent"] == continent and m["faction"] & faction]


def nearest_master(faction: int, continent: str, pos: tuple[float, float]) -> tuple[dict[str, Any], float] | None:
    masters = flight_masters(faction, continent)
    if not masters:
        return None
    best = min(masters, key=lambda m: _dist(pos, (m["wx"], m["wy"])))
    return best, _dist(pos, (best["wx"], best["wy"]))


def plan_route(points: list[SubZone], faction: int,
               start: tuple[str, tuple[float, float]] | None = None) -> Route | None:
    """Itinéraire d'un continent passant par toutes les sous-zones données : plus proche voisin puis décroisement,
    depuis `start` (nom, position) ou, à défaut, depuis le maître de vol de la faction qui donne le trajet le plus
    court. Une étape par zone traversée ; pour une étape loin de la précédente, le maître de vol le plus proche."""
    if not points:
        return None
    continent = points[0].continent
    points = [p for p in points if p.continent == continent][:MAX_ROUTE]
    if start is None:
        candidates = [(m["name"], (float(m["wx"]), float(m["wy"]))) for m in flight_masters(faction, continent)]
        # Les maîtres de vol les plus proches d'une sous-zone à découvrir seulement : le calcul reste rapide.
        candidates.sort(key=lambda c: min(_dist(c[1], _pos(p)) for p in points))
        candidates = candidates[:6]
        if not candidates:
            candidates = [(points[0].name, _pos(points[0]))]
        best = None
        for name, pos in candidates:
            path = _nearest_path(pos, points)
            total = _length(pos, path)
            if best is None or total < best[0]:
                best = (total, name, pos, path)
        _, name, pos, path = best
    else:
        name, pos = start
        path = _nearest_path(pos, points)
    path = _two_opt(pos, path)
    legs: list[Leg] = []
    here = pos
    for s in path:
        step = _dist(here, _pos(s))
        if not legs or legs[-1].zone != s.zone:
            leg = Leg(s.zone, [], 0.0)
            if legs and step > FLY_FROM:
                near = nearest_master(faction, continent, _pos(s))
                if near and near[1] < step / 2:
                    leg.flight_master = {"nom": near[0]["name"], "distance_m": round(near[1])}
            legs.append(leg)
        legs[-1].subzones.append(s)
        legs[-1].yards += step
        here = _pos(s)
    return Route(continent, name, legs, sum(leg.yards for leg in legs))


def travel_speed(level: int | None, measured: float | None = None, forced_pct: int | None = None) -> tuple[float, int]:
    """(mètres par seconde, bonus de monture en %) : bonus imposé, sinon vitesse mesurée en jeu sur sa monture
    (arrondie à 60 ou 100 % si elle en est proche : un bonus d'aura ou de talent ne compte pas), sinon 60 % dès le
    niveau 40, à pied avant."""
    if forced_pct is not None:
        return WALK * (1 + forced_pct / 100), forced_pct
    if measured and measured > WALK:
        pct = round((measured / WALK - 1) * 100)
        for usual in (60, 100):
            if abs(pct - usual) <= 15:
                pct = usual
        return WALK * (1 + pct / 100), pct
    if (level or 0) >= MOUNT_LEVEL:
        return MOUNT, 60
    return WALK, 0


def travel_minutes(yards: float, speed: float) -> int:
    """Durée du trajet en minutes à cette vitesse (sans les vols ni les combats)."""
    return max(1, round(yards / speed / 60))
