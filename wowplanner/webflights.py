"""Page « Vols » : durée des vols chronométrés en jeu par les membres avec l'addon (flights.py), par continent, avec
une recherche sur le nom des maîtres de vol."""
from __future__ import annotations

from typing import TYPE_CHECKING

from aiohttp import web

from .flights import continent_name, duration
from .webui import esc

if TYPE_CHECKING:
    from .web import WebSite
    from .webmember import MemberPages

STYLE = """<style>
.flights .filters{margin:12px 0}.flights td.num,.flights th.num{text-align:right;white-space:nowrap}
.flights h2{margin-top:22px}
</style>"""


class FlightPages:
    def __init__(self, site: WebSite, pages: MemberPages):
        self.site = site
        self.pages = pages

    def register(self, router: web.UrlDispatcher) -> None:
        router.add_get("/vols", self.page)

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
<h1 class="title">🦅 Durée des vols</h1>
<p class="sub">Vols chronométrés en jeu par les membres avec l'addon : {len(rows)} trajet(s). En jeu, la durée s'affiche
au survol des destinations chez le maître de vol, et un compteur tourne pendant le vol (<code>/wp vol</code>).</p>
<form class="filters" method="get" action="/vols"><input type="search" name="q" value="{esc(search)}"
placeholder="Maître de vol (ex. Hurlevent)"> <button type="submit">Chercher</button></form>
{body}</div>"""
        return self.pages._render(request, "Durée des vols", "vols", html)
