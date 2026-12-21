"""Page « Vols » : carte d'Azeroth où l'on choisit un départ et une arrivée (durée du vol, bateaux et zeppelins ;
données : travel.py), horaires des transports, et liste des vols chronométrés en jeu avec l'addon (flights.py)."""
from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from aiohttp import web

from .flights import continent_name, duration
from .travel import TRAVEL_DIR, faction_of, map_data, travel
from .webui import esc

if TYPE_CHECKING:
    from .web import WebSite
    from .webmember import MemberPages

ICONS = {"bateau": "⛵", "zeppelin": "🎈", "navire volant": "🛸"}
FACTIONS = {1: "Alliance", 2: "Horde", 3: "Les deux"}

STYLE = """<style>
.flights .filters{margin:12px 0}.flights td.num,.flights th.num{text-align:right;white-space:nowrap}
.flights h2{margin-top:22px}
.travel{display:grid;grid-template-columns:minmax(0,1fr) 340px;gap:18px;align-items:start}
.travel-map{overflow-x:auto;border:1px solid var(--line);border-radius:10px}
.travel-map svg{display:block;width:100%;min-width:620px;height:auto}
.travel-map .fly{fill:none;stroke:#fff;stroke-width:.7;opacity:.28}
.travel-map .sea{fill:none;stroke:#04264a;stroke-width:2;stroke-dasharray:6 4;opacity:.95}
.travel-map .air{stroke:#6a1f5c}
.travel-map .seahit{fill:none;stroke:transparent;stroke-width:12;cursor:pointer}
.travel-map .seahit:hover+.sea,.travel-map .sea.hot{opacity:1;stroke-width:3}
.travel-map .way{fill:none;stroke:#111;stroke-width:5;opacity:.55;stroke-linejoin:round;pointer-events:none}
.travel-map .way.in{stroke:#ffe14d;stroke-width:2.6;opacity:1}
.travel-map .way.dash{stroke-dasharray:6 4}
.travel-map .node{cursor:pointer}
.travel-map .node circle{fill:#ffd34d;stroke:#241503;stroke-width:1.4}
.travel-map .node rect{fill:#7fd0ff;stroke:#06223a;stroke-width:1.4}
.travel-map .node .hit{fill:transparent;stroke:none}
.travel-map .node:hover .dot,.travel-map .node.on .dot{stroke:#fff;stroke-width:2.4}
.travel-map .node.from .dot{fill:#4ade80}.travel-map .node.to .dot{fill:#ff6b5e}
.travel-map text{font-size:12px;font-weight:700;fill:#fff;stroke:#1b1003;stroke-width:3;paint-order:stroke;pointer-events:none}
.travel-panel{display:grid;gap:10px}
.travel-panel label{display:grid;gap:4px;font-size:13px;color:var(--muted)}
.travel-panel select{background:var(--panel);color:var(--text);border:1px solid var(--line);border-radius:8px;padding:8px;font:inherit;width:100%}
.travel-panel .sides{display:flex;gap:6px;flex-wrap:wrap}
.travel-panel .sides button[aria-pressed=true]{border-color:var(--accent);color:var(--accent)}
.travel-result{border:1px solid var(--line);border-radius:10px;background:var(--panel);padding:12px 14px}
.travel-result .big{font-size:24px;font-weight:700;color:var(--accent)}
.travel-result ol{margin:8px 0 0;padding-left:20px}.travel-result li{margin:5px 0}
.travel-result .opt+.opt{border-top:1px solid var(--line);margin-top:12px;padding-top:12px}
@media (max-width:950px){.travel{grid-template-columns:minmax(0,1fr)}.travel-panel{order:-1}}
</style>"""

SCRIPT = """
<script>
(() => {
  const D = JSON.parse(document.getElementById("travel-data").textContent);
  const svg = document.querySelector(".travel-map svg"), NS = "http://www.w3.org/2000/svg";
  const box = document.getElementById("travel-result");
  const from = document.getElementById("travel-from"), to = document.getElementById("travel-to");
  const sides = [...document.querySelectorAll(".sides button[data-side]")];
  const WALK = 7, DETOUR = 1.3;  // à pied : 7 m/s, et 30 % de plus que la ligne droite
  let side = Number(document.querySelector(".sides").dataset.side), a = "", b = "";
  try { side = Number(localStorage.getItem("travel-side")) || side; } catch (e) {}

  const ICON = {"bateau": "⛵", "zeppelin": "🎈", "navire volant": "🛸"};
  const open = f => (f & side) !== 0;
  const name = id => D.nodes[id].name;
  const short = id => name(id).split(",")[0];
  const walk = yards => yards * DETOUR / WALK;
  const time = s => { s = Math.round(s); return s < 60 ? s + " s" : Math.floor(s / 60) + " min " + String(s % 60).padStart(2, "0"); };
  const about = s => s < 60 ? "≈ 1 min" : "≈ " + Math.round(s / 60) + " min";
  const el = (tag, attrs, parent) => {
    const e = document.createElementNS(NS, tag);
    for (const k in attrs) e.setAttribute(k, attrs[k]);
    if (parent) parent.append(e);
    return e;
  };
  const div = (tag, cls, text, parent) => {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text) e.textContent = text;
    if (parent) parent.append(e);
    return e;
  };
  // Attente moyenne en arrivant à un moment quelconque : nulle si le transport est à quai.
  const waiting = (line, stop) => (line.period - stop.wait) ** 2 / (2 * line.period);

  // Liaisons depuis chaque lieu, pour la faction choisie.
  function links(flightsOnly) {
    const out = {}, add = (i, link) => (out[i] ||= []).push(link);
    for (const [i, j, s, known, path] of D.flights)
      if (open(D.nodes[i].faction) && open(D.nodes[j].faction)) add(i, {to: j, s, known, path, kind: "vol"});
    if (flightsOnly) return out;
    for (const w of D.walks)
      if (open(D.nodes[w.a].faction) && open(D.nodes[w.b].faction))
        for (const [i, j] of [[w.a, w.b], [w.b, w.a]]) add(i, {to: j, s: walk(w.yards), kind: "marche"});
    for (const line of D.lines.filter(l => open(l.faction))) {
      const n = line.stops.length;
      line.stops.forEach((stop, k) => {
        let ride = 0;
        for (let step = 1; step < n; step++) {
          const end = line.stops[(k + step) % n];
          ride += line.stops[(k + step - 1) % n].leg + (step > 1 ? line.stops[(k + step - 1) % n].wait : 0);
          stop.nodes.forEach((i, x) => end.nodes.forEach((j, y) => {
            if (!open(D.nodes[i].faction) || !open(D.nodes[j].faction)) return;
            const wait = waiting(line, stop), foot = walk(stop.yards[x]), foot2 = walk(end.yards[y]);
            add(i, {to: j, s: foot + wait + ride + foot2, kind: line.kind, line, wait, ride, foot, foot2, stops: step - 1});
          }));
        }
      });
    }
    return out;
  }

  // Trajet le plus rapide (Dijkstra) : liste des liaisons, ou null.
  function route(start, end, flightsOnly) {
    const graph = links(flightsOnly), best = {[start]: 0}, came = {}, done = new Set();
    for (;;) {
      let i = null;
      for (const k in best) if (!done.has(k) && (i === null || best[k] < best[i])) i = k;
      if (i === null) return null;
      if (i === String(end)) break;
      done.add(i);
      for (const link of graph[i] || []) {
        const s = best[i] + link.s;
        if (!(link.to in best) || s < best[link.to]) { best[link.to] = s; came[link.to] = {...link, from: i}; }
      }
    }
    const path = [];
    for (let i = String(end); i !== String(start); i = came[i].from) path.unshift(came[i]);
    // Vols enchaînés = un seul vol pour le joueur ; durée exacte si ce trajet complet a été chronométré.
    const steps = [];
    for (const link of path) {
      const last = steps[steps.length - 1];
      if (link.kind === "vol" && last?.kind === "vol") {
        last.via.push(last.to); last.to = link.to; last.s += link.s; last.known = last.known && link.known;
        last.paths.push(link.path);
      } else steps.push({...link, via: [], paths: [link.path]});
    }
    for (const s of steps) if (s.kind === "vol") {
      const exact = D.recorded[s.from + ">" + s.to];
      if (exact) { s.s = exact; s.known = 1; }
    }
    return steps;
  }
  const total = steps => steps.reduce((n, s) => n + s.s, 0);
  const onlyFlight = steps => steps.length === 1 && steps[0].kind === "vol";

  function describe(steps, title) {
    const opt = div("div", "opt", "", box);
    if (title) div("div", "muted", title, opt);
    if (onlyFlight(steps)) {
      const s = steps[0];
      div("div", "big", "🦅 " + (s.known ? "" : "≈ ") + time(s.s), opt);
      div("div", "muted", s.known ? "Durée chronométrée en jeu par la guilde." : "Estimation d'après la longueur du vol : pas encore chronométré.", opt);
      if (s.via.length) div("div", "", "Passe par " + s.via.map(short).join(", ") + ".", opt);
      return;
    }
    div("div", "big", about(total(steps)), opt);
    div("div", "muted", "En tout, avec une attente moyenne aux quais.", opt);
    const list = div("ol", "", "", opt);
    for (const s of steps) {
      let text;
      if (s.kind === "vol") text = `🦅 Vol ${short(s.from)} → ${short(s.to)} : ${s.known ? "" : "≈ "}${time(s.s)}`;
      else if (s.kind === "marche") text = `🚶 À pied jusqu'à ${short(s.to)} : ${about(s.s)}`;
      else {
        text = `${ICON[s.kind]} ${s.kind[0].toUpperCase() + s.kind.slice(1)} ${short(s.from)} → ${short(s.to)} : traversée ≈ ${time(s.ride)}`
          + `, passe toutes les ${about(s.line.period)} (attente moyenne ${about(s.wait)})`;
        if (s.stops) text += `, ${s.stops} escale en route`;
        if (s.foot + s.foot2 > 30) text += ` ; quais à pied ${about(s.foot + s.foot2)}`;
      }
      div("li", "", text, list);
    }
  }

  const layers = {};
  for (const k of ["fly", "sea", "way", "node", "text"]) layers[k] = el("g", {}, svg);
  const line = points => "M" + points.map(p => p.join(" ")).join("L");
  // Tracé d'un transport : une courbe entre les deux quais.
  const arc = (i, j) => {
    const p = D.nodes[i], q = D.nodes[j], dx = q.x - p.x, dy = q.y - p.y;
    return `M${p.x} ${p.y}Q${(p.x + q.x) / 2 - dy * .12} ${(p.y + q.y) / 2 + dx * .12} ${q.x} ${q.y}`;
  };
  const here = ids => ids.find(i => open(D.nodes[i].faction));

  function drawWay(steps) {
    layers.way.replaceChildren();
    for (const s of steps || []) {
      const shapes = s.kind === "vol" ? s.paths.map(line) : [arc(s.from, s.to)];
      for (const cls of ["way", "way in"]) for (const d of shapes)
        el("path", {d, class: cls + (s.kind === "vol" ? "" : " dash")}, layers.way);
    }
  }

  function drawMap() {
    for (const k in layers) layers[k].replaceChildren();
    const seen = new Set();
    for (const [i, j, , , path] of D.flights) {
      if (!open(D.nodes[i].faction) || !open(D.nodes[j].faction) || seen.has(j + ">" + i)) continue;
      seen.add(i + ">" + j);
      el("path", {d: line(path), class: "fly"}, layers.fly);
    }
    for (const l of D.lines.filter(l => open(l.faction))) {
      const n = l.stops.length;
      for (let k = 0; k < (n === 2 ? 1 : n); k++) {
        const i = here(l.stops[k].nodes), j = here(l.stops[(k + 1) % n].nodes);
        const hit = el("path", {d: arc(i, j), class: "seahit"}, layers.sea);
        el("title", {}, hit).textContent = `${ICON[l.kind]} ${short(i)} ${n === 2 ? "⇄" : "→"} ${short(j)} : traversée ≈ ${time(l.stops[k].leg)}, passe toutes les ${about(l.period)}`;
        hit.addEventListener("click", () => { a = String(i); b = String(j); update(); });
        el("path", {d: arc(i, j), class: "sea" + (l.kind === "bateau" ? "" : " air")}, layers.sea);
      }
    }
    for (const id in D.nodes) {
      const n = D.nodes[id];
      if (!open(n.faction)) continue;
      const g = el("g", {class: "node", "data-id": id}, layers.node);
      el("circle", {cx: n.x, cy: n.y, r: 11, class: "hit"}, g);
      if (n.port) el("rect", {x: n.x - 4.5, y: n.y - 4.5, width: 9, height: 9, class: "dot"}, g);
      else el("circle", {cx: n.x, cy: n.y, r: 5, class: "dot"}, g);
      if (n.port && !n.continent)  // île hors des deux continents : son nom reste affiché
        el("text", {x: n.x, y: n.y + 18, "text-anchor": "middle"}, g).textContent = short(id);
      el("title", {}, g);
      g.addEventListener("click", () => {
        if (!a || b) { a = id; b = ""; } else if (a !== id) b = id;
        update();
      });
      g.addEventListener("mouseenter", () => {
        let text = n.name;
        if (a && a !== id) {
          const fly = route(a, id, true), any = fly || route(a, id, false);
          if (fly) text += " : vol " + (fly[0].known ? "" : "≈ ") + time(total(fly));
          else if (any) text += " : " + about(total(any)) + " (vol et transports)";
        }
        g.querySelector("title").textContent = text;
      });
    }
    for (const select of [from, to]) {
      select.replaceChildren(new Option("Choisis…", ""));
      for (const [c, label] of [[1414, "Kalimdor"], [1415, "Royaumes de l'Est"], [0, "Ailleurs"]]) {
        const group = document.createElement("optgroup");
        group.label = label;
        Object.keys(D.nodes).filter(i => open(D.nodes[i].faction) && D.nodes[i].continent === c)
          .sort((x, y) => name(x).localeCompare(name(y), "fr")).forEach(i => group.append(new Option(name(i), i)));
        if (group.children.length) select.append(group);
      }
    }
  }

  function update() {
    from.value = a; to.value = b;
    layers.text.replaceChildren();
    for (const g of layers.node.children) {
      const id = g.dataset.id;
      g.classList.toggle("from", id === a);
      g.classList.toggle("to", id === b);
      if ((id === a || id === b) && !g.querySelector("text")) {
        const n = D.nodes[id], right = n.x > 640;
        el("text", {x: n.x + (right ? -9 : 9), y: n.y - 8, "text-anchor": right ? "end" : "start"}, layers.text).textContent = short(id);
      }
    }
    box.replaceChildren();
    drawWay(null);
    if (!a || !b) {
      div("div", "muted", a ? `Départ : ${name(a)}. Clique maintenant sur l'arrivée.` : "Clique sur un point de départ, puis sur une arrivée.", box);
      return;
    }
    if (a === b) { div("div", "muted", "Départ et arrivée sont au même endroit.", box); return; }
    const fly = route(a, b, true), any = route(a, b, false);
    if (!any) { div("div", "muted", "Aucune liaison connue entre ces deux points pour cette faction.", box); return; }
    const faster = !onlyFlight(any) && (!fly || total(any) < total(fly) * .9);
    if (fly) describe(fly, "En vol");
    if (faster) describe(any, fly ? "Plus rapide avec les transports" : "Pas de liaison aérienne : avec les transports");
    drawWay(fly || any);
  }

  function setSide(value) {
    side = value;
    try { localStorage.setItem("travel-side", side); } catch (e) {}
    sides.forEach(s => s.setAttribute("aria-pressed", String(Number(s.dataset.side) === side)));
    if (a && !open(D.nodes[a].faction)) a = "";
    if (b && !open(D.nodes[b].faction)) b = "";
    if (!a && b) { a = b; b = ""; }
    drawMap(); update();
  }
  sides.forEach(s => s.addEventListener("click", () => setSide(Number(s.dataset.side))));
  from.addEventListener("change", () => { a = from.value; update(); });
  to.addEventListener("change", () => { b = to.value; update(); });
  document.getElementById("travel-swap").addEventListener("click", () => { [a, b] = [b, a]; update(); });
  document.getElementById("travel-clear").addEventListener("click", () => { a = b = ""; update(); });
  setSide(side);
})();
</script>
"""


def _about(seconds: int) -> str:
    return f"≈ {max(1, round(seconds / 60))} min"


def lines_table() -> str:
    """Bateaux, zeppelins et navires volants : durée de chaque traversée et fréquence de passage."""
    nodes, rows = travel()["nodes"], []
    for line in travel()["lines"]:
        names = [nodes[str(s["nodes"][0])]["name"].split(",")[0] for s in line["stops"]]
        legs = [duration(s["leg"]) for s in line["stops"]]
        if len(names) == 2:
            label, crossing = " ⇄ ".join(names), f"≈ {legs[0]} (retour ≈ {legs[1]})"
        else:  # boucle à sens unique
            label = " → ".join([*names, names[0]])
            crossing = "≈ " + " · ".join(legs)
        rows.append(f'<tr><td>{ICONS[line["kind"]]} {esc(line["kind"].capitalize())}</td><td>{esc(label)}</td>'
                    f'<td>{FACTIONS[line["faction"]]}</td><td>{crossing}</td>'
                    f'<td class="num">{_about(line["period"])}</td></tr>')
    return ('<div class="table-wrap"><table><thead><tr><th>Transport</th><th>Ligne</th><th>Faction</th><th>Traversée</th>'
            f'<th class="num">Passe toutes les</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>')


class FlightPages:
    def __init__(self, site: WebSite, pages: MemberPages):
        self.site = site
        self.pages = pages

    def register(self, router: web.UrlDispatcher) -> None:
        router.add_get("/vols", self.page)
        router.add_get("/static/travel/azeroth.webp", self.image)

    async def image(self, request: web.Request) -> web.StreamResponse:
        return web.FileResponse(TRAVEL_DIR / "azeroth.webp",
                                headers={"Content-Type": "image/webp", "Cache-Control": "public, max-age=604800"})

    def _map_html(self, rows: list[Any]) -> str:
        user = self.pages._web_user()
        side = faction_of([c.race for c in self.site.db.get_characters(user.id)] if user else [])
        size = travel()
        data = json.dumps(map_data(rows), ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
        return f"""<div class="travel">
<div class="travel-map"><svg viewBox="0 0 {size["w"]} {size["h"]}" role="img" aria-label="Carte d'Azeroth : maîtres de vol, bateaux et zeppelins">
<image href="/static/travel/azeroth.webp" width="{size["w"]}" height="{size["h"]}"/></svg></div>
<div class="travel-panel">
<div class="sides" data-side="{side}"><button type="button" class="act" data-side="1">Alliance</button>
<button type="button" class="act" data-side="2">Horde</button></div>
<label>Départ<select id="travel-from"></select></label>
<label>Arrivée<select id="travel-to"></select></label>
<div class="sides"><button type="button" class="act" id="travel-swap">⇅ Inverser</button>
<button type="button" class="act" id="travel-clear">Effacer</button></div>
<div class="travel-result" id="travel-result" aria-live="polite"></div>
<p class="muted">🟡 maître de vol · 🟦 quai · pointillés : bateaux, zeppelins et navires volants (clique dessus aussi).</p>
</div></div>
<script type="application/json" id="travel-data">{data}</script>"""

    async def page(self, request: web.Request) -> web.Response:
        rows = self.site.db.flights()
        search = request.query.get("q", "").strip()
        wanted = search.lower()
        shown = [r for r in rows if not wanted or wanted in r["origin"].lower() or wanted in r["dest"].lower()]
        by_continent: dict[str, list[str]] = {}
        for r in sorted(shown, key=lambda r: (r["origin"], r["seconds"])):
            by_continent.setdefault(continent_name(r["continent"]), []).append(
                f'<tr><td>{esc(r["origin"])}</td><td>{esc(r["dest"])}</td>'
                f'<td class="num">{duration(r["seconds"])}</td><td class="num muted">{r["samples"]}</td></tr>')
        if not rows:
            body = ('<p class="muted">Aucun vol chronométré pour l\'instant. Ils arrivent avec l\'addon (1.12 ou plus) et '
                    'le client WoW Planner (1.11 ou plus) : chaque vol pris chez un maître de vol est noté.</p>')
        elif not shown:
            body = '<p class="muted">Aucun vol pour cette recherche.</p>'
        else:
            body = "".join(
                f'<h2>{esc(name)}</h2><div class="table-wrap"><table class="ah-table"><thead><tr><th>Départ</th>'
                f'<th>Arrivée</th><th class="num">Durée</th><th class="num">Vols notés</th></tr></thead>'
                f'<tbody>{"".join(lines)}</tbody></table></div>'
                for name, lines in sorted(by_continent.items()))
        html = f"""{STYLE}<div class="flights">
<h1 class="title">🦅 Vols et transports</h1>
<p class="sub">Clique sur un départ puis sur une arrivée pour voir la durée du trajet.</p>
{self._map_html(rows)}
<h2>⛵ Bateaux, zeppelins et navires volants</h2>
<p class="muted">Horaires approximatifs, calculés d'après le parcours dans les fichiers du jeu. Chaque transport reste
environ une minute à quai.</p>
{lines_table()}
<details class="fold" id="chronos"{" open" if search else ""}><summary>⏱️ Vols chronométrés par la guilde
<span class="n">{len(rows)}</span></summary>
<p class="muted">Vols chronométrés en jeu par les membres avec l'addon. En jeu, la durée s'affiche au survol des
destinations chez le maître de vol, et un compteur tourne pendant le vol (<code>/wp vol</code>).</p>
<form class="filters" method="get" action="/vols#chronos"><input type="search" name="q" value="{esc(search)}"
placeholder="Maître de vol (ex. Hurlevent)"> <button type="submit">Chercher</button></form>
{body}</details></div>"""
        return self.pages._render(request, "Vols et transports", "vols", html, SCRIPT)
