"""Page « Addon WoW » (jeton du client local, téléchargements, ce que le site a reçu du jeu) et API du client.

API (jeton dans l'en-tête « Authorization: Bearer wp_… ») :
- GET  /api/addon/moi        : à qui appartient le jeton, ses persos (test de connexion du client) ;
- GET  /api/addon/prix       : prix de l'HdV pour Data.lua (ETag : rien n'est renvoyé si rien n'a changé) ;
- POST /api/addon/inventaire : ce que l'addon a vu en jeu (voir addon.parse_inventory) ;
- GET  /api/addon/version    : version de l'addon servi par le site, et l'empreinte SHA-256 de son .zip ;
- GET  /api/addon/zip        : l'addon en .zip (le client le pose dans le jeu quand le site en a un plus récent) ;
- GET  /api/addon/data       : Data.lua complet (prix et quêtes de donjon), écrit tel quel par le client (ETag) ;
- POST /api/addon/sorts      : textes des sorts lus en jeu par l'addon (/wp sorts), pour les bulles des journaux.
L'envoi de l'inventaire peut aussi porter les relevés de la chasse au trésor (« hunt », voir quests.parse_hunt).
Voir addon.py pour le fonctionnement d'ensemble.
"""
from __future__ import annotations

import hashlib
import hmac
import io
import json
import logging
import re
import time
import zipfile
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from aiohttp import web

from . import commerce, news
from .addon import PayloadError, hash_token, match_recipes, new_token, parse_inventory
from .db import Character
from .auctions import FACTION_CUT, NEUTRAL_CUT, game_item, parse_ingame_names, parse_ingame_scans
from .gameicons import item_kind
from .profit import VENDOR_REAGENTS
from .flights import lua_flights, parse_flights
from .farm import frozen_valuation, parse_farm_sessions
from .gather import herb_rates, lua_herb_rates, lua_nodes, parse_gather_log, parse_gather_loot, parse_nodes
from .quests import AREAS, lua_data, lua_gaps, merge_loot, parse_hunt, parse_loot, parse_places, wiki_loot
from .recipes import normalize
from .webauth import MEMBER_RECHECK_SECONDS
from .webcommerce import CommercePages
from .weblegal import REPO
from .webauction import MIN_SELL_QUANTITY
from .webui import COPY_SCRIPT, PAGE_TABS_SCRIPT, _VIEWER, esc, page_tabs

if TYPE_CHECKING:
    from .web import WebSite
    from .webmember import MemberPages

log = logging.getLogger(__name__)

# Dossier de l'addon (à la racine du dépôt ; copié dans l'image Docker).
ADDON_DIR = Path(__file__).resolve().parent.parent / "addon" / "WowPlanner"
CLIENT_URL = f"{REPO}/releases/latest"
MAX_SPELLS = 5000  # textes de sorts par envoi (une lecture en jeu en donne quelques centaines)
GAPS_IN_ADDON = 15  # écarts avec Baie-du-Butin listés dans l'addon, dans chaque sens
GAPS_MIN_GAIN = 1000  # 10 pa à l'unité au moins


def addon_version() -> str | None:
    """Version de l'addon (ligne « ## Version: » du .toc), None si absente."""
    try:
        text = (ADDON_DIR / "WowPlanner.toc").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    match = re.search(r"^## Version:\s*(\S+)", text, re.MULTILINE)
    return match.group(1) if match else None


def news_html() -> str:
    """Les nouveautés du client et de l'addon, de la plus récente à la plus ancienne."""
    blocks = []
    for item in news.NEWS:
        lines = "".join(f"<li>{line}</li>" for line in item.items)
        blocks.append(f'<section class="card admin-sec"><h3>{esc(item.title)} <small class="muted">· '
                      f'{item.day.strftime("%d/%m/%Y")}</small></h3><ul>{lines}</ul></section>')
    return "".join(blocks) or '<p class="muted">Pas encore de nouveautés.</p>'


def addon_zip() -> bytes | None:
    """L'addon en .zip (dossier WowPlanner/ prêt à poser dans Interface/AddOns), None s'il est absent."""
    if not ADDON_DIR.is_dir():
        return None
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(ADDON_DIR.rglob("*")):
            if path.is_file():
                archive.write(path, Path("WowPlanner") / path.relative_to(ADDON_DIR))
    return buffer.getvalue()


def find_character(game_name: str, characters: list[Character]) -> Character | None:
    """Perso du site correspondant au nom vu en jeu. Sur Forever, « Hollie Tétine » s'appelle « Hollie » pour le jeu :
    nom exact, sinon premier mot du nom (s'il ne désigne qu'un seul des persos du joueur)."""
    wanted = normalize(game_name.strip())
    exact = [c for c in characters if normalize(c.name.strip()) == wanted]
    if exact:
        return exact[0]
    first = [c for c in characters if c.name.split() and normalize(c.name.split()[0]) == wanted]
    return first[0] if len(first) == 1 else None


class AddonPages:
    def __init__(self, site: WebSite, pages: MemberPages):
        self.site = site
        self.pages = pages  # pour la mise en page, les jetons de formulaire et les messages
        self._zip: bytes | None = None

    def register(self, router: web.UrlDispatcher) -> None:
        router.add_get("/addon", self.addon_page)
        router.add_post("/addon/jeton", self.create_token)
        router.add_post("/addon/jeton/supprimer", self.delete_token)
        router.add_get("/addon/WowPlanner.zip", self.download)
        router.add_get("/api/addon/moi", self.api_me)
        router.add_get("/api/addon/prix", self.api_prices)
        router.add_post("/api/addon/inventaire", self.api_inventory)
        router.add_get("/api/addon/version", self.api_version)
        router.add_get("/api/addon/zip", self.api_zip)
        router.add_get("/api/addon/data", self.api_data)
        router.add_post("/api/addon/sorts", self.api_spells)

    def _addon(self) -> bytes | None:
        """L'addon en .zip, construit une fois (il ne change qu'avec une nouvelle image du site)."""
        if self._zip is None:
            self._zip = addon_zip()
        return self._zip

    # ============================================================ page

    def _when(self, ts: int | None) -> str:
        if not ts:
            return "jamais"
        return datetime.fromtimestamp(ts, self.pages.tz).strftime("%d/%m/%Y à %H:%M")

    async def addon_page(self, request: web.Request, token: str = "") -> web.Response:
        db = self.site.db
        user = self.pages._web_user()
        title = "Addon WoW"
        if user is None or not user.id:
            body = f'<h1 class="title">{title}</h1><p class="muted">Connexion Discord nécessaire pour utiliser l\'addon.</p>'
            return self.pages._render(request, title, "", body)
        row = db.addon_token(user.id)
        csrf = self.pages._csrf_field()
        if token:
            key_block = f"""<div class="flash" role="status"><p><b>Ton jeton</b> (affiché une seule fois : copie-le
maintenant dans le client WoW Planner) :</p>
<p class="token-line"><code>{esc(token)}</code> <button type="button" class="act" data-copy="{esc(token)}"><span>Copier</span>
</button></p><p class="muted">Garde-le pour toi : il permet de lire les prix et d'envoyer l'inventaire de tes persos.</p></div>"""
        elif row:
            key_block = (
                f'<p>Jeton créé le {self._when(row["created_at"])}, dernière utilisation : '
                f'{self._when(row["last_used_at"])}.</p>'
            )
        else:
            key_block = "<p>Tu n'as pas encore de jeton.</p>"
        label = "Créer un nouveau jeton (l'ancien ne marchera plus)" if row else "Créer mon jeton"
        buttons = (
            f'<form method="post" action="/addon/jeton" class="inline">{csrf}<button class="act" type="submit">'
            f"{label}</button></form>"
        )
        if row:
            buttons += (
                f' <form method="post" action="/addon/jeton/supprimer" class="inline">{csrf}'
                '<button class="act danger" type="submit">Supprimer le jeton</button></form>'
            )

        lines = []
        for c in _VIEWER.get().characters if _VIEWER.get() else []:
            meta, items = db.game_inventory(c.id)
            if meta is None:
                continue
            bank = f"banque vue le {self._when(meta['bank_at'])}" if meta["bank_at"] else "banque jamais ouverte"
            lines.append(
                f"<tr><td><b>{esc(c.name)}</b></td><td>{self._when(meta['updated_at'])}</td><td>{bank}</td>"
                f'<td class="num">{len(items)}</td>'
                f'<td><a href="/calculatrice?perso={c.id}&amp;jeu=1">Calculatrice avec ce stock →</a></td></tr>'
            )
        received = (
            '<div class="table-wrap"><table><thead><tr><th>Perso</th><th>Dernier relevé</th><th>Banque</th>'
            f'<th class="num">Objets</th><th></th></tr></thead><tbody>{"".join(lines)}</tbody></table></div>'
            if lines else '<p class="muted">Rien reçu du jeu pour l\'instant.</p>'
        )
        install = f"""<section class="card admin-sec">
<ol>
<li>Télécharge le <a href="{CLIENT_URL}" target="_blank" rel="noopener">client WoW Planner</a> (Windows ou macOS) et
lance-le.</li>
<li>Dans le client, choisis le dossier du jeu (celui qui contient <code>Interface</code> et <code>WTF</code>) :
le client y installe l'addon tout seul, puis le met à jour quand le site en a une nouvelle version (en jeu :
<code>/reload</code>). Le client lui-même se met aussi à jour tout seul (version 1.4 ou plus).</li>
<li>Colle ton jeton (ci-dessous) dans le client.</li>
</ol>
<p class="muted">Sans le client, tu peux poser l'addon à la main : <a href="/addon/WowPlanner.zip">WowPlanner.zip</a>, à
décompresser dans <code>Interface/AddOns</code>. Il n'aura alors pas les prix ni l'envoi de l'inventaire.</p>
</section>"""
        key = f'<section class="card admin-sec">{key_block}<div class="actions">{buttons}</div></section>'
        in_game = """<section class="card admin-sec">
<ul>
<li>Bouton sur la minimap (ou <code>/wp quetes</code>) : les quêtes de donjon de ton niveau, leurs suites et un waypoint vers chaque donneur. En jouant, tu participes à la chasse au trésor de la guilde : chaque quête qu'un PNJ te propose complète la carte pour tout le monde.</li>
<li>Survole un objet : prix le plus bas à l'HdV (à l'unité et pour la pile), prix marchand à l'unité, bénéfice ou perte en le vendant à l'HdV plutôt qu'au marchand (5 % de commission déduits) et ventes estimées par jour.</li>
<li><code>/wp</code> : date des prix et état de l'addon. <code>/wp maj</code> : recharge l'interface pour prendre les
derniers prix téléchargés par le client.</li>
<li><code>/wp reglages</code> : réglages de l'addon, dont le journal de combat (en donjon et en raid seulement,
et journal avancé).</li>
<li>Ouvre ta banque et chacune de tes fenêtres de métier une fois : l'addon les note pour le site.</li>
</ul>
<p class="muted">Le jeu n'enregistre ce que voit l'addon qu'à la déconnexion ou au <code>/reload</code> : le client
l'envoie au site juste après.</p>
</section>"""
        tabs = [
            ("installer", "1. Installer", install),
            ("jeton", "2. Ton jeton", key),
            ("jeu", "3. En jeu", in_game),
            ("recu", "📦 Reçu du jeu", f'<section class="card admin-sec">{received}</section>'),
            ("nouveautes", "✨ Nouveautés", news_html()),
        ]
        # Jeton tout juste créé (affiché une seule fois) : cet onglet ; déjà en route : ce que le site a reçu.
        default = "jeton" if token else ("recu" if lines else None)
        body = f"""
<h1 class="title">🧩 Addon WoW</h1>
<p class="sub">Les prix de l'hôtel des ventes et les quêtes de donjon dans le jeu, et ton inventaire (sacs, banque),
tes métiers et tes recettes envoyés au site pour la calculatrice.</p>
{page_tabs(tabs, "Addon WoW", default)}"""
        return self.pages._render(request, title, "", body, COPY_SCRIPT + PAGE_TABS_SCRIPT)

    def _form_ok(self, request: web.Request, form: Any, user_id: int) -> bool:
        return self.pages._same_origin(request) and hmac.compare_digest(
            str(form.get("csrf", "")), self.pages.csrf_token(user_id)
        )

    async def create_token(self, request: web.Request) -> web.StreamResponse:
        user = self.pages._web_user()
        if user is None or not user.id:
            raise web.HTTPForbidden(text="Connexion Discord nécessaire.")
        form = await request.post()
        if not self._form_ok(request, form, user.id):
            response = self.site._redirect("/addon")
            self.pages._set_flash(response, "Formulaire expiré : recharge la page et recommence.", False)
            return response
        token = new_token()
        self.site.db.set_addon_token(user.id, hash_token(token), int(time.time()))
        log.info("Addon : nouveau jeton pour %s", user.id)
        response = await self.addon_page(request, token)
        response.headers["Cache-Control"] = "no-store"
        return response

    async def delete_token(self, request: web.Request) -> web.StreamResponse:
        user = self.pages._web_user()
        if user is None or not user.id:
            raise web.HTTPForbidden(text="Connexion Discord nécessaire.")
        form = await request.post()
        response = self.site._redirect("/addon")
        if not self._form_ok(request, form, user.id):
            self.pages._set_flash(response, "Formulaire expiré : recharge la page et recommence.", False)
        elif self.site.db.delete_addon_token(user.id):
            self.pages._set_flash(response, "Jeton supprimé : le client ne peut plus rien lire ni envoyer.", True)
        return response

    async def download(self, request: web.Request) -> web.Response:
        archive = self._addon()
        if not archive:
            raise web.HTTPNotFound(text="Addon introuvable sur ce serveur.")
        return web.Response(
            body=archive, content_type="application/zip",
            headers={"Content-Disposition": 'attachment; filename="WowPlanner.zip"'},
        )

    # ============================================================ API

    @staticmethod
    def _error(status: int, text: str) -> web.Response:
        return web.json_response({"error": text}, status=status)

    async def _owner(self, request: web.Request) -> int | web.Response:
        """Joueur du jeton (en-tête Authorization), ou la réponse d'erreur à renvoyer."""
        header = request.headers.get("Authorization", "")
        token = header[7:].strip() if header.lower().startswith("bearer ") else ""
        row = self.site.db.addon_token_owner(hash_token(token)) if token else None
        if row is None:
            return self._error(401, "Jeton inconnu : crée-en un sur la page Addon WoW du site.")
        user_id, now = int(row["user_id"]), int(time.time())
        checked = False
        if self.site._is_member is not None and now - (row["checked_at"] or 0) > MEMBER_RECHECK_SECONDS:
            member = await self.site._is_member(user_id)
            if member is False:
                return self._error(403, "Tu n'es plus membre du serveur Discord.")
            checked = member is True
        self.site.db.touch_addon_token(user_id, now, checked)
        return user_id

    async def api_me(self, request: web.Request) -> web.Response:
        owner = await self._owner(request)
        if isinstance(owner, web.Response):
            return owner
        characters = self.site.db.get_characters(owner)
        return web.json_response({"characters": [c.name for c in characters]})

    async def api_version(self, request: web.Request) -> web.Response:
        owner = await self._owner(request)
        if isinstance(owner, web.Response):
            return owner
        archive, version = self._addon(), addon_version()
        if not archive or not version:
            return self._error(404, "Addon introuvable sur ce serveur.")
        return web.json_response({"version": version, "sha256": hashlib.sha256(archive).hexdigest()})

    async def api_zip(self, request: web.Request) -> web.Response:
        owner = await self._owner(request)
        if isinstance(owner, web.Response):
            return owner
        archive = self._addon()
        if not archive:
            return self._error(404, "Addon introuvable sur ce serveur.")
        return web.Response(body=archive, content_type="application/zip")

    async def api_data(self, request: web.Request) -> web.Response:
        """Data.lua complet (prix de l'HdV et quêtes de donjon), prêt à écrire tel quel par le client."""
        owner = await self._owner(request)
        if isinstance(owner, web.Response):
            return owner
        db = self.site.db
        snapshot = db.ah_snapshot_time() or 0
        cover = db.conn.execute("SELECT MAX(ts) FROM ah_sales_cover").fetchone()[0] or 0
        etag = (f'"{snapshot}-{cover}-{db.quests_version()}-{db.loot_version()}-{db.spells_version()}-'
                f'{db.commerce_version()}-{db.ah_neutral_snapshot_time() or 0}-{db.ah_ingame_time("alliance") or 0}-'
                f'{db.ah_ingame_time("neutral") or 0}-{db.gather_version()}-{db.flights_version()}-'
                f'{db.gather_loot_version()}"')
        if request.headers.get("If-None-Match") == etag:
            return web.Response(status=304, headers={"ETag": etag})
        now = int(time.time())
        prices = {"ts": snapshot, "generated": now, "items": db.addon_prices(now)}
        loot = merge_loot(db.boss_loot_by_source(), wiki_loot())
        trade = None
        if db.commerce_writs():
            trade = commerce.lua_commerce(CommercePages(self.site, self.pages).data()[0])
        gaps = None
        if db.ah_neutral_snapshot_time():  # listes d'achat de l'addon à l'HdV (Auction.lua)
            gaps = lua_gaps(*(
                [r for r in db.ah_gaps(buy_neutral, (FACTION_CUT, NEUTRAL_CUT), GAPS_MIN_GAIN, 200)
                 if r["sell_quantity"] >= MIN_SELL_QUANTITY][:GAPS_IN_ADDON]
                for buy_neutral in (False, True)))
        vendor = {i: -(-r["purchase_price"] // max(r["purchase_quantity"] or 1, 1))
                  for i, r in db.ah_items_map(VENDOR_REAGENTS).items() if r["purchase_price"]}
        gathered, flights = db.gather_nodes(), db.flights()
        text = lua_data(prices, db.quest_rows(), db.quest_links(), db.quest_places(), loot, db.spells_to_read(),
                        trade, gaps, vendor, lua_nodes(gathered) if gathered else None,
                        lua_flights(flights) if flights else None,
                        lua_herb_rates(herb_rates(db.gather_harvests(), db.gather_loot(), self.pages.tz, now)))
        response = web.Response(text=text, content_type="text/plain", headers={"ETag": etag})
        response.enable_compression()
        return response

    async def api_spells(self, request: web.Request) -> web.Response:
        """{"locale": "frFR", "spells": [{"id": 116, "n": "Éclair de givre", "d": "…"}, …]} : textes lus en jeu."""
        owner = await self._owner(request)
        if isinstance(owner, web.Response):
            return owner
        try:
            body = await request.json()
            locale = str(body.get("locale") or "")[:8]
            rows = []
            for entry in (body.get("spells") or [])[:MAX_SPELLS]:
                spell_id = int(entry["id"])
                if spell_id <= 0:
                    continue
                name, desc = entry.get("n"), entry.get("d")
                rows.append((spell_id, str(name)[:200] if name else None, str(desc)[:2000] if desc else None))
        except (ValueError, TypeError, KeyError, AttributeError):
            return self._error(400, "Envoi des sorts illisible.")
        if not re.fullmatch(r"[a-z]{2}[A-Z]{2}", locale):
            return self._error(400, "Langue du jeu manquante.")
        stored = self.site.db.set_game_spells(rows, locale, int(time.time()))
        return web.json_response({"stored": stored, "received": len(rows)})

    async def api_prices(self, request: web.Request) -> web.Response:
        owner = await self._owner(request)
        if isinstance(owner, web.Response):
            return owner
        db = self.site.db
        snapshot = db.ah_snapshot_time() or 0
        cover = db.conn.execute("SELECT MAX(ts) FROM ah_sales_cover").fetchone()[0] or 0
        etag = f'"{snapshot}-{cover}"'
        if request.headers.get("If-None-Match") == etag:
            return web.Response(status=304, headers={"ETag": etag})
        now = int(time.time())
        data = {"ts": snapshot, "generated": now, "items": [list(r[:4]) for r in db.addon_prices(now)]}
        response = web.Response(
            text=json.dumps(data, separators=(",", ":")), content_type="application/json", headers={"ETag": etag}
        )
        response.enable_compression()
        return response

    async def api_inventory(self, request: web.Request) -> web.Response:
        owner = await self._owner(request)
        if isinstance(owner, web.Response):
            return owner
        try:
            payload = await request.json()
            received = parse_inventory(payload)
        except PayloadError as exc:
            return self._error(400, str(exc))
        except ValueError:
            return self._error(400, "JSON illisible.")
        db = self.site.db
        characters = db.get_characters(owner)
        updated, unknown, unmatched = [], [], 0
        game_names: dict[int, tuple[str, int | None, tuple[int, int] | None]] = {}
        for game in received:
            character = find_character(game.name, characters)
            if character is None:
                unknown.append(game.name)
                continue
            recipe_ids: set[int] | None = None
            if game.recipes is not None:
                recipe_ids = set()
                for profession, seen in game.recipes.items():
                    ids, missing = match_recipes(seen, db.recipes_of_profession(profession))
                    recipe_ids |= ids
                    unmatched += missing
            db.store_game_character(
                character.id, level=game.level, money=game.money, updated_at=game.updated_at or int(time.time()),
                bags=game.bags, bank=game.bank, bank_at=game.bank_at, professions=game.professions,
                recipe_ids=recipe_ids,
            )
            if game.spellbook:
                db.store_game_spellbook(character.id, game.spellbook)
            if game.exploration or game.mount_speed:
                db.store_game_exploration(character.id, game.exploration, game.mount_speed)
            if game.gear:
                db.store_game_gear(character.id, game.gear, game.bank_at)
                for piece in (p for part in game.gear.values() if isinstance(part, list) for p in part):
                    if piece.get("name"):
                        kind = (piece["class"], piece["subclass"]) if piece.get("class") is not None \
                            and piece.get("subclass") is not None else None
                        game_names[piece["id"]] = (piece["name"], piece.get("quality"), kind)
            updated.append(character.name)
        if updated:
            log.info("Addon : inventaire reçu pour %s (%s)", owner, ", ".join(updated))
        result: dict[str, Any] = {"updated": updated, "unknown": unknown, "unmatched_recipes": unmatched}
        sightings, links = parse_hunt(payload.get("hunt"))
        if sightings or links:
            discovered, new_links = db.store_hunt(sightings, links, int(time.time()))
            rows = db.quest_rows() if discovered else {}
            in_dungeons = [
                str(rows[q].get("title") or f"quête {q}") for q in discovered if rows.get(q, {}).get("area_id") in AREAS
            ]
            result["hunt"] = {"discovered": len(discovered), "dungeon": in_dungeons, "links": new_links}
            if discovered or new_links:
                log.info("Chasse au trésor : %d quête(s), %d suite(s) de %s", len(discovered), new_links, owner)
        now = int(time.time())
        places = parse_places(payload.get("hunt"))
        if places and db.store_places(places, now):
            log.info("Chasse au trésor : quêtes vues avancer en donjon (%s)", owner)
        writs = commerce.parse_writ_reports(payload.get("hunt"))
        if writs:
            fixed = db.store_writ_reports(writs, now, commerce.norm)
            result["writs"] = {"seen": len(writs), "fixed": fixed}
            if fixed:
                log.info("Commerce : %d commission(s) précisée(s) en jeu par %s", fixed, owner)
        for item_id, (name, quality) in parse_ingame_names(payload.get("scans")).items():
            game_names.setdefault(item_id, (name, quality, None))
        if game_names:
            # Noms lus en jeu : complètent le catalogue pour les objets que Blizzard ne nomme pas (en français).
            class_names = db.ah_class_names()
            named = db.store_game_item_names([
                game_item(item_id, name, quality, kind or item_kind(item_id), class_names)
                for item_id, (name, quality, kind) in game_names.items()])
            if named:
                log.info("Catalogue : %d objet(s) nommé(s) d'après le jeu (%s)", named, owner)
        scans = parse_ingame_scans(payload.get("scans"), now)
        names = {normalize(c.name) for c in characters}
        stored = [s for s in scans if normalize(s.character.split("-")[0]) in names  # relevé d'un de ses persos
                  and db.store_ingame_scan(s.house, s.ts, s.items)]
        if stored:
            result["scans"] = {"stored": len(stored), "items": sum(len(s.items) for s in stored)}
            log.info("HdV : relevé en jeu reçu de %s (%s)", owner, ", ".join(s.house for s in stored))
        nodes = parse_nodes(payload.get("nodes"))
        if nodes:
            new_nodes = db.store_gather_nodes(nodes, now)
            result["nodes"] = {"received": len(nodes), "new": new_nodes}
            log.info("Récolte : %d point(s) reçu(s) de %s, dont %d nouveau(x)", len(nodes), owner, new_nodes)
        gathered_loot = parse_gather_loot(payload.get("gather_loot"))
        if gathered_loot:
            changed = db.store_gather_loot(owner, gathered_loot, now)
            result["gather_loot"] = {"received": len(gathered_loot), "changed": changed}
        harvests = parse_gather_log(payload.get("gather_log"), now)
        if harvests:
            new_harvests = db.store_gather_harvests(owner, harvests)
            result["gather_log"] = {"received": len(harvests), "new": new_harvests}
            if new_harvests:
                log.info("Récolte : %d récolte(s) datée(s) nouvelle(s) de %s", new_harvests, owner)
        if isinstance(payload.get("farm_sessions"), list):  # client 1.15 ou plus (la liste peut être vide)
            sessions = parse_farm_sessions(payload["farm_sessions"], now)
            new_sessions, changed_sessions = db.store_farm_sessions(
                owner, sessions, now, lambda s: frozen_valuation(db, s))
            result["farm_sessions"] = {"received": len(sessions), "new": new_sessions, "changed": changed_sessions}
        flights = parse_flights(payload.get("flights"))
        if flights:
            changed = db.store_flights(flights, now)
            result["flights"] = {"received": len(flights), "changed": changed}
            if changed:
                log.info("Vols : %d durée(s) nouvelle(s) ou changée(s) reçue(s) de %s", changed, owner)
        drops = parse_loot(payload.get("hunt"))
        new_loot = 0
        for group, boss, item, who in drops:
            new_loot += db.store_loot([(group, boss, item)], "hunt", who, now)
        if drops:
            result["loot"] = {"new": new_loot}
            if new_loot:
                log.info("Chasse au butin : %d objet(s) nouveau(x) de %s", new_loot, owner)
        return web.json_response(result)
