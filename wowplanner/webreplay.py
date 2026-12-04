"""Onglet Carte d'un run : replay des positions des joueurs et des monstres (relevées par combatdetails._position).

Fond : le plan du jeu quand on l'a (static/maps, tiré des fichiers du jeu par tools/dungeon_maps.py, avec le rectangle
du monde que couvre chaque image : les positions s'y posent comme dans le jeu) ; sinon les trajets des joueurs et des
monstres des derniers runs de la même instance (les couloirs où l'on est passé). Un étage par carte du jeu.
Coordonnées du jeu : x vers le nord, y vers l'ouest ; à l'écran, nord en haut : X = -y, Y = -x.
"""
from __future__ import annotations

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


def assign_floors(tracks: dict[str, Any], floors: dict[int, dict[str, Any]]) -> dict[str, Any]:
    """Étage (carte du jeu) de chaque position. Le journal de Forever ne donne pas les cartes des donjons (son client
    n'en a pas) : la position est rangée sur le plan qui la contient ; quand plusieurs se recouvrent, on reste sur celui
    du point d'avant s'il la contient encore, sinon le plus petit. Une carte déjà connue du plan est gardée."""
    if not floors:
        return tracks

    def inside(ui: int, x: float, y: float) -> bool:
        x1, y1, x2, y2 = floors[ui]["bounds"]
        return x1 <= x <= x2 and y1 <= y <= y2

    def area(ui: int) -> float:
        x1, y1, x2, y2 = floors[ui]["bounds"]
        return (x2 - x1) * (y2 - y1)

    units = {}
    for guid, unit in (tracks.get("units") or {}).items():
        pts, last = [], None
        for t, x, y, m in unit.get("pts") or []:
            if m not in floors:
                if last is not None and inside(last, x, y):
                    m = last
                else:
                    found = sorted((ui for ui in floors if inside(ui, x, y)), key=area)
                    m = found[0] if found else m
            last = m if m in floors else None
            pts.append([t, x, y, m])
        units[guid] = {**unit, "pts": pts}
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
                colors: dict[str, str], roles: dict[str, str | None]) -> dict[str, Any]:
    """Tout ce qu'il faut au replay, heures en secondes depuis tracks["t0"]."""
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
        if unit.get("died") is not None:
            row["died"] = unit["died"]
        units.append(row)
    segments = [{"name": s["name"], "kind": s["kind"], "success": s.get("success"),
                 "start": round(s["start"] - t0, 1), "end": round(s["end"] - t0, 1)}
                for s in details.get("segments") or []]
    deaths = [{"id": d["guid"], "t": round(d["ts"] - t0, 1), "by": d.get("by") or "",
               "name": combatlog.player_name(names.get(d["guid"], "?"))} for d in details.get("deaths") or []]
    return {"t0": t0, "start": round(run["start_ts"] - t0, 1), "end": round(run["end_ts"] - t0, 1),
            "units": units, "segments": segments, "deaths": deaths,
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
      ctx.beginPath(); ctx.arc(x, y, 6.5, 0, 7);
      ctx.fillStyle = dead ? "#555" : u.color; ctx.fill();
      ctx.lineWidth = 2; ctx.strokeStyle = "#0b0f19"; ctx.stroke();
      label((dead ? "✝ " : "") + u.name, x, y - 11, dead ? muted : text, false);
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
    playBtn.textContent = playing ? "❚❚" : "▶";
    playBtn.setAttribute("aria-label", playing ? "Pause" : "Lecture");
    draw();
  }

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
