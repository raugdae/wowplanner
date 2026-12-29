"""Hôtel des ventes : relève les prix de l'hôtel des ventes AUCTION_HOUSE_ID pour la page du site.

- Toutes les 20 minutes, on demande les deux listes de Blizzard (objets uniques et ressources, ~1 Mo chacune) ;
  si elles ont changé depuis le dernier relevé (Blizzard les met à jour environ toutes les heures), on enregistre un
  relevé par objet (voir auctions.aggregate). Si l'API ne répond pas, le site garde les derniers prix connus.
- Base locale des objets : tout le catalogue de Forever (noms, types, qualité, prix chez le marchand) récupéré par la
  recherche d'objets de l'API (1000 objets par requête), puis complété objet par objet pour les nouveautés.
- Icônes : demandées petit à petit (une requête par objet), les plus vendus d'abord.
- Ventes estimées : à chaque nouveau relevé, comparaison des annonces avec le relevé précédent (gardé en mémoire et
  dans data/ah_listing.bin, relu au redémarrage : un redémarrage ne fait pas perdre d'heure). Voir
  auctions.estimate_sales.
- Une fois par jour : l'historique au-delà de 7 jours est réduit à un relevé par jour, et effacé après 90 jours.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections import Counter
from typing import TYPE_CHECKING

import aiohttp
from discord.ext import commands, tasks

from ..armory import ArmoryError
from ..auctions import (
    HOURLY_DAYS, KEEP_DAYS, SALES_MAX_GAP, ItemRecord, ListingState, aggregate, estimate_sales, listing_state,
    load_listing, neutral_house, parse_item_detail, parse_search_item, placeholder_item, save_listing,
)
from ..gameicons import item_kind

if TYPE_CHECKING:
    from ..bot import WowPlannerBot
    from .armory import ArmoryCog

log = logging.getLogger(__name__)

POLL_MINUTES = 20
# Catalogue complet des objets : relu chaque semaine (nouveaux objets des patchs).
CATALOG_MAX_AGE = 7 * 24 * 3600
CATALOG_MAX_PAGES = 200  # garde-fou : 200 000 objets
# Contenu du catalogue ; un nouveau numéro fait tout relire au prochain relevé. 2 : prix d'achat marchand ; 3 : noms
# anglais (recherche) et source des fiches.
CATALOG_VERSION = "3"
# Par relevé : objets inconnus demandés un par un (deux requêtes au plus : Forever puis Classic), et icônes.
UNKNOWN_PER_RUN = 300
# Fiches incertaines (nom du jeu, anglais ou provisoire) redemandées à Blizzard au bout d'une semaine.
UNSURE_RECHECK = 7 * 24 * 3600
ICONS_PER_RUN = 300
COMPACT_EVERY = 24 * 3600


class AuctionCog(commands.Cog):
    def __init__(self, bot: WowPlannerBot):
        self.bot = bot
        self.db = bot.db
        self._lock = asyncio.Lock()
        self._listing: ListingState | None = None  # annonces du dernier relevé, pour estimer les ventes
        # Hôtel des ventes neutre (Baie-du-Butin) comparé au premier : None = pas encore cherché, 0 = aucun.
        self._neutral: int | None = getattr(bot.config, "neutral_house_id", 0)
        data_dir = getattr(bot.config, "data_dir", None)
        self._listing_path = data_dir / "ah_listing.bin" if data_dir else None
        if self._listing_path is not None:
            self._listing = load_listing(self._listing_path)

    @property
    def armory(self) -> ArmoryCog | None:
        cog = self.bot.get_cog("ArmoryCog")
        return cog if cog is not None and cog.available else None  # type: ignore[return-value]

    @property
    def enabled(self) -> bool:
        return bool(self.bot.config.auction_house_id)

    async def cog_load(self) -> None:
        if self.enabled:
            self.poll.start()
        else:
            log.info("Hôtel des ventes désactivé (AUCTION_HOUSE_ID non renseigné)")

    async def cog_unload(self) -> None:
        self.poll.cancel()

    @tasks.loop(minutes=POLL_MINUTES)
    async def poll(self) -> None:
        if self._lock.locked():
            return
        async with self._lock:
            try:
                await self.refresh()
            except Exception:
                log.exception("Hôtel des ventes : relevé en échec")

    @poll.before_loop
    async def _before_poll(self) -> None:
        await self.bot.wait_until_ready()

    # ================================================================ relevé

    async def refresh(self) -> str:
        """Un passage complet ; renvoie un bilan d'une ligne (pour les logs et l'administration)."""
        armory = self.armory
        if armory is None or armory.client is None:
            return "armurerie non configurée (clés Blizzard absentes)"
        client = armory.client
        cfg = self.bot.config
        text = await self._snapshot(client, cfg.auction_ruleset, cfg.auction_house_id)
        text += await self._neutral_snapshot(client, cfg.auction_ruleset, cfg.auction_house_id)
        await self._catalog(client)
        await self._unknown_items(client)
        icons = self.db.ah_missing_icons(ICONS_PER_RUN)
        if icons:
            await armory.fetch_item_icons(set(icons))
        self._compact()
        return text

    async def _snapshot(self, client, ruleset: int, house: int) -> str:
        try:
            items, items_date = await client.auctions(ruleset, house, commodities=False)
            goods, goods_date = await client.auctions(ruleset, house, commodities=True)
        except (ArmoryError, aiohttp.ClientError, asyncio.TimeoutError) as exc:
            log.warning("Hôtel des ventes injoignable : %s (on garde les derniers prix)", exc)
            return "injoignable, derniers prix gardés"
        dates = [d for d in (items_date, goods_date) if d]
        stamp = max(dates) if dates else time.time()  # date des données chez Blizzard
        key = f"{int(items_date or 0)}:{int(goods_date or 0)}"
        self.db.set_setting("ah_checked_at", str(int(time.time())))  # dernière vérification chez Blizzard
        fresh = not (items_date and goods_date and self.db.get_setting("ah_data_version") == key)
        if not fresh and self._listing is not None:
            return "pas de nouvelles données"
        auctions = [*(items.get("auctions") or []), *(goods.get("auctions") or [])]
        sales = await self._estimate_sales(listing_state(auctions, stamp)) if auctions else ""
        if not fresh:  # premier passage après un redémarrage : sert de point de départ aux ventes
            return "pas de nouvelles données"
        points = aggregate(auctions)
        if not points:
            log.warning("Hôtel des ventes %s : aucune annonce reçue, derniers prix gardés", house)
            return "aucune annonce reçue, derniers prix gardés"
        ts = int(stamp) // 3600 * 3600  # un relevé par heure au plus
        self.db.store_ah_snapshot(ts, points)
        self.db.set_setting("ah_data_version", key)
        self.db.set_setting("ah_data_stamp", str(int(stamp)))  # date exacte des données chez Blizzard
        log.info("Hôtel des ventes %s : %d objets relevés%s", house, len(points), sales)
        return f"{len(points)} objets relevés{sales}"

    async def _neutral_snapshot(self, client, ruleset: int, house: int) -> str:
        """Relevé de l'hôtel des ventes neutre (Baie-du-Butin), pour comparer : prix seulement, pas de ventes."""
        if self._neutral is None:  # trouvé dans la liste de Blizzard : même rang que le premier dans sa famille
            try:
                index = await client.get(f"/data/wow/ruleset/{ruleset}/auctions/", "dynamic-forever")
            except (ArmoryError, aiohttp.ClientError, asyncio.TimeoutError) as exc:
                log.info("Liste des hôtels des ventes injoignable : %s", exc)
                return ""
            self._neutral = neutral_house(index, house) or 0
            log.info("Hôtel des ventes neutre comparé : %s", self._neutral or "aucun trouvé")
        if not self._neutral:
            return ""
        website = getattr(self.bot, "website", None)
        if website is not None:
            website.neutral_house = self._neutral
        try:
            items, items_date = await client.auctions(ruleset, self._neutral, commodities=False)
            goods, goods_date = await client.auctions(ruleset, self._neutral, commodities=True)
        except (ArmoryError, aiohttp.ClientError, asyncio.TimeoutError) as exc:
            log.info("Hôtel des ventes neutre injoignable : %s", exc)
            return ", neutre injoignable"
        key = f"{int(items_date or 0)}:{int(goods_date or 0)}"
        if items_date and goods_date and self.db.get_setting("ah_neutral_data_version") == key:
            return ""
        points = aggregate([*(items.get("auctions") or []), *(goods.get("auctions") or [])])
        if not points:
            return ", neutre vide"
        dates = [d for d in (items_date, goods_date) if d]
        stamp = max(dates) if dates else time.time()  # date des données chez Blizzard
        self.db.store_ah_snapshot(int(stamp) // 3600 * 3600, points, neutral=True)
        self.db.set_setting("ah_neutral_data_version", key)
        return f", neutre {self._neutral} : {len(points)} objets"

    async def _estimate_sales(self, state: ListingState) -> str:
        """Ventes depuis le relevé précédent, rangées dans l'heure du milieu de l'intervalle."""
        before, self._listing = self._listing, state
        if self._listing_path is not None and (before is None or state.ts != before.ts):
            try:
                await asyncio.to_thread(save_listing, state, self._listing_path)
            except OSError as exc:
                log.warning("Relevé de l'hôtel des ventes non enregistré : %s", exc)
        if before is None or not 0 < state.ts - before.ts <= SALES_MAX_GAP:
            return ""
        sold = estimate_sales(before, state)
        self.db.store_ah_sales(int((before.ts + state.ts) / 2) // 3600 * 3600, sold)
        return f", {sum(sold.values())} ventes estimées"

    async def _catalog(self, client) -> None:
        """Catalogue complet des objets de Forever, une fois au départ puis chaque semaine."""
        last = float(self.db.get_setting("ah_catalog_at") or 0)
        current = self.db.get_setting("ah_catalog_version") == CATALOG_VERSION
        if current and self.db.ah_item_count() and time.time() - last < CATALOG_MAX_AGE:
            return
        from_id, total = 1, 0
        for _ in range(CATALOG_MAX_PAGES):
            try:
                page = await client.search_items(from_id)
            except (ArmoryError, aiohttp.ClientError, asyncio.TimeoutError) as exc:
                log.warning("Catalogue des objets interrompu à l'objet %s : %s", from_id, exc)
                return  # repris au prochain relevé
            records = [r for r in (parse_search_item(d, client.locale) for d in page) if r]
            self.db.upsert_ah_items(records)
            total += len(records)
            ids = [d.get("id") for d in page if isinstance(d.get("id"), int)]
            if len(page) < 1000 or not ids:
                break
            from_id = max(ids) + 1
            await asyncio.sleep(0.2)
        self.db.set_setting("ah_catalog_at", str(int(time.time())))
        self.db.set_setting("ah_catalog_version", CATALOG_VERSION)
        log.info("Catalogue des objets de Forever : %d objets", total)

    async def _lookup_item(self, client, item_id: int) -> ItemRecord | None:
        """Fiche de Blizzard d'un objet : données de Forever, sinon de Classic (objets que Forever n'a pas dans son API,
        2244, 16685…), dans toutes les langues (nom français, et anglais pour la recherche). None : inconnu des deux ;
        une autre erreur (API injoignable) remonte."""
        for namespace, source in (("static-forever", "forever"), ("static-classic1x", "classic")):
            try:
                data = await client.item(item_id, namespace, all_locales=True)
            except ArmoryError as exc:
                if exc.status != 404:
                    raise
                continue
            record = parse_item_detail(data, source)
            if record:
                return record
        return None

    async def _unknown_items(self, client) -> str:
        """Objets vus à l'HdV sans fiche (absents des données de Forever, ou nouveaux), et fiches incertaines à
        revérifier : demandés un par un. Sans nom nulle part, l'objet a une fiche provisoire (« Objet 123 », type
        d'après le client du jeu) jusqu'à ce que l'addon lise son nom en jeu. Renvoie un bilan pour les logs."""
        now = int(time.time())
        candidates = self.db.ah_unknown_items(UNKNOWN_PER_RUN, now - UNSURE_RECHECK)
        if not candidates:
            return ""
        known = self.db.ah_items_map(candidates)
        class_names = self.db.ah_class_names()
        records, unchanged, sources = [], [], Counter()
        for item_id in candidates:
            try:
                record = await self._lookup_item(client, item_id)
            except (ArmoryError, aiohttp.ClientError, asyncio.TimeoutError) as exc:
                log.warning("Catalogue : objet %s non vérifié (%s), repris au prochain relevé", item_id, exc)
                break
            if record is None:
                if item_id in known:  # nom du jeu ou fiche provisoire déjà là
                    unchanged.append(item_id)
                    continue
                record = placeholder_item(item_id, item_kind(item_id), class_names)
            records.append(record)
            sources[record.source] += 1
            await asyncio.sleep(0.05)
        self.db.upsert_ah_items(records, now)
        self.db.touch_ah_items(unchanged, now)
        unnamed, examples = self.db.ah_unnamed_on_sale()
        if not records and not unnamed:
            return ""
        names = {"forever": "Forever", "classic": "Classic", "anglais": "nom anglais", "aucun": "sans nom"}
        text = ", ".join(f"{n} {names[s]}" for s, n in sources.most_common())
        log.info("Catalogue : %d fiche(s) complétée(s)%s ; %d objet(s) en vente sans nom%s",
                 len(records), f" ({text})" if text else "", unnamed,
                 f" (ex. {', '.join(map(str, examples))} : noms lus en jeu au prochain relevé de l'addon)" if unnamed
                 else "")
        return f", {len(records)} fiches complétées" if records else ""

    def _compact(self) -> None:
        last = float(self.db.get_setting("ah_compact_at") or 0)
        now = int(time.time())
        if now - last < COMPACT_EVERY:
            return
        self.db.compact_ah_prices(now, HOURLY_DAYS, KEEP_DAYS)
        self.db.compact_ah_sales(now, HOURLY_DAYS, KEEP_DAYS)
        self.db.set_setting("ah_compact_at", str(now))


async def setup(bot: WowPlannerBot) -> None:
    await bot.add_cog(AuctionCog(bot))
