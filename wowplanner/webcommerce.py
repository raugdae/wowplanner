"""Page « Commerce » : la réputation Administration commerciale d'Azeroth (Transports logistiques Durotar côté
Horde) au meilleur prix, d'après l'hôtel des ventes. Données et calculs dans commerce.py."""
from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from aiohttp import web

from . import commerce
from .auctions import money_text
from .commerce import (
    LABEL_QUEST_FAVOR, LABEL_QUEST_REP, RANK_LABELS, RECEIPT_FAVOR, RECEIPT_REP, Commerce, CrateOption, WritOption,
)
from .gamedata import REPUTATION_TIERS
from .webauction import item_icon
from .webui import _VIEWER, PAGE_TABS_SCRIPT, QUALITY_COLORS, esc, page_tabs

if TYPE_CHECKING:
    from .web import WebSite
    from .webmember import MemberPages

STYLE = """<style>
.commerce .best{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px;margin:12px 0}
.commerce .best .card{padding:12px 14px}
.commerce .best .card h3{margin:0 0 4px;font-size:1rem}
.commerce .best .big{font-size:1.35rem;font-weight:700}
.commerce .best .first{outline:2px solid var(--accent,#c9a227)}
.commerce .rank{display:inline-block;padding:0 6px;border:1px solid currentColor;border-radius:8px;font-size:.8rem}
.commerce .rank.compagnon{color:#4fb34f}.commerce .rank.expert{color:#4a9dff}.commerce .rank.artisan{color:#b56bff}
.commerce .rank.apprenti{color:#bbb}
.commerce td.num,.commerce th.num{text-align:right;white-space:nowrap}
.commerce .guess{color:#d9a400;cursor:help}
.commerce .standings{display:flex;flex-wrap:wrap;gap:8px;margin:8px 0}
.commerce .standings span{border:1px solid var(--line,#444);border-radius:10px;padding:2px 8px}
.commerce nav.filters a.active{font-weight:700;text-decoration:underline}
</style>"""


def gold(copper: float | int | None) -> str:
    return '<span class="muted">—</span>' if copper is None else esc(money_text(int(round(copper))))


def per_thousand(per_rep: float | None) -> str:
    """Coût de 1 000 points de réputation (plus parlant que le coût d'un point)."""
    return gold(None if per_rep is None else per_rep * 1000)


def item_label(row: Any, item_id: int | None, fallback: str = "") -> str:
    if row is None:
        return esc(fallback or (f"Objet n° {item_id}" if item_id else "?"))
    color = QUALITY_COLORS.get(row["quality"] or "", "inherit")
    return (f'<a href="/hdv/objet/{row["id"]}" data-item="{row["id"]}">{item_icon(row)}'
            f'<span style="color:{color}">{esc(row["name"])}</span></a>')


def rank_tag(rank: str | None) -> str:
    return f'<span class="rank {esc(rank)}">{esc(RANK_LABELS.get(rank, "?"))}</span>' if rank else ""


class CommercePages:
    def __init__(self, site: WebSite, pages: MemberPages):
        self.site = site
        self.pages = pages

    def register(self, router: web.UrlDispatcher) -> None:
        router.add_get("/commerce", self.page)

    def data(self) -> tuple[Commerce, dict[int, Any]]:
        """Le calcul complet aux prix actuels, et le catalogue des objets utilisés (pour les noms et icônes)."""
        db = self.site.db
        writs = db.commerce_writs()
        gid = self.site.guild_id()
        recipes: dict[int, Any] = {}
        if gid is not None:
            for r in db.guild_recipes(gid):
                if r.crafted_item_id and r.reagents and r.crafted_item_id not in recipes:
                    recipes[r.crafted_item_id] = r
        items = db.ah_items_map(commerce.item_ids(writs, recipes))
        return commerce.compute(writs, items, recipes), items

    async def page(self, request: web.Request) -> web.Response:
        c, items = self.data()
        rank = request.query.get("rang")
        rank = rank if rank in commerce.RANKS else None
        snapshot = self.site.db.ah_snapshot_time()
        when = f"{datetime.fromtimestamp(snapshot, self.pages.tz):%H:%M le %d/%m}" if snapshot else "pas encore relevés"
        tabs = [
            ("commissions", "📜 Commissions", self._writs(c, items, rank)),
            ("caisses", "📦 Caisses et Faveurs", self._crates(c, items)),
            ("comment", "❔ Comment ça marche", self._howto()),
        ]
        body = f"""{STYLE}<div class="commerce">
<h1 class="title">🏛️ Réputation Commerce</h1>
<p class="sub"><b>Administration commerciale d'Azeroth</b> (Alliance) et <b>Transports logistiques Durotar</b> (Horde) :
la réputation au meilleur prix d'après l'<a href="/hdv">hôtel des ventes</a> (prix de {when}). Coûts donnés pour
<b>1 000 points de réputation</b>. Aussi en jeu : <code>/wp commerce</code> dans l'addon.</p>
{self._standings()}
{self._best(c, items)}
{page_tabs(tabs, "Réputation Commerce")}</div>"""
        return self.pages._render(request, "Réputation Commerce", "commerce", body, PAGE_TABS_SCRIPT)

    # ------------------------------------------------------------ morceaux

    def _standings(self) -> str:
        viewer = _VIEWER.get()
        if viewer is None or not viewer.characters:
            return ""
        chips = []
        for ch in sorted(viewer.characters, key=lambda x: (not x.favorite, x.name.lower())):
            rep = commerce.standing(ch.reputations)
            if rep is None:
                continue
            tier = rep.get("tier") if isinstance(rep.get("tier"), int) and 0 <= rep["tier"] < 8 else None
            label, color = REPUTATION_TIERS[tier] if tier is not None else (rep.get("rank") or "?", "#888")
            numbers = (f' {rep["value"]}/{rep["max"]}' if isinstance(rep.get("value"), int)
                       and isinstance(rep.get("max"), int) and tier != 7 else "")
            chips.append(f'<span>{esc(ch.name)} : <b style="color:{color}">{esc(label)}</b>{esc(numbers)}</span>')
        if not chips:
            return ('<p class="muted">Aucun de tes persos n\'a encore cette réputation dans l\'armurerie (elle apparaît '
                    'après la première remise).</p>')
        return f'<div class="standings">{"".join(chips)}</div>'

    def _best(self, c: Commerce, items: dict[int, Any]) -> str:
        """Les voies les moins chères, côte à côte."""
        cards: list[tuple[float, str]] = []
        for w in c.best_writs(3):
            target = items.get(w.target_id) if w.target_id else None
            cards.append((w.per_rep, f"""<h3>📜 {esc(w.name.split(":", 1)[1].strip())} {rank_tag(w.rank)}</h3>
<div class="big">{per_thousand(w.per_rep)}</div><small class="muted">pour 1 000 · une fois par jour ·
{w.rep} de réputation pour {gold(w.total)} ({w.target_qty} × {esc(target["name"]) if target else "?"}
{"fabriqué" if w.target.source == "fabrication" else "à l'HdV"} + la commission)</small>"""))
        if c.receipt_per_rep is not None and c.empty_crate is not None:
            cards.append((c.receipt_per_rep, f"""<h3>🧾 Faux reçu + caisse vide</h3>
<div class="big">{per_thousand(c.receipt_per_rep)}</div><small class="muted">pour 1 000 · à partir d'Amical, sans
limite · {RECEIPT_REP} de réputation pour {gold(c.receipt_total)} ({esc(c.empty_crate.crate.name)} vide à
{gold(c.empty_crate.price)} + {RECEIPT_FAVOR} Faveurs à {gold(c.favor)})</small>"""))
        for rank in ("compagnon", "expert", "artisan"):
            per_rep = c.sealed_per_rep(rank)
            if per_rep is not None:
                cards.append((per_rep, f"""<h3>✉️ Commission {esc(RANK_LABELS[rank].lower())} scellée</h3>
<div class="big">{per_thousand(per_rep)}</div><small class="muted">pour 1 000 · en moyenne (commission au hasard) ·
{commerce.RANKS[rank][1]} de réputation pour ~{gold(c.sealed_total(rank))}</small>"""))
        if not cards:
            return ('<p class="empty">Pas encore de calcul : les commissions arrivent avec la synchro Blizzard de la '
                    'nuit (ou /admin sync), les prix avec le relevé de l\'hôtel des ventes.</p>')
        cards.sort(key=lambda x: x[0])
        html = "".join(f'<section class="card{" first" if n == 0 else ""}">{text}</section>'
                       for n, (_, text) in enumerate(cards[:6]))
        return f'<h2>Le moins cher en ce moment</h2><div class="best">{html}</div>'

    def _writs(self, c: Commerce, items: dict[int, Any], rank: str | None) -> str:
        chips = "".join(
            f'<a href="/commerce{f"?rang={k}" if k else ""}#commissions" class="{"active" if k == rank else ""}">'
            f'{label}</a>' for k, label in ((None, "Toutes"), ("compagnon", "Compagnon"), ("expert", "Expert"),
                                            ("artisan", "Artisan"))
        )
        rows = []
        for w in c.writs:
            if rank and w.rank != rank:
                continue
            rows.append(self._writ_row(w, items))
        if not rows:
            return f'<nav class="filters">{chips}</nav><p class="empty">Aucune commission connue pour l\'instant.</p>'
        guessed = sum(1 for w in c.writs if not w.qty_seen)
        note = (f'<p class="sub"><span class="guess">*</span> quantité pas encore vue en jeu ({guessed} commission(s)) : '
                '1 supposé. L\'addon la note quand quelqu\'un ouvre ou rend la commission.</p>' if guessed else "")
        return f"""<nav class="filters">{chips}</nav>
<p class="sub">Une commission se prend à l'HdV (ou se loote), on apporte l'objet demandé au client indiqué sur la carte.
Chaque commission ne peut être rendue qu'<b>une fois par jour</b>. Objet au plus bas entre l'HdV et sa fabrication par
un membre de la guilde (composants au prix de l'HdV ou du marchand).</p>
<div class="table-wrap"><table class="ah-table"><thead><tr><th>Commission</th><th>Rang</th><th class="num">Réput.</th>
<th class="num">Commission</th><th>Objet demandé</th><th class="num">Objet</th><th class="num">Total</th>
<th class="num">Pour 1 000</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>{note}"""

    def _writ_row(self, w: WritOption, items: dict[int, Any]) -> str:
        target = items.get(w.target_id) if w.target_id else None
        wanted = commerce.writ_wanted(w.name) or ""
        qty = f'{w.target_qty} × ' if w.target_qty > 1 or w.qty_seen else ""
        guess = '' if w.qty_seen else ('<span class="guess" title="Quantité pas encore vue en jeu : 1 supposé">*'
                                       '</span>')
        if w.target.source == "fabrication":
            who = ", ".join(w.target.crafters[:3]) + ("…" if len(w.target.crafters) > 3 else "")
            how = f'<small class="muted" title="HdV : {esc(money_text(w.target.buy)) if w.target.buy else "pas en vente"}">' \
                  f'🔨 fabriqué ({esc(who)})</small>'
        elif w.target.source == "hdv":
            how = '<small class="muted">HdV</small>'
        else:
            how = '<small class="muted">pas en vente</small>'
        return (f'<tr><td>{item_label(items.get(w.item_id), w.item_id, w.name)}</td><td>{rank_tag(w.rank)}</td>'
                f'<td class="num">{w.rep}</td><td class="num">{gold(w.writ_price)}</td>'
                f'<td>{qty}{item_label(target, w.target_id, wanted)}{guess}</td>'
                f'<td class="num">{gold(w.target.unit * w.target_qty if w.target.unit is not None else None)} {how}</td>'
                f'<td class="num">{gold(w.total)}</td><td class="num"><b>{per_thousand(w.per_rep)}</b></td></tr>')

    def _crates(self, c: Commerce, items: dict[int, Any]) -> str:
        rows = []
        for o in sorted(c.crates, key=lambda o: (o.per_favor is None, o.per_favor or 0)):
            rows.append(self._crate_row(o, items))
        favor = (f'Une Faveur marchande revient à <b>{gold(c.favor)}</b> en remplissant '
                 f'<b>{esc(c.favor_crate.crate.name)}</b>.' if c.favor_crate else "Pas encore de prix.")
        empty = (f'Caisse vide la moins chère : <b>{esc(c.empty_crate.crate.name)}</b> à {gold(c.empty_crate.price)}.'
                 if c.empty_crate else "")
        return f"""<p class="sub">Les caisses remplies se rendent contre des <b>Faveurs marchandes</b> (recettes, monture,
tabard… chez le représentant de ta faction), <b>sans réputation</b>. Mais à partir d'<b>Amical</b>, le
<b>faux reçu de livraison</b> ({RECEIPT_FAVOR} Faveurs) transforme une caisse <b>vide</b> en {RECEIPT_REP} de
réputation. {favor} {empty}</p>
<div class="table-wrap"><table class="ah-table"><thead><tr><th>Caisse</th><th>Rang</th><th class="num">Niv.</th>
<th class="num">Caisse vide</th><th>Lot le moins cher</th><th class="num">Lot</th><th class="num">Faveurs</th>
<th class="num">Par Faveur</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>
<p class="sub">Contenu des caisses lu dans le jeu (API Blizzard). Faveurs par caisse d'après les guides, à confirmer :
dis-le sur le Discord si un chiffre est faux.</p>"""

    def _crate_row(self, o: CrateOption, items: dict[int, Any]) -> str:
        bundle = "—"
        if o.bundle:
            qty, item = o.bundle
            bundle = f"{qty} × {item_label(items.get(item), item)}"
        return (f'<tr><td>{item_label(items.get(o.crate.id), o.crate.id, o.crate.name)}</td><td>{rank_tag(o.crate.rank)}'
                f'</td><td class="num">{o.crate.level}</td><td class="num">{gold(o.price)}</td><td>{bundle}</td>'
                f'<td class="num">{gold(o.bundle_cost)}</td><td class="num">{o.crate.favor}</td>'
                f'<td class="num"><b>{gold(o.per_favor)}</b></td></tr>')

    @staticmethod
    def _howto() -> str:
        return f"""<section class="card admin-sec"><ul>
<li><b>Camp</b> : dans les Carmines, au carrefour à l'ouest du lac (Alliance) ; devant la porte ouest de la Croisée,
dans les Tarides (Horde).</li>
<li><b>Commissions d'artisan</b> : clic droit sur la commission pour prendre la quête, apporte l'objet demandé au client
(sur la carte). Compagnon : 75 de réputation, expert : 125, artisan : 200. Une fois par jour par commission ; pas besoin
du métier, l'objet s'achète aussi. Les <b>commissions scellées</b> donnent une commission au hasard de leur rang.</li>
<li><b>Caisses détournées</b> : à remplir avec un des lots écrits dessus, à rendre au représentant de ta faction contre
des Faveurs marchandes (pas de réputation).</li>
<li><b>Faux reçu de livraison</b> (Amical, {RECEIPT_FAVOR} Faveurs chez le scribe) : posé sur une caisse vide, elle
rapporte {RECEIPT_REP} de réputation.</li>
<li><b>Étiquette d'envoi</b> : la première fois, une quête donne {LABEL_QUEST_REP} de réputation et
{LABEL_QUEST_FAVOR} Faveurs.</li>
</ul><p class="sub">Réputation, rangs et contenu des caisses : API Blizzard. Objet demandé et sa quantité : retrouvés par
leur nom, puis relevés en jeu par l'addon WoW Planner (il suffit d'ouvrir une commission).</p></section>"""
