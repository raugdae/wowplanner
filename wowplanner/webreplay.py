"""Onglet Carte d'un run : replay des positions des joueurs et des monstres (relevées par combatdetails._position).

Fond : le plan du jeu quand on l'a (static/maps, tiré des fichiers du jeu par tools/dungeon_maps.py, avec le rectangle
du monde que couvre chaque image : les positions s'y posent comme dans le jeu) ; sinon les trajets des joueurs et des
monstres des derniers runs de la même instance (les couloirs où l'on est passé). Un étage par carte du jeu.
Coordonnées du jeu : x vers le nord, y vers l'ouest ; à l'écran, nord en haut : X = -y, Y = -x.
"""
from __future__ import annotations

import base64
import functools
import json
from pathlib import Path
from typing import Any

from . import combatlog
from .webui import esc

OUTLINE_GAP = 10.0  # secondes sans position : le trajet est coupé (sinon un trait traverserait les murs)
OUTLINE_JUMP = 30.0  # mètres d'un point à l'autre : coupé aussi (téléportation, résurrection…)
OUTLINE_STEP = 1.5  # mètres : points plus proches ignorés pour le fond
MAX_OUTLINE_POINTS = 60000
FLOOR_SWITCH = 6.0  # coût d'un changement d'étage, en points de clarté (floor_score) : quelques pas dans une salle
MAPS_DIR = Path(__file__).parent / "static" / "maps"


@functools.cache
def dungeon_maps() -> dict[int, dict[str, Any]]:
    """Plans des donjons : carte du jeu → {name, instance, bounds [x min, y min, x max, y max], w, h, order}."""
    path = MAPS_DIR / "maps.json"
    if not path.is_file():
        return {}
    return {int(k): v for k, v in json.loads(path.read_text(encoding="utf-8")).items()}


def instance_floors(instance_id: int) -> dict[int, dict[str, Any]]:
    return {ui: m for ui, m in dungeon_maps().items() if m["instance"] == instance_id}


@functools.cache
def floor_grids() -> dict[int, tuple[int, int, bytes]]:
    """Clarté des plans des instances à plusieurs étages (tools/dungeon_maps.py) : carte → (largeur, hauteur, octets)."""
    path = MAPS_DIR / "grids.json"
    if not path.is_file():
        return {}
    return {int(k): (g["w"], g["h"], base64.b64decode(g["data"]))
            for k, g in json.loads(path.read_text(encoding="utf-8")).items()}


def floor_score(ui: int, floor: dict[str, Any], x: float, y: float) -> float:
    """À quel point (x, y) tombe dans une salle dessinée sur ce plan : clarté de l'endroit, en écarts interquartiles
    au-dessus du parchemin (les salles de l'étage sont claires, les autres étages en filigrane plus sombres)."""
    grid = floor_grids().get(ui)
    if grid is None:
        return 0.0
    w, h, data = grid
    x1, y1, x2, y2 = floor["bounds"]
    col = min(w - 1, max(0, int((y2 - y) / (y2 - y1) * w)))  # coin haut gauche du plan : (x max, y max)
    row = min(h - 1, max(0, int((x2 - x) / (x2 - x1) * h)))
    return max(-2.0, min(3.0, (data[row * w + col] - 128) / 32))


def assign_floors(tracks: dict[str, Any], floors: dict[int, dict[str, Any]]) -> dict[str, Any]:
    """Étage (carte du jeu) de chaque position. Le journal de Forever ne donne pas les cartes des donjons (son client
    n'en a pas) : la position est rangée sur un plan qui la contient. Quand plusieurs se recouvrent (étages
    superposés), on suit le trajet de chaque unité et on garde la suite d'étages qui passe le plus par des salles
    dessinées sur leur plan (floor_score), un changement d'étage coûtant FLOOR_SWITCH : un point douteux ne fait pas
    sauter d'étage, un passage soutenu dans les salles d'un autre plan si. À égalité, le plus petit plan.
    Une carte déjà connue du plan est gardée ; une position hors de tout plan aussi."""
    if not floors:
        return tracks

    def inside(ui: int, x: float, y: float) -> bool:
        x1, y1, x2, y2 = floors[ui]["bounds"]
        return x1 <= x <= x2 and y1 <= y <= y2

    def area(ui: int) -> float:
        x1, y1, x2, y2 = floors[ui]["bounds"]
        return (x2 - x1) * (y2 - y1)

    # Petit avantage au plus petit plan (le plus précis), pour départager les égalités.
    bonus = {ui: -0.01 * rank for rank, ui in enumerate(sorted(floors, key=area))}

    def choose(pts: list[list[Any]]) -> list[Any]:
        """Viterbi sur les points rangeables : étage par point, ou None (carte connue ou hors plan : inchangé)."""
        best: dict[int, float] = {}
        back: list[dict[int, int | None]] = []
        steps: list[int] = []  # indices des points pris en compte
        for i, (_t, x, y, m) in enumerate(pts):
            if m in floors:
                cand = {m: 0.0}
            else:
                cand = {ui: floor_score(ui, floors[ui], x, y) + bonus[ui] for ui in floors if inside(ui, x, y)}
                if not cand:
                    continue
            top = max(best.values()) if best else 0.0
            arg = max(best, key=best.get) if best else None
            new, ptr = {}, {}
            for ui, score in cand.items():
                stay = best.get(ui)
                if stay is not None and stay >= top - FLOOR_SWITCH:
                    new[ui], ptr[ui] = stay + score, ui
                else:
                    new[ui], ptr[ui] = top - (FLOOR_SWITCH if best else 0.0) + score, arg
            best = new
            back.append(ptr)
            steps.append(i)
        out: list[Any] = [None] * len(pts)
        if not steps:
            return out
        ui: int | None = max(best, key=best.get)
        for k in range(len(steps) - 1, -1, -1):
            out[steps[k]] = ui
            ui = back[k][ui]
        return out

    units = {}
    for guid, unit in (tracks.get("units") or {}).items():
        pts = unit.get("pts") or []
        chosen = choose(pts)
        units[guid] = {**unit, "pts": [[t, x, y, m if c is None else c] for (t, x, y, m), c in zip(pts, chosen)]}
    return {**tracks, "units": units}


def map_outline(all_tracks: list[dict[str, Any]]) -> dict[str, list[list[float]]]:
    """Trajets de toutes les unités de ces runs, par étage : {carte: [[x, y, x, y, …], …]}."""
    out: dict[str, list[list[float]]] = {}
    kept = 0
    for tracks in all_tracks:
        for unit in (tracks.get("units") or {}).values():
            line: list[float] = []
            prev: list[float] | None = None
            for point in unit.get("pts") or []:
                t, x, y, m = point
                if prev is not None and (m != prev[3] or t - prev[0] > OUTLINE_GAP
                                         or (x - prev[1]) ** 2 + (y - prev[2]) ** 2 > OUTLINE_JUMP ** 2):
                    out.setdefault(str(prev[3]), []).append(line)
                    line = []
                if not line or (x - line[-2]) ** 2 + (y - line[-1]) ** 2 >= OUTLINE_STEP ** 2:
                    line += [x, y]
                    kept += 1
                prev = point
            if line and prev is not None:
                out.setdefault(str(prev[3]), []).append(line)
            if kept >= MAX_OUTLINE_POINTS:
                return out
    return out


def replay_data(run: dict[str, Any], tracks: dict[str, Any] | None, others: list[dict[str, Any]],
                colors: dict[str, str], roles: dict[str, str | None], icons: dict[int, str] | None = None,
                weapons: dict[str, dict[int, str]] | None = None) -> dict[str, Any]:
    """Tout ce qu'il faut au replay, heures en secondes depuis tracks["t0"] : positions, sections, morts, plans ;
    pour le panneau Combat, les lancers des joueurs (heure, joueur, sort, interrompu ?), le nom et l'icône des sorts
    (icons ; attaque et tirs : l'arme de chacun, weapons) et les dégâts et soins par tranche de chaque section."""
    if not tracks:
        return {"units": []}
    floors = instance_floors(int(run.get("instance_id") or 0))
    tracks = assign_floors(tracks, floors)
    t0 = tracks["t0"]
    details = run.get("details") or {}
    names = {p["guid"]: p["name"] for p in run["players"]}
    units = []
    for guid, unit in tracks["units"].items():
        row = {"id": guid, "kind": unit["kind"], "name": unit["name"], "pts": unit["pts"]}
        if unit["kind"] == "player":
            row["name"] = combatlog.player_name(names.get(guid, unit["name"]))
            row["color"] = colors.get(guid, "#888")
            row["role"] = roles.get(guid)
            if weapons and weapons.get(guid):
                row["weapons"] = weapons[guid]
        if unit.get("died") is not None:
            row["died"] = unit["died"]
        units.append(row)
    segments = [{"key": s["key"], "name": s["name"], "kind": s["kind"], "success": s.get("success"),
                 "start": round(s["start"] - t0, 1), "end": round(s["end"] - t0, 1)}
                for s in details.get("segments") or []]
    starts = {s["key"]: s["start"] for s in details.get("segments") or []}
    casts = sorted(
        [round(starts[key] + e[0] - t0, 2), guid, e[1], 1 if e[4] == "interrupted" else 0]
        for key, by_player in (details.get("events") or {}).items() if key in starts
        for guid, events in by_player.items() if guid in names
        for e in events
    )
    spell_info = details.get("spell_info") or {}
    icons = icons or {}
    spells = {k: [v.get("name") or "?", icons.get(int(k)), v.get("school") or ""] for k, v in spell_info.items()}
    timeline = details.get("timeline") or {}
    meter = {"step": timeline.get("step") or 5,
             **{kind: {g: v for g, v in (timeline.get(kind) or {}).items() if g in names}
                for kind in ("damage", "healing")},
             # Par sort, sur tout le combat : {genre: {section: {joueur: [[sort, montant], …]}}}
             "spells": {kind: {key: {g: [[r[0], r[2]] for r in rows] for g, rows in by_player.items() if g in names}
                               for key, by_player in (details.get(kind) or {}).items()}
                        for kind in ("damage", "healing")}}
    deaths = [{"id": d["guid"], "t": round(d["ts"] - t0, 1), "by": d.get("by") or "",
               "name": combatlog.player_name(names.get(d["guid"], "?"))} for d in details.get("deaths") or []]
    return {"t0": t0, "start": round(run["start_ts"] - t0, 1), "end": round(run["end_ts"] - t0, 1),
            "units": units, "segments": segments, "deaths": deaths, "casts": casts, "spells": spells, "meter": meter,
            "background": map_outline([tracks, *(assign_floors(o, floors) for o in others)]),
            "maps": {str(ui): {"url": f"/static/maps/{ui}.webp", "bounds": m["bounds"], "name": m["name"],
                               "order": m["order"]} for ui, m in floors.items()}}


def replay_panel(src: str, at: float | None) -> str:
    """Contenu de l'onglet Carte ; les données arrivent (src) quand l'onglet s'ouvre. at : heure (époque) où démarrer."""
    start = f' data-at="{at:.1f}"' if at is not None else ""
    speeds = "".join(f'<option value="{s}"{" selected" if s == 5 else ""}>× {s}</option>' for s in (1, 2, 5, 10, 30))
    return f"""<div class="replay" data-src="{esc(src)}"{start}>
<div class="rp-top"><span class="rp-phase">Chargement de la carte…</span><span class="rp-floors"></span></div>
<div class="rp-stage"><canvas aria-label="Carte du run : positions des joueurs et des monstres"></canvas>
<p class="rp-msg" hidden></p>
<aside class="rp-side"><button type="button" class="rp-fold" aria-expanded="true">Combat <span>▸</span></button>
<div class="rp-side-body">
<div class="rp-mhead"><span class="rp-mtabs"><button type="button" data-k="damage" class="on">DPS</button><button type="button"
data-k="healing">HPS</button></span><small class="rp-mwhat"></small></div>
<select class="rp-who" aria-label="Joueur suivi"><option value="">Tout le groupe</option></select>
<div class="rp-gauge"><b class="rp-total">—</b><span class="rp-gbar"><i></i></span><small class="rp-gwhat"></small></div>
<ol class="rp-meter"></ol>
<h4 class="rp-feedtitle">Sorts lancés</h4><ol class="rp-feed"></ol>
</div></aside>
<div class="rp-legend"><span><i class="dot pl"></i>joueurs (couleur de classe)</span><span><i class="dot mob"></i>monstres</span>
<span><i class="dot boss"></i>boss</span><span>✕ mort</span></div></div>
<div class="rp-bar"><button type="button" class="rp-play" aria-label="Lecture">▶</button>
<select class="rp-speed" aria-label="Vitesse">{speeds}</select>
<span class="rp-clock">0:00</span><span class="muted rp-help">Molette : zoom · glisser : déplacer · double-clic : recadrer</span></div>
<div class="rp-track"><div class="rp-bands"></div><input type="range" class="rp-range" min="0" max="1" step="0.1" value="0"
aria-label="Moment du run"></div>
</div>"""


REPLAY_STYLE = """<style>
.replay { display:flex; flex-direction:column; gap:8px; }
.rp-top { display:flex; justify-content:space-between; align-items:center; gap:10px; flex-wrap:wrap; min-height:30px; }
.rp-phase { font-weight:700; }
.rp-phase.boss { color:var(--accent); }
.rp-floors { display:flex; gap:4px; flex-wrap:wrap; }
.rp-floors button, .rp-bar button, .rp-bar select { background:var(--panel2); color:var(--text);
  border:1px solid var(--line); border-radius:0; padding:4px 10px; font:inherit; cursor:pointer; }
.rp-floors button.active { border-color:var(--accent); color:var(--accent); }
.rp-stage { position:relative; height:min(68vh, 640px); background:var(--bg); border:1px solid var(--line);
  overflow:hidden; touch-action:none; cursor:grab; }
.rp-stage.dragging { cursor:grabbing; }
.rp-stage canvas { display:block; width:100%; height:100%; }
.rp-msg { position:absolute; inset:0; display:grid; place-items:center; margin:0; padding:20px; text-align:center;
  color:var(--muted); }
.rp-legend { position:absolute; left:8px; bottom:6px; display:flex; gap:12px; flex-wrap:wrap; font-size:12px;
  color:var(--muted); background:color-mix(in srgb, var(--bg) 80%, transparent); padding:3px 8px; pointer-events:none; }
.rp-legend .dot { display:inline-block; width:9px; height:9px; border-radius:50%; margin-right:4px; vertical-align:-1px; }
.rp-legend .dot.pl { background:linear-gradient(90deg,#c79c6e,#3fc7eb,#fff468); }
.rp-legend .dot.mob { background:#d9443a; }
.rp-legend .dot.boss { background:#d9443a; width:13px; height:13px; box-shadow:0 0 0 2px var(--accent); vertical-align:-3px; }
.rp-side { position:absolute; top:8px; right:8px; width:270px; max-height:calc(100% - 16px); display:flex;
  flex-direction:column; background:color-mix(in srgb, var(--panel) 92%, transparent); border:1px solid var(--line);
  font-size:13px; cursor:default; }
.rp-side.folded { width:auto; }
.rp-side.folded .rp-side-body { display:none; }
.rp-fold { background:var(--panel2); color:var(--text); border:0; border-bottom:1px solid var(--line); padding:5px 10px;
  font:inherit; font-weight:700; text-align:left; cursor:pointer; display:flex; justify-content:space-between; gap:12px; }
.rp-side-body { overflow:auto; padding:8px 10px 10px; }
.rp-mhead { display:flex; align-items:center; justify-content:space-between; gap:6px; }
.rp-mtabs button { background:transparent; color:var(--muted); border:1px solid var(--line); padding:1px 8px; font:inherit;
  cursor:pointer; }
.rp-mtabs button.on { color:var(--accent); border-color:var(--accent); }
.rp-mwhat, .rp-gwhat { color:var(--muted); font-size:11px; }
.rp-gauge { margin:8px 0 6px; }
.rp-who { width:100%; margin-top:6px; background:var(--panel2); color:var(--text); border:1px solid var(--line);
  border-radius:0; padding:3px 6px; font:inherit; }
.rp-meter li { cursor:pointer; }
.rp-meter li.spell { cursor:default; }
.rp-meter li img, .rp-meter li .ph { position:relative; width:16px; height:16px; flex:none; display:inline-block; }
.rp-meter li .nm { display:flex; align-items:center; gap:5px; min-width:0; }
.rp-meter small { position:relative; color:var(--muted); }
.rp-total { font-size:22px; font-variant-numeric:tabular-nums; }
.rp-gbar { display:block; height:8px; background:var(--panel2); margin:3px 0 2px; }
.rp-gbar i { display:block; height:100%; width:0; background:var(--accent); transition:width .2s; }
.rp-meter, .rp-feed { list-style:none; margin:0; padding:0; }
.rp-meter li { position:relative; display:flex; justify-content:space-between; gap:8px; padding:2px 5px; margin:2px 0;
  background:var(--panel2); font-variant-numeric:tabular-nums; }
.rp-meter li i { position:absolute; left:0; top:0; bottom:0; opacity:.45; }
.rp-meter li span, .rp-meter li b { position:relative; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.rp-side h4 { margin:10px 0 4px; font-size:12px; color:var(--muted); font-weight:600; }
.rp-feed li { display:flex; align-items:center; gap:6px; padding:1px 0; white-space:nowrap; overflow:hidden; }
.rp-feed li small { color:var(--muted); font-variant-numeric:tabular-nums; flex:none; }
.rp-feed li img, .rp-feed li .ph { width:18px; height:18px; flex:none; }
.rp-feed li .ph { display:inline-block; }
.rp-feed li em { font-style:normal; overflow:hidden; text-overflow:ellipsis; }
.rp-feed li.cut em { text-decoration:line-through; color:var(--muted); }
.rp-bar { display:flex; align-items:center; gap:8px; flex-wrap:wrap; }
.rp-play { min-width:42px; }
.rp-clock { font-variant-numeric:tabular-nums; }
.rp-help { font-size:12px; margin-left:auto; }
.rp-track { position:relative; height:46px; }
.rp-bands { position:absolute; left:0; right:0; top:4px; height:26px; background:var(--panel2); }
.rp-bands .band { position:absolute; top:0; bottom:0; background:color-mix(in srgb, var(--muted) 35%, transparent); }
.rp-bands .band.boss { background:color-mix(in srgb, var(--accent) 55%, transparent); overflow:hidden; }
.rp-bands .band.boss.wipe { background:color-mix(in srgb, #d9443a 55%, transparent); }
.rp-bands .band span { position:absolute; left:3px; top:5px; font-size:11px; white-space:nowrap; color:var(--text);
  text-shadow:0 0 3px #000; }
.rp-bands .mark { position:absolute; top:-3px; width:2px; height:32px; background:#ff5a4f; }
.rp-bands .mark.wipe { width:4px; background:#ff2d20; }
.rp-range { position:absolute; left:0; right:0; top:0; width:100%; height:46px; margin:0; background:transparent;
  -webkit-appearance:none; appearance:none; cursor:pointer; }
.rp-range::-webkit-slider-runnable-track { height:46px; background:transparent; }
.rp-range::-moz-range-track { height:46px; background:transparent; }
.rp-range::-webkit-slider-thumb { -webkit-appearance:none; width:3px; height:46px; background:var(--text);
  box-shadow:0 0 0 1px #000; border:0; border-radius:0; }
.rp-range::-moz-range-thumb { width:3px; height:46px; background:var(--text); border:0; border-radius:0; }
</style>"""


REPLAY_SCRIPT = r"""<script>
(() => {
  const root = document.querySelector(".replay");
  if (!root) return;
  const stage = root.querySelector(".rp-stage"), canvas = stage.querySelector("canvas"), ctx = canvas.getContext("2d");
  const range = root.querySelector(".rp-range"), clock = root.querySelector(".rp-clock");
  const playBtn = root.querySelector(".rp-play"), speedSel = root.querySelector(".rp-speed");
  const phase = root.querySelector(".rp-phase"), floorsEl = root.querySelector(".rp-floors");
  const bands = root.querySelector(".rp-bands"), msg = root.querySelector(".rp-msg");
  const css = name => getComputedStyle(root).getPropertyValue(name).trim();
  const MOB = "#d9443a", CORPSE = 8, TRAIL = 8, HOLD_MOB = 20, EARLY = 15;
  let data = null, units = [], t = 0, tMin = 0, tMax = 1, playing = false, last = 0;
  let floor = null, autoFloor = true, view = null, drag = null, W = 0, H = 0;
  let meterKind = "damage", lastSide = 0, bestGroup = {damage: 1, healing: 1}, focus = "";
  const bestPlayer = {damage: {}, healing: {}};
  const who = root.querySelector(".rp-who");
  const side = root.querySelector(".rp-side"), feed = root.querySelector(".rp-feed"), meterEl = root.querySelector(".rp-meter");
  const iconCache = {};
  const SCHOOL = {physical: "#c7a26b", holy: "#f5e17a", fire: "#ff7a2f", nature: "#5fd36a", frost: "#6fd1ff",
                  shadow: "#9b6bff", arcane: "#ff8cf2"};
  const paths = {}, fitted = {}, images = {};

  const fmt = s => {
    s = Math.max(0, Math.round(s));
    const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), x = s % 60;
    return (h ? h + ":" + String(m).padStart(2, "0") : m) + ":" + String(x).padStart(2, "0");
  };
  const say = text => { msg.textContent = text; msg.hidden = false; phase.textContent = ""; };

  function load() {
    if (root.dataset.loading) return;
    root.dataset.loading = "1";
    fetch(root.dataset.src, {credentials: "same-origin"}).then(r => r.json()).then(d => { data = d; init(); })
      .catch(() => say("Carte indisponible pour le moment."));
  }
  new ResizeObserver(() => { if (stage.clientWidth) { load(); resize(); } }).observe(stage);

  // Position d'une unité à l'instant t : entre deux relevés proches, en ligne droite ; sinon le dernier relevé.
  function at(u, time) {
    const p = u.pts;
    if (time < p[0][0]) return null;
    let lo = 0, hi = p.length - 1;
    if (time >= p[hi][0]) return p[hi];
    while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (p[mid][0] <= time) lo = mid; else hi = mid; }
    const a = p[lo], b = p[hi];
    if (b[0] - a[0] > 12 || a[3] !== b[3]) return a;
    const k = (time - a[0]) / (b[0] - a[0]);
    return [time, a[1] + (b[1] - a[1]) * k, a[2] + (b[2] - a[2]) * k, a[3]];
  }

  function init() {
    units = (data.units || []).filter(u => u.pts && u.pts.length);
    if (!units.length) {
      say("Pas de positions pour ce run : il faut le journal de combat avancé (option du jeu, que l'addon active), " +
          "et un run analysé depuis la version 1.43 du site.");
      return;
    }
    units.forEach(u => { u.t1 = u.pts[0][0]; u.t2 = u.pts[u.pts.length - 1][0]; });
    const players = units.filter(u => u.kind === "player");
    // Mort d'un joueur : jusqu'à son prochain relevé de position (il agit de nouveau).
    const byId = Object.fromEntries(players.map(u => [u.id, u]));
    data.deaths.forEach(d => {
      const u = byId[d.id];
      if (!u) return;
      const next = u.pts.find(p => p[0] > d.t + 1);
      (u.dead = u.dead || []).push([d.t, next ? next[0] : Infinity]);
    });
    tMin = Math.min(data.start, ...units.map(u => u.t1));
    tMax = Math.max(data.end, ...players.map(u => u.t2));
    range.min = tMin; range.max = tMax;
    const wanted = parseFloat(root.dataset.at);
    t = isNaN(wanted) ? tMin : Math.min(tMax, Math.max(tMin, wanted - data.t0 - 1));
    const asked = parseFloat(new URLSearchParams(location.search).get("t"));  // ?t=secondes depuis le début du run
    if (!isNaN(asked)) t = Math.min(tMax, Math.max(tMin, tMin + asked));
    // Étages : du plus fréquenté au moins fréquenté.
    const counts = {};
    units.forEach(u => u.pts.forEach(p => { counts[p[3]] = (counts[p[3]] || 0) + (u.kind === "player" ? 1 : .2); }));
    const floors = Object.keys(counts).sort((a, b) => counts[b] - counts[a]);
    // Plans du jeu : chargés une fois, la carte est redessinée quand ils arrivent.
    Object.entries(data.maps || {}).forEach(([f, m]) => {
      const img = new Image();
      img.onload = () => { images[f] = img; delete fitted[f]; if (f === floor) { view = null; draw(); } };
      img.src = m.url;
    });
    const floorName = (f, i) => data.maps && data.maps[f] ? "Niveau " + data.maps[f].order : "Étage " + (i + 1);
    if (floors.length > 1) {
      const rank = f => data.maps && data.maps[f] ? data.maps[f].order : 100 + floors.indexOf(f);
      const sorted = [...floors].sort((a, b) => rank(a) - rank(b));
      const buttons = [["auto", "Auto"], ...sorted.map((f, i) => [f, floorName(f, i)])];
      floorsEl.innerHTML = buttons.map(([k, l]) => `<button type="button" data-floor="${k}">${l}</button>`).join("");
      floorsEl.querySelectorAll("button").forEach(b => b.addEventListener("click", () => {
        autoFloor = b.dataset.floor === "auto";
        if (!autoFloor) floor = b.dataset.floor;
        sync();
      }));
    }
    floor = floors[0];
    // Panneau Combat : meilleur total du groupe par seconde sur une section (pour la jauge), lancers par joueur.
    const m = data.meter || {};
    ["damage", "healing"].forEach(k => data.segments.forEach(s => {
      const len = Math.max(1, s.end - s.start);
      const sum = Object.values(m[k] || {}).reduce((a, bySeg) => a + (bySeg[s.key] || []).reduce((x, y) => x + y, 0), 0);
      bestGroup[k] = Math.max(bestGroup[k], sum / len);
      Object.entries(m[k] || {}).forEach(([id, bySeg]) => {
        const mine = (bySeg[s.key] || []).reduce((x, y) => x + y, 0) / len;
        bestPlayer[k][id] = Math.max(bestPlayer[k][id] || 1, mine);
      });
    }));
    who.innerHTML += players.map(u => `<option value="${esc(u.id)}">${esc(u.name)}</option>`).join("");
    const named = (new URLSearchParams(location.search).get("joueur") || "").toLowerCase();  // ?joueur=Nom
    const pick = named && players.find(u => u.id.toLowerCase() === named || u.name.toLowerCase() === named);
    if (pick) { focus = pick.id; who.value = focus; }
    data.casts = data.casts || [];
    players.forEach(u => { u.casts = data.casts.filter(c => c[1] === u.id); });
    if (W < 700) side.classList.add("folded");
    timeline();
    sync();
  }

  function pct(x) { return ((x - tMin) / (tMax - tMin) * 100).toFixed(3) + "%"; }

  function timeline() {
    const html = [];
    data.segments.forEach(s => {
      const cls = s.kind === "boss" ? "band boss" + (s.success === false ? " wipe" : "") : "band";
      const label = s.kind === "boss" ? `${s.name} ${s.success ? "✔" : s.success === false ? "✖" : ""}` : s.name;
      const width = Math.max(.15, (s.end - s.start) / (tMax - tMin) * 100);
      html.push(`<div class="${cls}" style="left:${pct(s.start)};width:${width.toFixed(3)}%" title="${esc(label)} · ` +
                `${fmt(s.end - s.start)}">${s.kind === "boss" && width > 2.5 ? "<span>" + esc(s.name) + "</span>" : ""}</div>`);
    });
    data.deaths.forEach(d => html.push(`<div class="mark" style="left:${pct(d.t)}" title="${esc(d.name)} tué(e)` +
                                       `${d.by ? " par " + esc(d.by) : ""} à ${fmt(d.t - tMin)}"></div>`));
    bands.innerHTML = html.join("");
  }

  function esc(s) { return String(s).replace(/[&<>"]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"})[c]); }

  function resize() {
    const dpr = window.devicePixelRatio || 1;
    W = stage.clientWidth; H = stage.clientHeight;
    canvas.width = Math.round(W * dpr); canvas.height = Math.round(H * dpr);
    Object.keys(fitted).forEach(k => delete fitted[k]);
    if (data) { view = null; draw(); }
  }

  // Cadrage d'un étage : son plan s'il est chargé, sinon tout ce qui y a été vu (fond et relevés), nord en haut.
  function fit(f) {
    let x1 = Infinity, x2 = -Infinity, y1 = Infinity, y2 = -Infinity;
    const add = (x, y) => { const sx = -y, sy = -x; x1 = Math.min(x1, sx); x2 = Math.max(x2, sx);
                            y1 = Math.min(y1, sy); y2 = Math.max(y2, sy); };
    if (images[f]) {
      const b = data.maps[f].bounds;
      add(b[0], b[1]); add(b[2], b[3]);
      const s = Math.min((W - 20) / (x2 - x1), (H - 20) / (y2 - y1));
      return {s, ox: W / 2 - (x1 + x2) / 2 * s, oy: H / 2 - (y1 + y2) / 2 * s};
    }
    (data.background[f] || []).forEach(l => { for (let i = 0; i < l.length; i += 2) add(l[i], l[i + 1]); });
    units.forEach(u => u.pts.forEach(p => { if (String(p[3]) === f) add(p[1], p[2]); }));
    if (x1 === Infinity) return {s: 1, ox: W / 2, oy: H / 2};
    const s = Math.min(12, (W - 60) / Math.max(1, x2 - x1), (H - 60) / Math.max(1, y2 - y1));
    return {s, ox: W / 2 - (x1 + x2) / 2 * s, oy: H / 2 - (y1 + y2) / 2 * s};
  }

  function outline(f) {
    if (!paths[f]) {
      const p = new Path2D();
      (data.background[f] || []).forEach(l => {
        p.moveTo(-l[1], -l[0]);
        if (l.length === 2) p.lineTo(-l[1] + .01, -l[0]);
        for (let i = 2; i < l.length; i += 2) p.lineTo(-l[i + 1], -l[i]);
      });
      paths[f] = p;
    }
    return paths[f];
  }

  const screen = p => [-p[2] * view.s + view.ox, -p[1] * view.s + view.oy];

  function deadAt(u, time) { return (u.dead || []).some(([a, b]) => a <= time && time < b); }

  function currentFloor() {
    if (!autoFloor) return floor;
    const votes = {};
    units.forEach(u => {
      if (u.kind !== "player") return;
      const p = at(u, t);
      if (p) votes[p[3]] = (votes[p[3]] || 0) + 1;
    });
    const best = Object.keys(votes).sort((a, b) => votes[b] - votes[a])[0];
    return best !== undefined ? best : floor;
  }

  // Noms : remontés d'une ligne tant qu'ils en chevauchent un autre (joueurs serrés au contact).
  let placed = [];
  function label(text, x, y, color, bold) {
    ctx.font = (bold ? "700 " : "") + "12px system-ui, sans-serif";
    ctx.textAlign = "center";
    const w = ctx.measureText(text).width;
    for (let n = 0; n < 8 && placed.some(r => Math.abs(r[0] - x) < (r[2] + w) / 2 + 2 && Math.abs(r[1] - y) < 13); n++) y -= 13;
    placed.push([x, y, w]);
    ctx.lineWidth = 3; ctx.strokeStyle = "rgba(0,0,0,.85)"; ctx.strokeText(text, x, y);
    ctx.fillStyle = color; ctx.fillText(text, x, y);
  }

  function draw() {
    if (!data || !units.length || !W) return;
    const f = currentFloor();
    if (f !== floor) { floor = f; view = null; }
    if (!view) view = fitted[floor] || (fitted[floor] = fit(floor));
    floorsEl.querySelectorAll("button").forEach(b => b.classList.toggle("active",
      autoFloor ? b.dataset.floor === "auto" : b.dataset.floor === floor));
    const dpr = window.devicePixelRatio || 1;
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    // Fond : les couloirs parcourus (bord, puis sol).
    ctx.setTransform(dpr * view.s, 0, 0, dpr * view.s, dpr * view.ox, dpr * view.oy);
    ctx.lineCap = "round"; ctx.lineJoin = "round";
    const plan = images[floor];
    if (plan) {  // plan du jeu : son coin haut gauche est (x max, y max) du rectangle qu'il couvre
      const b = data.maps[floor].bounds;
      ctx.drawImage(plan, -b[3], -b[2], b[3] - b[1], b[2] - b[0]);
    } else {
      const path = outline(floor);
      ctx.strokeStyle = css("--line"); ctx.lineWidth = 9 + 2 / view.s; ctx.stroke(path);
      ctx.strokeStyle = css("--panel2"); ctx.lineWidth = 9; ctx.stroke(path);
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    placed = [];
    const text = css("--text"), muted = css("--muted"), accent = css("--accent");
    // Monstres : vivants (depuis leur premier relevé), corps quelques secondes, puis plus rien.
    const bosses = [];
    units.forEach(u => {
      if (u.kind === "player" || t < u.t1 - EARLY) return;
      const died = u.died !== undefined ? u.died : null;
      if (died === null && t > u.t2 + HOLD_MOB) return;
      if (died !== null && t > died + CORPSE) return;
      const p = t < u.t1 ? u.pts[0] : at(u, died !== null ? Math.min(t, died) : t);
      if (!p || String(p[3]) !== floor) return;
      const [x, y] = screen(p);
      const big = u.kind === "boss";
      if (died !== null && t >= died) {
        ctx.globalAlpha = 1 - (t - died) / CORPSE;
        label("✕", x, y + 4, muted, true);
        ctx.globalAlpha = 1;
        return;
      }
      ctx.globalAlpha = t < u.t1 ? .45 : 1;  // pas encore engagé : il attend là où on le verra
      ctx.beginPath(); ctx.arc(x, y, big ? 8 : 4.5, 0, 7);
      ctx.fillStyle = MOB; ctx.fill();
      ctx.lineWidth = big ? 2.5 : 1; ctx.strokeStyle = big ? accent : "rgba(0,0,0,.6)"; ctx.stroke();
      ctx.globalAlpha = 1;
      if (big) bosses.push([u.name, x, y]);
    });
    bosses.forEach(([name, x, y]) => label(name, x, y - 14, accent, true));
    // Joueurs : traînée des dernières secondes, point de la couleur de la classe, nom.
    units.forEach(u => {
      if (u.kind !== "player") return;
      const p = at(u, t);
      if (!p || String(p[3]) !== floor) return;
      const trail = u.pts.filter(q => q[0] > t - TRAIL && q[0] < t && String(q[3]) === floor);
      if (trail.length) {
        ctx.beginPath();
        trail.concat([p]).forEach((q, i) => { const [x, y] = screen(q); i ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
        ctx.strokeStyle = u.color; ctx.globalAlpha = .45; ctx.lineWidth = 2; ctx.stroke(); ctx.globalAlpha = 1;
      }
      const [x, y] = screen(p);
      const dead = deadAt(u, t);
      const dim = focus && u.id !== focus;
      ctx.globalAlpha = dim ? .3 : 1;
      if (focus && !dim) {
        ctx.beginPath(); ctx.arc(x, y, 11, 0, 7);
        ctx.lineWidth = 2.5; ctx.strokeStyle = accent; ctx.stroke();
      }
      // Sort lancé dans la dernière seconde et demie : son icône à côté du joueur.
      const c = !dead && u.casts && (() => {
        let lo = 0, hi = u.casts.length;
        while (lo < hi) { const mid = (lo + hi) >> 1; if (u.casts[mid][0] <= t) lo = mid + 1; else hi = mid; }
        return lo && t - u.casts[lo - 1][0] < 1.5 ? u.casts[lo - 1] : null;
      })();
      const pic = c && icon(spellOf(u, c[2])[1]);
      if (pic) {
        ctx.drawImage(pic, x + 8, y - 8, 16, 16);
        ctx.lineWidth = 1; ctx.strokeStyle = "#000"; ctx.strokeRect(x + 8, y - 8, 16, 16);
      }
      ctx.beginPath(); ctx.arc(x, y, 6.5, 0, 7);
      ctx.fillStyle = dead ? "#555" : u.color; ctx.fill();
      ctx.lineWidth = 2; ctx.strokeStyle = "#0b0f19"; ctx.stroke();
      label((dead ? "✝ " : "") + u.name, x, y - 11, dead ? muted : text, false);
      ctx.globalAlpha = 1;
    });
  }

  function sync() {
    range.value = t;
    const wall = new Date((data.t0 + t) * 1000).toLocaleTimeString("fr-FR", {hour: "2-digit", minute: "2-digit", second: "2-digit"});
    clock.textContent = `${fmt(t - tMin)} / ${fmt(tMax - tMin)} · ${wall}`;
    const seg = data.segments.find(s => s.start <= t && t <= s.end);
    const next = data.segments.find(s => s.start > t);
    phase.className = "rp-phase" + (seg && seg.kind === "boss" ? " boss" : "");
    phase.textContent = seg ? (seg.kind === "boss" ? "⚔ " : "") + seg.name
      : "Hors combat" + (next ? " · ensuite : " + next.name : "");
    const now = performance.now();
    if (!playing || now - lastSide > 200) { lastSide = now; panel(); }
    playBtn.textContent = playing ? "❚❚" : "▶";
    playBtn.setAttribute("aria-label", playing ? "Pause" : "Lecture");
    draw();
  }

  function icon(url) {
    if (!url) return null;
    if (!iconCache[url]) { const img = new Image(); img.onload = () => draw(); img.src = url; iconCache[url] = img; }
    return iconCache[url].complete && iconCache[url].naturalWidth ? iconCache[url] : null;
  }

  function spellOf(u, id) {
    const s = (data.spells || {})[id] || ["?", null, ""];
    return [s[0], (u && u.weapons && u.weapons[id]) || s[1], s[2]];
  }

  const num = v => Math.round(v).toLocaleString("fr-FR");

  // Jauge et classement du combat en cours (ou du dernier), lancers récents.
  function panel() {
    if (side.classList.contains("folded")) return;
    const m = data.meter || {}, step = m.step || 5;
    let seg = data.segments.find(s => s.start <= t && t <= s.end), done = false;
    if (!seg) { seg = [...data.segments].reverse().find(s => s.end < t); done = true; }
    const players = units.filter(u => u.kind === "player");
    const what = root.querySelector(".rp-mwhat"), gwhat = root.querySelector(".rp-gwhat");
    if (!seg) {
      what.textContent = ""; gwhat.textContent = "pas encore de combat";
      root.querySelector(".rp-total").textContent = "—"; root.querySelector(".rp-gbar i").style.width = "0";
      meterEl.innerHTML = "";
    } else {
      const elapsed = Math.max(1, Math.min(t, seg.end) - seg.start);
      const rows = players.map(u => {
        const bins = ((m[meterKind] || {})[u.id] || {})[seg.key] || [];
        const full = Math.floor(elapsed / step);
        let sum = 0;
        for (let i = 0; i < Math.min(full, bins.length); i++) sum += bins[i];
        if (full < bins.length) sum += bins[full] * (elapsed - full * step) / step;
        return [sum / elapsed, u];
      }).sort((a, b) => b[0] - a[0]);
      const unit = meterKind === "damage" ? " DPS" : " HPS";
      const mine = focus && rows.find(r => r[1].id === focus);
      const total = mine ? mine[0] : rows.reduce((a, r) => a + r[0], 0);
      const best = mine ? bestPlayer[meterKind][focus] || 1 : bestGroup[meterKind];
      const top = Math.max(1, rows[0] ? rows[0][0] : 1);
      root.querySelector(".rp-total").textContent = num(total) + unit;
      root.querySelector(".rp-gbar i").style.width = Math.min(100, total / best * 100) + "%";
      root.querySelector(".rp-gbar i").style.background = mine ? mine[1].color : "";
      const rank = mine ? rows.indexOf(mine) + 1 : 0;
      gwhat.textContent = (mine ? mine[1].name + " · " + (rank === 1 ? "1er" : rank + "e") + " du groupe" : "groupe") + " · " + (done ? "dernier combat : " : "") + seg.name + " · " + fmt(elapsed);
      what.textContent = done ? "terminé" : "en cours";
      if (mine) {  // ses sorts sur tout le combat (le journal ne les découpe pas dans le temps)
        const list = (((m.spells || {})[meterKind] || {})[seg.key] || {})[focus] || [];
        const sum = list.reduce((a, r) => a + r[1], 0) || 1, high = Math.max(1, ...list.map(r => r[1]));
        meterEl.innerHTML = [...list].sort((a, b) => b[1] - a[1]).map(([id, amount]) => {
          const [name, url, school] = spellOf(mine[1], id);
          const pic = url ? `<img src="${esc(url)}" alt="">`
                          : `<span class="ph" style="background:${SCHOOL[school] || "#777"}"></span>`;
          return `<li class="spell" title="${esc(name)} : ${num(amount)}"><i style="width:${(amount / high * 100).toFixed(1)}%;` +
                 `background:${mine[1].color}"></i><span class="nm">${pic}<span>${esc(name)}</span></span>` +
                 `<b>${(amount / sum * 100).toFixed(0)} %</b></li>`;
        }).join("") + '<li class="spell"><small>Répartition sur tout le combat.</small></li>';
      } else {
        meterEl.innerHTML = rows.filter(r => r[0] > 0).map(([v, u]) =>
          `<li data-id="${esc(u.id)}" title="Suivre ${esc(u.name)}"><i style="width:${(v / top * 100).toFixed(1)}%;` +
          `background:${u.color}"></i><span>${esc(u.name)}</span><b>${num(v)}</b></li>`).join("");
      }
    }
    // Les 12 derniers lancers avant t.
    let hi = data.casts.length;
    { let lo = 0; while (lo < hi) { const mid = (lo + hi) >> 1; if (data.casts[mid][0] <= t) lo = mid + 1; else hi = mid; } }
    const byId = Object.fromEntries(players.map(u => [u.id, u]));
    const pool = focus ? (byId[focus] && byId[focus].casts) || [] : data.casts;
    if (focus) { hi = 0; while (hi < pool.length && pool[hi][0] <= t) hi++; }
    const recent = pool.slice(Math.max(0, hi - 12), hi).reverse();
    root.querySelector(".rp-feedtitle").textContent = focus && byId[focus] ? "Sorts de " + byId[focus].name : "Sorts lancés";
    feed.innerHTML = recent.map(([ct, id, spell, cut]) => {
      const u = byId[id], [name, url, school] = spellOf(u, spell);
      const pic = url ? `<img src="${esc(url)}" alt="" loading="lazy">`
                      : `<span class="ph" style="background:${SCHOOL[school] || "#777"}"></span>`;
      return `<li class="${cut ? "cut" : ""}" title="${esc(name)}${cut ? " (interrompu)" : ""}"><small>${fmt(ct - tMin)}</small>${pic}` +
             `<span style="color:${u ? u.color : "inherit"}">${esc(u ? u.name : "?")}</span><em>${esc(name)}</em></li>`;
    }).join("") || '<li class="muted">Aucun sort pour l’instant.</li>';
  }

  root.querySelector(".rp-fold").addEventListener("click", () => {
    const folded = side.classList.toggle("folded");
    root.querySelector(".rp-fold").setAttribute("aria-expanded", String(!folded));
    root.querySelector(".rp-fold span").textContent = folded ? "◂" : "▸";
    if (data) panel();
  });
  function follow(id) {
    focus = id || "";
    who.value = focus;
    if (data) { panel(); draw(); }
  }
  who.addEventListener("change", () => follow(who.value));
  meterEl.addEventListener("click", e => {
    const li = e.target.closest("li[data-id]");
    if (li) follow(li.dataset.id);
  });
  root.querySelectorAll(".rp-mtabs button").forEach(b => b.addEventListener("click", () => {
    meterKind = b.dataset.k;
    root.querySelectorAll(".rp-mtabs button").forEach(x => x.classList.toggle("on", x === b));
    if (data) panel();
  }));
  ["pointerdown", "wheel", "dblclick"].forEach(ev => side.addEventListener(ev, e => e.stopPropagation()));

  function frame(now) {
    if (!playing) return;
    t = Math.min(tMax, t + (now - last) / 1000 * parseFloat(speedSel.value));
    last = now;
    if (t >= tMax) playing = false;
    sync();
    if (playing) requestAnimationFrame(frame);
  }

  playBtn.addEventListener("click", () => {
    if (!data || !units.length) return;
    playing = !playing;
    if (playing) { if (t >= tMax) t = tMin; last = performance.now(); requestAnimationFrame(frame); }
    sync();
  });
  range.addEventListener("input", () => { if (data) { t = parseFloat(range.value); sync(); } });
  stage.addEventListener("wheel", e => {
    if (!view) return;
    e.preventDefault();
    const r = stage.getBoundingClientRect(), mx = e.clientX - r.left, my = e.clientY - r.top;
    const k = Math.exp(-e.deltaY * .0015);
    view = {s: view.s * k, ox: mx - (mx - view.ox) * k, oy: my - (my - view.oy) * k};
    fitted[floor] = view;
    draw();
  }, {passive: false});
  stage.addEventListener("pointerdown", e => {
    if (!view) return;
    drag = [e.clientX, e.clientY, view.ox, view.oy];
    stage.setPointerCapture(e.pointerId); stage.classList.add("dragging");
  });
  stage.addEventListener("pointermove", e => {
    if (!drag) return;
    view = {s: view.s, ox: drag[2] + e.clientX - drag[0], oy: drag[3] + e.clientY - drag[1]};
    fitted[floor] = view;
    draw();
  });
  const stop = () => { drag = null; stage.classList.remove("dragging"); };
  stage.addEventListener("pointerup", stop);
  stage.addEventListener("pointercancel", stop);
  stage.addEventListener("dblclick", () => { if (data) { fitted[floor] = view = fit(floor); draw(); } });
})();
</script>"""
