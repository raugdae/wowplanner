"""Page « Récolte » : les points de récolte de la guilde (herbes, filons, coffres) relevés par l'addon. On choisit une
ressource (ou un type) pour voir les zones où la trouver, puis la carte d'une zone avec ses points. Données et cartes :
gather.py (tools/zone_maps.py pour les images)."""
from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode

from aiohttp import web

from .armory import icon_url
from .gather import (KIND_ICONS, KINDS, PATCHES, PERIODS, UNRELIABLE, ZONES_DIR, Period, before_after,
                     item_names, make_period, map_name, patch_time, period_rates, zones)
from .profit import raw_unit
from .auctions import money_text
from .webui import SORT_SCRIPT, esc

if TYPE_CHECKING:
    from .web import WebSite
    from .webmember import MemberPages

COLORS = {"herb": "#5fd35f", "mine": "#e0a040", "chest": "#d9c24a"}

STYLE = """<style>
.gather .filters{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:12px 0}
.gather .kinds a{margin-right:10px}.gather .kinds a.active{font-weight:700;text-decoration:underline}
.gather td.num,.gather th.num{text-align:right;white-space:nowrap}
.gather .zone-map{position:relative;max-width:1002px;margin:12px 0;line-height:0}
.gather .zone-map img.map{display:block;width:100%;height:auto;border-radius:6px}
.gather .dot{position:absolute;width:10px;height:10px;margin:-5px 0 0 -5px;border-radius:50%;
  border:1px solid #000;box-shadow:0 0 0 1px rgba(255,255,255,.6);cursor:help}
.gather .dot.dim{opacity:.25;width:7px;height:7px;margin:-3.5px 0 0 -3.5px}
.gather .pin{position:absolute;width:18px;height:18px;margin:-9px 0 0 -9px;border-radius:4px;cursor:help;
  border:1px solid #000;box-shadow:0 0 0 1px var(--kind,#fff),0 1px 3px rgba(0,0,0,.7)}
.gather .pin.dim{opacity:.3;width:12px;height:12px;margin:-6px 0 0 -6px}
.gather .res-icon{width:16px;height:16px;vertical-align:-3px;margin-right:4px;border-radius:3px}
.gather .legend{display:flex;flex-wrap:wrap;gap:6px 14px;margin:6px 0}
.gather .legend a.active{font-weight:700}
.gather .swatch{display:inline-block;width:9px;height:9px;border-radius:50%;border:1px solid #000;margin-right:4px}
.gather .tag{font-size:.8em;padding:0 6px;border-radius:8px;border:1px solid currentColor;color:#e0a040;margin-left:4px}
.gather .up{color:#5fd38d}.gather .down{color:#ff8a8a}
</style>"""


def _url(path: str, **params: Any) -> str:
    query = urlencode({k: v for k, v in params.items() if v})
    return path + (f"?{query}" if query else "")


class GatherPages:
    def __init__(self, site: WebSite, pages: MemberPages):
        self.site = site
        self.pages = pages

    def register(self, router: web.UrlDispatcher) -> None:
        router.add_get("/recolte", self.page)
        router.add_get("/recolte/zone/{map_id:\\d+}", self.zone)
        router.add_get("/static/zones/{name}", self.zone_image)

    async def zone_image(self, request: web.Request) -> web.StreamResponse:
        name = request.match_info["name"]
        if not name.endswith(".webp") or not name.removesuffix(".webp").isdigit():
            raise web.HTTPNotFound()
        path = ZONES_DIR / name
        if not path.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(path, headers={"Content-Type": "image/webp", "Cache-Control": "public, max-age=604800"})

    # ------------------------------------------------------------ morceaux communs

    def _icons(self, pairs: set[tuple[str, str]]) -> dict[tuple[str, str], str]:
        """Icône de l'objet récolté sur chaque point (herbe, minerai) : (type, nom du point) -> adresse."""
        candidates = {pair: item_names(pair[1], pair[0]) for pair in pairs if pair[0] != "chest"}
        rows = self.site.db.ah_items_by_name({n for names in candidates.values() for n in names})
        out = {}
        for pair, names in candidates.items():
            for n in names:
                row = rows.get(n.lower())
                if row is not None and row["icon"] and str(row["icon"]).startswith("https://"):
                    out[pair] = icon_url(row["icon"])
                    break
        return out

    @staticmethod
    def _small(icons: dict[tuple[str, str], str], kind: str, name: str) -> str:
        url = icons.get((kind, name))
        if url:
            return f'<img class="res-icon" src="{esc(url)}" alt="" loading="lazy" referrerpolicy="no-referrer">'
        return f'<span class="swatch" style="background:{COLORS[kind]}"></span>'

    def _filters(self, rows: list[Any], resource: str, kind: str, action: str) -> str:
        totals: dict[tuple[str, str], int] = {}
        for r in rows:
            totals[(r["kind"], r["name"])] = totals.get((r["kind"], r["name"]), 0) + r["nodes"]
        groups = []
        for k, label in KINDS.items():
            names = sorted((n for (kk, n) in totals if kk == k), key=str.lower)
            if names:
                options = "".join(
                    f'<option value="{esc(n)}"{" selected" if n == resource else ""}>{esc(n)} ({totals[(k, n)]})</option>'
                    for n in names)
                groups.append(f'<optgroup label="{KIND_ICONS[k]} {esc(label)}">{options}</optgroup>')
        kinds = " ".join(
            f'<a href="{esc(_url(action, type=k))}" class="{"active" if k == kind and not resource else ""}">'
            f'{KIND_ICONS[k]} {esc(label)}</a>' for k, label in KINDS.items())
        everything = f'<a href="{esc(action)}" class="{"active" if not kind and not resource else ""}">Tout</a>'
        return f"""<form method="get" action="{esc(action)}" class="filters">
<select name="r" onchange="this.form.submit()" aria-label="Ressource"><option value="">Choisir une ressource…</option>
{"".join(groups)}</select><noscript><button class="act primary">Voir</button></noscript>
<span class="kinds">{everything} {kinds}</span></form>"""

    def _period(self, request: web.Request) -> Period:
        q = request.query
        try:
            return make_period(q.get("periode", "patch"), self.pages.tz, int(datetime.now().timestamp()),
                               q.get("depuis", "").strip(), q.get("jusqua", "").strip())
        except ValueError:
            return make_period("patch", self.pages.tz, int(datetime.now().timestamp()))

    def _period_form(self, period: Period, resource: str, kind: str) -> str:
        bounds = period.bounds(self.pages.tz) if period.key == "dates" else {"depuis": "", "jusqua": ""}
        options = "".join(f'<option value="{k}"{" selected" if k == period.key else ""}>{esc(label)}</option>'
                          for k, label in PERIODS.items() if k != "dates")
        hidden = "".join(f'<input type="hidden" name="{k}" value="{esc(v)}">' for k, v in (("r", resource), ("type", kind)) if v)
        return f"""<form method="get" action="/recolte" class="filters">{hidden}
<label>Période <select name="periode" aria-label="Période">{options}</select></label>
<label>ou du <input type="date" name="depuis" value="{esc(bounds["depuis"] or "")}"></label>
<label>au <input type="date" name="jusqua" value="{esc(bounds["jusqua"] or "")}"></label>
<button class="act primary">Voir</button></form>"""

    def _loot(self, resource: str, kind: str, period: Period) -> str:
        """Butin moyen par récolte (toute la guilde) sur la période : récolte principale, composants rares et leur
        taux, valeur ; puis, pour une ressource, la comparaison avant / après le dernier patch."""
        db = self.site.db
        harvests, legacy = db.gather_harvests(), db.gather_loot()
        all_rates = period_rates(harvests, legacy, make_period("tout", self.pages.tz, 0))
        rates = [r for r in period_rates(harvests, legacy, period).values()
                 if (r.name == resource if resource else (not kind or r.kind == kind))]
        dated = sum(1 for h in harvests if period.contains(h.t))
        undated = sum(e.n for e in legacy)
        scope = (f"{dated} récolte(s) datée(s)" + (f" + {undated} sans date (avant l'addon 1.19)" if period.undated else
                 (f" ; {undated} récolte(s) plus ancienne(s) sans date exclue(s) (comptées seulement dans « Tout »)"
                  if undated else "")))
        head = f"""<h2>Butin par récolte · {esc(period.label)}</h2>
{self._period_form(period, resource, kind)}
<p class="muted">Ce que donne une récolte en moyenne, d'après le butin noté en jeu par l'addon de toute la guilde : la
récolte principale, puis les composants rares avec la part des récoltes où ils tombent (0 % : déjà vu sur ce point,
mais pas sur la période). Valeur : meilleure vente (HdV commission déduite, ou marchand) de tout ce que donne une
récolte. Période : {scope}. <span class="tag">peu fiable</span> : moins de {UNRELIABLE} récoltes.</p>"""
        if not rates:
            return head + '<p class="muted">Aucune récolte suivie sur cette période.</p>' if all_rates else ""
        rates.sort(key=lambda r: -r.n)
        items = db.ah_items_map({i for r in all_rates.values() for i, _, _ in r.items})
        icons = self._icons({(r.kind, r.name) for r in rates if r.kind})
        lines = []

        def label(item_id: int) -> str:
            row = items.get(item_id)
            return esc(row["name"]) if row is not None else f"objet n° {item_id}"
        for r in rates:
            value = sum(raw_unit(items.get(i)) * per for i, per, _ in r.items)
            main = next(x for x in r.items if x[0] == r.main)
            rare = ", ".join(f'{label(i)} <b>{rate * 100:.0f} %</b>' + (f" ({per:.1f})" if per > rate + 0.01 else "")
                             for i, per, rate in r.items if i != r.main) or "<span class='muted'>aucun pour l’instant</span>"
            warn = ' <span class="tag">peu fiable</span>' if r.unreliable else ""
            lines.append(
                f'<tr><td data-v="{esc(r.name)}">{self._small(icons, r.kind, r.name) if r.kind else ""}{esc(r.name)}</td>'
                f'<td class="num" data-v="{r.n}">{r.n}{warn}</td><td>{label(main[0])} × {main[1]:.1f}</td><td>{rare}</td>'
                f'<td class="num" data-v="{int(value) if value else ""}">'
                f'{esc(money_text(int(value))) if value else "—"}</td></tr>')
        table = f"""<div class="table-wrap"><table class="ah-table sortable"><thead><tr><th data-sort="text">Point</th>
<th class="num" data-sort="num">Récoltes suivies</th><th data-sort="text">Récolte principale</th>
<th data-sort="text">Composants rares</th><th class="num" data-sort="num">Valeur / récolte</th></tr></thead>
<tbody>{"".join(lines)}</tbody></table></div>"""
        return head + table + (self._before_after(harvests, legacy, resource, label) if resource else "")

    def _before_after(self, harvests: list[Any], legacy: list[Any], resource: str, label: Any) -> str:
        """Avant / après le dernier patch pour un point : récoltes, quantité moyenne, taux des composants rares."""
        if not PATCHES:
            return ""
        patch = PATCHES[-1]
        before, after = before_after(harvests, legacy, patch_time(patch, self.pages.tz))
        b, a = before.get(resource), after.get(resource)
        if b is None and a is None:
            return ""

        def cell(r: Any, item_id: int, main: bool) -> str:
            if r is None:
                return '<td class="num muted">—</td>'
            per, rate = next(((p, t) for i, p, t in r.items if i == item_id), (0.0, 0.0))
            return f'<td class="num">{per:.2f}</td>' if main else f'<td class="num">{rate * 100:.1f} %</td>'

        def gap(item_id: int, main: bool) -> str:
            if b is None or a is None:
                return "<td></td>"
            pb, rb = next(((p, t) for i, p, t in b.items if i == item_id), (0.0, 0.0))
            pa, ra = next(((p, t) for i, p, t in a.items if i == item_id), (0.0, 0.0))
            x, y = (pb, pa) if main else (rb, ra)
            if x == 0:
                return '<td class="num muted">—</td>'
            change = (y - x) / x * 100
            cls = "up" if change > 0 else "down" if change < 0 else ""
            return f'<td class="num {cls}">{change:+.0f} %</td>'
        ref = a or b
        count = lambda r: (f"{r.n}" + (' <span class="tag">peu fiable</span>' if r.unreliable else "")) if r else "0"  # noqa: E731
        rows = [f'<tr><td>Récoltes suivies</td><td class="num">{count(b)}</td><td class="num">{count(a)}</td><td></td></tr>',
                f'<tr><td>{label(ref.main)} (par récolte)</td>{cell(b, ref.main, True)}{cell(a, ref.main, True)}'
                f'{gap(ref.main, True)}</tr>']
        for item_id, _, _ in ref.items:
            if item_id != ref.main:
                rows.append(f'<tr><td>{label(item_id)} (taux)</td>{cell(b, item_id, False)}{cell(a, item_id, False)}'
                            f'{gap(item_id, False)}</tr>')
        return f"""<h3>{esc(resource)} : avant / après le patch du {patch.date[8:10]}/{patch.date[5:7]}/{patch.date[:4]}
({esc(patch.label)})</h3>
<p class="muted">Récoltes datées seulement (addon 1.19 ou plus) : les anciens totaux sans date n'entrent dans aucun des
deux côtés. Écart : variation relative de la quantité moyenne ou du taux.</p>
<div class="table-wrap"><table class="ah-table"><thead><tr><th></th><th class="num">Avant</th><th class="num">Après</th>
<th class="num">Écart</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>"""

    @staticmethod
    def _matches(r: Any, resource: str, kind: str) -> bool:
        if resource:
            return r["name"] == resource
        return not kind or r["kind"] == kind

    # ------------------------------------------------------------ pages

    async def page(self, request: web.Request) -> web.Response:
        db = self.site.db
        rows = db.gather_summary()
        resource = request.query.get("r", "").strip()
        kind = request.query.get("type", "")
        kind = kind if kind in KINDS else ""
        per_zone: dict[int, dict[str, Any]] = {}
        for r in rows:
            if not self._matches(r, resource, kind):
                continue
            z = per_zone.setdefault(r["map"], {"nodes": 0, "names": {}, "last": 0})
            z["nodes"] += r["nodes"]
            z["names"][r["name"]] = z["names"].get(r["name"], 0) + r["nodes"]
            z["last"] = max(z["last"], r["last_ts"] or 0)
        known = zones()
        icons = self._icons({(r["kind"], r["name"]) for r in rows if self._matches(r, resource, kind)})
        kind_of = {r["name"]: r["kind"] for r in rows}
        lines = []
        for ui, z in sorted(per_zone.items(), key=lambda kv: (-kv[1]["nodes"], map_name(kv[0]))):
            top = sorted(z["names"].items(), key=lambda kv: -kv[1])[:4]
            names = ", ".join(f"{self._small(icons, kind_of[n], n)}{esc(n)} ({c})" for n, c in top)                 + ("…" if len(z["names"]) > 4 else "")
            continent = known.get(ui, {}).get("continent", "Instance")
            when = datetime.fromtimestamp(z["last"], self.pages.tz).strftime("%d/%m/%Y") if z["last"] else "—"
            lines.append(
                f'<tr><td><a href="{esc(_url(f"/recolte/zone/{ui}", r=resource, type=kind))}">{esc(map_name(ui))}</a></td>'
                f'<td class="muted">{esc(continent)}</td><td class="num">{z["nodes"]}</td>'
                f'<td data-v="{esc(top[0][0]) if top else ""}">{names}</td>'
                f'<td class="num muted" data-v="{z["last"] or ""}">{when}</td></tr>')
        total = sum(r["nodes"] for r in rows)
        if not rows:
            table = ('<p class="muted">Aucun point relevé pour l\'instant. Ils arrivent avec l\'addon (1.9 ou plus) et le '
                     'client WoW Planner (1.9 ou plus) : chaque herbe cueillie, filon miné ou coffre ouvert est noté.</p>')
        elif not lines:
            table = '<p class="muted">Rien pour cette recherche.</p>'
        else:
            what = esc(resource) if resource else (esc(KINDS[kind]).lower() if kind else "tous les points")
            table = f"""<h2>Où trouver : {what}</h2>
<div class="table-wrap"><table class="ah-table sortable"><thead><tr><th data-sort="text">Zone</th>
<th data-sort="text">Continent</th><th class="num" data-sort="num">Points</th><th data-sort="text">Ressources</th>
<th class="num" data-sort="num">Dernier relevé</th></tr></thead><tbody>{"".join(lines)}</tbody></table></div>"""
        body = f"""{STYLE}<div class="gather">
<h1 class="title">🌿 Points de récolte</h1>
<p class="sub">Herbes, filons et coffres relevés en jeu par les membres avec l'addon : {total} point(s) en tout. Choisis
une ressource pour voir les zones où la trouver, puis une zone pour sa carte. En jeu, les points de la guilde
s'affichent aussi sur ta carte et ta minimap (<code>/wp recolte</code>).</p>
{self._filters(rows, resource, kind, "/recolte")}
{table}
{self._loot(resource, kind, self._period(request))}</div>"""
        return self.pages._render(request, "Points de récolte", "recolte", body, SORT_SCRIPT)

    async def zone(self, request: web.Request) -> web.Response:
        ui = int(request.match_info["map_id"])
        db = self.site.db
        nodes = db.gather_nodes(ui)
        if not nodes:
            raise web.HTTPNotFound(text="Aucun point de récolte sur cette carte.")
        resource = request.query.get("r", "").strip()
        kind = request.query.get("type", "")
        kind = kind if kind in KINDS else ""
        if resource and not any(n["name"] == resource for n in nodes):
            resource = ""
        counts: dict[tuple[str, str], int] = {}
        for n in nodes:
            counts[(n["kind"], n["name"])] = counts.get((n["kind"], n["name"]), 0) + 1
        here = f"/recolte/zone/{ui}"
        icons = self._icons(set(counts))
        legend = []
        for (k, name), c in sorted(counts.items(), key=lambda kv: (list(KINDS).index(kv[0][0]), kv[0][1].lower())):
            active = " active" if name == resource else ""
            legend.append(f'<a class="{active.strip()}" href="{esc(_url(here, r=name))}">'
                          f'{self._small(icons, k, name)}{esc(name)} ({c})</a>')
        filtered = bool(resource or kind)
        dots = []
        for n in nodes:
            on = self._matches(n, resource, kind)
            tip = f'{n["name"]} · relevé {n["hits"]} fois'
            dim = "" if on or not filtered else " dim"
            where = f'left:{n["x"] * 100:.2f}%;top:{n["y"] * 100:.2f}%'
            url = icons.get((n["kind"], n["name"]))
            if url:  # icône de la plante ou du minerai, liseré de la couleur du type
                dots.append(f'<img class="pin{dim}" src="{esc(url)}" alt="" title="{esc(tip)}" loading="lazy" '
                            f'referrerpolicy="no-referrer" style="{where};--kind:{COLORS[n["kind"]]}">')
            else:
                dots.append(f'<span class="dot{dim}" title="{esc(tip)}" style="{where};background:{COLORS[n["kind"]]}">'
                            '</span>')
        zone = zones().get(ui)
        if zone:
            picture = (f'<div class="zone-map"><img class="map" src="/static/zones/{ui}.webp" width="{zone["w"]}" '
                       f'height="{zone["h"]}" alt="Carte : {esc(zone["name"])}">{"".join(dots)}</div>')
        else:
            picture = '<p class="muted">Pas de carte pour ce lieu (donjon ou carte inconnue) : liste des ressources seulement.</p>'
        shown = sum(1 for n in nodes if self._matches(n, resource, kind))
        back = _url("/recolte", r=resource, type=kind)
        body = f"""{STYLE}<div class="gather">
<p><a href="{esc(back)}">← Toutes les zones</a></p>
<h1 class="title">🌿 {esc(map_name(ui))}</h1>
<p class="sub">{shown} point(s){(" de " + esc(resource)) if resource else ""} sur {len(nodes)} relevé(s) dans cette zone.
Survole un point pour son nom ; clique une ressource de la liste pour ne mettre qu'elle en avant.</p>
<div class="legend"><a href="{esc(here)}" class="{"" if filtered else "active"}">Tout</a>{"".join(legend)}</div>
{picture}</div>"""
        return self.pages._render(request, f"Récolte : {map_name(ui)}", "recolte", body)
