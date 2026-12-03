"""Journaux de combat : réception des fichiers envoyés par le client local, analyse, pages « Journaux de combat ».

- POST /api/addon/journaux : un fichier WoWCombatLog*.txt compressé en gzip (corps de la requête, lu en continu),
  avec en-têtes X-Sha256 (empreinte du fichier d'origine), X-File-Name, X-Raw-Size, X-File-Mtime, X-Tz-Offset
  (minutes à l'est d'UTC sur le PC du joueur). Jeton du client local, comme le reste de /api/addon/.
- GET /api/addon/journaux/etat?sha256=… : le site a-t-il déjà ce fichier (évite de le renvoyer).

Le fichier est gardé compressé dans DATA_DIR/combatlogs/AAAA-MM/ pendant RAW_RETENTION_DAYS (puis supprimé par la
synchro de nuit), et analysé une fois, dans un processus à part (combatlog.analyze) pour ne pas bloquer le bot et le
site. Seul le résultat est rangé en base et lu par les pages.

Un journal envoyé pendant qu'il s'écrit encore sera renvoyé plus complet : le nouvel envoi remplace l'ancien.
"""
from __future__ import annotations

import asyncio
import gzip
import logging
import os
import re
import sqlite3
import time
from concurrent.futures import Executor, ProcessPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from aiohttp import web

from . import combatlog
from .roles import LABELS as ROLE_LABELS
from .webui import CLASS_COLORS, esc

if TYPE_CHECKING:
    from .db import Database
    from .web import WebSite
    from .webaddon import AddonPages
    from .webmember import MemberPages

log = logging.getLogger(__name__)

RAW_RETENTION_DAYS = 90
MAX_UPLOAD = 300 * 1024 * 1024  # compressé ; un soir de raid en mode « tout le temps » reste bien en dessous
DAILY_QUOTA = 1024 * 1024 * 1024  # par joueur et par 24 h
FILE_NAME_RE = re.compile(r"^WoWCombatLog[\w .()-]{0,100}\.txt$", re.IGNORECASE)
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
KINDS = {"donjon": "Donjons", "raid": "Raids"}
WEEKDAYS = ("lun.", "mar.", "mer.", "jeu.", "ven.", "sam.", "dim.")
MONTHS = ("janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc.")

STYLE = """<style>
.runs { display:grid; grid-template-columns:repeat(auto-fill,minmax(300px,1fr)); gap:12px; }
a.run-card { display:block; color:inherit; text-decoration:none; padding:12px 16px 14px; }
a.run-card:hover { border-color:var(--accent); }
.run-card h2 { margin:2px 0 4px; font-size:17px; }
.run-card .when { color:var(--muted); font-size:13px; margin-bottom:8px; }
.run-card ul { list-style:none; margin:0; padding:0; columns:2; font-size:14px; }
.run-card li { padding:1px 0; break-inside:avoid; }
.run-card .bosses { margin-top:8px; font-size:13px; color:var(--muted); }
.kind { display:inline-block; font-size:11px; font-weight:700; text-transform:uppercase; letter-spacing:.04em;
  border:1px solid var(--line); border-radius:999px; padding:0 8px; color:var(--muted); }
.kind.raid { color:#ff8000; border-color:#ff8000; }
.role { color:var(--muted); font-size:12px; }
.filters a { border:1px solid var(--line); border-radius:999px; padding:3px 12px; color:var(--text); text-decoration:none; }
.filters a.active { border-color:var(--accent); color:var(--accent); font-weight:700; }
.win { color:#7fff7f; } .wipe { color:#ff7f7f; }
</style>"""


def _gzip_ok(path: Path) -> bool:
    with open(path, "rb") as fh:
        return fh.read(2) == b"\x1f\x8b"


class CombatPages:
    def __init__(self, site: WebSite, pages: MemberPages, addon: AddonPages):
        self.site = site
        self.pages = pages
        self.addon = addon
        # Processus d'analyse (un seul : les journaux sont analysés l'un après l'autre). Les tests le remplacent.
        self.executor: Executor | None = None
        self._tasks: set[asyncio.Task[None]] = set()

    def register(self, app: web.Application) -> None:
        router = app.router
        router.add_get("/api/addon/journaux/etat", self.api_state)
        router.add_post("/api/addon/journaux", self.api_upload)
        router.add_get("/journaux", self.list_page)
        router.add_get("/journaux/{run_id:\\d+}", self.run_page)
        app.on_startup.append(self._resume)
        app.on_cleanup.append(self._shutdown)

    @property
    def data_dir(self) -> Path | None:
        return getattr(self.site, "data_dir", None)

    # ============================================================ analyse

    async def _resume(self, app: web.Application) -> None:
        """Au démarrage : relance l'analyse des envois interrompus (site redémarré pendant une analyse)."""
        for row in self.site.db.combat_pending_uploads():
            self._schedule(int(row["id"]))

    async def _shutdown(self, app: web.Application) -> None:
        if isinstance(self.executor, ProcessPoolExecutor):
            self.executor.shutdown(wait=False, cancel_futures=True)

    def _schedule(self, upload_id: int) -> None:
        task = asyncio.create_task(self.analyze(upload_id))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def analyze(self, upload_id: int) -> None:
        db, data_dir = self.site.db, self.data_dir
        row = db.combat_upload(upload_id)
        if row is None or data_dir is None:
            return
        if self.executor is None:
            self.executor = ProcessPoolExecutor(max_workers=1)
        path = data_dir / row["path"]
        started = time.monotonic()
        try:
            result: dict[str, Any] = await asyncio.get_running_loop().run_in_executor(
                self.executor, combatlog.analyze, str(path), int(row["tz_offset"]), float(row["file_mtime"])
            )
        except (OSError, EOFError, gzip.BadGzipFile, ValueError) as exc:
            log.warning("Journal de combat %s illisible : %s", upload_id, exc)
            db.set_combat_upload_status(upload_id, "error", "fichier illisible (abîmé pendant l'envoi ?)")
            return
        except Exception:
            log.exception("Analyse du journal de combat %s impossible", upload_id)
            db.set_combat_upload_status(upload_id, "error", "analyse impossible (erreur du site)")
            return
        if result["sha256"] != row["sha256"]:
            db.set_combat_upload_status(upload_id, "error", "fichier incomplet ou abîmé pendant l'envoi")
            return
        now = int(time.time())
        runs = db.store_combat_analysis(upload_id, result, now)
        for old in db.combat_uploads_superseded(upload_id):
            self._delete_raw(old)
            db.delete_combat_upload(int(old["id"]), now)
        log.info("Journal de combat %s analysé en %.1f s : %d lignes, %d run(s) %s", upload_id,
                 time.monotonic() - started, result["lines"], len(result["runs"]), runs)

    def _delete_raw(self, row: sqlite3.Row) -> None:
        if self.data_dir is not None:
            (self.data_dir / row["path"]).unlink(missing_ok=True)

    # ============================================================ API du client

    async def api_state(self, request: web.Request) -> web.Response:
        owner = await self.addon._owner(request)
        if isinstance(owner, web.Response):
            return owner
        sha = request.query.get("sha256", "").lower()
        if not SHA_RE.match(sha):
            return self.addon._error(400, "Empreinte (sha256) invalide.")
        row = self.site.db.combat_upload_by_sha(sha)
        return web.json_response({"known": row is not None, "status": row["status"] if row else None})

    async def api_upload(self, request: web.Request) -> web.Response:
        owner = await self.addon._owner(request)
        if isinstance(owner, web.Response):
            return owner
        if self.data_dir is None:
            return self.addon._error(503, "Journaux de combat non disponibles sur ce serveur.")
        h = request.headers
        sha = h.get("X-Sha256", "").lower()
        name = os.path.basename(h.get("X-File-Name", ""))
        try:
            raw_size, mtime, tz = int(h.get("X-Raw-Size", "")), int(h.get("X-File-Mtime", "")), int(h.get("X-Tz-Offset", "0"))
        except ValueError:
            return self.addon._error(400, "En-têtes X-Raw-Size, X-File-Mtime ou X-Tz-Offset invalides.")
        if not SHA_RE.match(sha) or not FILE_NAME_RE.match(name) or raw_size <= 0 or not -900 <= tz <= 900:
            return self.addon._error(400, "Fichier refusé : seuls les journaux WoWCombatLog*.txt sont acceptés.")
        db = self.site.db
        if db.combat_upload_by_sha(sha):
            return web.json_response({"duplicate": True})
        length = request.content_length
        if length is not None and length > MAX_UPLOAD:
            return self.addon._error(413, f"Fichier trop gros (plus de {MAX_UPLOAD // 1024 // 1024} Mo compressé).")
        now = int(time.time())
        if db.combat_uploaded_bytes(owner, now - 86400) + (length or 0) > DAILY_QUOTA:
            return self.addon._error(429, "Trop de journaux envoyés en 24 h : la suite partira plus tard.")

        rel = Path("combatlogs") / datetime.fromtimestamp(now).strftime("%Y-%m") / f"{sha}.txt.gz"
        target = self.data_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_name(target.name + f".{os.getpid()}.part")
        size = 0
        try:
            with open(part, "wb") as fh:
                async for chunk in request.content.iter_chunked(1 << 20):
                    size += len(chunk)
                    if size > MAX_UPLOAD:
                        return self.addon._error(413, "Fichier trop gros.")
                    fh.write(chunk)
            if size == 0 or not _gzip_ok(part):
                return self.addon._error(400, "Le fichier doit être envoyé compressé (gzip).")
            os.replace(part, target)
        finally:
            part.unlink(missing_ok=True)
        try:
            upload_id = db.add_combat_upload(owner, sha, name, raw_size, size, rel.as_posix(), tz, mtime, now)
        except sqlite3.IntegrityError:  # le même fichier, envoyé au même moment par un autre membre
            return web.json_response({"duplicate": True})
        log.info("Journal de combat reçu de %s : %s (%.1f Mo compressé)", owner, name, size / 1e6)
        self._schedule(upload_id)
        return web.json_response({"ok": True, "id": upload_id})

    # ============================================================ pages

    def _when(self, ts: float) -> datetime:
        return datetime.fromtimestamp(ts, self.pages.tz)

    def _day(self, ts: float) -> str:
        d = self._when(ts)
        return f"{WEEKDAYS[d.weekday()]} {d.day} {MONTHS[d.month - 1]} {d.year}"

    @staticmethod
    def _duration(seconds: float) -> str:
        minutes = int(seconds // 60)
        return f"{minutes // 60} h {minutes % 60:02d}" if minutes >= 60 else f"{minutes} min {int(seconds % 60):02d} s"

    def _guild(self) -> dict[str, Any]:
        """Persos de la guilde par nom (en minuscules) : classe et rôle préféré des membres."""
        gid = self.site.guild_id()
        chars = self.site.db.guild_characters(gid) if gid else self.site.db.all_characters()
        return {c.name.lower(): c for c in chars}

    def _player(self, player: dict[str, Any], guild: dict[str, Any], with_role: bool = True) -> str:
        name = combatlog.player_name(player["name"])
        c = guild.get(name.lower())
        if c is None:
            return f'<span title="{esc(player["name"])} (hors guilde)">{esc(name)}</span>'
        role = (f' <span class="role">{esc(ROLE_LABELS.get(c.preferred_role, ""))}</span>'
                if with_role and c.preferred_role else "")
        return (f'<a href="/perso/{c.id}" style="color:{CLASS_COLORS.get(c.wow_class, "inherit")}">{esc(name)}</a>'
                f"{role}")

    @staticmethod
    def _bosses(run: dict[str, Any]) -> str:
        enc = run["encounters"]
        if not enc:
            return "Pas de boss enregistré"
        kills = {e["id"] for e in enc if e.get("success")}
        wipes = sum(1 for e in enc if e.get("success") is False)
        text = f"{len(kills)} boss vaincu(s)"
        return text + (f", {wipes} échec(s)" if wipes else "")

    def _my_uploads(self, user_id: int) -> str:
        rows = self.site.db.user_combat_uploads(user_id)
        if not rows:
            return ""
        states = {"pending": "⏳ en cours d'analyse", "done": "✅ analysé", "error": "⚠️ "}
        items = []
        for r in rows:
            state = states.get(r["status"], r["status"])
            if r["status"] == "error":
                state += esc(r["message"] or "erreur")
            elif r["status"] == "done":
                state += f" : {r['runs']} run(s)"
                if r["advanced"] == 0:
                    state += " · journal simple (active le journal avancé : /wp avance on)"
            items.append(f"<li><code>{esc(r['file_name'])}</code> ({r['stored_size'] / 1e6:.1f} Mo), envoyé le "
                         f"{self._when(r['uploaded_at']):%d/%m à %H:%M} : {state}</li>")
        return (f'<details class="card admin-sec"><summary>Mes derniers envois</summary><ul>{"".join(items)}</ul>'
                f'<p class="muted">Les fichiers bruts sont gardés {RAW_RETENTION_DAYS} jours, les runs restent.</p>'
                "</details>")

    async def list_page(self, request: web.Request) -> web.Response:
        kind = request.query.get("type")
        kind = kind if kind in KINDS else None
        runs = self.site.db.combat_runs(kind)
        guild = self._guild()
        chips = "".join(
            f'<a href="/journaux{f"?type={k}" if k else ""}" class="{"active" if k == kind else ""}">{label}</a>'
            for k, label in ((None, "Tous"), *KINDS.items())
        )
        cards = []
        for run in runs:
            players = "".join(f"<li>{self._player(p, guild)}</li>" for p in run["players"])
            cards.append(f"""<a class="card run-card" href="/journaux/{run['id']}">
<span class="kind {esc(run['kind'])}">{esc(run['kind'])}</span>
<h2>{esc(run['zone'])}</h2>
<div class="when">{self._day(run['start_ts'])} · {self._when(run['start_ts']):%H:%M} → {self._when(run['end_ts']):%H:%M}
({self._duration(run['end_ts'] - run['start_ts'])})</div>
<ul>{players}</ul>
<div class="bosses">{self._bosses(run)}</div></a>""")
        empty = """<section class="card admin-sec"><p>Aucun run pour l'instant.</p><ol>
<li>En jeu : <code>/wp reglages</code>, coche <b>Enregistrer le journal de combat</b> (seulement en donjon et en raid)
et <b>Journal de combat avancé</b>.</li>
<li>Dans le client WoW Planner : coche <b>Envoyer mes journaux de combat</b>.</li>
<li>Fais un donjon : le client envoie le journal quelques minutes après, et le run apparaît ici.</li></ol></section>"""
        user = self.pages._web_user()
        mine = self._my_uploads(user.id) if user is not None and user.id else ""
        body = f"""{STYLE}
<h1 class="title">⚔️ Journaux de combat</h1>
<p class="sub">Les runs de donjon et de raid enregistrés par les membres (journal de combat du jeu, envoyé par le client
WoW Planner). Un run enregistré par plusieurs membres du groupe n'apparaît qu'une fois.</p>
<nav class="filters">{chips}</nav>
{f'<div class="runs">{"".join(cards)}</div>' if cards else empty}
{mine}"""
        return self.pages._render(request, "Journaux de combat", "journaux", body)

    async def run_page(self, request: web.Request) -> web.Response:
        run = self.site.db.combat_run(int(request.match_info["run_id"]))
        if run is None:
            raise web.HTTPNotFound(text="Run introuvable (supprimé, ou adresse erronée).")
        guild = self._guild()
        rows = "".join(
            f"<tr><td>{self._player(p, guild, with_role=False)}</td><td>{self._role(p, guild)}</td>"
            "<td>—</td><td>—</td><td>—</td></tr>"
            for p in run["players"]
        )
        fights = []
        boss_time = 0.0
        for e in run["encounters"]:
            length = (e["end"] - e["start"]) if e.get("end") else None
            boss_time += length or 0
            outcome = ('<span class="win">vaincu</span>' if e.get("success")
                       else '<span class="wipe">échec</span>' if e.get("success") is False else "combat interrompu")
            fights.append(f"<tr><td>{self._when(e['start']):%H:%M:%S}</td><td><b>{esc(e['name'])}</b></td>"
                          f"<td>{outcome}</td><td>{self._duration(length) if length else '—'}</td></tr>")
        total = run["end_ts"] - run["start_ts"]
        fights_table = (
            '<div class="table-wrap"><table><thead><tr><th>Heure</th><th>Boss</th><th>Résultat</th><th>Durée</th>'
            f'</tr></thead><tbody>{"".join(fights)}</tbody></table></div>'
            f'<p class="muted">Temps en combat de boss : {self._duration(boss_time)} · le reste (trash, '
            f"déplacements) : {self._duration(max(0.0, total - boss_time))}.</p>"
            if fights else '<p class="muted">Aucun combat de boss dans ce run.</p>'
        )
        body = f"""{STYLE}
<p><a href="/journaux">← Journaux de combat</a></p>
<span class="kind {esc(run['kind'])}">{esc(run['kind'])}</span>
<h1 class="title">{esc(run['zone'])}</h1>
<p class="sub">{self._day(run['start_ts'])}, de {self._when(run['start_ts']):%H:%M} à {self._when(run['end_ts']):%H:%M}
({self._duration(total)}) · {len(run['uploaders'])} enregistrement(s) fusionné(s).</p>
<section class="card admin-sec"><h2>Participants</h2>
<div class="table-wrap"><table><thead><tr><th>Perso</th><th>Rôle</th><th>Niveau d'objet</th><th>DPS</th><th>HPS</th></tr>
</thead><tbody>{rows}</tbody></table></div>
<p class="muted">Dégâts, soins, niveau d'objet et talents : en préparation (la lecture des montants sera calibrée sur un
vrai journal de WoW Forever).</p></section>
<section class="card admin-sec"><h2>Combats de boss</h2>{fights_table}</section>"""
        return self.pages._render(request, run["zone"], "journaux", body)

    @staticmethod
    def _role(player: dict[str, Any], guild: dict[str, Any]) -> str:
        c = guild.get(combatlog.player_name(player["name"]).lower())
        return esc(ROLE_LABELS.get(c.preferred_role, "")) if c is not None and c.preferred_role else "—"


# ================================================================ rétention (synchro de nuit)


def purge_raw(db: Database, data_dir: Path, now: int | None = None) -> tuple[int, int]:
    """Supprime les fichiers bruts de plus de RAW_RETENTION_DAYS jours (les runs restent). Renvoie (fichiers, octets
    libérés)."""
    now = int(time.time()) if now is None else now
    count = freed = 0
    for row in db.combat_raw_expired(now - RAW_RETENTION_DAYS * 86400):
        freed += int(row["stored_size"])
        (data_dir / row["path"]).unlink(missing_ok=True)
        db.mark_combat_raw_deleted(int(row["id"]), now)
        count += 1
    return count, freed
