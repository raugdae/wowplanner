"""Page « Mes sessions » : les sessions de farm du membre connecté (et seulement les siennes), notées en jeu par
l'addon (Farm.lua) et envoyées par le client. Liste triable, détail d'une session, comparaison par zone. Calculs :
farm.py."""
from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from aiohttp import web

from .auctions import money_text
from .farm import FEW, FarmSession, Valuation, current_valuations, frozen_from_json, per_hour, zone_summary
from .gather import parse_day
from .webui import _VIEWER, SORT_SCRIPT, esc

if TYPE_CHECKING:
    from .web import WebSite
    from .webmember import MemberPages

STYLE = """<style>
.farm td.num,.farm th.num{text-align:right;white-space:nowrap}
.farm .filters{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:12px 0}
.farm .tag{display:inline-block;font-size:.8em;padding:0 6px;border-radius:8px;border:1px solid currentColor;
  margin-left:4px;opacity:.85}
.farm .tag.run{color:#5fd38d}.farm .tag.warn{color:#e0a040}
.farm .cards{display:flex;flex-wrap:wrap;gap:10px;margin:10px 0}
.farm .card{border:1px solid rgba(127,127,127,.35);border-radius:8px;padding:8px 12px;min-width:150px}
.farm .card b{display:block;font-size:1.15em}
</style>"""


def _money(copper: int | None) -> str:
    return money_text(int(copper)) if copper else "—"


def duration_text(seconds: int) -> str:
    minutes = max(0, seconds) // 60
    return f"{minutes} min" if minutes < 60 else f"{minutes // 60} h {minutes % 60:02d}"


def _sessions(db: Any, user_id: int, start: int | None = None, end: int | None = None
              ) -> list[tuple[FarmSession, Valuation | None, Any]]:
    out = []
    for row in db.farm_sessions(user_id, start, end):
        try:
            out.append((FarmSession.from_row(row), frozen_from_json(row["frozen_data"]), row))
        except (ValueError, KeyError, TypeError):
            continue
    return out


def _names(db: Any, sessions: list[FarmSession]) -> dict[int, str]:
    ids = {i for s in sessions for i in s.items}
    rows = db.ah_items_map(ids)
    out = {}
    for s in sessions:
        for i in s.items:
            row = rows.get(i)
            out[i] = (row["name"] if row is not None and row["name"] else None) or s.names.get(i) or f"objet n° {i}"
    return out


class FarmPages:
    def __init__(self, site: WebSite, pages: MemberPages):
        self.site = site
        self.pages = pages

    def register(self, router: web.UrlDispatcher) -> None:
        router.add_get("/sessions", self.page)
        router.add_get("/sessions/{sid}", self.detail)

    def _when(self, ts: int | None) -> str:
        return datetime.fromtimestamp(ts, self.pages.tz).strftime("%d/%m/%Y %H:%M") if ts else "—"

    @staticmethod
    def _viewer_id() -> int | None:
        """Membre connecté (pas l'accès invité : les sessions sont privées)."""
        viewer = _VIEWER.get()
        if viewer is None or not viewer.user or viewer.guest:
            return None
        return int(viewer.user["id"]) or None

    def _closed(self, request: web.Request) -> web.Response:
        body = (f'{STYLE}<div class="farm"><h1 class="title">⏱️ Mes sessions de farm</h1><p class="muted">Tes sessions '
                "sont privées : connecte-toi avec Discord pour les voir (l'accès invité ne les montre pas).</p></div>")
        return self.pages._render(request, "Mes sessions", "sessions", body)

    async def page(self, request: web.Request) -> web.Response:
        user_id = self._viewer_id()
        if user_id is None:
            return self._closed(request)
        db, tz = self.site.db, self.pages.tz
        since, until = request.query.get("depuis", "").strip(), request.query.get("jusqua", "").strip()
        char = request.query.get("perso", "").strip()
        try:
            start = parse_day(since, tz) if since else None
            end = parse_day(until, tz) + 86400 if until else None
        except ValueError:
            start = end = None
            since = until = ""
        entries = _sessions(db, user_id, start, end)
        chars = sorted({s.character for s, _, _ in entries}, key=str.lower)
        if char:
            entries = [e for e in entries if e[0].character.lower() == char.lower()]
        sessions = [s for s, _, _ in entries]
        current = current_valuations(db, sessions)
        lines = []
        for s, frozen, _ in entries:
            now_v = current[s.id]
            fixed = frozen.value if frozen else None
            tags = []
            if s.running:
                tags.append('<span class="tag run">en cours</span>')
            if s.short:
                tags.append('<span class="tag warn" title="Moins de 15 minutes actives">peu fiable</span>')
            if s.approx:
                tags.append('<span class="tag warn" title="Ancienne session (addon 1.18) : durée à l’horloge">approx.</span>')
            if frozen and frozen.unpriced or now_v.unpriced:
                tags.append('<span class="tag warn" title="Objets sans prix, non comptés">sans prix</span>')
            fixed_hour = per_hour(fixed, s.active) if fixed is not None else None
            now_hour = now_v.per_hour(s.active)
            title = esc(s.note) if s.note else ""
            lines.append(
                f'<tr><td data-v="{s.start}"><a href="/sessions/{esc(s.id)}">{self._when(s.start)}</a>'
                f'{f"<br><small>{title}</small>" if title else ""}</td><td>{esc(s.character)}</td>'
                f'<td>{esc(s.zone)}</td><td class="num" data-v="{s.active}">{duration_text(s.active)}</td>'
                f'<td class="num">{s.harvests}</td>'
                f'<td class="num" data-v="{fixed if fixed is not None else ""}">{_money(fixed)}</td>'
                f'<td class="num" data-v="{fixed_hour or ""}">{_money(fixed_hour)}</td>'
                f'<td class="num" data-v="{now_v.value}">{_money(now_v.value)}</td>'
                f'<td class="num" data-v="{now_hour or ""}">{_money(now_hour)}</td><td>{"".join(tags)}</td></tr>')
        options = "".join(f'<option value="{esc(c)}"{" selected" if c.lower() == char.lower() else ""}>{esc(c)}</option>'
                          for c in chars)
        filters = f"""<form method="get" action="/sessions" class="filters">
<select name="perso" aria-label="Perso"><option value="">Tous mes persos</option>{options}</select>
<label>Du <input type="date" name="depuis" value="{esc(since)}"></label>
<label>au <input type="date" name="jusqua" value="{esc(until)}"></label><button class="act primary">Voir</button></form>"""
        if not lines:
            table = ('<p class="muted">Aucune session pour l\'instant. Elles arrivent avec l\'addon 1.19 et le client 1.15 : '
                     'une session démarre toute seule à la première récolte (ou avec « Démarrer » dans la fenêtre '
                     'Récolte, <code>/wp recolte</code>), et part au site à la synchro suivante.</p>')
        else:
            table = f"""<div class="table-wrap"><table class="ah-table sortable"><thead><tr>
<th data-sort="num">Début</th><th data-sort="text">Perso</th><th data-sort="text">Zone</th>
<th class="num" data-sort="num">Durée active</th><th class="num" data-sort="num">Récoltes</th>
<th class="num" data-sort="num">Valeur (fin)</th><th class="num" data-sort="num">Po/h (fin)</th>
<th class="num" data-sort="num">Valeur (actuelle)</th><th class="num" data-sort="num">Po/h (actuels)</th>
<th data-sort="text"></th></tr></thead><tbody>{"".join(lines)}</tbody></table></div>"""
        body = f"""{STYLE}<div class="farm">
<h1 class="title">⏱️ Mes sessions de farm</h1>
<p class="sub">Tes tournées notées en jeu par l'addon (privées : toi seul les vois). Valeur : objets ramassés pendant la
session au meilleur prix de vente (HdV moins 5 %, ou marchand s'il est meilleur) + or ramassé ; « fin » = prix du relevé
de l'HdV le plus proche de la fin de la session, « actuelle » = prix du dernier relevé ({self._when(db.ah_snapshot_time())}).
Po/h = valeur / durée active (le temps hors ligne et les pauses de plus de 10 minutes ne comptent pas). Peu fiable :
moins de 15 minutes actives. Clique une colonne pour trier.</p>
{filters}{table}{self._zones(entries, current)}</div>"""
        return self.pages._render(request, "Mes sessions", "sessions", body, SORT_SCRIPT)

    def _zones(self, entries: list[tuple[FarmSession, Valuation | None, Any]], current: dict[str, Valuation]) -> str:
        if not entries:
            return ""
        fixed = {z.zone: z for z in zone_summary([(s, (f.value if f else current[s.id].value)) for s, f, _ in entries])}
        now = {z.zone: z for z in zone_summary([(s, current[s.id].value) for s, _, _ in entries])}
        lines = []
        for zone, z in fixed.items():
            warn = (f' <span class="tag warn" title="Moins de {FEW} sessions">peu fiable</span>' if z.unreliable else "")
            lines.append(
                f'<tr><td>{esc(zone)}{warn}</td><td class="num">{z.sessions}</td>'
                f'<td class="num" data-v="{z.active}">{duration_text(z.active)}</td>'
                f'<td class="num" data-v="{z.value}">{_money(z.value)}</td>'
                f'<td class="num" data-v="{z.per_hour or ""}">{_money(z.per_hour)}</td>'
                f'<td class="num" data-v="{now[zone].per_hour or ""}">{_money(now[zone].per_hour)}</td></tr>')
        return f"""<h2>Comparaison par zone</h2>
<p class="muted">Chaque session compte dans sa zone principale (celle où elle a passé le plus de temps). Po/h = valeur
totale / durée totale des sessions de la zone (pas la moyenne des po/h). Sessions en cours : prix actuels.</p>
<div class="table-wrap"><table class="ah-table sortable"><thead><tr><th data-sort="text">Zone</th>
<th class="num" data-sort="num">Sessions</th><th class="num" data-sort="num">Durée totale</th>
<th class="num" data-sort="num">Valeur (fin)</th><th class="num" data-sort="num">Po/h (fin)</th>
<th class="num" data-sort="num">Po/h (actuels)</th></tr></thead><tbody>{"".join(lines)}</tbody></table></div>"""

    async def detail(self, request: web.Request) -> web.Response:
        user_id = self._viewer_id()
        if user_id is None:
            return self._closed(request)
        db = self.site.db
        sid = request.match_info["sid"]
        found = next(((s, f) for s, f, _ in _sessions(db, user_id) if s.id == sid), None)
        if found is None:  # inconnue, ou session d'un autre membre
            raise web.HTTPNotFound(text="Session introuvable.")
        s, frozen = found
        now_v = current_valuations(db, [s])[s.id]
        names = _names(db, [s])
        fixed_unit = {i: u for i, _, u in frozen.lines} if frozen else {}
        now_unit = {i: u for i, _, u in now_v.lines}
        rows = []
        for item_id, qty in sorted(s.items.items(), key=lambda kv: -(now_unit.get(kv[0], 0) * kv[1])):
            fu, nu = fixed_unit.get(item_id), now_unit.get(item_id)
            rows.append(
                f'<tr><td>{esc(names[item_id])}</td><td class="num">{qty}</td>'
                f'<td class="num" data-v="{(fu or 0) * qty}">{_money(fu * qty) if fu else "sans prix" if frozen else "—"}</td>'
                f'<td class="num" data-v="{(nu or 0) * qty}">{_money(nu * qty) if nu else "sans prix"}</td></tr>')
        if s.money:
            rows.append(f'<tr><td>Or ramassé</td><td class="num">—</td><td class="num">{_money(s.money)}</td>'
                        f'<td class="num">{_money(s.money)}</td></tr>')
        unpriced = sorted({names[i] for i, _ in now_v.unpriced} | ({names[i] for i, _ in frozen.unpriced} if frozen else set()))
        zones = "".join(f'<li>{esc(name)} : {duration_text(secs)}</li>' for _, name, secs in s.zones) or "<li>inconnues</li>"
        nodes = ", ".join(f"{esc(n)} × {c}" for n, c in sorted(s.nodes.items(), key=lambda kv: -kv[1])) or "aucune"
        addon_hour = s.addon_per_hour
        site_hour = per_hour(frozen.value, s.active) if frozen else now_v.per_hour(s.active)
        gap = ""
        if s.addon_value is not None:
            ref = frozen if frozen else now_v
            gap = (f'<p class="muted">En jeu, l\'addon affichait {_money(s.addon_value)} ({_money(addon_hour)} / h) avec '
                   f'les prix du {self._when(s.addon_price_ts)} ; ici {_money(ref.value)} ({_money(site_hour)} / h) avec '
                   f'le relevé du {self._when(ref.price_ts)}. Un écart vient des prix (autre relevé, ou relevé fait en jeu) '
                   "ou d'objets sans prix d'un côté.</p>")
        status = "en cours" if s.running else f"terminée le {self._when(s.stop)}"
        warn = []
        if s.short:
            warn.append("moins de 15 minutes actives : po/h peu fiables")
        if s.approx:
            warn.append("ancienne session (addon 1.18) : durée à l'horloge, sans zones ni récoltes par point")
        cards = (f'<div class="cards"><div class="card">Durée active<b>{duration_text(s.active)}</b></div>'
                 f'<div class="card">Valeur (fin){f"<b>{_money(frozen.value)}</b><small>relevé du {self._when(frozen.price_ts)}</small>" if frozen else "<b>—</b><small>à la fin de la session</small>"}</div>'
                 f'<div class="card">Po/h (fin)<b>{_money(per_hour(frozen.value, s.active)) if frozen else "—"}</b></div>'
                 f'<div class="card">Valeur (actuelle)<b>{_money(now_v.value)}</b><small>relevé du {self._when(now_v.price_ts)}</small></div>'
                 f'<div class="card">Po/h (actuels)<b>{_money(now_v.per_hour(s.active))}</b></div></div>')
        body = f"""{STYLE}<div class="farm"><p><a href="/sessions">← Mes sessions</a></p>
<h1 class="title">⏱️ {esc(s.note or s.zone)}</h1>
<p class="sub">{esc(s.character)} · du {self._when(s.start)}, {status} · {s.harvests} récolte(s)</p>
{"".join(f'<p class="muted">⚠️ {esc(w)}</p>' for w in warn)}{cards}
<h2>Zones traversées</h2><ul>{zones}</ul>
<h2>Butin</h2><div class="table-wrap"><table class="ah-table sortable"><thead><tr><th data-sort="text">Objet</th>
<th class="num" data-sort="num">Quantité</th><th class="num" data-sort="num">Valeur (fin)</th>
<th class="num" data-sort="num">Valeur (actuelle)</th></tr></thead><tbody>{"".join(rows) or '<tr><td colspan="4" class="muted">Rien</td></tr>'}</tbody></table></div>
{f'<p class="muted">Sans prix (non comptés dans la valeur) : {esc(", ".join(unpriced))}.</p>' if unpriced else ""}
<p>Récoltes par point : {nodes}</p>{gap}</div>"""
        return self.pages._render(request, f"Session : {s.zone}", "sessions", body, SORT_SCRIPT)

