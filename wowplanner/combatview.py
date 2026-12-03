"""Graphiques des journaux de combat (SVG dans la page, sans bibliothèque) : timeline des dégâts ou des soins.

Colonnes : dégâts (ou soins) par seconde dans chaque tranche de temps. Ligne : moyenne depuis le début de la sélection
(même unité, donc même axe ; sa valeur à la fin est le DPS ou HPS de la sélection). Les sections choisies (combats de
boss, trash) sont mises bout à bout, séparées par un trait et nommées ; les morts sont marquées en haut.
"""
from __future__ import annotations

import math
import json
from typing import Any

from .webui import esc

MAX_COLUMNS = 120
W, H = 960, 240
LEFT, RIGHT, TOP, BOTTOM = 52, 12, 30, 30


def _nice(value: float) -> float:
    """Arrondi « rond » au-dessus (1, 2, 2.5, 5 × 10^n) pour le haut de l'axe."""
    if value <= 0:
        return 1.0
    exp = 10 ** math.floor(math.log10(value))
    for m in (1, 2, 2.5, 5, 10):
        if value <= m * exp:
            return m * exp
    return 10 * exp


def _num(value: float) -> str:
    return f"{round(value):,}".replace(",", " ")


def _clock(seconds: float) -> str:
    return f"{int(seconds // 60)}:{int(seconds % 60):02d}"


def timeline_svg(segments: list[dict[str, Any]], series: dict[str, list[float]], step: float, unit: str,
                 deaths: list[tuple[float, str]] = (), label: str = "",
                 layers: list[tuple[str, str, dict[str, list[float]]]] | None = None,
                 wipes: list[tuple[float, list[str]]] = ()) -> str:
    """segments : sections choisies, dans l'ordre ; series : clé de section → montants par tranche de `step` secondes
    depuis le début de la section (déjà additionnés sur les joueurs voulus) ; deaths : (horodatage, nom).
    layers : (nom, couleur, séries comme `series`) par joueur, pour des colonnes empilées ; sinon colonnes simples.
    wipes : (horodatage, noms) quand plus personne n'est en vie (un seul repère au lieu d'une mort par joueur)."""
    if not layers:
        layers = [("", "", series)]

    def flat(by_seg: dict[str, list[float]]) -> list[float]:
        out: list[float] = []
        for seg in segments:
            count = max(1, math.ceil((seg["end"] - seg["start"]) / step))
            values = list(by_seg.get(seg["key"]) or [])[:count]
            out.extend(values + [0.0] * (count - len(values)))
        return out

    bounds: list[tuple[int, dict[str, Any]]] = []  # (première tranche de la section, section)
    n = 0
    for seg in segments:
        bounds.append((n, seg))
        n += max(1, math.ceil((seg["end"] - seg["start"]) / step))
    flats = [(name, color, flat(by_seg)) for name, color, by_seg in layers]
    flats = [f for f in flats if any(f[2])]
    if not n or not flats:
        return '<p class="muted">Rien à tracer dans cette sélection.</p>'
    flats.sort(key=lambda f: -sum(f[2]))  # le plus gros en bas de la pile
    stacked = len(flats) > 1 or bool(flats[0][0])
    # Tranches regroupées pour ne pas dépasser MAX_COLUMNS colonnes.
    k = max(1, math.ceil(n / MAX_COLUMNS))
    width = step * k
    per_layer = [[sum(raw[i:i + k]) / width for i in range(0, n, k)] for _, _, raw in flats]
    rates = [sum(col) for col in zip(*per_layer)]
    cumulative, running = 0.0, []
    for i, v in enumerate(rates, 1):
        cumulative += v * width
        running.append(cumulative / (i * width))
    top = _nice(max(max(rates), max(running)))
    plot_w, plot_h = W - LEFT - RIGHT, H - TOP - BOTTOM
    cw = plot_w / len(rates)
    y = lambda v: TOP + plot_h * (1 - v / top)  # noqa: E731

    parts = [f'<svg class="tl" viewBox="0 0 {W} {H}" role="img" aria-label="{esc(label or unit)} au fil du combat">']
    for frac in (0, .25, .5, .75, 1):  # grille et graduations
        v = top * frac
        parts.append(f'<line class="grid" x1="{LEFT}" x2="{W - RIGHT}" y1="{y(v):.1f}" y2="{y(v):.1f}"/>'
                     f'<text class="axis" x="{LEFT - 6}" y="{y(v) + 4:.1f}" text-anchor="end">{_num(v)}</text>')
    elapsed = 0.0
    bar_w = max(.5, cw - (2 if cw > 4 else .5))
    for i, (rate, avg) in enumerate(zip(rates, running)):
        x = LEFT + i * cw
        tip = f"{_clock(elapsed)} à {_clock(elapsed + width)} : {_num(rate)} {unit} · moyenne {_num(avg)} {unit}"
        rects, base = [], TOP + plot_h
        if stacked:
            detail = [(per_layer[j][i], flats[j][0]) for j in range(len(flats)) if per_layer[j][i] > 0]
            tip += "".join(f"\n{name} : {_num(v)}" for v, name in sorted(detail, reverse=True))
        for j, (_, color, _raw) in enumerate(flats):
            h = plot_h * per_layer[j][i] / top
            if h <= 0:
                continue
            gap = 1 if stacked and h > 2 else 0  # trait du fond entre deux joueurs
            fill = f' style="fill:{color}"' if color else ""
            rects.append(f'<rect class="tlbar" x="{x + 1:.1f}" y="{base - h:.1f}" width="{bar_w:.1f}" '
                         f'height="{h - gap:.1f}"{fill}/>')
            base -= h
        parts.append(f'<g class="col"><rect class="hit" x="{x:.1f}" y="{TOP}" width="{cw:.1f}" height="{plot_h}"/>'
                     f'{"".join(rects)}<title>{esc(tip)}</title></g>')
        elapsed += width
    points = " ".join(f"{LEFT + (i + .5) * cw:.1f},{y(v):.1f}" for i, v in enumerate(running))
    parts.append(f'<polyline class="avg" points="{points}"/>')
    # Sections : trait de séparation et nom ; morts : repère en haut.
    total_s = n * step
    for first, seg in bounds:
        x = LEFT + plot_w * first / n
        if first:
            parts.append(f'<line class="sep" x1="{x:.1f}" x2="{x:.1f}" y1="{TOP - 4}" y2="{H - BOTTOM}"/>')
        name = seg["name"] if len(bounds) > 1 or seg["kind"] == "boss" else ""
        if name and (seg["end"] - seg["start"]) / total_s > .06:
            parts.append(f'<text class="seg {esc(seg["kind"])}" x="{x + 4:.1f}" y="{TOP - 12}">{esc(name)}</text>')
    for ts, who in deaths:
        for first, seg in bounds:
            if seg["start"] <= ts <= seg["end"]:
                x = LEFT + plot_w * (first + (ts - seg["start"]) / step) / n
                parts.append(f'<g class="death"><line x1="{x:.1f}" x2="{x:.1f}" y1="{TOP}" y2="{H - BOTTOM}"/>'
                             f'<rect x="{x - 4:.1f}" y="{TOP}" width="8" height="8"/><title>{esc(who)} meurt</title></g>')
                break
    for ts, who in wipes:
        for first, seg in bounds:
            if seg["start"] <= ts <= seg["end"]:
                x = LEFT + plot_w * (first + (ts - seg["start"]) / step) / n
                tip = f"Wipe : plus personne en vie ({', '.join(who)})"
                parts.append(f'<g class="wipe"><line x1="{x:.1f}" x2="{x:.1f}" y1="{TOP - 4}" y2="{H - BOTTOM}"/>'
                             f'<rect x="{x - 15:.1f}" y="{TOP - 3}" width="30" height="11"/>'
                             f'<text x="{x:.1f}" y="{TOP + 5.5:.1f}" text-anchor="middle">WIPE</text>'
                             f'<title>{esc(tip)}</title></g>')
                break
    for frac in (0, .25, .5, .75, 1):  # temps écoulé dans la sélection
        x = LEFT + plot_w * frac
        anchor = "start" if frac == 0 else "end" if frac == 1 else "middle"
        parts.append(f'<text class="axis" x="{x:.1f}" y="{H - 10}" text-anchor="{anchor}">{_clock(total_s * frac)}</text>')
    parts.append("</svg>")
    if stacked:
        keys = "".join(f'<span><i class="sw" style="background:{c}"></i>{esc(name)}</span>' for name, c, _ in flats)
        keys += f'<span class="muted">{esc(unit)} par tranche de {_clock(width)}, empilés par joueur</span>'
    else:
        keys = f'<span><i class="sw acc"></i>{esc(unit)} par tranche de {_clock(width)}</span>'
    legend = (f'<div class="tl-legend">{keys}'
              f'<span><i class="sw avg"></i>moyenne depuis le début ({_num(running[-1])} {esc(unit)} au final)</span>'
              + ('<span><i class="sw death"></i>mort</span>' if deaths else "")
              + ('<span><i class="sw wipe"></i>wipe (plus personne en vie)</span>' if wipes else "") + "</div>")
    return f'<figure class="tl-wrap">{"".join(parts)}{legend}</figure>'


TIMELINE_STYLE = """<style>
.tl-wrap { margin:6px 0 14px; padding:10px 12px 8px; background:var(--panel); border:1px solid var(--line); }
svg.tl { width:100%; height:auto; display:block; }
svg.tl .grid { stroke:var(--line); stroke-width:1; }
svg.tl .axis { fill:var(--muted); font-size:11px; font-variant-numeric:tabular-nums; }
svg.tl .tlbar { fill:var(--accent); opacity:.85; }
svg.tl .hit { fill:transparent; }
svg.tl .col:hover .tlbar { opacity:1; }
svg.tl .col:hover .hit { fill:var(--text); opacity:.06; }
svg.tl .avg { fill:none; stroke:var(--text); stroke-width:2; stroke-linejoin:miter; pointer-events:none; }
svg.tl .sep { stroke:var(--muted); stroke-dasharray:3 3; }
svg.tl .seg { fill:var(--muted); font-size:8.5px; } svg.tl .seg.boss { fill:var(--text); font-weight:600; }
svg.tl .wipe line { stroke:#ff4d4d; stroke-width:2; } svg.tl .wipe rect { fill:#ff4d4d; }
svg.tl .wipe text { fill:#fff; font-size:8px; font-weight:700; letter-spacing:.05em; pointer-events:none; }
svg.tl .death line { stroke:#ff7f7f; stroke-width:1; opacity:.6; } svg.tl .death rect { fill:#ff7f7f; }
.tl-legend { display:flex; flex-wrap:wrap; gap:6px 16px; font-size:13px; color:var(--muted); margin-top:6px; }
.tl-legend span { white-space:nowrap; }
.tl-legend .sw { display:inline-block; width:12px; height:12px; margin-right:6px; vertical-align:-1px; }
.tl-legend .sw.acc { background:var(--accent); opacity:.85; }
.tl-legend .sw.avg { height:2px; background:var(--text); vertical-align:3px; }
.tl-legend .sw.death { width:8px; height:8px; background:#ff7f7f; }
.tl-legend .sw.wipe { width:14px; height:8px; background:#ff4d4d; }
</style>"""


# ================================================================ timeline des sorts d'un joueur

SCHOOL_COLORS = {
    "physical": "#c8a77a", "holy": "#f2d75c", "fire": "#ff7a3d", "nature": "#7fd45a", "frost": "#69ccf0",
    "shadow": "#9d86d9", "arcane": "#e08bff",
}
AURA_KINDS = {"buff": "Buff", "debuff": "Débuff", "proc": "Proc"}
SCHOOL_NAMES = {
    "physical": "Physique", "holy": "Sacré", "fire": "Feu", "nature": "Nature", "frost": "Givre", "shadow": "Ombre",
    "arcane": "Arcanes",
}
SPELL_SIDES = (("enemy", "Sorts offensifs"), ("ally", "Sorts sur les alliés (soins, absorptions)"))


def spell_side(spell_id: int, spell_info: dict[str, dict[str, Any]], ally_ids: set[int] = frozenset()) -> str:
    """« ally » (soin, absorption, cible alliée) ou « enemy » : d'après spell_info[id]["target"] quand l'analyse du
    journal l'a noté, sinon d'après les soins du joueur (un sort qui a soigné ou absorbé vise un allié)."""
    target = (spell_info.get(str(spell_id)) or {}).get("target")
    if target in ("ally", "enemy"):
        return target
    return "ally" if int(spell_id) in ally_ids else "enemy"


def _secs(value: float) -> str:
    return f"{value:.1f}".replace(".", ",") + " s"


def _initials(name: str) -> str:
    words = [w for w in name.replace(":", " ").replace("'", " ").split() if w[:1].isalpha() and len(w) > 2]
    return ("".join(w[0] for w in words[:2]) or name[:2]).upper()


def spell_icon_html(spell_id: int, name: str, icons: dict[int, str], school: str = "") -> str:
    url = icons.get(int(spell_id))
    if url:
        return f'<img class="sicon" src="{esc(url)}" alt="" loading="lazy" width="20" height="20">'
    color = SCHOOL_COLORS.get(school, "#777")
    return f'<span class="sicon ph" style="background:{color}">{esc(_initials(name))}</span>'


def spell_facts(events: dict[str, dict[str, list[list[Any]]]]) -> dict[int, str]:
    """Ce que le journal dit d'un sort, tous joueurs confondus (details["events"]) : incantation, canalisation, durée
    de l'effet. Exemple : « Incantation 3,0 s · effet 18,0 s »."""
    seen: dict[int, list[float]] = {}  # id → [incantation, effet, canalisé]
    for by_player in events.values():
        for rows in by_player.values():
            for _t, spell_id, cast, effect, outcome in rows:
                f = seen.setdefault(int(spell_id), [0.0, 0.0, 0.0])
                if outcome == "channel":
                    f[2] = max(f[2], float(effect))
                elif outcome == "ok":
                    f[0], f[1] = max(f[0], float(cast)), max(f[1], float(effect))
    out = {}
    for spell_id, (cast, effect, channel) in seen.items():
        parts = [f"Canalisé {_secs(channel)}"] if channel else [f"Incantation {_secs(cast)}" if cast else "Instantané"]
        if effect and not channel:
            parts.append(f"effet {_secs(effect)}")
        out[spell_id] = " · ".join(parts)
    return out


def spell_tips_json(ids: set[int], spell_info: dict[str, dict[str, Any]],
                    descriptions: dict[int, tuple[str, bool]], facts: dict[int, str]) -> str:
    """Données des bulles des sorts (nom, école, ce qu'en dit le journal, description), lues par SPELL_TIP_SCRIPT.
    descriptions : id → (texte, lu en jeu par l'addon ?) ; sinon, texte du jeu actuel (valeurs différentes)."""
    data = {}
    for spell_id in ids:
        info = spell_info.get(str(spell_id)) or {}
        school = info.get("school") or ""
        text, from_game = descriptions.get(spell_id, ("", False))
        data[str(spell_id)] = {"n": info.get("name") or f"Sort {spell_id}", "s": SCHOOL_NAMES.get(school, ""),
                               "c": SCHOOL_COLORS.get(school, "#ccc"), "f": facts.get(spell_id, ""),
                               "d": text or "", "g": 1 if from_game else 0}
    text = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")  # pas de « </script> » dans le texte
    return f'<script type="application/json" id="spell-tips">{text}</script>'


SPELL_TIP_STYLE = """<style>
[data-spell] { cursor:help; }
.stip { position:fixed; z-index:50; max-width:320px; padding:8px 10px; background:#0b0f19; color:#e9edf6;
  border:1px solid #5a6478; box-shadow:0 6px 20px rgba(0,0,0,.5); font-size:13px; line-height:1.35; pointer-events:none; }
.stip b { display:block; font-size:14px; } .stip small { color:#9aa3b5; }
.stip p { margin:6px 0 0; } .stip .f { color:#ffd100; } .stip .src { display:block; margin-top:6px; font-size:11px; }
</style>"""

SPELL_TIP_SCRIPT = """<script>
(() => {
  const src = document.getElementById("spell-tips");
  if (!src) return;
  const data = JSON.parse(src.textContent);
  const tip = document.createElement("div");
  tip.className = "stip"; tip.hidden = true; document.body.appendChild(tip);
  const esc = t => String(t).replace(/[&<>"]/g, c => ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;"})[c]);
  const place = e => {
    const r = tip.getBoundingClientRect();
    let x = e.clientX + 16, y = e.clientY + 16;
    if (x + r.width > innerWidth - 8) x = e.clientX - r.width - 16;
    if (y + r.height > innerHeight - 8) y = e.clientY - r.height - 16;
    tip.style.left = Math.max(8, x) + "px"; tip.style.top = Math.max(8, y) + "px";
  };
  document.addEventListener("mouseover", e => {
    const el = e.target.closest("[data-spell]");
    const d = el && data[el.dataset.spell];
    if (!d) { tip.hidden = true; return; }
    tip.innerHTML = `<b style="color:${d.c}">${esc(d.n)}</b>` + (d.s ? `<small>${esc(d.s)}</small>` : "")
      + (d.f ? `<p class="f">${esc(d.f)}</p>` : "")
      + (d.d ? `<p>${esc(d.d)}</p><small class="src">${d.g ? "Texte du jeu, lu par l'addon."
        : "Texte du jeu actuel : les valeurs chiffrées ne sont pas celles de Forever."}</small>` : "");
    tip.hidden = false; place(e);
  });
  document.addEventListener("mousemove", e => { if (!tip.hidden) place(e); });
})();
</script>"""


def cast_timeline_html(segments: list[dict[str, Any]], events: dict[str, list[list[Any]]],
                       spans: dict[str, list[list[Any]]], spell_info: dict[str, dict[str, Any]],
                       icons: dict[int, str], deaths: list[tuple[float, str]] = (),
                       ally_ids: set[int] = frozenset()) -> str:
    """Timeline d'un joueur sur les sections choisies (mises bout à bout).

    events : clé de section → [[t, id du sort, incantation (s), durée de l'effet (s), issue], …], t en secondes depuis
    le début de la section ; issue : « ok », « interrupted » (interrompu) ou « channel » (canalisé : la durée de
    l'effet est la canalisation). spans : clé de section → [[id, type (buff, debuff, proc), début, fin], …].
    Les sorts sont rangés en deux groupes : offensifs, puis sur les alliés (voir spell_side)."""
    offsets, total = {}, 0.0
    for seg in segments:
        offsets[seg["key"]] = total
        total += seg["end"] - seg["start"]
    if total <= 0:
        return ""
    by_spell: dict[int, list[tuple[float, float, float, str]]] = {}
    for key, rows in events.items():
        if key not in offsets:
            continue
        for t, spell_id, cast, effect, outcome in rows:
            by_spell.setdefault(int(spell_id), []).append((offsets[key] + t, float(cast), float(effect), outcome))
    by_aura: dict[tuple[int, str], list[tuple[float, float]]] = {}
    for key, rows in spans.items():
        if key not in offsets:
            continue
        for spell_id, kind, start, end in rows:
            by_aura.setdefault((int(spell_id), kind), []).append((offsets[key] + start, offsets[key] + end))
    if not by_spell and not by_aura:
        return '<p class="muted">Pas de sort enregistré dans cette sélection.</p>'

    def pct(x: float) -> str:
        return f"{max(0.0, min(100.0, 100 * x / total)):.3f}%"

    def info(spell_id: int) -> tuple[str, str]:
        i = spell_info.get(str(spell_id)) or {}
        return i.get("name") or f"Sort {spell_id}", i.get("school") or ""

    labels, rows_html = [], []
    ordered: list[tuple[int, str]] = []  # (id du sort, 0) ou (0, titre du groupe)
    for side, title in SPELL_SIDES:
        ids = sorted((i for i in by_spell if spell_side(i, spell_info, ally_ids) == side), key=lambda i: -len(by_spell[i]))
        if ids:
            ordered += [(0, title)] + [(i, "") for i in ids]
    for spell_id, title in ordered:
        if title:
            labels.append(f'<div class="ctl-label ctl-group">{esc(title)}</div>')
            rows_html.append('<div class="ctl-row ctl-group"></div>')
            continue
        casts = by_spell[spell_id]
        name, school = info(spell_id)
        color = SCHOOL_COLORS.get(school, "#aaa")
        interrupted = sum(1 for c in casts if c[3] == "interrupted")
        labels.append(f'<div class="ctl-label" data-spell="{spell_id}">{spell_icon_html(spell_id, name, icons, school)}'
                      f'<span>{esc(name)}</span><small>{len(casts)}{f" · {interrupted} int." if interrupted else ""}</small></div>')
        marks = []
        for t, cast, effect, outcome in sorted(casts):
            clock = f"{_clock(t)}{f'{t % 1:.1f}'[1:]}"
            if outcome == "channel":
                tip = f"{name} · {clock} · canalisé {_secs(effect)}"
                marks.append(f'<span class="m chan" style="left:{pct(t)};width:{pct(effect)};background:{color}" '
                             f'title="{esc(tip)}"></span>')
                continue
            tip = f"{name} · {clock}" + (f" · incantation {_secs(cast)}" if cast else " · instantané")
            if outcome == "interrupted":
                marks.append(f'<span class="m int" style="left:{pct(t)};width:{pct(max(cast, .3))}" '
                             f'title="{esc(tip)} · interrompu"></span>')
                continue
            if effect:
                tip += f" · effet {_secs(effect)}"
                marks.append(f'<span class="m eff" style="left:{pct(t + cast)};width:{pct(effect)};background:{color}">'
                             "</span>")
            if cast:
                marks.append(f'<span class="m cast" style="left:{pct(t)};width:{pct(cast)};background:{color}" '
                             f'title="{esc(tip)}"></span>')
            else:
                marks.append(f'<span class="m inst" style="left:{pct(t)};background:{color}" title="{esc(tip)}"></span>')
        rows_html.append(f'<div class="ctl-row">{"".join(marks)}</div>')
    if by_aura:
        labels.append('<div class="ctl-label ctl-group">Buffs et procs</div>')
        rows_html.append('<div class="ctl-row ctl-group"></div>')
        for (spell_id, kind), periods in sorted(by_aura.items(), key=lambda x: (x[0][1] != "proc", x[0][0])):
            name, school = info(spell_id)
            up = sum(min(e, total) - max(s, 0) for s, e in periods)
            labels.append(f'<div class="ctl-label" data-spell="{spell_id}">'
                          f'{spell_icon_html(spell_id, name, icons, school)}<span>{esc(name)}</span><small>{AURA_KINDS.get(kind, kind)} · {up / total:.0%}</small></div>')
            marks = "".join(
                f'<span class="m aura {esc(kind)}" style="left:{pct(s)};width:{pct(e - s)}" '
                f'title="{esc(name)} · {_clock(s)} → {_clock(e)} ({_secs(e - s)})"></span>'
                for s, e in periods
            )
            rows_html.append(f'<div class="ctl-row">{marks}</div>')

    step = next((s for s in (5, 10, 15, 30, 60, 120, 300, 600) if total / s <= 24), 900)
    ticks = "".join(f'<span class="tick" style="left:{pct(x)}">{_clock(x)}</span>'
                    for x in range(0, int(total) + 1, step))
    overlay = "".join(f'<span class="sepl" style="left:{pct(offsets[s["key"]])}" title="{esc(s["name"])}"></span>'
                      for s in segments[1:])
    overlay += "".join(f'<span class="segname" style="left:{pct(offsets[s["key"]])}">{esc(s["name"])}</span>'
                       for s in segments if len(segments) > 1 and (s["end"] - s["start"]) / total > .05)
    for ts, who in deaths:
        for s in segments:
            if s["start"] <= ts <= s["end"]:
                x = offsets[s["key"]] + ts - s["start"]
                overlay += f'<span class="deathl" style="left:{pct(x)}" title="{esc(who)} meurt à {_clock(x)}"></span>'
    fit = max(1.0, min(14.0, 1100 / total))
    zoom = "".join(f'<button type="button" data-zoom="{z}" class="{"active" if z == 1 else ""}">{label}</button>'
                   for z, label in ((1, "Ajusté"), (2, "×2"), (4, "×4"), (8, "×8")))
    legend = ('<span><i class="lg cast"></i>incantation</span><span><i class="lg inst"></i>instantané</span>'
              '<span><i class="lg eff"></i>durée de l\'effet</span><span><i class="lg chan"></i>canalisé</span>'
              '<span><i class="lg int"></i>interrompu</span><span><i class="lg aura"></i>buff / proc actif</span>')
    return f"""<div class="ctl" data-fit="{fit:.2f}" style="--pps:{fit:.2f}px">
<div class="ctl-tools"><div class="ctl-zoom" role="group" aria-label="Zoom">{zoom}</div><div class="ctl-legend">{legend}</div></div>
<div class="ctl-body"><div class="ctl-labels"><div class="ctl-axis-l"></div>{"".join(labels)}</div>
<div class="ctl-scroll"><div class="ctl-canvas" style="width:calc(var(--pps) * {total:.1f})">
<div class="ctl-axis">{ticks}</div>{"".join(rows_html)}<div class="ctl-overlay">{overlay}</div></div></div></div></div>"""


CAST_TIMELINE_STYLE = """<style>
.ctl { margin:6px 0 16px; }
.ctl-tools { display:flex; flex-wrap:wrap; gap:12px; align-items:center; justify-content:space-between; margin-bottom:8px; }
.ctl-zoom { display:flex; gap:4px; }
.ctl-zoom button { background:var(--panel); color:var(--text); border:1px solid var(--line); border-radius:0;
  padding:3px 10px; cursor:pointer; font:inherit; font-size:13px; }
.ctl-zoom button.active { border-color:var(--accent); color:var(--accent); font-weight:700; }
.ctl-legend { display:flex; flex-wrap:wrap; gap:12px; font-size:12px; color:var(--muted); }
.ctl-legend .lg { display:inline-block; width:16px; height:8px; margin-right:5px; border-radius:0; vertical-align:0; }
.lg.cast { background:#69ccf0; } .lg.inst { width:3px; background:#69ccf0; } .lg.eff { background:#69ccf0; opacity:.3; }
.lg.chan { background:#69ccf0; opacity:.6; } .lg.aura { background:var(--accent); opacity:.45; }
.lg.int, .ctl .m.int { background:repeating-linear-gradient(45deg,#ff7f7f 0 3px,transparent 3px 6px); }
.ctl-body { display:grid; grid-template-columns:minmax(150px,230px) minmax(0,1fr); border:1px solid var(--line);
  border-radius:0; background:var(--panel); overflow:hidden; }
.ctl-labels { border-right:1px solid var(--line); background:var(--panel); }
.ctl-axis-l, .ctl-axis { height:24px; border-bottom:1px solid var(--line); background:var(--panel2); }
.ctl-label, .ctl-row { height:26px; border-bottom:1px solid color-mix(in srgb, var(--line) 50%, transparent); }
.ctl-label { display:flex; align-items:center; gap:6px; padding:0 8px; font-size:13px; white-space:nowrap; }
.ctl-label span { overflow:hidden; text-overflow:ellipsis; flex:1; }
.ctl-label small { color:var(--muted); font-variant-numeric:tabular-nums; }
.ctl-label.ctl-group, .ctl-row.ctl-group { height:22px; font-size:11px; font-weight:700; text-transform:uppercase;
  letter-spacing:.05em; color:var(--muted); background:var(--panel2); }
.sicon { width:20px; height:20px; border-radius:0; flex:none; }
.sicon.ph { display:inline-flex; align-items:center; justify-content:center; font-size:9px; font-weight:800;
  color:#111; }
.ctl-scroll { overflow-x:auto; }
.ctl-canvas { position:relative; min-width:100%; }
.ctl-axis { position:relative; font-size:11px; color:var(--muted); }
.ctl-axis .tick { position:absolute; top:5px; padding-left:3px; border-left:1px solid var(--line); height:19px;
  white-space:nowrap; font-variant-numeric:tabular-nums; }
.ctl-row { position:relative; }
.ctl .m { position:absolute; top:6px; height:14px; border-radius:0; }
.ctl .m.cast { opacity:.95; z-index:2; cursor:help; }
.ctl .m.inst { width:3px; margin-left:-1px; top:4px; height:18px; border-radius:0; z-index:2; cursor:help; }
.ctl .m.eff { top:10px; height:6px; opacity:.3; z-index:1; }
.ctl .m.chan { opacity:.6; cursor:help; }
.ctl .m.int { cursor:help; z-index:2; border:1px solid #ff7f7f; }
.ctl .m.aura { top:7px; height:12px; background:var(--accent); opacity:.45; cursor:help; }
.ctl .m.aura.proc { opacity:.8; }
.ctl .m.aura.debuff { background:#ff7f7f; }
.ctl .m:hover { outline:2px solid var(--text); z-index:3; }
.ctl-overlay { position:absolute; inset:0; pointer-events:none; }
.ctl-overlay .sepl { position:absolute; top:0; bottom:0; border-left:1px dashed var(--muted); }
.ctl-overlay .segname { position:absolute; top:24px; padding:1px 5px; font-size:10px; color:var(--muted);
  background:var(--panel); border-radius:0; }
.ctl-overlay .deathl { position:absolute; top:0; bottom:0; border-left:2px solid #ff7f7f; opacity:.7; pointer-events:auto; }
</style>"""

CAST_TIMELINE_SCRIPT = """<script>
document.querySelectorAll(".ctl").forEach(ctl => {
  const fit = parseFloat(ctl.dataset.fit) || 4;
  ctl.querySelectorAll("[data-zoom]").forEach(b => b.addEventListener("click", () => {
    ctl.style.setProperty("--pps", (fit * parseFloat(b.dataset.zoom)) + "px");
    ctl.querySelectorAll("[data-zoom]").forEach(x => x.classList.toggle("active", x === b));
  }));
});
</script>"""
