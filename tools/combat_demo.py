"""Démo de la page Journaux de combat : runs inventés (persos, dégâts, soins, morts) pour travailler le rendu avant
d'avoir de vrais journaux de WoW Forever. Rien de tout ça ne vient du jeu.

Usage (depuis la racine du dépôt) : python tools/combat_demo.py [port]   puis http://127.0.0.1:8767/journaux
La base de démo est recréée à chaque lancement (combat_demo.db, à côté de ce script, ignorée par git).
"""
from __future__ import annotations

import asyncio
import random
import sys
import time
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from wowplanner.db import Database  # noqa: E402
from wowplanner.web import WebSite  # noqa: E402

DB = Path(__file__).with_name("combat_demo.db")
GUILD = 42
rng = random.Random(7)

# (classe, spé, rôle) → [(id, sort, poids, part de critiques)] ; id 0 : attaque au corps à corps.
SPELLS = {
    ("guerrier", "dps"): [(0, "Attaque", 40, .2), (11567, "Frappe héroïque", 25, .25), (11601, "Revanche", 15, .2),
                          (11581, "Coup de tonnerre", 12, .15), (23894, "Sanguinaire", 8, .3)],
    ("guerrier", "tank"): [(0, "Attaque", 35, .15), (11601, "Revanche", 25, .15), (11567, "Frappe héroïque", 20, .2),
                           (11581, "Coup de tonnerre", 15, .1), (23922, "Heurt de bouclier", 5, .15)],
    ("pretre", "heal"): [(585, "Châtiment", 60, .1), (589, "Mot de l'ombre : Douleur", 40, 0)],
    ("pretre", "dps"): [(10894, "Mot de l'ombre : Douleur", 30, 0), (18807, "Fouet mental", 45, 0),
                        (10947, "Attaque mentale", 25, .1)],
    ("mage", "dps"): [(116, "Éclair de givre", 50, .25), (10, "Blizzard", 20, 0), (1449, "Explosion des arcanes", 15, .2),
                      (2136, "Trait de feu", 10, .25), (5019, "Tir (baguette)", 5, .05)],
    ("voleur", "dps"): [(0, "Attaque", 45, .25), (1752, "Attaque pernicieuse", 30, .3), (2098, "Éviscération", 15, .3),
                        (8680, "Poison instantané", 10, .1)],
    ("demoniste", "dps"): [(686, "Trait de l'ombre", 45, .1), (172, "Corruption", 20, 0),
                           (980, "Malédiction d'agonie", 15, 0), (348, "Immolation", 12, .1),
                           (3110, "Diablotin : Éclair de feu", 8, .05)],
    ("chasseur", "dps"): [(75, "Tir automatique", 40, .2), (3044, "Tir des arcanes", 20, .2),
                          (1978, "Morsure de serpent", 15, 0), (17253, "Familier : Morsure", 25, .1)],
    ("druide", "heal"): [(5176, "Colère", 70, .1), (8921, "Éclat lunaire", 30, .05)],
    ("paladin", "tank"): [(0, "Attaque", 40, .15), (20925, "Bouclier sacré", 20, .1), (20116, "Consécration", 25, 0),
                          (20271, "Jugement", 15, .15)],
    ("chaman", "heal"): [(403, "Éclair", 70, .1), (8042, "Horion de terre", 30, .1)],
}
HEALS = {
    "pretre": [(2061, "Soins rapides", 35, .1), (2060, "Soins supérieurs", 30, .1), (139, "Rénovation", 25, 0),
               (596, "Prière de soins", 10, .1),
               (10901, "Mot de pouvoir : Bouclier", 20, 0)],
    "druide": [(5185, "Toucher guérisseur", 40, .1), (8936, "Rétablissement", 25, .1), (774, "Récupération", 35, 0)],
    "chaman": [(331, "Vague de soins", 45, .1), (1064, "Salve de guérison", 40, .1), (8004, "Vague de soins inférieurs", 15, .1)],
}
SMALL_HEALS = [(18610, "Bandage en tissu runique épais", 60, 0), (17534, "Potion de soins majeure", 40, 0)]
# Dégâts ou soins par seconde de base selon le rôle, au niveau de la démo.
BASE = {"dps": 260, "tank": 170, "heal_dmg": 25, "heal": 230}
STEP = 5  # secondes par tranche de la timeline

GROUP = [  # nom, classe, spé, rôle, ilvl, points (3 arbres), membre de la guilde ?
    ("Grom", "guerrier", "Protection", "tank", 57, [5, 15, 31], True),
    ("Feuille", "pretre", "Sacré", "heal", 55, [21, 30, 0], True),
    ("Elwyn", "mage", "Givre", "dps", 58, [11, 0, 40], True),
    ("Gwoo", "voleur", "Combat", "dps", 56, [15, 31, 5], True),
    ("Brokksson", "demoniste", "Affliction", "dps", 52, [31, 20, 0], False),
]
RAID = GROUP[:4] + [
    ("Aelys", "paladin", "Protection", "tank", 59, [0, 31, 20], True),
    ("Brindille", "druide", "Restauration", "heal", 58, [11, 0, 40], True),
    ("Mirielle", "chaman", "Restauration", "heal", 57, [0, 15, 36], True),
    ("Tarvak", "chasseur", "Précision", "dps", 58, [10, 31, 10], False),
    ("Sylène", "mage", "Givre", "dps", 59, [17, 0, 34], True),
    ("Ogrin", "guerrier", "Fureur", "dps", 60, [20, 31, 0], False),
]
RUNS = [  # zone, instance, type, difficulté, il y a (jours), heure, boss, (boss raté une fois)
    ("Profondeurs de Rochenoire", 230, "donjon", 1, 0, 20.5,
     ["Seigneur Roccor", "Grand interrogateur Gerstahn", "Golem seigneur Argelmach", "Ambassadeur Cinglefouet",
      "Général Forgehargne", "Empereur Dagran Thaurissan"], "Empereur Dagran Thaurissan"),
    ("Les Mortemines", 36, "donjon", 1, 1, 21.0,
     ["Rhahk'Zor", "Sneed", "Gilnid", "M. Smite", "Capitaine Vertepeau", "Edwin VanCleef"], None),
    ("Profondeurs des tertres", 2914, "raid", 9, 2, 20.0,
     ["Gardien des tertres", "Haut-roi Galdrek", "La Sans-Visage", "Ysgard le Brisé"], "La Sans-Visage"),
    ("Donjon d'Ombrecroc", 33, "donjon", 1, 4, 19.25,
     ["Rethilgore", "Razorclaw le Boucher", "Baron Silverlaine", "Commandant Springvale", "Archimage Arugal"], None),
]


def guid(name: str) -> str:
    return f"Player-4701-{zlib.crc32(name.encode()) % 10**8:08d}"  # stable d'un lancement à l'autre


def spells_for(wow_class: str, role: str, healing: bool) -> list[tuple[int, str, int, float]]:
    if healing:
        return HEALS[wow_class] if role == "heal" else SMALL_HEALS
    return SPELLS.get((wow_class, role)) or SPELLS[(wow_class, "dps")]


def amounts(total: float, spells: list[tuple[int, str, int, float]], avg_hit: float) -> list[list]:
    weights = [w * rng.uniform(.7, 1.3) for _, _, w, _ in spells]
    out = []
    for (spell_id, name, _, crit), w in zip(spells, weights):
        amount = int(total * w / sum(weights))
        if amount <= 0:
            continue
        hits = max(1, int(amount / (avg_hit * rng.uniform(.6, 1.6))))
        out.append([spell_id, name, amount, hits, int(hits * crit * rng.uniform(.6, 1.4)),
                    int(amount / hits * rng.uniform(1.8, 3.2))])
    return out


def cast_events(spells: list[list], length: float) -> list[list]:
    """Lancers d'un joueur sur une section : un sort principal en boucle, les autres glissés entre, effets durables
    relancés à leur fin, quelques interruptions."""
    events, t = [], rng.uniform(0, 1.5)
    usable = [r for r in spells if r[0] != 0]
    if not usable:
        return events
    weights = [r[2] for r in usable]
    next_ready: dict[int, float] = {}
    while t < length - 1:
        spell = rng.choices(usable, weights)[0]
        spell_id = spell[0]
        _school, cast, effect, channel = SPELL_FACTS.get(spell_id, ("physical", 0, 0, False))
        if effect and not channel and next_ready.get(spell_id, 0) > t:  # effet encore actif : autre chose
            spell_id, cast, effect, channel = usable[0][0], *SPELL_FACTS.get(usable[0][0], ("", 0, 0, False))[1:]
        if channel:
            events.append([round(t, 2), spell_id, 0, min(effect, length - t), "channel"])
            t += effect + rng.uniform(.2, .6)
            continue
        if cast and rng.random() < .04:
            stop = cast * rng.uniform(.3, .8)
            events.append([round(t, 2), spell_id, round(stop, 2), 0, "interrupted"])
            t += stop + rng.uniform(.3, .8)
            continue
        events.append([round(t, 2), spell_id, cast, min(effect, max(0, length - t - cast)), "ok"])
        if effect:
            next_ready[spell_id] = t + cast + effect
        t += max(cast, 1.5) + rng.uniform(.05, .5)  # temps de recharge global, réaction
    return events


def aura_periods(kind: str, length: float) -> list[tuple[float, float]]:
    if kind == "buff":
        return [(0.0, length)]
    out, t = [], rng.uniform(2, 12)
    while t < length - 1:
        d = rng.uniform(2, 10)
        out.append((round(t, 2), round(min(length, t + d), 2)))
        t += d + rng.uniform(5, 30)
    return out


def series(total: float, length: float, boss: bool) -> list[float]:
    """Montants par tranche de STEP secondes, qui s'additionnent à total (pic d'ouverture, creux, reprise…)."""
    n = max(1, int(length // STEP) + 1)
    weights = [rng.uniform(.4, 1.6) * (1.5 if i < 3 else 1) * (1 + (.35 if boss and i > n * .7 else 0))
               for i in range(n)]
    return [round(total * w / sum(weights)) for w in weights]


AURAS = {  # classe → [(id, effet, type)]
    "guerrier": [(6673, "Cri de guerre", "buff"), (12880, "Enrager", "proc"), (12966, "Rafale", "proc")],
    "voleur": [(5171, "Débiter", "buff"), (13877, "Déluge de lames", "buff"), (13964, "Spécialisation Épée", "proc")],
    "mage": [(7301, "Armure de givre", "buff"), (12536, "Idées claires", "proc")],
    "demoniste": [(706, "Armure démoniaque", "buff"), (17941, "Transe de l'ombre", "proc")],
    "pretre": [(588, "Feu intérieur", "buff"), (15363, "Inspiration", "proc")],
    "paladin": [(465, "Aura de dévotion", "buff"), (20128, "Redoute", "proc")],
    "druide": [(1126, "Marque du fauve", "buff"), (16870, "Idées claires", "proc")],
    "chaman": [(324, "Bouclier de foudre", "buff"), (16246, "Focalisation", "proc")],
    "chasseur": [(3045, "Tir rapide", "buff"), (6150, "Tir accéléré", "proc")],
}
# Sort → (école, incantation en s, durée de l'effet en s, canalisé ?). Instantané : 0 ; sans effet durable : 0.
SPELL_FACTS = {
    0: ("physical", 0, 0, False), 11567: ("physical", 0, 0, False), 11601: ("physical", 0, 0, False),
    11581: ("physical", 0, 0, False), 23894: ("physical", 0, 0, False), 23922: ("physical", 0, 0, False),
    585: ("holy", 2.5, 0, False), 589: ("shadow", 0, 18, False), 10894: ("shadow", 0, 18, False),
    18807: ("shadow", 0, 3, True), 10947: ("shadow", 1.5, 0, False), 116: ("frost", 3.0, 0, False),
    10: ("frost", 0, 8, True), 1449: ("arcane", 0, 0, False), 2136: ("fire", 0, 0, False), 5019: ("arcane", 0, 0, False),
    1752: ("physical", 0, 0, False), 2098: ("physical", 0, 0, False), 8680: ("nature", 0, 0, False),
    686: ("shadow", 3.0, 0, False), 172: ("shadow", 0, 18, False), 980: ("shadow", 0, 24, False),
    348: ("fire", 2.0, 15, False), 3110: ("fire", 0, 0, False), 75: ("physical", 0, 0, False),
    3044: ("arcane", 0, 0, False), 1978: ("nature", 0, 15, False), 17253: ("physical", 0, 0, False),
    5176: ("nature", 2.0, 0, False), 8921: ("arcane", 0, 12, False), 20925: ("holy", 0, 10, False),
    20116: ("holy", 0, 8, False), 20271: ("holy", 0, 0, False), 403: ("nature", 2.5, 0, False),
    8042: ("nature", 0, 0, False), 2061: ("holy", 1.5, 0, False), 2060: ("holy", 3.0, 0, False),
    139: ("holy", 0, 15, False), 596: ("holy", 3.0, 0, False), 5185: ("nature", 3.5, 0, False),
    8936: ("nature", 2.0, 21, False), 774: ("nature", 0, 12, False), 331: ("nature", 3.0, 0, False),
    1064: ("nature", 2.5, 0, False), 8004: ("nature", 1.5, 0, False), 18610: ("physical", 0, 8, True),
    17534: ("holy", 0, 0, False), 10901: ("holy", 0, 30, False),
}
AURA_SCHOOL = {"buff": "holy", "proc": "arcane", "debuff": "shadow"}

GROUP_BUFFS = [(1243, "Mot de pouvoir : Robustesse", "buff"), (1459, "Intelligence des Arcanes", "buff")]


def build_run(zone, instance, kind, difficulty, days_ago, hour, bosses, wiped):
    members = RAID if kind == "raid" else GROUP
    day = time.mktime(time.localtime(time.time() - days_ago * 86400)[:3] + (0, 0, 0, 0, 0, -1))
    t = day + hour * 3600
    start = t
    segments, damage, healing, deaths = [], {}, {}, []
    casts, auras, taken = {}, {}, {}
    events, aura_spans, spell_info = {}, {}, {}
    timeline = {"step": STEP, "damage": {}, "healing": {}}
    n = 0
    queue = []
    for boss in bosses:
        queue.append(("trash", "Trash", None))
        if boss == wiped:
            queue.append(("boss", boss, False))
        queue.append(("boss", boss, True))
    for kind_seg, name, success in queue:
        n += 1
        length = rng.uniform(150, 330) if kind_seg == "trash" else rng.uniform(70, 210 if kind == "donjon" else 300)
        if success is False:
            length *= .6
        seg = {"key": f"s{n}", "kind": kind_seg, "name": name if kind_seg == "boss" else f"Trash {n // 2 + 1}",
               "start": t, "end": t + length, "success": success if kind_seg == "boss" else None}
        segments.append(seg)
        dmg, heal, cast, aura, hurt, ev, spans = {}, {}, {}, {}, {}, {}, {}
        foe = name if kind_seg == "boss" else rng.choice(["Ouvrier sombrefer", "Garde Rochenoire", "Gargouille"])
        for pname, cls, _spec, role, ilvl, _pts, _member in members:
            g = guid(pname)
            skill = rng.uniform(.8, 1.2) * (ilvl / 55) ** 2
            boss_mult = 1.15 if kind_seg == "boss" else 1.0
            dps = (BASE["heal_dmg"] if role == "heal" else BASE[role]) * skill * boss_mult
            dmg[g] = amounts(dps * length, spells_for(cls, role, False), 120 if role != "heal" else 90)
            hps = BASE["heal"] * skill if role == "heal" else (rng.uniform(0, 12) if rng.random() < .4 else 0)
            if kind == "raid" and role == "heal":
                hps *= 1.3
            if hps:
                heal[g] = amounts(hps * length, spells_for(cls, role, True), 600 if role == "heal" else 400)
            timeline["damage"].setdefault(g, {})[seg["key"]] = series(sum(r[2] for r in dmg[g]), length, kind_seg == "boss")
            if hps:
                timeline["healing"].setdefault(g, {})[seg["key"]] = series(sum(r[2] for r in heal[g]), length,
                                                                          kind_seg == "boss")
            for r in dmg[g]:
                spell_info[str(r[0])] = {"name": r[1], "school": SPELL_FACTS.get(r[0], ("physical",))[0]}
            for r in heal.get(g, []):
                spell_info[str(r[0])] = {"name": r[1], "school": SPELL_FACTS.get(r[0], ("physical",))[0],
                                         "target": "ally"}
            ev[g] = cast_events(dmg[g] + heal.get(g, []), length)
            counted: dict[int, int] = {}
            for e in ev[g]:
                counted[e[1]] = counted.get(e[1], 0) + 1
            cast[g] = [[i, spell_info[str(i)]["name"], c] for i, c in counted.items()]
            spans[g], aura[g] = [], []
            for a, aura_name, kind_a in AURAS[cls] + GROUP_BUFFS:
                spell_info[str(a)] = {"name": aura_name, "school": AURA_SCHOOL[kind_a]}
                periods = aura_periods(kind_a, length)
                spans[g].extend([a, kind_a, s0, e0] for s0, e0 in periods)
                aura[g].append([a, aura_name, kind_a, len(periods), round(sum(e0 - s0 for s0, e0 in periods))])
            share = {"tank": .65, "heal": .1, "dps": .25 / 3}[role] * rng.uniform(.6, 1.4)
            hit_total = 420 * length * share * (1.4 if kind_seg == "boss" else 1)
            hurt[g] = [[foe, "Attaque", int(hit_total * .7), max(1, int(hit_total * .7 / 180))],
                       [foe, "Frappe brutale" if kind_seg == "boss" else "Coup de bouclier", int(hit_total * .3),
                        max(1, int(hit_total * .3 / 420))]]
        damage[seg["key"]], healing[seg["key"]] = dmg, heal
        casts[seg["key"]], auras[seg["key"]], taken[seg["key"]] = cast, aura, hurt
        events[seg["key"]], aura_spans[seg["key"]] = ev, spans
        if success is False:  # le wipe : tout le monde y passe, l'un après l'autre, et plus personne n'agit ensuite
            for pname, *_ in members:
                g, died_at = guid(pname), length * rng.uniform(.75, .97)
                deaths.append({"guid": g, "ts": t + died_at, "by": name})
                ev[g] = [e for e in ev[g] if e[0] + e[2] < died_at]
                counted = {}
                for e in ev[g]:
                    counted[e[1]] = counted.get(e[1], 0) + 1
                cast[g] = [[i, spell_info[str(i)]["name"], c] for i, c in counted.items()]
                spans[g] = [[a, k, s0, min(e0, died_at)] for a, k, s0, e0 in spans[g] if s0 < died_at]
                for kind_tl in ("damage", "healing"):
                    values = timeline[kind_tl].get(g, {}).get(seg["key"])
                    if values:
                        for i in range(int(died_at // STEP) + 1, len(values)):
                            values[i] = 0
        elif rng.random() < .25:
            victim = rng.choice(members)[0]
            deaths.append({"guid": guid(victim), "ts": t + length * rng.uniform(.3, .9),
                           "by": name if kind_seg == "boss" else "Ouvrier sombrefer"})
        t += length + rng.uniform(30, 120)  # pause, déplacement
    players = {guid(p[0]): {"class": p[1], "spec": p[2], "role": p[3], "ilvl": p[4], "points": p[5]} for p in members}
    run = {
        "instance_id": instance, "zone": zone, "kind": kind, "difficulty": difficulty, "start": start, "end": t,
        "lines": 100000, "players": [{"guid": guid(p[0]), "name": f"{p[0]}-Forever"} for p in members],
        "encounters": [{"id": i, "name": s["name"], "start": s["start"], "end": s["end"], "success": s["success"]}
                       for i, s in enumerate(segments) if s["kind"] == "boss"],
    }
    details = {"demo": True, "segments": segments, "players": players, "damage": damage, "healing": healing,
               "deaths": deaths, "timeline": timeline, "casts": casts, "auras": auras, "taken": taken,
               "events": events, "aura_spans": aura_spans, "spell_info": spell_info}
    return run, details


def build() -> Database:
    DB.unlink(missing_ok=True)
    db = Database(DB)
    now = int(time.time())
    for uid, (name, cls, _spec, role, *_rest, member) in enumerate(RAID, 1):
        if not member:
            continue
        db.conn.execute("INSERT OR IGNORE INTO guild_members (guild_id, user_id) VALUES (?, ?)", (GUILD, uid))
        db.conn.execute(
            "INSERT INTO characters (user_id, name, wow_class, race, preferred_role, level, created_at) "
            "VALUES (?, ?, ?, 'humain', ?, 60, ?)", (uid, name, cls, role, now))
    db.conn.commit()
    for n, spec in enumerate(RUNS, 1):
        run, details = build_run(*spec)
        upload = db.add_combat_upload(1, f"{n:064x}", f"WoWCombatLog-demo{n}.txt", 1, 1, "-", 60, 0, now)
        (run_id,) = db.store_combat_analysis(upload, {"runs": [run]}, now)
        db.set_combat_run_details(run_id, details)
    return db


async def fetch_icons(db: Database) -> None:
    """Icônes des sorts de la démo, demandées à Blizzard comme le fait la synchro (clés dans .env), sinon pastilles."""
    import os

    import aiohttp
    from dotenv import load_dotenv

    from wowplanner.armory import ArmoryClient

    load_dotenv(".env")
    cid, secret = os.getenv("BLIZZARD_CLIENT_ID", "").strip(), os.getenv("BLIZZARD_CLIENT_SECRET", "").strip()
    todo = db.spell_icons_to_fetch(500)
    if not cid or not secret or not todo:
        print("Icônes : pas de clés Blizzard dans .env, pastilles à la place.", flush=True)
        return
    async with aiohttp.ClientSession() as session:
        api = ArmoryClient(session, cid, secret, os.getenv("BLIZZARD_REGION", "eu"))
        found = 0
        for spell_id, name in todo:
            try:
                url, description = await api.spell_media(spell_id, name)
            except Exception:
                continue
            db.set_spell_icon(spell_id, url, int(time.time()), description)
            found += url is not None
    print(f"Icônes : {found}/{len(todo)} trouvées chez Blizzard.", flush=True)


async def main() -> None:
    db = build()
    await fetch_icons(db)
    site = WebSite(db, lambda: GUILD)
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8767
    await site.start("127.0.0.1", port)
    print(f"Démo des journaux de combat : http://127.0.0.1:{port}/journaux  (Ctrl+C pour arrêter)", flush=True)
    while True:
        await asyncio.sleep(3600)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
