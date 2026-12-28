"""Synchro de tout ce qui vient de l'extérieur (wiki, guide, API Blizzard), au même endroit.

- **Chaque nuit à 4 h** (fuseau TIMEZONE) : donjons, priorités de stats, persos, quêtes de donjon (nouvelles) ; les arbres de talents
  s'ils ont plus d'une semaine, et seulement les recettes nouvelles. Les persos ajoutés depuis Discord et
  introuvables dans l'armurerie depuis plus de 2 jours sont retirés (leur joueur est prévenu en MP). Au démarrage, si la dernière synchro
  date de plus de 20 h (bot éteint pendant la nuit, premier lancement), elle est rattrapée.
- DerniÃ¨re Ã©tape de la nuit (et de /admin sync) : sauvegarde de la base dans DATA_DIR/backups (voir backup.py).
- **/admin sync** : la même chose tout de suite, en forçant les talents et toutes les recettes, avec
  l'avancement affiché.
"""
from __future__ import annotations

import asyncio
import logging
import time
from datetime import time as dtime
from pathlib import Path
from typing import TYPE_CHECKING, Awaitable, Callable

import aiohttp
import discord
from discord.ext import commands, tasks

from .. import backup, commerce, webcombat
from .. import quests as quest_data
from ..armory import ArmoryError
from ..db import SOURCE_WEB
from .armory import PURGE_GRACE_DAYS, FullSyncReport

if TYPE_CHECKING:
    from ..bot import WowPlannerBot

log = logging.getLogger(__name__)

NIGHTLY_AT = dtime(4, 0)
CATCH_UP_AFTER_SECONDS = 20 * 3600

# (icône, texte) d'une étape terminée.
StepResult = tuple[str, str]
Progress = Callable[[list[str]], Awaitable[None]]
OK, WARN, SKIP = "✅", "⚠️", "⏭️"
NO_ARMORY = "armurerie non configurée (clés Blizzard absentes)"


class SyncCog(commands.Cog):
    def __init__(self, bot: WowPlannerBot):
        self.bot = bot
        self._lock = asyncio.Lock()
        # Bilan de la relecture des persos, transmis à l'étape de nettoyage qui suit.
        self._char_report: FullSyncReport | None = None
        self.nightly.change_interval(time=NIGHTLY_AT.replace(tzinfo=bot.config.timezone))

    async def cog_load(self) -> None:
        self.nightly.start()
        asyncio.create_task(self._catch_up())

    async def cog_unload(self) -> None:
        self.nightly.cancel()

    # ============================================================ horaires

    @property
    def _stamp(self) -> Path:
        return Path(self.bot.config.data_dir) / "last_sync"

    def _last_run(self) -> float | None:
        try:
            return float(self._stamp.read_text().strip())
        except (OSError, ValueError):
            return None

    async def _catch_up(self) -> None:
        await self.bot.wait_until_ready()
        last = self._last_run()
        if last is None or time.time() - last > CATCH_UP_AFTER_SECONDS:
            log.info("Synchro de nuit manquée ou jamais faite : rattrapage maintenant")
            await self._nightly_run()

    @tasks.loop(time=NIGHTLY_AT)
    async def nightly(self) -> None:
        await self._nightly_run()

    async def _nightly_run(self) -> None:
        if self._lock.locked():
            log.info("Synchro de nuit sautée : une synchro est déjà en cours")
            return
        async with self._lock:
            await self._run_steps(full=False, name="Synchro de nuit")

    # ============================================================== étapes

    @property
    def _armory(self):
        armory = self.bot.get_cog("ArmoryCog")
        return armory if armory is not None and armory.available else None

    async def _instances(self, full: bool) -> StepResult:
        count = await self.bot.instances.refresh(self.bot.http_session)
        return OK, f"{count} donjons et raids"

    async def _stats(self, full: bool) -> StepResult:
        statsync = self.bot.get_cog("StatSyncCog")
        if statsync is None:
            return SKIP, "module absent"
        if await statsync.refresh():
            return OK, "priorités relues"
        return WARN, "guide injoignable ou modifié, anciennes priorités gardées"

    async def _talents(self, full: bool) -> StepResult:
        armory = self._armory
        if armory is None:
            return SKIP, NO_ARMORY
        trees = await armory.fetch_talent_trees(force=full)
        if trees:
            return OK, f"{trees} arbre(s)"
        # La nuit, rien à faire tant que les arbres ont moins d'une semaine.
        return (WARN, "aucun arbre reçu, anciens gardés") if full else (OK, "déjà à jour (relus chaque semaine)")

    async def _achievements(self, full: bool) -> StepResult:
        armory = self._armory
        if armory is None:
            return SKIP, NO_ARMORY
        count = await armory.fetch_achievement_catalog(force=full)
        if count:
            return OK, f"{count} haut(s) fait(s)"
        if full or self.bot.db.achievement_catalog_age() is None:
            return WARN, "catalogue non reçu, ancien gardé"
        return OK, "déjà à jour (relu chaque semaine)"

    async def _characters(self, full: bool) -> StepResult:
        self._char_report = None
        armory = self._armory
        if armory is None:
            return SKIP, NO_ARMORY
        r = await armory.sync_all()
        self._char_report = r
        if not r.characters:
            return OK, "aucun perso déclaré"
        text = f"{r.found}/{r.characters} trouvé(s)"
        if r.not_found:
            text += f", {r.not_found} introuvable(s) (niveau < 10 ou faute de nom)"
        if r.unreachable:
            text += f", {r.unreachable} sans réponse"
        return (WARN if r.unreachable else OK), text

    async def _cleanup(self, full: bool) -> StepResult:
        """Retire les persos ajoutés depuis Discord que l'armurerie ne connaît toujours pas, après un délai de
        grâce. Les persos ajoutés depuis le site ont été vérifiés à l'ajout : jamais retirés."""
        report = self._char_report
        if report is None:
            return SKIP, "persos non relus (armurerie absente ou en échec)"
        now = time.time()
        grace = PURGE_GRACE_DAYS * 86400
        doomed = [
            c for c in report.missing
            if c.source != SOURCE_WEB and c.created_at is not None and now - c.created_at > grace
        ]
        if not doomed:
            return OK, "rien à retirer"
        # Garde-fou : une armurerie détraquée qui répond « introuvable » à tout le monde ne vide pas la base.
        if report.found == 0:
            log.warning("Nettoyage annulé : aucun perso trouvé dans l'armurerie (%d introuvables)", report.not_found)
            return WARN, "annulé : aucun perso trouvé dans l'armurerie, elle a sûrement un souci"
        events = self.bot.get_cog("EventsCog")
        for c in doomed:
            affected = self.bot.db.delete_character(c.user_id, c.id)
            log.info("Nettoyage : %s (joueur %s) retiré, introuvable dans l'armurerie", c.name, c.user_id)
            if events is not None:
                for message_id in affected:
                    await events.refresh_event(message_id)
            await self._tell_owner(
                c.user_id,
                f"🧹 Ton perso **{c.name}** a été retiré du bot : {PURGE_GRACE_DAYS} jours après son ajout, il est "
                "toujours introuvable dans l'armurerie WoW Forever. Elle ne connaît que les persos niveau 10 ou plus, "
                "après une déconnexion. Vérifie le nom (prénom et nom) et rajoute-le depuis le site.",
            )
        return OK, f"{len(doomed)} perso(s) introuvable(s) retiré(s) : " + ", ".join(c.name for c in doomed)

    async def _combat_logs(self, full: bool) -> StepResult:
        if self.bot.db is None:
            return SKIP, "pas de base"
        count, freed = await asyncio.to_thread(webcombat.purge_raw, self.bot.db, Path(self.bot.config.data_dir))
        return OK, (f"{count} fichier(s) supprimé(s), {freed / 1e6:.0f} Mo libérés (les runs restent)" if count
                    else "rien à supprimer")

    async def _combat_players(self, full: bool) -> StepResult:
        """Joueurs vus dans les journaux de combat : classe, spé, niveau d'objet et talents lus dans l'armurerie."""
        armory = self._armory
        if armory is None or armory.client is None:
            return SKIP, NO_ARMORY
        found, missing, failed = await armory.fetch_combat_players(200)
        if not (found or missing or failed):
            return OK, "rien à relire"
        text = f"{found} fiche(s) lue(s)" + (f", {missing} introuvable(s)" if missing else "")
        return (WARN if failed else OK), text + (f", {failed} sans réponse" if failed else "")

    async def _spell_icons(self, full: bool) -> StepResult:
        """Icônes des sorts vus dans les journaux de combat, demandées une fois (au plus 400 par synchro)."""
        armory = self._armory
        if armory is None or armory.client is None:
            return SKIP, NO_ARMORY
        todo = self.bot.db.spell_icons_to_fetch(400)
        if not todo:
            return OK, "rien de nouveau"
        found = failed = 0
        for spell_id, name in todo:
            try:
                url, description = await armory.client.spell_media(spell_id, name)
            except (ArmoryError, aiohttp.ClientError, asyncio.TimeoutError):
                failed += 1
                continue
            self.bot.db.set_spell_icon(spell_id, url, int(time.time()), description)
            found += url is not None
            await asyncio.sleep(0.05)
        text = f"{found}/{len(todo)} icône(s) trouvée(s)"
        return (WARN if failed else OK), text + (f", {failed} sans réponse" if failed else "")

    async def _backup(self, full: bool) -> StepResult:
        data_dir = Path(self.bot.config.data_dir)
        db_path = data_dir / "wowplanner.db"
        if not db_path.exists():
            return SKIP, "pas encore de base"
        path = await asyncio.to_thread(backup.snapshot, db_path, data_dir / "backups")
        return OK, f"{path.name} ({path.stat().st_size / 1e6:.1f} Mo, {backup.KEEP_DAYS} derniÃ¨res gardÃ©es)"

    async def _tell_owner(self, user_id: int, text: str) -> None:
        try:
            user = self.bot.get_user(user_id) or await self.bot.fetch_user(user_id)
            await user.send(text)
        except discord.HTTPException:
            pass  # MP fermés : tant pis

    async def _recipes(self, full: bool) -> StepResult:
        armory = self._armory
        if armory is None:
            return SKIP, NO_ARMORY
        ids = self.bot.db.all_recipe_ids() if full else self.bot.db.recipes_missing_details()
        if not ids:
            return OK, "aucune recette connue" if full else "rien de nouveau"
        done = await armory.fetch_recipe_details(ids)
        what = "relue(s)" if full else "nouvelle(s) récupérée(s)"
        return (OK if done == len(ids) else WARN), f"{done}/{len(ids)} recette(s) {what}"

    async def _quests(self, full: bool) -> StepResult:
        """Quêtes des zones de donjon, et celles de leurs suites relevées en jeu : seulement les nouvelles la nuit,
        toutes avec /admin sync."""
        armory = self._armory
        if armory is None or armory.client is None:
            return SKIP, NO_ARMORY
        client, db = armory.client, self.bot.db
        listed: set[int] = set()
        failed_areas = 0
        for area in sorted(quest_data.AREAS):
            try:
                data = await client.get(f"/data/wow/quest/area/{area}", "static-forever")
            except (ArmoryError, aiohttp.ClientError, asyncio.TimeoutError) as exc:
                log.info("Quêtes de la zone %s : %s", area, exc)
                failed_areas += 1
                continue
            listed.update(q["id"] for q in data.get("quests") or [] if isinstance(q, dict) and isinstance(q.get("id"), int))
        wanted = sorted(listed | db.quest_ids()) if full else db.quests_to_fetch(listed)
        rows, failed = [], 0
        prereq_links: list[tuple[int, int]] = []
        for qid in wanted:
            try:
                row = quest_data.parse_blizzard_quest(await client.get(f"/data/wow/quest/{qid}", "static-forever"))
            except (ArmoryError, aiohttp.ClientError, asyncio.TimeoutError):
                failed += 1
                continue
            if row:
                rows.append(row)
                prereq_links.extend((prev, row["id"]) for prev in row.get("prereqs") or [])
            if len(rows) >= 50:
                db.upsert_quests(rows, int(time.time()))
                rows = []
            await asyncio.sleep(0.05)
        if rows:
            db.upsert_quests(rows, int(time.time()))
        if prereq_links:  # prérequis donnés par Blizzard : rangés avec les suites relevées en jeu
            db.store_hunt([], prereq_links, int(time.time()))
        text = f"{len(listed)} quête(s) dans les donjons, {len(wanted) - failed}/{len(wanted)} lue(s)"
        if failed_areas:
            text += f", {failed_areas} zone(s) sans réponse"
        return (WARN if failed or failed_areas else OK), text

    async def _commerce(self, full: bool) -> StepResult:
        """Commissions d'artisan (réputation Administration commerciale d'Azeroth) : rang, réputation et objet demandé.
        Les nouvelles la nuit, toutes avec /admin sync."""
        armory = self._armory
        if armory is None or armory.client is None:
            return SKIP, NO_ARMORY
        client, db = armory.client, self.bot.db
        found: dict[int, str] = {}
        page, pages = 1, 1
        while page <= pages:
            try:
                results, pages = await client.search_items_named(commerce.WRIT_PREFIX, page)
            except (ArmoryError, aiohttp.ClientError, asyncio.TimeoutError) as exc:
                return WARN, f"recherche des commissions injoignable ({exc})"
            for data in results:
                name = data.get("name")
                name = name.get("fr_FR") if isinstance(name, dict) else name
                if isinstance(data.get("id"), int) and isinstance(name, str) and commerce.writ_wanted(name):
                    found[data["id"]] = name
            page += 1
        known = db.commerce_writ_ids()
        todo = sorted(found) if full else sorted(set(found) - known)
        names = db.item_ids_by_name({commerce.norm(commerce.writ_wanted(n)) for n in found.values()}, commerce.norm)
        rows, failed = [], 0
        for item_id in todo:
            try:
                item = await client.item(item_id)
                preview = item.get("preview_item") or {}
                quest_id = ((preview.get("item_starts_quest") or {}).get("quest") or {}).get("id")
                quest = await client.get(f"/data/wow/quest/{quest_id}", "static-forever") if quest_id else None
            except (ArmoryError, aiohttp.ClientError, asyncio.TimeoutError):
                failed += 1
                continue
            row = commerce.parse_writ(item, quest)
            if row is None:
                continue
            row["target_id"] = commerce.find_target(item_id, row["name"], names)
            rows.append(row)
            await asyncio.sleep(0.05)
        if rows:
            db.store_commerce_writs(rows, int(time.time()))
        missing = sum(1 for r in rows if r["target_id"] is None)
        text = f"{len(found)} commission(s), {len(rows)} lue(s)" + ("" if full else " (nouvelles)")
        if missing:
            text += f", {missing} sans objet reconnu"
        if failed:
            text += f", {failed} sans réponse"
        return (WARN if failed or missing else OK), text

    async def _journal(self, full: bool) -> StepResult:
        """Butin des boss dans le journal des rencontres de Blizzard : vide pour Forever pour l'instant, vérifié chaque
        nuit. Dès qu'il se remplit, son butin est rangé avec celui de la chasse (lu une fois, puis avec /admin sync)."""
        armory = self._armory
        if armory is None or armory.client is None:
            return SKIP, NO_ARMORY
        client, db = armory.client, self.bot.db
        try:
            index = await client.get("/data/wow/journal-instance/index", "static-forever")
        except (ArmoryError, aiohttp.ClientError, asyncio.TimeoutError) as exc:
            return WARN, f"journal des rencontres injoignable ({exc})"
        instances = [i for i in index.get("instances") or [] if isinstance(i, dict) and isinstance(i.get("id"), int)]
        retail = await self._retail_journal(full)
        if not instances:
            return OK, f"pas encore de journal Forever chez Blizzard ; {retail}"
        if not full and db.has_loot("blizzard"):
            return OK, f"journal Forever : {len(instances)} instance(s), déjà lu (relu avec /admin sync) ; {retail}"
        drops: list[tuple[str, str, int]] = []
        failed = 0
        for inst in instances:
            group = quest_data.group_of_instance(inst.get("name"))
            if group is None:
                continue
            try:
                data = await client.get(f"/data/wow/journal-instance/{inst['id']}", "static-forever")
                for enc in data.get("encounters") or []:
                    if not isinstance(enc, dict) or not isinstance(enc.get("id"), int):
                        continue
                    encounter = await client.get(f"/data/wow/journal-encounter/{enc['id']}", "static-forever")
                    boss = str(encounter.get("name") or enc.get("name") or "").strip()
                    for entry in encounter.get("items") or []:
                        item = (entry.get("item") or {}).get("id") if isinstance(entry, dict) else None
                        if boss and isinstance(item, int):
                            drops.append((group.name, boss, item))
                    await asyncio.sleep(0.05)
            except (ArmoryError, aiohttp.ClientError, asyncio.TimeoutError):
                failed += 1
        new = db.store_loot(sorted(drops), "blizzard", None, int(time.time()))
        text = f"journal Forever : {len(drops)} objet(s), {new} nouveau(x) ; {retail}"
        if failed:
            text += f", {failed} instance(s) sans réponse"
        return (WARN if failed else OK), text

    async def _retail_journal(self, full: bool) -> str:
        """Journal des rencontres du jeu actuel, rubrique Classic : butin des donjons jamais refaits (quests.JOURNAL_NAMES),
        objets classiques seulement. Lu une fois, puis avec /admin sync. Renvoie le bilan."""
        client, db = self._armory.client, self.bot.db
        if not full and db.has_loot("journal"):
            return "journal du jeu actuel déjà lu"
        try:
            tiers = await client.get("/data/wow/journal-expansion/index", "static")
            tier = next((t for t in tiers.get("tiers") or [] if isinstance(t, dict) and t.get("id") == 68), None)
            if tier is None:
                return "rubrique Classic absente du journal du jeu actuel"
            expansion = await client.get(f"/data/wow/journal-expansion/{tier['id']}", "static")
        except (ArmoryError, aiohttp.ClientError, asyncio.TimeoutError) as exc:
            return f"journal du jeu actuel injoignable ({exc})"
        drops: list[tuple[str, str, int]] = []
        for inst in [*(expansion.get("dungeons") or []), *(expansion.get("raids") or [])]:
            group = quest_data.journal_group(inst.get("name")) if isinstance(inst, dict) else None
            if group is None or not isinstance(inst.get("id"), int):
                continue
            try:
                data = await client.get(f"/data/wow/journal-instance/{inst['id']}", "static")
                for enc in data.get("encounters") or []:
                    if not isinstance(enc, dict) or not isinstance(enc.get("id"), int):
                        continue
                    encounter = await client.get(f"/data/wow/journal-encounter/{enc['id']}", "static")
                    boss = str(encounter.get("name") or enc.get("name") or "").strip()
                    for entry in encounter.get("items") or []:
                        item = (entry.get("item") or {}).get("id") if isinstance(entry, dict) else None
                        if boss and isinstance(item, int) and item <= quest_data.JOURNAL_MAX_ITEM:
                            drops.append((group, boss, item))
                    await asyncio.sleep(0.05)
            except (ArmoryError, aiohttp.ClientError, asyncio.TimeoutError):
                continue
        new = db.store_loot(drops, "journal", None, int(time.time()))
        return f"journal du jeu actuel : {len(drops)} objet(s), {new} nouveau(x)"

    async def _run_steps(self, full: bool, progress: Progress | None = None, name: str = "Synchro") -> list[str]:
        """Enchaîne les étapes ; une étape en échec n'empêche pas les suivantes. Renvoie le bilan ligne à ligne.
        Chaque étape est aussi notée dans les logs du serveur (début, résultat, durée), avec le bilan à la fin."""
        steps: list[tuple[str, Callable[[bool], Awaitable[StepResult]]]] = [
            ("Donjons et raids (wiki)", self._instances),
            ("Priorités de stats (stillsixty)", self._stats),
            ("Arbres de talents (Blizzard)", self._talents),
            ("Hauts faits d'héritage : catalogue (Blizzard)", self._achievements),
            ("Persos : métiers, recettes, équipement, talents (armurerie)", self._characters),
            ("Nettoyage des persos Discord introuvables", self._cleanup),
            ("Détails des recettes (Blizzard)", self._recipes),
            ("Quêtes de donjon (Blizzard)", self._quests),
            ("Commissions d'artisan, réputation Commerce (Blizzard)", self._commerce),
            ("Butin des boss (journal Blizzard)", self._journal),
            ("Journaux de combat : fichiers bruts de plus de 90 jours", self._combat_logs),
            ("Icônes des sorts des journaux de combat (Blizzard)", self._spell_icons),
            ("Joueurs des journaux de combat (armurerie)", self._combat_players),
            ("Sauvegarde de la base", self._backup),
        ]
        lines: list[str] = []
        started = time.monotonic()
        log.info("%s lancée (%d étapes)", name, len(steps))
        for n, (label, step) in enumerate(steps, 1):
            lines.append(f"⏳ {label}…")
            if progress:
                await progress(lines)
            log.info("%s %d/%d : %s…", name, n, len(steps), label)
            step_started = time.monotonic()
            try:
                icon, text = await step(full)
            except Exception as exc:
                log.exception("%s : échec de « %s »", name, label)
                icon, text = WARN, f"échec ({exc})"
            lines[-1] = f"{icon} **{label}** : {text}"
            log.log(logging.WARNING if icon == WARN else logging.INFO, "%s %d/%d : %s %s : %s (%.0f s)",
                    name, n, len(steps), icon, label, text, time.monotonic() - step_started)
        minutes, seconds = divmod(int(time.monotonic() - started), 60)
        warnings = sum(1 for line in lines if line.startswith(WARN))
        log.info("%s terminée en %d min %02d s%s", name, minutes, seconds,
                 f", {warnings} étape(s) à vérifier" if warnings else "")
        try:
            self._stamp.write_text(str(int(time.time())))
        except OSError as exc:
            log.warning("Impossible de noter l'heure de la synchro : %s", exc)
        return lines

    # ============================================================ /admin sync

    @property
    def busy(self) -> bool:
        return self._lock.locked()

    async def run_full(self, progress: Progress | None = None) -> list[str] | None:
        """Synchro complète (page d'administration du site). None si une synchro est déjà en cours."""
        if self._lock.locked():
            return None
        async with self._lock:
            return await self._run_steps(full=True, progress=progress, name="Synchro complète (site)")

    def last_run(self) -> float | None:
        return self._last_run()

    async def run(self, interaction: discord.Interaction) -> None:
        if self._lock.locked():
            await interaction.response.send_message("⏳ Une synchro est déjà en cours.", ephemeral=True)
            return
        async with self._lock:
            await interaction.response.defer(ephemeral=True, thinking=True)
            started = time.monotonic()

            async def progress(lines: list[str]) -> None:
                await self._show(interaction, lines)

            lines = await self._run_steps(full=True, progress=progress, name="Synchro complète (/admin sync)")
            minutes, seconds = divmod(int(time.monotonic() - started), 60)
            await self._show(interaction, lines, done=f"Terminé en {minutes} min {seconds:02d} s.")

    async def _show(self, interaction: discord.Interaction, lines: list[str], done: str | None = None) -> None:
        embed = discord.Embed(
            title="🔄 Synchro complète" + (" terminée" if done else " en cours…"),
            description="\n".join(lines),
            color=0x2ECC71 if done else 0x3498DB,
        )
        if done:
            embed.set_footer(text=done)
        try:
            await interaction.edit_original_response(embed=embed)
        except discord.HTTPException:
            # Discord n'autorise plus la modification après 15 min : le bilan final part en MP.
            if done:
                try:
                    await interaction.user.send(embed=embed)
                except discord.HTTPException:
                    log.info("/admin sync : bilan non transmis (réponse expirée, MP fermés)")


async def setup(bot: WowPlannerBot) -> None:
    await bot.add_cog(SyncCog(bot))
