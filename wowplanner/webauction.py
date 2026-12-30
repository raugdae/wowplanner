"""Page « Hôtel des ventes » du site : prix des objets en vente, recherche, types, favoris, cours de chaque objet.

Les prix viennent de la base locale (relevés par cogs/auctions.py) : la page marche même si l'API de Blizzard ne
répond plus, avec les derniers prix connus. Au survol d'un prix, une petite courbe des 7 derniers jours ; au survol
du nom, l'infobulle de l'objet (celle du jeu, lue chez Blizzard une fois puis gardée, et à quoi il sert dans la
guilde : recettes, commerce) ; un clic ouvre la fiche de l'objet, avec sa courbe sur la période choisie et le tableau
des relevés.
"""
from __future__ import annotations

import asyncio
import hmac
import json
import logging
import math
import time
from datetime import datetime
from typing import Any
from urllib.parse import urlencode

import aiohttp
from aiohttp import web

from . import commerce
from .armory import ArmoryError, icon_url
from .auctions import FACTION_CUT, NEUTRAL_CUT, money_parts, money_text
from .recipes import normalize
from .webui import PAGE_TABS_SCRIPT, QUALITY_COLORS, esc, page_tabs
from .webmember import MemberPages

log = logging.getLogger(__name__)

PAGE_SIZE = 50
# Infobulle du jeu d'un objet (Blizzard) : relue après un mois ; un objet inconnu redemandé après une semaine.
TOOLTIP_MAX_AGE = 30 * 86400
TOOLTIP_MISSING_RETRY = 7 * 86400
TOOLTIP_USES_SHOWN = 8
_TOOLTIP_FETCHES = asyncio.Semaphore(3)  # lectures chez Blizzard en même temps, au plus
PERIODS = {"24h": (1, "24 heures"), "3j": (3, "3 jours"), "7j": (7, "7 jours"), "30j": (30, "30 jours"),
           "90j": (90, "90 jours")}
DEFAULT_PERIOD = "7j"
# Comparaison : la même période décalée (None : décalée de sa propre durée).
COMPARES = {"veille": (86400, "la veille"), "semaine": (7 * 86400, "la semaine d'avant"),
            "precedente": (None, "la période d'avant")}
MAX_DAYS = 90  # le site ne garde pas plus vieux (db.compact_ah_prices)
SORTS = {"nom": "Nom", "prix": "Prix croissant", "-prix": "Prix décroissant", "quantite": "Plus disponibles",
         "annonces": "Plus d'annonces"}


def number(value: int) -> str:
    """12345 → « 12 345 » (espace fine insécable, comme en français)."""
    return f"{value:,}".replace(",", " ")


def money_html(copper: int | None) -> str:
    """Prix en po / pa / pc, chaque pièce dans sa couleur (le texte reste lisible sans les couleurs)."""
    if copper is None:
        return '<span class="muted">—</span>'
    gold, silver, cop = money_parts(copper)
    parts = []
    if gold:
        parts.append(f'<span class="mg">{number(gold)}</span>')
    if silver:
        parts.append(f'<span class="ms">{silver}</span>')
    if cop or not parts:
        parts.append(f'<span class="mc">{cop}</span>')
    return f'<span class="money" title="{esc(money_text(copper))}">{"".join(parts)}</span>'


COIN_HEADS = '<th class="coin mg">po</th><th class="coin ms">pa</th><th class="coin mc">pc</th>'


def money_cells(copper: int | None, item_id: int | None = None) -> str:
    """Prix en trois colonnes alignées (po, pa, pc) ; les zéros de tête restent vides. Avec `item_id`, chaque
    chiffre est un lien vers la fiche de l'objet (courbe des 7 jours au survol)."""
    if copper is None:
        return '<td class="coin muted">—</td><td class="coin"></td><td class="coin"></td>'
    gold, silver, cop = money_parts(copper)
    shown = [gold > 0, gold > 0 or silver > 0, True]
    cells = []
    for value, show, cls in zip((gold, silver, cop), shown, ("mg", "ms", "mc")):
        text = (number(value) if value else '<span class="zero">0</span>') if show else ""
        if text and item_id is not None:
            text = f'<a class="price" href="/hdv/objet/{item_id}" data-item="{item_id}">{text}</a>'
        cells.append(f'<td class="coin {cls}">{text}</td>')
    return "".join(cells)


def change_html(now: int, before: int | None) -> str:
    """Variation du prix le plus bas sur 24 h (hausse en rouge pour l'acheteur, baisse en vert), avec flèche."""
    if not before:
        return '<span class="muted">—</span>'
    pct = (now - before) / before * 100
    if abs(pct) < 0.5:
        return '<span class="muted">= 0 %</span>'
    arrow, cls = ("▲", "up") if pct > 0 else ("▼", "down")
    return f'<span class="chg {cls}">{arrow} {abs(pct):.0f} %</span>'


def item_icon(row: Any) -> str:
    url = row["icon"] if row is not None else None
    if url and str(url).startswith("https://"):
        return f'<img class="ah-icon" src="{esc(icon_url(url))}" alt="" loading="lazy" referrerpolicy="no-referrer">'
    return '<span class="ah-icon none"></span>'


def item_name(row: Any) -> str:
    name = row["name"] or f"Objet n° {row['item_id']}"
    color = QUALITY_COLORS.get(row["quality"] or "", "inherit")
    return f'<span style="color:{color}">{esc(name)}</span>'


def game_lines_html(info: dict | None) -> str:
    """Lignes de l'infobulle du jeu (armory.parse_item), aux couleurs du jeu (classes .tt de la fiche perso)."""
    return "".join(f'<div class="{esc(kind)}">{esc(text)}</div>' for kind, text in (info or {}).get("lines") or [])


def item_uses(db: Any, guild_id: int | None, item_id: int) -> tuple[list[Any], list[Any], list[str]]:
    """(recettes de la guilde qui le fabriquent, recettes où il sert, demandes du commerce marchand)."""
    makers, uses = [], []
    if guild_id is not None:
        recipes = db.guild_recipes(guild_id)
        makers = [r for r in recipes if r.crafted_item_id == item_id]
        uses = [r for r in recipes if any(x[2] == item_id for x in r.reagents or [])]
    trade = [f"commission {w['name']} ({w.get('target_qty') or 1} demandé(s))"
             for w in db.commerce_writs() if w.get("target_id") == item_id]
    trade += [f"caisse {c.name} ({next(q for q, i in c.options if i == item_id)} pour {c.favor} Faveurs)"
              for c in commerce.CRATES if any(i == item_id for _, i in c.options)]
    return makers, uses, trade


def item_tooltip_html(row: Any, info: dict | None, makers: list[Any], uses: list[Any], trade: list[str]) -> str:
    """Infobulle d'un objet de l'HdV : nom, type, lignes du jeu (stats, « Utiliser : … », texte d'ambiance, niveau
    requis), prix marchand, puis à quoi il sert dans la guilde (fabriqué par, composant de, commerce)."""
    color = QUALITY_COLORS.get(row["quality"] or "", "#fff")
    name = row["name"] or f"Objet n° {row['item_id']}"
    kind = " · ".join(x for x in (row["class_name"], row["subclass_name"]) if x)
    parts = [f'<b style="color:{color}">{esc(name)}</b>']
    if kind:
        parts.append(f'<div class="type">{esc(kind)}</div>')
    parts.append(game_lines_html(info))
    if row["sell_price"]:
        parts.append(f'<div class="req">Vendu {esc(money_text(row["sell_price"]))} au marchand</div>')
    guild = []
    if makers:
        who = sorted({c for r in makers for c in r.crafters})
        guild.append(f'<div><span class="k">🔨 Fabriqué par</span> {esc(", ".join(who[:6]))}'
                     + (f" et {len(who) - 6} autre(s)" if len(who) > 6 else "") + "</div>")
    if uses:
        names = sorted({r.name for r in uses})
        guild.append(f'<div><span class="k">🧪 Composant de</span> {esc(", ".join(names[:TOOLTIP_USES_SHOWN]))}'
                     + (f" et {len(names) - TOOLTIP_USES_SHOWN} autre(s)" if len(names) > TOOLTIP_USES_SHOWN else "")
                     + "</div>")
    if trade:
        guild.append(f'<div><span class="k">📦 Commerce</span> {esc(", ".join(trade[:4]))}</div>')
    if guild:
        parts.append('<div class="uses">' + "".join(guild) + "</div>")
    elif not (info or {}).get("lines"):
        parts.append('<div class="req">Pas de description dans le jeu, et aucune recette connue de la guilde ne '
                     "l'utilise.</div>")
    return '<div class="tt">' + "".join(parts) + "</div>"


def _nice_step(span: float) -> float:
    """Pas « rond » pour ~4 graduations (1, 2, 5 × 10^n)."""
    raw = max(span / 4, 1)
    power = 10 ** (len(str(int(raw))) - 1)
    for mult in (1, 2, 5, 10):
        if raw <= mult * power:
            return mult * power
    return 10 * power


def _nice_ceil(value: float) -> float:
    """Plus petit nombre « rond » (1, 2, 2,5, 5 × 10^n) au moins égal à `value`."""
    if value <= 0:
        return 1
    power = 10 ** math.floor(math.log10(value))
    for mult in (1, 2, 2.5, 5, 10):
        if value <= mult * power + 1e-9:
            return mult * power
    return 10 * power


def _count(value: float) -> str:
    return number(int(value)) if value == int(value) else f"{value:.1f}".replace(".", ",")


def price_chart_svg(points: list[tuple[int, int, int, int, int]], days: float, tz: Any,
                    sales: list[tuple[int, int, int]] = (), window: tuple[int, int] | None = None,
                    compare: dict[str, Any] | None = None) -> str:
    """Courbe du prix le plus bas (trait plein) et du prix médian (pointillé), échelle dorée à gauche, et dans le même
    cadre les ventes estimées en barres (par heure ; moyenne par heure pour les jours compactés), échelle violette à
    droite calée sur la même grille. `window` : (début, fin) de l'axe du temps. `compare` : {"label", "offset",
    "points", "sales"} d'une autre période, décalée de `offset` secondes pour s'aligner : son prix le plus bas en gris,
    ses ventes en barres grises à côté de celles de la période. SVG sans bibliothèque ; la couche de survol (curseur
    commun + infobulle) est ajoutée par CHART_SCRIPT."""
    offset = compare["offset"] if compare else 0
    cmp_points = [(p[0] + offset, *p[1:]) for p in compare["points"]] if compare else []
    cmp_sales = [(t + offset, n, h) for t, n, h in compare["sales"]] if compare else []
    with_sales = any(r[1] for r in sales) or any(r[1] for r in cmp_sales)
    width, left, top, bottom = 820, 70, 22, 30
    right = 56 if with_sales else 16  # échelle des ventes à droite
    plot_w, plot_h = width - left - right, 300
    height = top + plot_h + bottom
    values = [p[1] for p in points] + [p[2] for p in points] + [p[1] for p in cmp_points]
    low, high = min(values), max(values)
    step = _nice_step(high - low or high or 1)
    y0 = max(int(low // step * step), 0)
    y1 = int(-(-high // step) * step) or step
    if y1 <= y0:
        y1 = y0 + step
    t0, t1 = window or (points[0][0], points[-1][0])
    if t1 <= t0:
        t1 = t0 + 3600
    x = lambda t: left + (min(max(t, t0), t1) - t0) / (t1 - t0) * plot_w  # noqa: E731
    y = lambda v: top + (1 - (v - y0) / (y1 - y0)) * plot_h  # noqa: E731

    # Grille commune : prix à gauche (or), ventes à droite (violet), mêmes lignes.
    intervals = max(1, round((y1 - y0) / step))
    rate = lambda r: r[1] / r[2]  # noqa: E731  (ventes par heure)
    top_rate = max([rate(r) for r in sales if r[2]] + [rate(r) for r in cmp_sales if r[2]] + [0])
    vstep = _nice_ceil(top_rate / intervals) if top_rate else 1
    v1 = vstep * intervals
    vy = lambda v: top + (1 - v / v1) * plot_h  # noqa: E731
    grid = []
    for i in range(intervals + 1):
        gy = top + plot_h - i * plot_h / intervals
        grid.append(
            f'<line class="grid" x1="{left}" x2="{width - right}" y1="{gy:.1f}" y2="{gy:.1f}"/>'
            f'<text class="axis paxis" x="{left - 8}" y="{gy + 4:.1f}" text-anchor="end">'
            f'{esc(money_text(int(y0 + i * step)))}</text>'
        )
        if with_sales:
            grid.append(f'<text class="axis vaxis" x="{width - right + 6}" y="{gy + 4:.1f}">{_count(i * vstep)}</text>')
    grid.append(f'<text class="axis paxis" x="{left - 8}" y="{top - 9}" text-anchor="end">Prix</text>')
    if with_sales:
        grid.append(f'<text class="axis vaxis" x="{width - right + 6}" y="{top - 9}">Ventes/h</text>')
    labels = []
    count = 6
    for i in range(count):
        t = t0 + (t1 - t0) * i / (count - 1)
        when = datetime.fromtimestamp(t, tz)
        text = when.strftime("%d/%m %Hh" if days <= 3 else "%d/%m")
        anchor = "start" if i == 0 else "end" if i == count - 1 else "middle"
        labels.append(f'<text class="axis" x="{x(t):.1f}" y="{height - 10}" text-anchor="{anchor}">{text}</text>')

    # Barres des ventes, derrière les courbes ; avec une comparaison, deux barres côte à côte par créneau.
    shapes, bars, cmp_bars = [], [], []
    for kind, rows in (("", sales), (" prev", cmp_sales)):
        for i, (start, sold, hours) in enumerate(rows):
            stop = start + (86400 if hours > 1 else 3600)
            (bars if not kind else cmp_bars).append([start, stop, sold, hours])
            r = sold / hours if hours else 0
            if stop <= t0 or start >= t1 or not r:
                continue
            bx, bw = x(start), x(stop) - x(start)
            if compare:
                bw /= 2
                bx += 0 if kind else bw
            gap = min(1.0, bw / 4)
            attr = "data-j" if kind else "data-i"
            shapes.append(
                f'<rect class="vol{kind}" {attr}="{i}" x="{bx + gap / 2:.1f}" y="{vy(r):.1f}" '
                f'width="{max(bw - gap, 0.6):.1f}" height="{max(vy(0) - vy(r), 0):.1f}"/>'
            )

    def path(pts: list, index: int) -> str:
        return "M" + " L".join(f"{x(p[0]):.1f},{y(p[index]):.1f}" for p in pts)

    single = len(points) == 1
    dots = (
        f'<circle class="s1" cx="{x(points[0][0]):.1f}" cy="{y(points[0][1]):.1f}" r="4"/>'
        f'<circle class="s2" cx="{x(points[0][0]):.1f}" cy="{y(points[0][2]):.1f}" r="4"/>'
        if single else ""
    )
    cmp_path = f'<path class="c1" d="{path(cmp_points, 1)}"/>' if len(cmp_points) > 1 else ""
    data = json.dumps({
        "x0": t0, "x1": t1, "y0": y0, "y1": y1, "left": left, "top": top, "w": plot_w, "h": plot_h,
        "points": [[p[0], p[1], p[2], p[3]] for p in points], "sales": bars,
        "cmp": {"label": compare["label"], "offset": offset, "points": [[p[0], p[1], p[2], p[3]] for p in cmp_points],
                "sales": cmp_bars} if compare else None,
    })
    return f"""<div class="chart-wrap"><svg class="price-chart" viewBox="0 0 {width} {height}" role="img"
aria-label="Courbe des prix et ventes estimées, voir le tableau des relevés pour les valeurs">
{"".join(grid)}{"".join(labels)}{"".join(shapes)}
{cmp_path}<path class="s2" d="{path(points, 2)}"/><path class="s1" d="{path(points, 1)}"/>{dots}
<g class="hover" hidden><line class="cross" y1="{top}" y2="{top + plot_h}"/><circle class="s2" r="5"/><circle class="s1" r="5"/><circle class="c1" r="4" hidden/></g>
<rect class="hit" x="{left}" y="{top}" width="{plot_w}" height="{plot_h}"/>
</svg><div class="chart-tip" hidden></div><script type="application/json" class="chart-data">{data.replace("</", "<" + chr(92) + "/")}</script></div>"""


WEEKDAYS = ("lun.", "mar.", "mer.", "jeu.", "ven.", "sam.", "dim.")


def _bars_svg(css: str, label: str, bars: list[tuple[float, float, float, str, bool]], x0: float, x1: float,
              axis: list[tuple[float, str, str]], height: int = 150) -> str:
    """Barres [(début, fin, valeur, infobulle, en évidence)] sur l'axe x0 → x1, mêmes marges que la courbe des prix
    (les deux graphiques s'alignent). Infobulle au survol par CHART_SCRIPT."""
    width, left, right, top, bottom = 820, 78, 16, 10, 28
    plot_w, plot_h = width - left - right, height - top - bottom
    high = max((b[2] for b in bars), default=0)
    step = max(_nice_step(high or 1), 1)
    y1 = int(-(-high // step) * step) or step
    x = lambda v: left + (min(max(v, x0), x1) - x0) / ((x1 - x0) or 1) * plot_w  # noqa: E731
    y = lambda v: top + (1 - v / y1) * plot_h  # noqa: E731
    grid, tick = [], 0
    while tick <= y1:
        grid.append(
            f'<line class="grid" x1="{left}" x2="{width - right}" y1="{y(tick):.1f}" y2="{y(tick):.1f}"/>'
            f'<text class="axis" x="{left - 8}" y="{y(tick) + 4:.1f}" text-anchor="end">{number(int(tick))}</text>'
        )
        tick += step
    ticks = "".join(
        f'<text class="axis" x="{x(v):.1f}" y="{height - 8}" text-anchor="{anchor}">{esc(text)}</text>'
        for v, text, anchor in axis
    )
    shapes = []
    for start, end, value, tip, on in bars:
        bx, bw = x(start), x(end) - x(start)
        if bw <= 0:
            continue
        gap = min(1.0, bw / 4)
        shapes.append(
            f'<g class="bar{" on" if on else ""}" data-tip="{esc(tip)}"><rect class="hitbar" x="{bx:.1f}" y="{top}" '
            f'width="{bw:.1f}" height="{plot_h}"/><rect class="fill" x="{bx + gap / 2:.1f}" y="{y(value):.1f}" '
            f'width="{max(bw - gap, 0.6):.1f}" height="{max(y(0) - y(value), 0):.1f}"/></g>'
        )
    return f"""<div class="chart-wrap bars-wrap"><svg class="price-chart {css}" viewBox="0 0 {width} {height}" role="img"
aria-label="{esc(label)}">{"".join(grid)}{ticks}{"".join(shapes)}</svg><div class="chart-tip" hidden></div></div>"""


def hour_profile(sales: list[tuple[int, int, int]], tz: Any) -> tuple[list[float], int] | None:
    """Moyenne des ventes par heure de la journée (heure locale) sur les heures relevées ; None sans au moins une
    journée de relevés. Renvoie (24 moyennes, nombre d'heures relevées)."""
    hourly = [(ts, sold) for ts, sold, hours in sales if hours == 1]
    if len(hourly) < 24:
        return None
    totals, counts = [0] * 24, [0] * 24
    for ts, sold in hourly:
        h = datetime.fromtimestamp(ts, tz).hour
        totals[h] += sold
        counts[h] += 1
    return [totals[h] / counts[h] if counts[h] else 0.0 for h in range(24)], len(hourly)


def hour_profile_svg(averages: list[float], current_hour: int) -> str:
    bars = [
        (h, h + 1, avg, f"Entre {h}h et {(h + 1) % 24}h : ≈ {avg:.1f} vendus en moyenne", h == current_hour)
        for h, avg in enumerate(averages)
    ]
    axis = [(h + 0.5, f"{h}h", "middle") for h in range(0, 24, 3)]
    return _bars_svg("hours-chart", "Ventes moyennes selon l'heure de la journée", bars, 0, 24, axis, 170)


# Prix en JS (même format que money_text) et petite courbe au survol d'un prix de la liste.
MONEY_JS = """
const moneyText = c => {
  c = Math.max(0, Math.round(c));
  const g = Math.floor(c / 10000), s = Math.floor(c / 100) % 100, k = c % 100, out = [];
  if (g) out.push(g.toLocaleString("fr-FR") + " po");
  if (s) out.push(s + " pa");
  if (k || !out.length) out.push(k + " pc");
  return out.join(" ");
};
"""

LIST_SCRIPT = """
<script>
(() => {
""" + MONEY_JS + """
  // Favoris : bascule sans recharger la page (le formulaire marche aussi sans JavaScript).
  document.querySelectorAll("form.ah-fav").forEach(f => f.addEventListener("submit", async e => {
    e.preventDefault();
    const b = f.querySelector("button");
    try {
      const r = await fetch(f.action, {method: "POST", body: new FormData(f), headers: {Accept: "application/json"}});
      const d = await r.json();
      if (typeof d.favorite !== "boolean") throw new Error();
      b.classList.toggle("on", d.favorite);
      b.textContent = d.favorite ? "★" : "☆";
      b.setAttribute("aria-pressed", d.favorite ? "true" : "false");
      b.title = d.favorite ? "Retirer des favoris" : "Ajouter aux favoris";
    } catch (err) { f.submit(); }
  }));
  // Petite courbe des 7 derniers jours au survol d'un prix (clic : fiche de l'objet).
  const pop = document.createElement("div");
  pop.className = "spark-pop"; pop.hidden = true; document.body.append(pop);
  const cache = new Map();
  let timer = null, current = null;
  const svgNS = "http://www.w3.org/2000/svg";
  function draw(d) {
    const pts = d.points;
    if (!pts.length) return '<p class="muted">Pas encore d\\'historique.</p>';
    const W = 260, H = 96, P = 6;
    const vals = pts.flatMap(p => [p[1], p[2]]);
    const lo = Math.min(...vals), hi = Math.max(...vals), span = (hi - lo) || 1;
    const t0 = pts[0][0], t1 = pts[pts.length - 1][0] || t0 + 1, tspan = (t1 - t0) || 1;
    const X = t => P + (t - t0) / tspan * (W - 2 * P), Y = v => P + (1 - (v - lo) / span) * (H - 2 * P);
    const line = i => "M" + pts.map(p => X(p[0]).toFixed(1) + "," + Y(p[i]).toFixed(1)).join(" L");
    const last = pts[pts.length - 1];
    return `<div class="spark-title">${d.name} · 7 derniers jours</div>
      <svg viewBox="0 0 ${W} ${H}" class="spark"><path class="s2" d="${line(2)}"/><path class="s1" d="${line(1)}"/>
      <circle class="s1" cx="${X(last[0]).toFixed(1)}" cy="${Y(last[1]).toFixed(1)}" r="3.5"/></svg>
      <div class="spark-legend"><span><i class="k1"></i>plus bas</span><span><i class="k2"></i>médian</span></div>
      <div class="spark-range">de ${moneyText(lo)} à ${moneyText(hi)}</div>`;
  }
  function place(el) {
    const r = el.getBoundingClientRect();
    const left = Math.min(window.scrollX + r.left, window.scrollX + document.documentElement.clientWidth - 290);
    pop.style.left = Math.max(window.scrollX + 8, left) + "px";
    pop.style.top = (window.scrollY + r.bottom + 6) + "px";
  }
  async function show(el) {
    const id = el.dataset.item;
    current = id;
    place(el);
    if (!cache.has(id)) {
      pop.innerHTML = '<p class="muted">Chargement…</p>'; pop.hidden = false;
      try {
        const r = await fetch(`/api/hdv/${id}/historique?jours=7`, {headers: {Accept: "application/json"}});
        cache.set(id, await r.json());
      } catch (e) { pop.hidden = true; return; }
    }
    if (current !== id) return;
    const d = cache.get(id);
    const name = document.createElement("span"); name.textContent = d.name || "";
    pop.innerHTML = draw({...d, name: name.innerHTML});
    pop.hidden = false;
  }
  document.querySelectorAll("a.price[data-item]").forEach(a => {
    a.addEventListener("mouseenter", () => { clearTimeout(timer); timer = setTimeout(() => show(a), 220); });
    a.addEventListener("mouseleave", () => { clearTimeout(timer); current = null; pop.hidden = true; });
    a.addEventListener("focus", () => show(a));
    a.addEventListener("blur", () => { current = null; pop.hidden = true; });
  });
})();
</script>
"""

# Infobulle d'un objet au survol de son nom (liens vers sa fiche), chargée une fois par objet.
ITEM_TIP_SCRIPT = """
<script>
(() => {
  const pop = document.createElement("div");
  pop.className = "item-pop"; pop.hidden = true; document.body.append(pop);
  const cache = new Map();
  let timer = null, current = null;
  const idOf = a => (a.getAttribute("href") || "").match(/^\\/hdv\\/objet\\/(\\d+)/)?.[1];
  function place(el) {
    const r = el.getBoundingClientRect(), w = 300;
    const left = Math.min(window.scrollX + r.left, window.scrollX + document.documentElement.clientWidth - w - 10);
    pop.style.left = Math.max(window.scrollX + 8, left) + "px";
    pop.style.top = (window.scrollY + r.bottom + 6) + "px";
  }
  async function show(a) {
    const id = idOf(a);
    if (!id) return;
    current = id;
    place(a);
    if (!cache.has(id)) {
      pop.innerHTML = '<div class="tt"><span class="req">Chargement…</span></div>'; pop.hidden = false;
      try {
        const r = await fetch(`/api/hdv/${id}/infobulle`, {headers: {Accept: "application/json"}});
        if (!r.ok) throw new Error();
        cache.set(id, (await r.json()).html);
      } catch (e) { if (current === id) pop.hidden = true; return; }
    }
    if (current !== id) return;
    pop.innerHTML = cache.get(id);
    pop.hidden = false;
  }
  function hide() { clearTimeout(timer); current = null; pop.hidden = true; }
  const target = e => e.target.closest && e.target.closest("a.ah-name[href^='/hdv/objet/']");
  document.addEventListener("mouseover", e => {
    const a = target(e);
    if (!a || a.contains(e.relatedTarget)) return;
    clearTimeout(timer); timer = setTimeout(() => show(a), 250);
  });
  document.addEventListener("mouseout", e => { const a = target(e); if (a && !a.contains(e.relatedTarget)) hide(); });
  document.addEventListener("focusin", e => { const a = target(e); if (a) show(a); });
  document.addEventListener("focusout", e => { if (target(e)) hide(); });
})();
</script>
"""

# Fiche d'un objet : curseur et infobulle sur la courbe.
CHART_SCRIPT = """
<script>
(() => {
""" + MONEY_JS + """
  document.querySelectorAll(".chart-wrap").forEach(wrap => {
    const raw = wrap.querySelector(".chart-data");
    if (!raw) return;
    const d = JSON.parse(raw.textContent), svg = wrap.querySelector("svg"), tip = wrap.querySelector(".chart-tip");
    const hover = svg.querySelector("g.hover"), cross = hover.querySelector("line");
    const [c2, c1] = hover.querySelectorAll("circle"), cc = hover.querySelector("circle.c1");
    const pct = (a, b) => {
      if (!b) return "";
      const v = Math.round((a - b) / b * 100);
      return v ? ` <span class="chg ${v > 0 ? "up" : "down"}">${v > 0 ? "▲" : "▼"} ${Math.abs(v)} %</span>` : " (=)";
    };
    const X = t => d.left + (t - d.x0) / ((d.x1 - d.x0) || 1) * d.w;
    const Y = v => d.top + (1 - (v - d.y0) / ((d.y1 - d.y0) || 1)) * d.h;
    const fmt = t => new Date(t * 1000).toLocaleString("fr-FR", {weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit"});
    function move(e) {
      const box = svg.getBoundingClientRect(), vb = svg.viewBox.baseVal;
      const sx = (e.clientX - box.left) / box.width * vb.width;
      let best = d.points[0];
      for (const p of d.points) if (Math.abs(X(p[0]) - sx) < Math.abs(X(best[0]) - sx)) best = p;
      const px = X(best[0]);
      cross.setAttribute("x1", px); cross.setAttribute("x2", px);
      c1.setAttribute("cx", px); c1.setAttribute("cy", Y(best[1]));
      c2.setAttribute("cx", px); c2.setAttribute("cy", Y(best[2]));
      hover.removeAttribute("hidden");
      const t = d.x0 + (sx - d.left) / d.w * (d.x1 - d.x0);
      svg.querySelectorAll("rect.vol.hot").forEach(r => r.classList.remove("hot"));
      const soldAt = (bars, attr, cls) => {
        const i = bars.findIndex(b => b[0] <= t && t < b[1]);
        if (i < 0) return null;
        svg.querySelector(`rect[${attr}="${i}"]`)?.classList.add("hot");
        return bars[i];
      };
      const say = (b, cls, who) => {
        if (!b) return "";
        const h = new Date((b[0] - (who ? d.cmp.offset : 0)) * 1000).getHours();
        const when = b[3] > 1 ? "ce jour-là" : `entre ${h}h et ${(h + 1) % 24}h`;
        return `<div><i class="${cls}"></i>≈ ${b[2].toLocaleString("fr-FR")} vendus ${when}${who ? " (" + who + ")" : ""}</div>`;
      };
      const mine = soldAt(d.sales, "data-i");
      let sold = say(mine, "kb", "");
      let other = "";
      cc.setAttribute("hidden", "");
      if (d.cmp) {
        let near = null;
        for (const p of d.cmp.points) if (!near || Math.abs(p[0] - best[0]) < Math.abs(near[0] - best[0])) near = p;
        if (near && Math.abs(near[0] - best[0]) <= Math.max(5400, (d.x1 - d.x0) / 60)) {
          cc.setAttribute("cx", X(near[0])); cc.setAttribute("cy", Y(near[1])); cc.removeAttribute("hidden");
          other = `<div><i class="kc"></i>${d.cmp.label} (${fmt(near[0] - d.cmp.offset)}) : ${moneyText(near[1])}</div>
            <div class="muted">écart du plus bas :${pct(best[1], near[1])}</div>`;
        }
        const theirs = soldAt(d.cmp.sales, "data-j");
        sold += say(theirs, "kbp", d.cmp.label);
      }
      tip.innerHTML = `<b>${fmt(best[0])}</b><div><i class="k1"></i>Plus bas : ${moneyText(best[1])}</div>
        <div><i class="k2"></i>Médian : ${moneyText(best[2])}</div><div class="muted">${best[3]} en vente</div>${other}${sold}`;
      tip.hidden = false;
      const left = px / vb.width * box.width;
      tip.style.left = Math.min(Math.max(left - 110, 0), box.width - 230) + "px";
    }
    const hit = svg.querySelector("rect.hit");
    hit.addEventListener("mousemove", move);
    hit.addEventListener("touchstart", e => move(e.touches[0]), {passive: true});
    hit.addEventListener("mouseleave", () => {
      hover.setAttribute("hidden", ""); tip.hidden = true;
      svg.querySelectorAll("rect.vol.hot").forEach(r => r.classList.remove("hot"));
    });
  });
  // Barres des ventes : infobulle au survol (ou au toucher) d'une barre.
  document.querySelectorAll(".bars-wrap").forEach(wrap => {
    const svg = wrap.querySelector("svg"), tip = wrap.querySelector(".chart-tip");
    const clear = () => wrap.querySelectorAll("g.bar.hot").forEach(b => b.classList.remove("hot"));
    const show = g => {
      clear();
      g.classList.add("hot");
      tip.textContent = g.dataset.tip;
      tip.hidden = false;
      const box = svg.getBoundingClientRect(), r = g.querySelector("rect").getBoundingClientRect();
      tip.style.left = Math.min(Math.max(r.left - box.left + r.width / 2 - 95, 0), box.width - 190) + "px";
    };
    wrap.querySelectorAll("g.bar").forEach(g => {
      g.addEventListener("mouseenter", () => show(g));
      g.addEventListener("touchstart", () => show(g), {passive: true});
    });
    svg.addEventListener("mouseleave", () => { tip.hidden = true; clear(); });
  });
})();
</script>
"""


def _local_hour(value: str | None, tz: Any) -> int | None:
    """« 2026-12-09T14:30 » (champ datetime-local, heure du site) → horodatage du début de l'heure ; None si invalide."""
    if not value:
        return None
    try:
        when = datetime.strptime(value[:13], "%Y-%m-%dT%H")
    except ValueError:
        return None
    return int(when.replace(tzinfo=tz).timestamp())


# Page Écarts : revente comptée seulement s'il y a au moins autant d'objets en vente de l'autre côté (sinon le « prix »
# est souvent une annonce isolée posée au hasard, qui ne se vendra pas).
MIN_SELL_QUANTITY = 3


class AuctionPages(MemberPages):
    """Pages de l'hôtel des ventes (réutilise les outils de MemberPages : messages, jeton des formulaires)."""

    def register_auction(self, router: web.UrlDispatcher) -> None:
        router.add_get("/hdv", self.listing)
        router.add_get("/hdv/objet/{id}", self.item_page)
        router.add_get("/hdv/ecarts", self.gaps_page)
        router.add_post("/hdv/favori/{id}", self.toggle_favorite)
        router.add_get("/api/hdv/{id}/historique", self.history_api)
        router.add_get("/api/hdv/{id}/infobulle", self.tooltip_api)

    @property
    def house(self) -> int:
        return int(getattr(self.site, "auction_house", 0) or 0)

    def _disabled(self, request: web.Request) -> web.Response:
        body = (
            '<h1 class="title">Hôtel des ventes</h1><p class="muted">Pas encore configuré : renseigne '
            "<code>AUCTION_HOUSE_ID</code> (et les clés Blizzard) dans le <code>.env</code> du bot.</p>"
        )
        return self._render(request, "Hôtel des ventes", "hdv", body)

    def _favorite_button(self, item_id: int, on: bool, back: str) -> str:
        csrf = self._csrf_field()
        if not csrf:
            return ""
        title = "Retirer des favoris" if on else "Ajouter aux favoris"
        return (
            f'<form method="post" action="/hdv/favori/{item_id}" class="inline ah-fav">{csrf}'
            f'<input type="hidden" name="retour" value="{esc(back)}">'
            f'<button class="fav{" on" if on else ""}" title="{title}" aria-label="{title}" '
            f'aria-pressed="{"true" if on else "false"}">{"★" if on else "☆"}</button></form>'
        )

    # ============================================================ liste

    async def listing(self, request: web.Request) -> web.Response:
        if not self.house:
            return self._disabled(request)
        db = self.site.db
        user = self._web_user()
        q = request.query
        query = q.get("q", "").strip()[:60]
        class_id = int(q["classe"]) if q.get("classe", "").isdigit() else None
        subclass_id = int(q["sous"]) if q.get("sous", "").isdigit() and class_id is not None else None
        sort = q.get("tri", "nom") if q.get("tri") in SORTS else "nom"
        only_fav = q.get("favoris") == "1" and user is not None
        page_no = max(int(q["page"]), 1) if q.get("page", "").isdigit() else 1

        rows, total = db.ah_listing(
            normalize(query), class_id, subclass_id, user.id if only_fav else None, sort,
            PAGE_SIZE, (page_no - 1) * PAGE_SIZE,
        )
        favorites = db.ah_favorite_ids(user.id) if user else set()
        back = request.path_qs
        lines = []
        for r in rows:
            kind = " · ".join(x for x in (r["class_name"], r["subclass_name"]) if x)
            lines.append(
                f"<tr><td>{self._favorite_button(r['item_id'], r['item_id'] in favorites, back)}</td>"
                f'<td><a class="ah-name" href="/hdv/objet/{r["item_id"]}">{item_icon(r)}<span>{item_name(r)}'
                f"<small>{esc(kind)}</small></span></a></td>"
                f'{money_cells(r["min_price"], r["item_id"])}<td class="gap"></td>{money_cells(r["median_price"])}'
                f'<td class="num split">{number(r["quantity"])}</td><td class="num">{number(r["listings"])}</td>'
                f'<td class="num">{change_html(r["min_price"], r["min_price_24h"])}</td></tr>'
            )

        classes = db.ah_classes()
        class_options = "".join(
            f'<option value="{cid}"{" selected" if cid == class_id else ""}>{esc(name)} ({sum(s[2] for s in subs)})</option>'
            for cid, name, subs in sorted(classes, key=lambda c: normalize(c[1]))
        )
        sub_select = ""
        chosen = next((c for c in classes if c[0] == class_id), None)
        if chosen and chosen[2]:
            sub_options = "".join(
                f'<option value="{sid}"{" selected" if sid == subclass_id else ""}>{esc(name)} ({n})</option>'
                for sid, name, n in sorted(chosen[2], key=lambda sc: normalize(sc[1]))
            )
            sub_select = (
                f'<select name="sous" data-autosubmit aria-label="Sous-type"><option value="">Tous les '
                f"{esc(chosen[1].lower())}</option>{sub_options}</select>"
            )
        sort_options = "".join(
            f'<option value="{k}"{" selected" if k == sort else ""}>{esc(v)}</option>' for k, v in SORTS.items()
        )
        fav_box = (
            f'<label class="fav-filter"><input type="checkbox" name="favoris" value="1"{" checked" if only_fav else ""}'
            ' onchange="this.form.submit()"> ★ Mes favoris</label>' if user else ""
        )
        filters = f"""<form method="get" action="/hdv" class="filters ah-filters">
<input type="search" name="q" value="{esc(query)}" placeholder="Chercher un objet : nom français ou anglais, ou numéro (ex. étoffe, krol blade, 2244)…"
autocomplete="off">
<select name="classe" data-autosubmit aria-label="Type"><option value="">Tous les types</option>{class_options}</select>
{sub_select}<select name="tri" data-autosubmit aria-label="Tri">{sort_options}</select>{fav_box}
<button class="act primary">Chercher</button></form>"""

        pages = -(-total // PAGE_SIZE)
        nav = ""
        if pages > 1:
            def link(n: int, label: str) -> str:
                params = {k: v for k, v in q.items() if k != "page"}
                params["page"] = str(n)
                return f'<a class="act" href="/hdv?{esc(urlencode(params))}">{label}</a>'
            nav = '<div class="pager">' + (link(page_no - 1, "← Précédents") if page_no > 1 else "") + (
                f'<span class="muted">Page {page_no} / {pages}</span>'
            ) + (link(page_no + 1, "Suivants →") if page_no < pages else "") + "</div>"

        snapshot = db.ah_snapshot_time()
        if snapshot:
            age = time.time() - snapshot
            stale = " ⚠️ l'API de Blizzard ne répond plus : derniers prix connus" if age > 3 * 3600 else ""
            fresh = f"données de {datetime.fromtimestamp(snapshot, self.tz):%H:%M le %d/%m}{stale}"
        else:
            fresh = "premier relevé en cours (quelques minutes après le démarrage du bot)"
        empty = (
            "Aucun objet ne correspond." if snapshot else "Pas encore de prix : le bot fait son premier relevé."
        )
        table = (
            '<div class="table-wrap ah-scroll"><table class="ah-table"><thead>'
            '<tr><th rowspan="2" title="Favori">★</th><th rowspan="2">Objet</th>'
            '<th colspan="3" class="group">Prix le plus bas</th><th rowspan="2" class="gap"></th>'
            '<th colspan="3" class="group">Prix médian</th><th rowspan="2" class="num split">Disponibles</th>'
            '<th rowspan="2" class="num">Annonces</th><th rowspan="2" class="num">24 h</th></tr>'
            f"<tr>{COIN_HEADS}{COIN_HEADS}</tr></thead>"
            f'<tbody>{"".join(lines)}</tbody></table></div>'
            if lines else f'<p class="empty">{empty}</p>'
        )
        body = f"""
<h1 class="title">Hôtel des ventes</h1>
<p class="sub">Prix de l'hôtel des ventes de l'Alliance (n° {self.house}), relevés toutes les heures · {fresh} ·
{number(total)} objet(s). Prix à l'unité ; survole un prix pour son cours sur 7 jours, clique pour le détail.
💰 <a href="/rentabilite">Ce que rapportent tes métiers</a>{self._gaps_link()}.</p>
{filters}
{table}
{nav}"""
        return self._render(request, "Hôtel des ventes", "hdv", body, LIST_SCRIPT + ITEM_TIP_SCRIPT)

    # ============================================================ fiche

    async def item_page(self, request: web.Request) -> web.Response:
        if not self.house:
            return self._disabled(request)
        item_id = self._id(request)
        db = self.site.db
        row = db.ah_item(item_id)
        if row is None:
            raise web.HTTPNotFound(text="Objet inconnu.")
        user = self._web_user()
        tz = self.tz
        now = int(time.time())
        hour_now = now // 3600 * 3600
        # Période : un des choix (jusqu'à maintenant) ou libre (« du » et « au », à l'heure près, « au » inclus).
        query = request.query
        period = query.get("periode", DEFAULT_PERIOD)
        if period not in PERIODS:
            period = DEFAULT_PERIOD
        first, last = _local_hour(query.get("du"), tz), _local_hour(query.get("au"), tz)
        notice = ""
        if first is not None and last is not None:
            last = min(last, hour_now)
            first = max(first, hour_now - MAX_DAYS * 86400)
            if last < first:
                notice = '<p class="muted">Période invalide (la fin est avant le début) : 7 derniers jours affichés.</p>'
                first = last = None
        elif query.get("du") or query.get("au"):
            notice = '<p class="muted">Date incomplète ou invalide : choisis un début et une fin.</p>'
        custom = first is not None and last is not None
        preset_first = hour_now - PERIODS[period][0] * 86400 + 3600
        if custom and "periode" in query and (first, last) == (preset_first, hour_now):
            custom = False  # formulaire renvoyé tel quel (pour changer la comparaison) : on reste sur le choix
        if not custom:
            days = PERIODS[period][0]
            last, first = hour_now, hour_now - days * 86400 + 3600
        span = last - first + 3600
        days = span / 86400
        since, until = first, min(last + 3599, now)
        period_label = (f"du {datetime.fromtimestamp(first, tz):%d/%m %Hh} au "
                        f"{datetime.fromtimestamp(last, tz):%d/%m %Hh}" if custom else PERIODS[period][1])
        compare_key = query.get("comparer", "")
        if compare_key not in COMPARES:
            compare_key = ""
        points = db.ah_history(item_id, since, until)
        sales = db.ah_sales_history(item_id, now - 7 * 86400)  # demande selon l'heure, ventes des 24 h
        shown_sales = db.ah_sales_history(item_id, since, until)
        compare = None
        if compare_key:
            shift, compare_label = COMPARES[compare_key]
            shift = shift or span
            compare = {"label": compare_label, "offset": shift,
                       "points": db.ah_history(item_id, since - shift, until - shift),
                       "sales": db.ah_sales_history(item_id, since - shift, until - shift)}

        def link(**params: Any) -> str:
            params = {k: v for k, v in {**params, "comparer": compare_key}.items() if v}
            return f"/hdv/objet/{item_id}" + ("?" + urlencode(params) if params else "")

        def hour_input(ts: int) -> str:
            return datetime.fromtimestamp(ts, tz).strftime("%Y-%m-%dT%H:00")

        tabs = "".join(
            f'<a class="act{" on" if key == period and not custom else ""}" href="{esc(link(periode=key))}">{esc(label)}</a>'
            for key, (_, label) in PERIODS.items()
        )
        before = link(du=hour_input(first - span), au=hour_input(last - span))
        after = (link(du=hour_input(first + span), au=hour_input(min(last + span, hour_now)))
                 if last < hour_now else "")
        options = "".join(
            f'<option value="{key}"{" selected" if key == compare_key else ""}>{esc(label)}</option>'
            for key, (_, label) in [("", (0, "rien")), *COMPARES.items()]
        )
        hidden = "" if custom else f'<input type="hidden" name="periode" value="{esc(period)}">'
        controls = f"""<div class="period-tabs">{tabs}</div>
<form class="period-form" method="get" action="/hdv/objet/{item_id}">
<a class="act" href="{esc(before)}" title="Même durée, juste avant">◀</a>
<label>Du <input type="datetime-local" name="du" step="3600" value="{hour_input(first)}"></label>
<label>au <input type="datetime-local" name="au" step="3600" value="{hour_input(last)}"></label>
{f'<a class="act" href="{esc(after)}" title="Même durée, juste après">▶</a>' if after else '<span class="act" aria-disabled="true">▶</span>'}
<label>Comparer à <select name="comparer" data-autosubmit>{options}</select></label>
{hidden}<button class="act primary" type="submit">Afficher</button>
</form>{notice}"""
        if points:
            lows = [p[1] for p in points]
            meds = [p[2] for p in points]
            stats = (
                f'<div class="facts"><span class="fact"><small>Plus bas</small>{money_html(min(lows))}</span>'
                f'<span class="fact"><small>Plus haut</small>{money_html(max(lows))}</span>'
                f'<span class="fact"><small>Médian moyen</small>{money_html(sum(meds) // len(meds))}</span></div>'
            )
            chart = price_chart_svg(points, days, tz, shown_sales, (since, until), compare)
            sold_total = sum(r[1] for r in shown_sales)
            cmp_sold = sum(r[1] for r in compare["sales"]) if compare else 0
            legend = (
                '<div class="chart-legend"><span><i class="k1"></i>Prix le plus bas</span>'
                '<span><i class="k2"></i>Prix médian</span>'
                + (f'<span><i class="kb"></i>Ventes estimées (≈ {number(sold_total)} sur la période)</span>'
                   if sold_total else "")
                + (f'<span><i class="kc"></i>Plus bas, {esc(compare["label"])}</span>' if compare else "")
                + (f'<span><i class="kbp"></i>Ventes, {esc(compare["label"])} (≈ {number(cmp_sold)})</span>'
                   if cmp_sold else "")
                + "</div>"
            )
            if compare:
                stats += self._compare_facts(points, shown_sales, compare)
            table_rows = "".join(
                f"<tr><td>{datetime.fromtimestamp(t, tz):%d/%m %H:%M}</td>{money_cells(lo)}<td class=\"gap\"></td>"
                f'{money_cells(med)}<td class="num split">{number(qty)}</td><td class="num">{number(n)}</td></tr>'
                for t, lo, med, qty, n in reversed(points)
            )
            history = f"""{stats}{legend}{chart}{self._sales_note(shown_sales)}
<details class="fold"><summary>Tableau des relevés<span class="n">{len(points)}</span></summary><div class="fold-body">
<div class="table-wrap ah-scroll"><table class="ah-table"><thead>
<tr><th rowspan="2">Relevé</th><th colspan="3" class="group">Plus bas</th><th rowspan="2" class="gap"></th>
<th colspan="3" class="group">Médian</th><th rowspan="2" class="num split">Disponibles</th>
<th rowspan="2" class="num">Annonces</th></tr><tr>{COIN_HEADS}{COIN_HEADS}</tr></thead>
<tbody>{table_rows}</tbody></table></div>
<p class="muted">Un relevé par heure sur les 7 derniers jours, puis un par jour (plus bas prix du jour, moyennes).</p>
</div></details>"""
        else:
            history = f'<p class="empty">Aucun relevé sur les {esc(period_label)} : l\'objet n\'était pas en vente.</p>'

        last_day = [r for r in sales if r[2] == 1 and r[0] >= now - 86400]
        sold_fact = (
            f'<span class="fact" title="Estimation : annonces achetées (ou retirées) sur les {len(last_day)} dernières '
            f'heures relevées"><small>Vendus (24 h)</small><b>≈ {number(sum(r[1] for r in last_day))}</b></span>'
            if last_day else ""
        )
        now_block = (
            f'<div class="facts"><span class="fact"><small>Prix le plus bas</small>{money_html(row["min_price"])}</span>'
            f'<span class="fact"><small>Prix médian</small>{money_html(row["median_price"])}</span>'
            f'<span class="fact"><small>Disponibles</small><b>{row["quantity"]}</b></span>'
            f'<span class="fact"><small>Annonces</small><b>{row["listings"]}</b></span>{sold_fact}</div>'
            if row["min_price"] is not None else '<p class="muted">Plus en vente pour l\'instant.</p>'
        )
        profile = hour_profile([r for r in sales if r[0] >= now - 7 * 86400], tz)
        if profile is not None and sum(profile[0]):
            averages, covered = profile
            best = max(range(24), key=lambda h: averages[h])
            demand = f"""<p class="muted">Ventes moyennes selon l'heure de la journée, sur les {covered} dernières heures relevées
(7 jours au plus). Le plus actif : <b>entre {best}h et {(best + 1) % 24}h</b>. L'heure actuelle est en surbrillance.</p>
{hour_profile_svg(averages, datetime.now(tz).hour)}"""
        elif sales:
            demand = ('<p class="muted">Pas encore assez de relevés : la demande heure par '
                      'heure apparaît après une journée complète.</p>')
        else:
            demand = ""
        vendor = (
            f' · vendu {money_text(row["sell_price"])} au marchand' if row["sell_price"] else ""
        )
        kind = " · ".join(x for x in (row["class_name"], row["subclass_name"]) if x)
        favorite = self._favorite_button(item_id, item_id in (db.ah_favorite_ids(user.id) if user else set()),
                                         request.path_qs)

        # Ce que dit le jeu (stats, « Utiliser : … », texte d'ambiance, niveau requis), lu chez Blizzard une fois.
        game = game_lines_html(await self._game_tooltip(item_id))
        description = f'<div class="tt ah-desc">{game}</div>' if game else ""

        # Liens avec les recettes de la guilde : qui sait le fabriquer, et dans quelles recettes il sert.
        guild = ""
        gid = self.site.guild_id()
        if gid is not None:
            recipes = db.guild_recipes(gid)
            makers = [r for r in recipes if r.crafted_item_id == item_id]
            uses = [r for r in recipes if any(x[2] == item_id for x in r.reagents or [])]
            parts = []
            if makers:
                parts.append("<p>🔨 Fabriqué sur le serveur : " + ", ".join(
                    f'<b>{esc(r.name)}</b> ({esc(", ".join(r.crafters))}) · '
                    f'<a class="order-link" href="/atelier?recette={r.id}#commande">🛒 Commander</a>'
                    for r in makers
                ) + "</p>")
            if uses:
                parts.append("<p>🧪 Composant de : " + ", ".join(esc(r.name) for r in uses[:12])
                             + (f" et {len(uses) - 12} autre(s)" if len(uses) > 12 else "") + "</p>")
            guild = "".join(parts)

        sections = [("cours", f"📈 Cours {'' if custom else 'sur '}{esc(period_label)}", f"{controls}{history}")]
        if demand:
            sections.append(("demande", "🕐 Quand ça se vend", demand))
        body = f"""
<p class="crumb"><a href="/hdv">← Hôtel des ventes</a></p>
<div class="ah-head">{item_icon(row)}<div><h1 class="title">{item_name(row)} {favorite}</h1>
<p class="sub">{esc(kind)}{esc(vendor)}</p></div></div>
{description}
{now_block}
{self._neutral_block(row)}
{self._ingame_block(row)}
{guild}
{page_tabs(sections, "Fiche de l'objet")}"""
        title = row["name"] or f"Objet n° {item_id}"
        return self._render(request, title, "hdv", body, CHART_SCRIPT + PAGE_TABS_SCRIPT)

    # ============================================================ hôtel des ventes neutre (Baie-du-Butin)

    @property
    def neutral(self) -> int:
        return int(getattr(self.site, "neutral_house", 0) or 0)

    def _gaps_link(self) -> str:
        return (' · ⚖️ <a href="/hdv/ecarts">Écarts avec Baie-du-Butin</a>'
                if self.site.db.ah_neutral_snapshot_time() else "")

    def _ingame_block(self, row: Any) -> str:
        """Dernier relevé fait en jeu par l'addon d'un membre (toute la liste de l'HdV, plus frais que l'API), s'il
        date de moins de 24 h."""
        db, now = self.site.db, int(time.time())
        facts = []
        for house, label in (("alliance", "Alliance"), ("neutral", "Baie-du-Butin")):
            ts = db.ah_ingame_time(house)
            if not ts or now - ts > 86400:
                continue
            minutes = max((now - ts) // 60, 0)
            age = f"{minutes} min" if minutes < 60 else f"{minutes // 60} h {minutes % 60:02d}"
            r = db.ah_ingame(row["item_id"]).get(house)
            value = (f'{money_html(r["min_price"])} <small>({number(r["quantity"])} en vente)</small>' if r
                     else "<b>pas en vente</b>")
            facts.append(f'<span class="fact" title="Relevé fait dans le jeu par l’addon WoW Planner d’un membre">'
                         f'<small>🏷️ {label}, relevé en jeu il y a {age}</small>{value}</span>')
        return f'<div class="facts ingame-facts">{"".join(facts)}</div>' if facts else ""

    def _neutral_block(self, row: Any) -> str:
        """Prix à l'hôtel des ventes neutre (Baie-du-Butin) à côté de celui de l'Alliance, et ce que rapporterait
        d'acheter d'un côté pour revendre de l'autre (commission de l'hôtel où l'on revend déduite)."""
        db = self.site.db
        if not db.ah_neutral_snapshot_time():
            return ""
        n = db.ah_neutral(row["item_id"])
        if n is None:
            return '<p class="muted">⚖️ Baie-du-Butin : pas en vente en ce moment.</p>'
        facts = [f'<span class="fact"><small>Baie-du-Butin, plus bas</small>{money_html(n["min_price"])}</span>',
                 f'<span class="fact"><small>Disponibles là-bas</small><b>{number(n["quantity"])}</b></span>']
        here = row["min_price"]
        if here:
            diff = (n["min_price"] - here) / here * 100
            cls = "up" if diff > 0 else "down"
            facts.append(f'<span class="fact"><small>Écart</small><b class="chg {cls}">'
                         f'{"+" if diff > 0 else "−"}{abs(diff):.0f} %</b></span>')
            to_here = int(here * (1 - FACTION_CUT)) - n["min_price"]
            to_there = int(n["min_price"] * (1 - NEUTRAL_CUT)) - here
            best = max((to_here, "acheter à Baie-du-Butin, revendre ici"),
                       (to_there, "acheter ici, revendre à Baie-du-Butin"))
            if best[0] > 0:
                facts.append(f'<span class="fact" title="Au prix le plus bas de chaque côté, commission de l\'hôtel '
                             f'où l\'on revend déduite"><small>{esc(best[1])}</small><b class="gain">+ '
                             f'{esc(money_text(best[0]))}</b></span>')
        return f'<div class="facts neutral-facts">{"".join(facts)}</div>'

    async def gaps_page(self, request: web.Request) -> web.Response:
        """Ce qui vaut le coup d'acheter sur un hôtel des ventes pour le revendre sur l'autre (Alliance et neutre)."""
        if not self.house:
            return self._disabled(request)
        db = self.site.db
        title = "Écarts avec Baie-du-Butin"
        snapshot = db.ah_neutral_snapshot_time()
        if not snapshot:
            body = (f'<p class="crumb"><a href="/hdv">← Hôtel des ventes</a></p><h1 class="title">⚖️ {title}</h1>'
                    '<p class="empty">Pas encore de relevé de l\'hôtel des ventes neutre de Baie-du-Butin : il arrive '
                    'avec le prochain relevé (le site vérifie toutes les 20 minutes, Blizzard publie environ toutes les heures).</p>')
            return self._render(request, title, "hdv", body)
        q = request.query
        min_gain = {"1pa": 100, "10pa": 1000, "1po": 10000, "10po": 100000}.get(q.get("min", "10pa"), 1000)
        sold_only = q.get("ventes") == "1"
        lonely = q.get("isolees") == "1"  # garder les reventes où il n'y a qu'une ou deux annonces (prix fantaisistes)

        def table(buy_neutral: bool) -> str:
            rows = db.ah_gaps(buy_neutral, (FACTION_CUT, NEUTRAL_CUT), min_gain, 2000)
            if sold_only:
                rows = [r for r in rows if r["sold"]]
            if not lonely:  # une ou deux annonces : souvent un prix posé au hasard, qui ne se vendra pas
                rows = [r for r in rows if r["sell_quantity"] >= MIN_SELL_QUANTITY]
            lines = "".join(
                f'<tr><td><a class="ah-name" href="/hdv/objet/{r["item_id"]}">{item_icon(r)}<span>{item_name(r)}'
                f'<small>{esc(" · ".join(x for x in (r["class_name"], r["subclass_name"]) if x))}</small></span></a></td>'
                f'{money_cells(r["buy_price"])}<td class="num split">{number(r["buy_quantity"])}</td><td class="gap"></td>'
                f'{money_cells(r["sell_price"])}<td class="num split">{number(r["sell_quantity"])}</td>'
                f'<td class="gap"></td>{money_cells(r["gain"])}<td class="num">{r["gain"] / r["buy_price"]:.0%}</td>'
                f'<td class="num">{number(r["sold"]) if r["sold"] else "—"}</td></tr>'
                for r in rows[:100]
            )
            buy, sell = ("Baie-du-Butin", "Alliance") if buy_neutral else ("Alliance", "Baie-du-Butin")
            if not lines:
                return '<p class="empty">Rien de rentable avec ces filtres.</p>'
            return (
                '<div class="table-wrap ah-scroll"><table class="ah-table"><thead>'
                f'<tr><th rowspan="2">Objet</th><th colspan="4" class="group">Achat ({buy}, plus bas)</th>'
                f'<th rowspan="2" class="gap"></th><th colspan="4" class="group">Revente ({sell}, plus bas)</th>'
                '<th rowspan="2" class="gap"></th><th colspan="3" class="group">Gain à l\'unité</th>'
                '<th rowspan="2" class="num">%</th><th rowspan="2" class="num" title="Ventes estimées sur 24 h à '
                f'l\'Alliance">Ventes 24 h</th></tr><tr>{COIN_HEADS}<th class="num split">Dispo.</th>{COIN_HEADS}'
                f'<th class="num split">Dispo.</th>{COIN_HEADS}</tr></thead><tbody>{lines}</tbody></table></div>')

        mins = "".join(
            f'<option value="{k}"{" selected" if v == min_gain else ""}>{label}</option>'
            for k, v, label in (("1pa", 100, "1 pa"), ("10pa", 1000, "10 pa"), ("1po", 10000, "1 po"),
                                ("10po", 100000, "10 po")))
        filters = f"""<form method="get" action="/hdv/ecarts" class="filters">
<label>Gain minimum à l'unité <select name="min" data-autosubmit>{mins}</select></label>
<label><input type="checkbox" name="ventes" value="1"{" checked" if sold_only else ""} onchange="this.form.submit()">
Seulement ce qui se vend à l'Alliance (ventes estimées sur 24 h)</label>
<label><input type="checkbox" name="isolees" value="1"{" checked" if lonely else ""} onchange="this.form.submit()">
Garder les reventes où il y a moins de {MIN_SELL_QUANTITY} objets en vente (souvent un prix posé au hasard)</label>
<noscript><button class="act">Filtrer</button></noscript></form>"""
        when = f"{datetime.fromtimestamp(snapshot, self.tz):%H:%M le %d/%m}"
        tabs = [("vers-alliance", "⬅️ Acheter à Baie-du-Butin", table(True)),
                ("vers-baie", "➡️ Revendre à Baie-du-Butin", table(False))]
        body = f"""<p class="crumb"><a href="/hdv">← Hôtel des ventes</a></p>
<h1 class="title">⚖️ {title}</h1>
<p class="sub">L'hôtel des ventes de Baie-du-Butin (neutre, n° {self.neutral or "?"}, relevé de {when}) est séparé de
celui de l'Alliance (n° {self.house}) : mêmes objets, autres vendeurs, autres prix. Il est ouvert aux deux factions.
Gain à l'unité au prix le plus bas de chaque côté, commission de l'hôtel où l'on revend déduite
({FACTION_CUT * 100:.0f} % à l'Alliance, {NEUTRAL_CUT * 100:.0f} % à Baie-du-Butin : taux de Classic, à vérifier en
jeu). Le prix le plus bas ne vaut parfois que pour une seule annonce, et ce qui est en vente ne part pas forcément :
regarde la quantité et les ventes avant d'acheter en gros.</p>
{filters}
{page_tabs(tabs, title)}"""
        return self._render(request, title, "hdv", body, PAGE_TABS_SCRIPT + ITEM_TIP_SCRIPT)

    @staticmethod
    def _compare_facts(points: list[tuple[int, int, int, int, int]], sales: list[tuple[int, int, int]],
                       compare: dict[str, Any]) -> str:
        """Période comparée : prix le plus bas moyen et ventes estimées, avec l'écart."""
        label = esc(compare["label"])
        theirs = compare["points"]
        if not theirs:
            return f'<p class="muted">Pas de relevé {label} pour comparer.</p>'
        mine_avg = sum(p[1] for p in points) // len(points)
        their_avg = sum(p[1] for p in theirs) // len(theirs)
        parts = [f'<span class="fact"><small>Plus bas moyen</small>{money_html(mine_avg)}</span>'
                 f'<span class="fact"><small>Plus bas moyen, {label}</small>{money_html(their_avg)} '
                 f'{change_html(mine_avg, their_avg)}</span>']
        if sales and compare["sales"]:
            mine_sold, their_sold = sum(r[1] for r in sales), sum(r[1] for r in compare["sales"])
            diff = (f" ({'+' if mine_sold >= their_sold else '−'}{abs(mine_sold - their_sold) / their_sold:.0%})"
                    if their_sold else "")
            parts.append(f'<span class="fact"><small>Ventes estimées</small><b>≈ {number(mine_sold)}</b></span>'
                         f'<span class="fact"><small>Ventes, {label}</small><b>≈ {number(their_sold)}</b>{diff}</span>')
        return f'<div class="facts compare">{"".join(parts)}</div>'

    @staticmethod
    def _sales_note(sales: list[tuple[int, int, int]]) -> str:
        """Comment lire les ventes estimées (sous le graphique)."""
        if not sales:
            return ""
        if not any(r[1] for r in sales):
            return '<p class="muted small-note">Aucune vente repérée sur la période.</p>'
        return (
            '<p class="muted small-note">Barres violettes (échelle de droite) : ventes estimées par heure. Une annonce qui disparaît de l\'hôtel des '
            "ventes bien avant la fin de sa durée a été achetée (ou, plus rarement, retirée par le vendeur) ; celles "
            "qui allaient expirer ne sont pas comptées, le vrai chiffre est donc plutôt un peu plus haut. Au-delà de "
            "7 jours, une barre par jour (moyenne par heure). Survole le graphique pour lire le prix et les ventes "
            "d'une même heure.</p>"
        )

    # ============================================================ actions

    async def toggle_favorite(self, request: web.Request) -> web.StreamResponse:
        item_id = self._id(request)
        user = self._web_user()
        wants_json = "application/json" in request.headers.get("Accept", "")
        if user is None:
            raise web.HTTPForbidden(text="Connexion Discord nécessaire.")
        form = await request.post()
        if not self._same_origin(request) or not hmac.compare_digest(str(form.get("csrf", "")), self.csrf_token(user.id)):
            if wants_json:
                return web.json_response({"error": "csrf"}, status=403)
            raise web.HTTPForbidden(text="Formulaire expiré : recharge la page.")
        on = self.site.db.toggle_ah_favorite(user.id, item_id)
        if wants_json:
            return web.json_response({"favorite": on})
        back = str(form.get("retour") or "/hdv")
        return self.site._redirect(back if back.startswith("/hdv") else "/hdv")

    async def _game_tooltip(self, item_id: int) -> dict | None:
        """Infobulle du jeu d'un objet : celle gardée en base, relue chez Blizzard si elle manque ou a vieilli (via le
        bot) ; en cas d'échec, l'ancienne (ou rien)."""
        db = self.site.db
        cached = db.item_tooltip(item_id)
        now = int(time.time())
        if cached is not None:
            data, fetched_at = cached
            if now - fetched_at < (TOOLTIP_MAX_AGE if data else TOOLTIP_MISSING_RETRY):
                return data
        backend = self.backend
        fetch = getattr(backend, "item_tooltip", None)
        if fetch is None or not getattr(backend, "armory_enabled", False):
            return cached[0] if cached else None
        async with _TOOLTIP_FETCHES:
            again = db.item_tooltip(item_id)  # lue entre-temps par une autre demande ?
            if again is not None and again != cached:
                return again[0]
            try:
                data = await fetch(item_id)
            except (ArmoryError, aiohttp.ClientError, asyncio.TimeoutError) as exc:
                log.info("Infobulle de l'objet %s : %s", item_id, exc)
                return cached[0] if cached else None
        db.store_item_tooltip(item_id, data, now)
        return data

    async def tooltip_api(self, request: web.Request) -> web.Response:
        """Infobulle d'un objet du catalogue (survol de son nom) : {"html": …}."""
        item_id = self._id(request)
        db = self.site.db
        row = db.ah_item(item_id)
        if row is None:
            return web.json_response({"html": ""}, status=404)
        info = await self._game_tooltip(item_id)
        makers, uses, trade = item_uses(db, self.site.guild_id(), item_id)
        html = item_tooltip_html(row, info, makers, uses, trade)
        return web.json_response({"html": html}, headers={"Cache-Control": "private, max-age=3600"})

    async def history_api(self, request: web.Request) -> web.Response:
        item_id = self._id(request)
        days = int(request.query["jours"]) if request.query.get("jours", "").isdigit() else 7
        days = min(max(days, 1), 90)
        row = self.site.db.ah_item(item_id)
        points = self.site.db.ah_history(item_id, int(time.time()) - days * 86400)
        name = (row["name"] if row is not None else None) or f"Objet n° {item_id}"
        return web.json_response({"name": name, "points": [list(p) for p in points]})
