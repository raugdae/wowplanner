"""Sessions de farm : notées en jeu par l'addon (Farm.lua, WowPlannerDB.farm), envoyées par le client avec
l'inventaire, gardées par membre (privées : chacun ne voit que les siennes, page « Mes sessions » et outil MCP
sessions_farm).

Valeur d'une session : objets ramassés × meilleure vente à l'unité (HdV moins 5 %, ou marchand s'il est meilleur :
profit.raw_unit, comme l'inventaire) + or ramassé. Deux valeurs :
* figée : prix du relevé de l'HdV le plus proche de la fin de la session (calculée une fois la session terminée) ;
* actuelle : prix du dernier relevé (recalculée à chaque affichage).
Les objets sans aucun prix sont listés à part, jamais comptés à 0 sans le dire. Po/h = valeur / durée active.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Callable

MAX_SESSIONS = 60          # par envoi
MAX_ITEMS = 200            # objets différents par session
MAX_TEXT = 80
MIN_TS = 1_600_000_000
SHORT = 15 * 60            # session plus courte : peu fiable
FEW = 3                    # moyenne sur moins de sessions : peu fiable
MIN_HOUR = 60              # po/h seulement après une minute active


@dataclass
class FarmSession:
    id: str
    character: str
    realm: str | None
    start: int
    stop: int | None           # None : en cours
    last: int                  # dernier gain
    active: int                # secondes actives
    running: bool
    zones: list[tuple[int, str, int]] = field(default_factory=list)   # (carte, nom, secondes), la plus longue d'abord
    items: dict[int, int] = field(default_factory=dict)
    names: dict[int, str] = field(default_factory=dict)
    nodes: dict[str, int] = field(default_factory=dict)
    harvests: int = 0
    money: int = 0
    note: str | None = None
    addon_value: int | None = None
    addon_per_hour: int | None = None
    addon_price_ts: int | None = None
    approx: bool = False

    @property
    def zone(self) -> str:
        """Zone principale : celle où la session a passé le plus de temps."""
        return self.zones[0][1] if self.zones else "Zone inconnue"

    @property
    def short(self) -> bool:
        return self.active < SHORT

    def data(self) -> str:
        """Contenu gardé en JSON (le reste a ses colonnes)."""
        return json.dumps({
            "realm": self.realm, "zones": [list(z) for z in self.zones],
            "items": {str(k): v for k, v in sorted(self.items.items())},
            "names": {str(k): v for k, v in sorted(self.names.items())}, "nodes": dict(sorted(self.nodes.items())),
            "harvests": self.harvests, "money": self.money, "addon_value": self.addon_value,
            "addon_per_hour": self.addon_per_hour, "addon_price_ts": self.addon_price_ts, "approx": self.approx,
        }, ensure_ascii=False, separators=(",", ":"))

    @classmethod
    def from_row(cls, row: Any) -> FarmSession:
        d = json.loads(row["data"])
        return cls(
            id=row["id"], character=row["character"], realm=d.get("realm"), start=row["start"], stop=row["stop"],
            last=row["last"], active=row["active"], running=bool(row["running"]),
            zones=[(int(z[0]), str(z[1]), int(z[2])) for z in d.get("zones") or []],
            items={int(k): int(v) for k, v in (d.get("items") or {}).items()},
            names={int(k): str(v) for k, v in (d.get("names") or {}).items()},
            nodes={str(k): int(v) for k, v in (d.get("nodes") or {}).items()},
            harvests=int(d.get("harvests") or 0), money=int(d.get("money") or 0), note=row["note"],
            addon_value=d.get("addon_value"), addon_per_hour=d.get("addon_per_hour"),
            addon_price_ts=d.get("addon_price_ts"), approx=bool(d.get("approx")))


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _opt_int(value: Any) -> int | None:
    return None if value is None else _int(value, 0) or None


def _pairs(raw: Any) -> list[tuple[Any, Any]]:
    return list(raw.items()) if isinstance(raw, dict) else []


def parse_farm_sessions(raw: Any, now: int) -> list[FarmSession]:
    """Sessions envoyées par le client (client.farm_sessions_payload) ; les entrées invalides sont ignorées."""
    if not isinstance(raw, list):
        return []
    out: list[FarmSession] = []
    for entry in raw[-MAX_SESSIONS:]:
        if not isinstance(entry, dict):
            continue
        sid, char = str(entry.get("id") or "").strip(), str(entry.get("char") or "").strip()
        start = _int(entry.get("start"))
        if not sid or len(sid) > MAX_TEXT or not char or len(char) > MAX_TEXT or not (MIN_TS < start <= now + 86400):
            continue
        running = bool(entry.get("running"))
        stop = None if running else _int(entry.get("stop")) or None
        last = max(start, _int(entry.get("last"), start))
        if stop is not None:
            stop = max(stop, start)
        zones = []
        for z in entry.get("zones") or []:
            if isinstance(z, dict) and _int(z.get("s")) > 0:
                zones.append((_int(z.get("map")), str(z.get("name") or "")[:MAX_TEXT] or "Zone inconnue", _int(z.get("s"))))
        zones.sort(key=lambda z: -z[2])
        items = {}
        for k, v in _pairs(entry.get("items"))[:MAX_ITEMS]:
            if _int(k) > 0 and _int(v) > 0:
                items[_int(k)] = _int(v)
        names = {_int(k): str(v)[:MAX_TEXT] for k, v in _pairs(entry.get("names")) if _int(k) in items and v}
        nodes = {str(k)[:MAX_TEXT]: _int(v) for k, v in _pairs(entry.get("nodes"))[:100] if str(k).strip() and _int(v) > 0}
        note = str(entry.get("note") or "").strip()[:MAX_TEXT] or None
        realm = str(entry.get("realm") or "").strip()[:MAX_TEXT] or None
        out.append(FarmSession(
            sid, char, realm, start, stop, last, max(0, _int(entry.get("active"))), running, zones, items, names,
            nodes, max(0, _int(entry.get("harvests"))), max(0, _int(entry.get("money"))), note,
            _opt_int(entry.get("value")), _opt_int(entry.get("per_hour")), _opt_int(entry.get("price_ts")),
            bool(entry.get("approx"))))
    return out


@dataclass
class Valuation:
    value: int                                   # cuivre : objets avec prix + or ramassé
    lines: list[tuple[int, int, int]]            # (objet, quantité, prix unitaire), du plus rentable au moins
    unpriced: list[tuple[int, int]]              # (objet, quantité) sans aucun prix
    price_ts: int | None                         # relevé de l'HdV utilisé

    def per_hour(self, active: int) -> int | None:
        return per_hour(self.value, active)


def per_hour(value: int, active: int) -> int | None:
    return int(value * 3600 / active) if active >= MIN_HOUR else None


def valuation(session: FarmSession, unit: Callable[[int], int | None], price_ts: int | None) -> Valuation:
    """Valeur d'une session avec unit(objet) -> meilleure vente à l'unité (None ou 0 : sans prix)."""
    lines, unpriced, value = [], [], session.money
    for item_id, qty in session.items.items():
        price = unit(item_id)
        if price:
            lines.append((item_id, qty, price))
            value += price * qty
        else:
            unpriced.append((item_id, qty))
    lines.sort(key=lambda x: (-x[1] * x[2], x[0]))
    unpriced.sort(key=lambda x: (-x[1], x[0]))
    return Valuation(value, lines, unpriced, price_ts)


def frozen_from_json(text: str | None) -> Valuation | None:
    if not text:
        return None
    d = json.loads(text)
    return Valuation(int(d["value"]), [tuple(x) for x in d["lines"]], [tuple(x) for x in d["unpriced"]], d.get("ts"))


def frozen_to_json(v: Valuation) -> str:
    return json.dumps({"value": v.value, "lines": [list(x) for x in v.lines], "unpriced": [list(x) for x in v.unpriced],
                       "ts": v.price_ts}, separators=(",", ":"))


@dataclass
class ZoneSummary:
    zone: str
    sessions: int
    active: int
    value: int
    per_hour: int | None
    unreliable: bool


def zone_summary(entries: list[tuple[FarmSession, int]]) -> list[ZoneSummary]:
    """Par zone principale : nombre de sessions, durée totale, po/h = valeur totale / durée totale (pas la moyenne
    des po/h de chaque session). entries : (session, valeur choisie)."""
    groups: dict[str, list[tuple[FarmSession, int]]] = {}
    for s, value in entries:
        groups.setdefault(s.zone, []).append((s, value))
    out = []
    for zone, group in groups.items():
        active = sum(s.active for s, _ in group)
        value = sum(v for _, v in group)
        out.append(ZoneSummary(zone, len(group), active, value, per_hour(value, active), len(group) < FEW))
    out.sort(key=lambda z: (-(z.per_hour or 0), z.zone))
    return out


FREEZE_WINDOW = 3 * 86400   # relevé de l'HdV le plus proche de la fin : à 3 jours au plus


def frozen_valuation(db: Any, session: FarmSession) -> Valuation:
    """Valeur au relevé de l'HdV le plus proche de la fin de la session (prix marchand s'il est meilleur)."""
    from collections import Counter

    from .profit import AH_CUT

    end = session.stop or session.last
    near = db.ah_prices_near(list(session.items), end, FREEZE_WINDOW)
    rows = db.ah_items_map(set(session.items))

    def unit(item_id: int) -> int | None:
        ah = int(near[item_id][0] * (1 - AH_CUT)) if item_id in near else 0
        row = rows.get(item_id)
        vendor = (row["sell_price"] or 0) if row is not None else 0
        return max(ah, vendor) or None

    used = Counter(ts for _, ts in near.values())
    return valuation(session, unit, used.most_common(1)[0][0] if used else None)


def current_valuations(db: Any, sessions: list[FarmSession]) -> dict[str, Valuation]:
    """Valeur de chaque session aux prix du dernier relevé : id -> farm.Valuation."""
    from .profit import raw_unit

    rows = db.ah_items_map({i for s in sessions for i in s.items})
    ts = db.ah_snapshot_time()
    return {s.id: valuation(s, lambda i: raw_unit(rows.get(i)) or None, ts) for s in sessions}
