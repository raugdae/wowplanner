"""Journaux de combat : réception des fichiers envoyés par le client local, analyse, pages « Journaux de combat ».

- POST /api/addon/journaux : un fichier WoWCombatLog*.txt compressé en gzip (corps de la requête, lu en continu),
  avec en-têtes X-Sha256 (empreinte du fichier d'origine), X-File-Name, X-Raw-Size, X-File-Mtime, X-Tz-Offset
  (minutes à l'est d'UTC sur le PC du joueur). Jeton du client local, comme le reste de /api/addon/.
- GET /api/addon/journaux/etat?sha256=… : le site a-t-il déjà ce fichier (évite de le renvoyer).

Le fichier est gardé compressé dans DATA_DIR/combatlogs/AAAA-MM/ pendant RAW_RETENTION_DAYS (puis supprimé par la
synchro de nuit), et analysé une fois, dans un processus à part (combatlog.analyze) pour ne pas bloquer le bot et le
site. Seul le résultat est rangé en base et lu par les pages.

Un journal envoyé pendant qu'il s'écrit encore sera renvoyé plus complet : le nouvel envoi remplace l'ancien.

Détails d'un run (colonne combat_runs.details, remplie par l'analyse des montants ; sans eux, la page montre seulement
les participants et les boss) :
    {"segments": [{"key": "s1", "kind": "trash" | "boss", "name": "…", "start": ts, "end": ts, "success": bool|None}],
     "players": {guid: {"class": "mage", "spec": "Givre", "ilvl": 34, "points": [0, 5, 26], "role": "dps"}},
     "damage":  {clé de section: {guid: [[id du sort, nom, montant, coups, critiques], …]}},
     "healing": {même forme},
     "deaths":  [{"guid": …, "ts": …, "by": "nom de la source"}]}
Le sort 0 est l'attaque au corps à corps. La durée d'une sélection est la somme des durées de ses sections (temps
en combat) : DPS et HPS sont calculés dessus.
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
from urllib.parse import quote

from aiohttp import web

from . import __version__, combatlog
from .recipes import normalize
from .roles import LABELS as ROLE_LABELS
from .gamedata import TALENT_TREES, class_label
from .combatview import (
    CAST_TIMELINE_SCRIPT,
    SPELL_TIP_SCRIPT,
    SPELL_TIP_STYLE,
    CAST_TIMELINE_STYLE,
    TIMELINE_STYLE,
    cast_timeline_html,
    SPELL_SIDES,
    spell_icon_html,
    spell_facts,
    spell_side,
    spell_tips_json,
    timeline_svg,
)
from .webauction import item_icon
from .webcharacter import talent_tree_html
from .gameicons import weapon_icons
from .webreplay import MAPS_DIR, REPLAY_SCRIPT, REPLAY_STYLE, replay_data, replay_panel
from .webui import CLASS_COLORS, PAGE_TABS_SCRIPT, QUALITY_COLORS, esc, page_tabs

# Emplacements de COMBATANT_INFO (ordre du jeu, à partir de 0).
GEAR_SLOTS = {0: "Tête", 1: "Cou", 2: "Épaules", 3: "Chemise", 4: "Torse", 5: "Taille", 6: "Jambes", 7: "Pieds",
              8: "Poignets", 9: "Mains", 10: "Doigt", 11: "Doigt", 12: "Bijou", 13: "Bijou", 14: "Dos",
              15: "Main droite", 16: "Main gauche", 17: "À distance", 18: "Tabard"}
STAT_LABELS = (("str", "Force"), ("agi", "Agilité"), ("sta", "Endurance"), ("int", "Intelligence"),
               ("spi", "Esprit"), ("armor", "Armure"))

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

# Icônes de rôle du jeu (recherche de groupe : bouclier sur fond bleu, croix blanche sur fond vert, épée sur fond
# rouge), réduites à 48 px dans static/roles/ et servies par le site.
ROLES_DIR = Path(__file__).parent / "static" / "roles"
ROLE_ICONS = {role: f"/static/roles/{role}.png" for role in ("tank", "heal", "dps")}


# Icônes de classe du jeu (servies par Blizzard).
CLASS_ICONS = {
    k: f"https://render.worldofwarcraft.com/eu/icons/56/classicon_{v}.jpg" for k, v in {
        "guerrier": "warrior", "paladin": "paladin", "chasseur": "hunter", "voleur": "rogue", "pretre": "priest",
        "chaman": "shaman", "mage": "mage", "demoniste": "warlock", "druide": "druid"}.items()
}


def class_icon(wow_class: str | None) -> str:
    """Icône de la classe, son nom en bulle ; rien si la classe est inconnue."""
    if wow_class not in CLASS_ICONS:
        return ""
    label = esc(class_label(wow_class))
    return (f'<img class="cicon" src="{CLASS_ICONS[wow_class]}" alt="{label}" title="{label}" loading="lazy" '
            'width="18" height="18">')


def level_tag(level: int | None) -> str:
    """Petit niveau à côté du nom (relevé dans l'armurerie juste après le run) ; rien s'il est inconnu."""
    if not isinstance(level, int) or level <= 0:
        return ""
    return f' <small class="plvl" title="Niveau au moment du run">{level}</small>'


def role_icon(role: str | None, label: bool = False) -> str:
    """Icône du rôle (tank, heal, DPS), nom du rôle en bulle ; avec label=True, le nom écrit à côté."""
    text = ROLE_LABELS.get(role or "", "")
    if role not in ROLE_ICONS:
        return '<span class="ricon none" title="Rôle inconnu">?</span>' + (" —" if label else "")
    img = (f'<img class="ricon {role}" src="{ROLE_ICONS[role]}?v={__version__}" alt="{esc(text)}" title="{esc(text)}" '
           'width="18" height="18">')
    return f'<span class="rlabel">{img}{esc(text)}</span>' if label else img


STYLE = """<style>
.runs { display:grid; grid-template-columns:repeat(auto-fill,minmax(290px,1fr)); gap:14px; align-items:start; }
a.card.run-card { display:flex; flex-direction:column; gap:6px; color:var(--text); text-decoration:none;
  padding:12px 16px 14px; border-top:3px solid var(--accent); transition:border-color .15s, transform .15s; }
a.card.run-card.raid { border-top-color:#ff8000; }
a.card.run-card:hover { border-color:var(--accent); transform:translateY(-2px); }
.run-card .rc-top { display:flex; justify-content:space-between; align-items:center; color:var(--muted); font-size:13px; }
.run-card h2 { margin:0; font-size:18px; color:var(--text); }
.run-card .when { color:var(--muted); font-size:13px; }
.run-card .rc-players { list-style:none; margin:4px 0 0; padding:8px 0 0; border-top:1px solid var(--line);
  display:grid; grid-template-columns:1fr 1fr; gap:3px 12px; font-size:14px; }
.run-card .rc-players li { display:flex; align-items:center; gap:6px; min-width:0; white-space:nowrap; overflow:hidden;
  text-overflow:ellipsis; }
.rtag { flex:none; font-size:10px; font-weight:700; text-transform:uppercase; border-radius:4px; padding:1px 4px;
  width:34px; text-align:center; background:var(--panel2); color:var(--muted); }
.rtag.tank { color:#8fb3ff; } .rtag.heal { color:#7fff7f; } .rtag.dps { color:#ff9f7f; }
.ricon { flex:none; display:inline-block; width:18px; height:18px; vertical-align:-4px; }
.ricon.none { text-align:center; font-size:11px; line-height:16px; color:var(--muted); border:1px solid var(--line);
  border-radius:50%; box-sizing:border-box; }
.rlabel { display:inline-flex; align-items:center; gap:6px; }
.meter .who { display:flex; align-items:center; gap:6px; min-width:0; }
.run-card .rc-foot { display:flex; align-items:center; gap:8px; margin-top:4px; font-size:13px; color:var(--muted); }
.prog { flex:1; height:6px; border-radius:3px; background:var(--panel2); overflow:hidden; }
.prog i { display:block; height:100%; background:var(--accent); border-radius:3px; }
.phead { margin:0 0 12px; } .phead h2 { margin:0 0 2px; font-size:26px; }
.run-title { margin:4px 0 0; font-size:18px; }
.spells table { margin:4px 0 10px 36px; width:calc(100% - 36px); font-size:13px; }
.spells.wide table { margin:0; width:100%; font-size:14px; }
.spells td, .spells th { padding:4px 8px; }
.up { display:inline-block; width:60px; height:6px; border-radius:3px; background:var(--panel2); margin-right:8px;
  overflow:hidden; vertical-align:middle; } .up i { display:block; height:100%; background:var(--accent); }
.kpi b + small { display:block; margin-top:2px; }
.slabel { display:inline-flex; align-items:center; gap:6px; } .slabel .sicon { width:18px; height:18px; }
.kind { display:inline-block; font-size:11px; font-weight:700; text-transform:uppercase; letter-spacing:.04em;
  border:1px solid var(--line); border-radius:999px; padding:0 8px; color:var(--muted); }
.kind.raid { color:#ff8000; border-color:#ff8000; }
.role { color:var(--muted); font-size:12px; }
.filters a { border:1px solid var(--line); border-radius:999px; padding:3px 12px; color:var(--text); text-decoration:none; }
.filters a.active { border-color:var(--accent); color:var(--accent); font-weight:700; }
.win { color:#7fff7f; } .wipe { color:#ff7f7f; }
tr.sgroup th { background:var(--panel); color:var(--muted); text-transform:uppercase; font-size:11px;
  letter-spacing:.05em; border-top:1px solid var(--line); } tr.sgroup th small { text-transform:none; margin-left:6px; }
.wipe-row { margin:4px 0; } .wipe-row > b { color:#ff4d4d; } .wipe-row ul { margin:2px 0 6px; }
.sections { display:flex; flex-wrap:wrap; gap:6px; margin:6px 0 14px; }
.sections a { border:1px solid var(--line); border-radius:8px; padding:4px 10px; color:var(--text); text-decoration:none;
  font-size:14px; background:var(--panel); }
.sections a.active { border-color:var(--accent); color:var(--accent); font-weight:700; }
.sections a[data-kind="trash"] { color:var(--muted); border-style:dashed; }
.sections a[data-kind="trash"].active { color:var(--accent); border-style:solid; }
.sections a small { margin-left:4px; padding:0 5px; background:var(--panel2); color:var(--muted); font-size:11px; }
.sections .sep { width:1px; background:var(--line); margin:0 4px; }
.kpis { display:flex; flex-wrap:wrap; gap:10px; margin:0 0 14px; }
.kpi { background:var(--panel); border:1px solid var(--line); border-radius:10px; padding:8px 14px; min-width:120px; }
.kpi b { display:block; font-size:20px; } .kpi small { color:var(--muted); }
td.num, th.num { text-align:right; white-space:nowrap; font-variant-numeric:tabular-nums; }
.pname { position:relative; display:inline-block; cursor:help; font-weight:600; }
.pcard { display:none; position:absolute; left:0; top:100%; z-index:20; width:250px; margin-top:4px;
  background:var(--panel2); border:1px solid var(--accent); border-radius:10px; padding:10px 12px;
  box-shadow:0 8px 24px rgba(0,0,0,.45); font-weight:400; color:var(--text); }
.pname:hover .pcard, .pname:focus-within .pcard { display:block; }
.pcard .tree { display:grid; grid-template-columns:1fr auto; gap:2px 10px; margin:6px 0; font-size:13px; }
.pcard .tree .top { color:var(--accent); font-weight:700; }
.meter { margin:0; border-bottom:1px solid var(--line); }
.meter summary { display:grid; grid-template-columns:26px minmax(110px,190px) 1fr 92px 70px 52px; gap:10px;
  align-items:center; padding:6px 4px; cursor:pointer; list-style:none; }
.meter summary::-webkit-details-marker { display:none; }
.meter summary:hover { background:var(--panel); }
.meter .rank { color:var(--muted); text-align:right; }
.meter .bar { height:16px; border-radius:4px; background:var(--panel); overflow:hidden; }
.meter .bar i { display:block; height:100%; border-radius:4px; opacity:.85; }
.meter .val { text-align:right; font-variant-numeric:tabular-nums; }
.meter .ps { text-align:right; color:var(--muted); font-variant-numeric:tabular-nums; }
.cicon { width:18px; height:18px; vertical-align:-4px; margin-right:5px; border:1px solid rgba(0,0,0,.5); }
.plvl { color:var(--muted); font-size:11px; font-variant-numeric:tabular-nums; margin-left:4px; }
.phead h2 .cicon { width:26px; height:26px; vertical-align:-5px; margin-right:8px; }
.group-wrap { overflow:visible; }  /* la bulle d'un joueur dépasse du tableau */
.gear-log { display:grid; grid-template-columns:minmax(0,1fr) 260px; gap:16px; align-items:start; }
.gear-log .ah-name { gap:8px; } .gear-log .ah-icon { width:24px; height:24px; }
@media (max-width:760px) { .gear-log { grid-template-columns:1fr; } }
.combat .tree, .combat .tal, .combat .statbox { border-radius:0; }
.demo-banner { background:#5f07b6; color:#fff; border-radius:8px; padding:6px 12px; margin:0 0 12px; font-size:14px; }
.spells table { background:var(--panel); border:1px solid var(--line); border-collapse:collapse; }
/* Pages des journaux : design carré, sans coins arrondis. */
.combat .tabs button, .combat .table-wrap, .combat .card, .combat .rtag, .combat .prog, .combat .prog i,
.combat .up, .combat .kpi, .combat .sections a, .combat .filters a, .combat .kind, .combat .pcard,
.combat .demo-banner, .combat .meter .bar, .combat .meter .bar i, .combat .sicon, .combat button { border-radius:0; }
</style>"""


CLASS_NAMES = {k: class_label(k) for k in TALENT_TREES}


# Changer de section garde l'onglet ouvert (Dégâts, Soins…), noté dans l'adresse (#soins).
KEEP_TAB_SCRIPT = """<script>
document.querySelectorAll(".sections a").forEach(a => a.addEventListener("click", () => {
  a.href = a.href.split("#")[0] + location.hash;
}));
</script>"""


def _n(value: float) -> str:
    """12345.6 → « 12 346 » (espace fine insécable entre les milliers)."""
    return f"{round(value):,}".replace(",", "\u202f")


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
        router.add_get("/journaux/{run_id:\\d+}/joueur/{guid}", self.player_page)
        router.add_get("/journaux/{run_id:\\d+}/carte.json", self.map_data)
        router.add_get("/static/roles/{name}", self.role_image)
        router.add_get("/static/maps/{name}", self.map_image)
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
        if runs:
            self._fetch_players()

    def _fetch_players(self) -> None:
        """Fiches de l'armurerie des joueurs des runs (classe, spé, niveau d'objet), lues en arrière-plan par le bot."""
        armory = getattr(getattr(self.site, "actions", None), "armory", None)
        if armory is None or not hasattr(armory, "fetch_combat_players"):
            return
        task = asyncio.create_task(armory.fetch_combat_players())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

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

    @staticmethod
    def _source(p: dict[str, Any]) -> str:
        return ('<p class="sub">Lus dans le journal de combat, au début du dernier combat de boss : ce que le joueur '
                'avait vraiment à ce moment-là.</p>' if p.get("nodes") or p.get("gear") else
                '<p class="sub">Lus dans l\'armurerie Blizzard (le journal ne les donne qu\'avec un combat de boss et '
                'le journal avancé) : l\'état du perso à sa dernière déconnexion.</p>')

    def _talents_html(self, p: dict[str, Any], wow_class: str) -> str:
        """Les trois arbres de talents du joueur, dessinés comme sur la fiche d'un perso."""
        trees = self.site.db.talent_trees(wow_class) if wow_class else []
        ranks = p.get("ranks") or {}
        if not trees or not ranks:
            return ('<p class="muted">Talents inconnus : ni le journal (combat de boss avec le journal avancé) ni '
                    'l\'armurerie ne les ont donnés.</p>')
        points = p.get("points") or [0] * len(trees)
        body = "".join(talent_tree_html(t, {int(k): (v, None) for k, v in ranks.items()}, n)
                       for t, n in zip(trees, points))
        return f'{self._source(p)}<div class="talents"><div class="trees">{body}</div></div>'

    def _gear_html(self, p: dict[str, Any]) -> str:
        """Équipement porté (objet et niveau d'objet par emplacement) et caractéristiques, d'après le journal."""
        gear = p.get("gear") or []
        stats = p.get("stats") or {}
        if not gear and not stats:
            return ('<p class="muted">Équipement inconnu : le journal le donne au début d\'un combat de boss, avec le '
                    'journal de combat avancé.</p>')
        items = self.site.db.ah_items_map({g[1] for g in gear})
        rows = []
        for slot, item_id, ilvl in sorted(gear, key=lambda g: g[0]):
            row = items.get(item_id)
            name = row["name"] if row is not None else f"Objet n° {item_id}"
            color = QUALITY_COLORS.get(row["quality"] or "", "inherit") if row is not None else "inherit"
            icon = item_icon(row) if row is not None else '<span class="ah-icon none"></span>'
            rows.append(f'<tr><td class="muted">{esc(GEAR_SLOTS.get(slot, "?"))}</td><td><a class="ah-name" '
                        f'href="/hdv/objet/{item_id}" data-item="{item_id}">{icon}<span style="color:{color}">'
                        f'{esc(name)}</span></a></td><td class="num">{ilvl}</td></tr>')
        stat_rows = "".join(f'<div class="srow"><span>{label}</span><b>{_n(stats[key])}</b></div>'
                            for key, label in STAT_LABELS if stats.get(key))
        return (f'{self._source(p)}<div class="gear-log">'
                + (f'<div class="table-wrap"><table><thead><tr><th>Emplacement</th><th>Objet</th>'
                   f'<th class="num">Niv. d\'objet</th></tr></thead><tbody>{"".join(rows)}</tbody></table></div>'
                   if rows else "")
                + (f'<div class="statbox"><h3>Caractéristiques</h3>{stat_rows}'
                   f'<small class="muted">Niveau d\'objet moyen : <b>{p.get("ilvl") or "—"}</b></small></div>'
                   if stat_rows else "")
                + "</div>")

    def _with_talents(self, runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Fiches des joueurs complétées par leurs talents (classe, spé, points, rangs), voir player_talents."""
        trees = self.site.db.talent_trees() if runs else []
        for run in runs:
            details = run.get("details")
            if not details:
                continue
            players = details.setdefault("players", {})
            for p in run["players"]:
                info = player_talents(players.get(p["guid"]) or {}, trees)
                if not info.get("role"):
                    role = infer_role(info, p["guid"], details)
                    if role:
                        info["role"] = role
                players[p["guid"]] = info
        return runs

    def _run(self, run_id: int) -> dict[str, Any] | None:
        run = self.site.db.combat_run(run_id)
        return self._with_talents([run])[0] if run else None

    def _guild(self) -> dict[str, Any]:
        """Persos de la guilde par nom (en minuscules) : classe et rôle préféré des membres."""
        gid = self.site.guild_id()
        chars = self.site.db.guild_characters(gid) if gid else self.site.db.all_characters()
        return {c.name.lower(): c for c in chars}

    def _player(self, player: dict[str, Any], guild: dict[str, Any], with_role: bool = True, link: bool = True) -> str:
        name = combatlog.player_name(player["name"])
        c = guild.get(name.lower())
        if c is None:
            return f'<span title="{esc(player["name"])} (hors guilde)">{esc(name)}</span>'
        role = (f' <span class="role">{esc(ROLE_LABELS.get(c.preferred_role, ""))}</span>'
                if with_role and c.preferred_role else "")
        color = CLASS_COLORS.get(c.wow_class, "inherit")
        if not link:  # dans une carte, déjà un lien : pas de lien dans le lien (le navigateur casserait la carte)
            return f'<span class="member" style="color:{color}">{esc(name)}</span>{role}'
        return f'<a href="/perso/{c.id}" style="color:{color}">{esc(name)}</a>{role}'

    def _card(self, run: dict[str, Any], guild: dict[str, Any]) -> str:
        """Carte d'un run. Toute la carte est un lien : rien de cliquable dedans (un lien dans un lien casse la page)."""
        info = (run.get("details") or {}).get("players") or {}
        order = {"tank": 0, "heal": 1, "dps": 2}
        people = []
        for p in run["players"]:
            name = combatlog.player_name(p["name"])
            c = guild.get(name.lower())
            role = (info.get(p["guid"]) or {}).get("role") or (c.preferred_role if c else None)
            wow_class = (info.get(p["guid"]) or {}).get("class") or (c.wow_class if c else "")
            level = (info.get(p["guid"]) or {}).get("level")
            people.append((order.get(role, 3), name.lower(), name, role, wow_class, c is not None, level))
        players = "".join(
            f'<li>{role_icon(role)}{class_icon(wow_class)}'
            f'<span style="color:{CLASS_COLORS.get(wow_class, "inherit")}">{esc(name)}</span>'
            f'{level_tag(level)}{"" if member else " <small class=muted>(hors guilde)</small>"}</li>'
            for _, _, name, role, wow_class, member, level in sorted(people)
        )
        enc = run["encounters"]
        names = {e["name"] for e in enc}
        kills = len({e["name"] for e in enc if e.get("success")})
        wipes = sum(1 for e in enc if e.get("success") is False)
        progress = (f'<span class="prog"><i style="width:{kills / len(names):.0%}"></i></span>'
                    f"<span>{kills}/{len(names)} boss{f' · {wipes} échec(s)' if wipes else ''}</span>"
                    if names else '<span class="muted">Pas de boss enregistré</span>')
        start, end = self._when(run["start_ts"]), self._when(run["end_ts"])
        return f"""<a class="card run-card {esc(run['kind'])}" href="/journaux/{run['id']}">
<div class="rc-top"><span class="kind {esc(run['kind'])}">{esc(run['kind'])}</span><span>{self._day(run['start_ts'])}</span></div>
<h2>{esc(run['zone'])}</h2>
<div class="when">{start:%H:%M} → {end:%H:%M} · {self._duration(run['end_ts'] - run['start_ts'])}</div>
<ul class="rc-players">{players}</ul>
<div class="rc-foot">{progress}</div></a>"""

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
        runs = self._with_talents(self.site.db.combat_runs(kind))
        guild = self._guild()
        chips = "".join(
            f'<a href="/journaux{f"?type={k}" if k else ""}" class="{"active" if k == kind else ""}">{label}</a>'
            for k, label in ((None, "Tous"), *KINDS.items())
        )
        cards = [self._card(run, guild) for run in runs]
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
        return self.pages._render(request, "Journaux de combat", "journaux", f'<div class="combat">{body}</div>')

    async def run_page(self, request: web.Request) -> web.Response:
        run = self._run(int(request.match_info["run_id"]))
        if run is None:
            raise web.HTTPNotFound(text="Run introuvable (supprimé, ou adresse erronée).")
        if run.get("details"):
            return self._details_page(request, run)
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
<p class="muted">Pas de dégâts ni de soins pour ce run : il a été analysé avant leur lecture, et son journal n'est
plus sur le site (gardé 90 jours).</p></section>
<section class="card admin-sec"><h2>Combats de boss</h2>{fights_table}</section>"""
        return self.pages._render(request, run["zone"], "journaux", f'<div class="combat">{body}</div>')

    async def role_image(self, request: web.Request) -> web.StreamResponse:
        name = request.match_info["name"]
        if not name.endswith(".png") or name.removesuffix(".png") not in ROLE_ICONS:
            raise web.HTTPNotFound()
        return web.FileResponse(ROLES_DIR / name, headers={"Content-Type": "image/png",
                                                           "Cache-Control": "public, max-age=31536000, immutable"})

    async def map_image(self, request: web.Request) -> web.StreamResponse:
        """Plan d'un donjon (tools/dungeon_maps.py) ; WebP donné explicitement (voir webhelp.image)."""
        name = request.match_info["name"]
        if not name.endswith(".webp") or not name.removesuffix(".webp").isdigit():
            raise web.HTTPNotFound()
        path = MAPS_DIR / name
        if not path.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(path, headers={"Content-Type": "image/webp",
                                               "Cache-Control": "public, max-age=604800"})

    async def map_data(self, request: web.Request) -> web.Response:
        """Positions du run pour l'onglet Carte (chargées à l'ouverture de l'onglet : elles sont lourdes)."""
        run_id = int(request.match_info["run_id"])
        run = self._run(run_id)
        if run is None or not run.get("details"):
            raise web.HTTPNotFound(text="Run introuvable.")
        db = self.site.db
        tracks = db.combat_run_tracks(run_id)
        others = [t for t in db.combat_instance_tracks(int(run["instance_id"])) if t.get("t0") != (tracks or {}).get("t0")]
        sel, guild = Selection(run, "tout"), self._guild()
        colors = {g: self._color(sel, g, guild) for g in sel.names}
        roles = {g: sel.info(g).get("role") for g in sel.names}
        icons = db.spell_icons({int(k) for k in sel.details.get("spell_info") or {}})
        weapons = {g: weapon_icons(sel.info(g)) for g in sel.names}
        return web.json_response(replay_data(run, tracks, others, colors, roles, icons, weapons),
                                 headers={"Cache-Control": "private, max-age=300"})

    # ------------------------------------------------------------ détail : dégâts et soins

    def _details_page(self, request: web.Request, run: dict[str, Any]) -> web.Response:
        sel = Selection(run, request.query.get("section", "tout"))
        guild, names = self._guild(), sel.names
        damage, healing = sel.spells("damage"), sel.spells("healing")
        group_dmg = sum(spell_sum(v) for v in damage.values())
        group_heal = sum(spell_sum(v) for v in healing.values())
        spell_info = sel.details.get("spell_info") or {}
        icons = self.site.db.spell_icons({int(k) for k in spell_info})
        tips = self._spell_tips(sel, {int(k) for k in spell_info})

        def meter(data: dict[str, dict[int, list[Any]]], unit: str) -> str:
            ranked = sorted(((spell_sum(spells), guid, spells) for guid, spells in data.items()), reverse=True)
            if not ranked or ranked[0][0] <= 0:
                return '<p class="muted">Rien dans cette sélection.</p>'
            best, total = ranked[0][0], sum(r[0] for r in ranked)
            rows = []
            for rank, (amount, guid, spells) in enumerate(ranked, 1):
                rows.append(f"""<details class="meter"><summary><span class="rank">{rank}</span>
<span class="who">{role_icon(sel.info(guid).get("role"))}{self._name(run, sel, guid, guild)}</span>
<span class="bar"><i style="width:{amount / best:.1%};background:{self._color(sel, guid, guild)}"></i></span>
<span class="val">{_n(amount)}</span><span class="ps">{_n(amount / sel.seconds)} {unit}</span>
<span class="ps">{amount / total:.0%}</span></summary>{spell_table(spells, amount, False, {**icons, **weapon_icons(sel.info(guid))}, spell_info)}</details>""")
            return "".join(rows)

        order = {"tank": 0, "heal": 1, "dps": 2}
        guids = sorted(names, key=lambda g: (order.get(sel.info(g).get("role"), 3), -spell_sum(damage.get(g, {}))))
        died: dict[str, int] = {}
        for d in sel.deaths:
            died[d["guid"]] = died.get(d["guid"], 0) + 1
        header = "".join(
            f"<tr><td>{self._name(run, sel, g, guild)}</td><td>{role_icon(sel.info(g).get('role'), True)}</td>"
            f'<td class="num">{sel.info(g).get("level") or "—"}</td>'
            f'<td class="num">{sel.info(g).get("ilvl") or "—"}</td>'
            f'<td class="num">{_n(spell_sum(damage.get(g, {})) / sel.seconds)}</td>'
            f'<td class="num">{_n(spell_sum(healing.get(g, {})) / sel.seconds)}</td>'
            f'<td class="num">{died.get(g, "")}</td></tr>'
            for g in guids
        )
        in_wipe = {id(d) for w in sel.party_wipes for d in w["deaths"]}
        deaths = [(d["ts"], combatlog.player_name(names.get(d["guid"], "?"))) for d in sel.deaths if id(d) not in in_wipe]
        wipes = [(w["ts"], [combatlog.player_name(names.get(d["guid"], "?")) for d in w["deaths"]])
                 for w in sel.party_wipes]
        who = {g: (combatlog.player_name(names[g]), self._color(sel, g, guild)) for g in names}
        fights = "".join(
            f"<tr><td>{self._when(s['start']):%H:%M:%S}</td><td><a href=\"{sel.href(run, s['key'])}\">"
            f"<b>{esc(s['name'])}</b></a></td><td>{'<span class=win>vaincu</span>' if s.get('success') else '<span class=wipe>échec</span>'}</td>"
            f"<td class=\"num\">{self._duration(s['end'] - s['start'])}</td></tr>"
            for s in sel.bosses
        ) or '<tr><td colspan="4" class="muted">Aucun combat de boss.</td></tr>'
        def death_li(d: dict[str, Any]) -> str:
            return (f"<li>{self._when(d['ts']):%H:%M:%S} · {self._name(run, sel, d['guid'], guild)} tué(e) par "
                    f"{esc(d.get('by') or '?')}</li>")

        entries = [(d["ts"], death_li(d)) for d in sel.deaths if id(d) not in in_wipe]
        entries += [(w["ts"], f'<li class="wipe-row"><b>☠ Wipe</b> à {self._when(w["ts"]):%H:%M:%S} sur '
                              f'{esc(w["segment"]["name"])} : plus personne en vie ({len(w["deaths"])} morts)'
                              f'<ul>{"".join(death_li(d) for d in w["deaths"])}</ul></li>')
                    for w in sel.party_wipes]
        death_rows = "".join(html for _, html in sorted(entries, key=lambda e: e[0]))
        tabs = [
            ("degats", "⚔️ Dégâts", sel.timeline("damage", "DPS", deaths, players=who, wipes=wipes) + meter(damage, "DPS")),
            ("soins", "✚ Soins", sel.timeline("healing", "HPS", deaths, players=who, wipes=wipes) + meter(healing, "HPS")),
            ("boss", f"Combats de boss ({len(sel.bosses)})",
             '<div class="table-wrap"><table><thead><tr><th>Heure</th><th>Boss</th><th>Résultat</th>'
             f'<th class="num">Durée</th></tr></thead><tbody>{fights}</tbody></table></div>'),
            ("morts", f"Morts ({len(sel.deaths)})", f"<ul>{death_rows}</ul>" if death_rows
             else '<p class="muted">Personne n\'est mort dans cette sélection. 🎉</p>'),
            ("carte", "🗺️ Carte", replay_panel(f"/journaux/{run['id']}/carte.json",
                                               sel.chosen[0]["start"] if sel.wanted != "tout" and sel.chosen else None)),
        ]
        body = f"""{self._head(run, sel)}
<div class="kpis"><div class="kpi"><small>Temps en combat</small><b>{self._duration(sel.seconds)}</b></div>
<div class="kpi"><small>DPS du groupe</small><b>{_n(group_dmg / sel.seconds)}</b></div>
<div class="kpi"><small>HPS du groupe</small><b>{_n(group_heal / sel.seconds)}</b></div>
<div class="kpi"><small>Boss vaincus</small><b>{sel.kills} / {len(sel.boss_names)}</b>{f"<small>{sel.wipes} échec(s)</small>" if sel.wipes else ""}</div>
<div class="kpi"><small>Morts</small><b>{len(sel.deaths)}</b>{f"<small>dont {len(sel.party_wipes)} wipe(s)</small>" if sel.party_wipes else ""}</div></div>
<section class="card admin-sec"><h2>Le groupe</h2>
<div class="table-wrap group-wrap"><table><thead><tr><th>Perso</th><th>Rôle</th><th class="num">Niveau</th>
<th class="num">Niveau d'objet</th>
<th class="num">DPS</th><th class="num">HPS</th><th class="num">Morts</th></tr></thead><tbody>{header}</tbody></table></div>
<p class="muted">Survole un nom pour sa spé et ses talents, clique dessus pour tout son combat. Clique sur une ligne des
dégâts ou des soins pour le détail par sort.</p></section>
{page_tabs(tabs, "Détail du run", "degats")}"""
        return self.pages._render(request, run["zone"], "journaux",
                                  f'{CAST_TIMELINE_STYLE}{SPELL_TIP_STYLE}{REPLAY_STYLE}<div class="combat">{body}</div>{tips}',
                                  PAGE_TABS_SCRIPT + KEEP_TAB_SCRIPT + SPELL_TIP_SCRIPT + REPLAY_SCRIPT)

    async def player_page(self, request: web.Request) -> web.Response:
        run = self._run(int(request.match_info["run_id"]))
        guid = request.match_info["guid"]
        if run is None or not run.get("details") or guid not in {p["guid"] for p in run["players"]}:
            raise web.HTTPNotFound(text="Joueur ou run introuvable.")
        sel = Selection(run, request.query.get("section", "tout"), guid)
        guild = self._guild()
        p = sel.info(guid)
        full = sel.names[guid]
        name = combatlog.player_name(full)
        c = guild.get(name.lower())
        wow_class = p.get("class") or (c.wow_class if c else "")
        color = CLASS_COLORS.get(wow_class, "inherit")
        damage = sel.spells("damage").get(guid, {})
        healing = sel.spells("healing").get(guid, {})
        group_dmg = sum(spell_sum(v) for v in sel.spells("damage").values()) or 1
        group_heal = sum(spell_sum(v) for v in sel.spells("healing").values()) or 1
        dmg, heal = spell_sum(damage), spell_sum(healing)
        taken = sel.rows("taken").get(guid, [])
        taken_total = sum(r[2] for r in taken)
        casts = sel.rows("casts").get(guid, [])
        auras = sel.rows("auras").get(guid, [])
        deaths = [d for d in sel.deaths if d["guid"] == guid]
        points = p.get("points") or []
        trees = " · ".join(f"{esc(t)} {n}" for t, n in zip(TALENT_TREES.get(wow_class, ()), points))
        minutes = sel.seconds / 60
        spell_info = sel.details.get("spell_info") or {}
        events, spans = sel.player_events(guid)
        ids = {int(k) for k in spell_info} | set(damage) | set(healing)
        icons = {**self.site.db.spell_icons(ids), **weapon_icons(p)}  # attaque et tirs : l'arme portée
        tips = self._spell_tips(sel, ids)

        def slabel(spell_id: int, label: str) -> str:
            school = (spell_info.get(str(spell_id)) or {}).get("school", "")
            return (f'<span class="slabel" data-spell="{int(spell_id)}">'
                    f'{spell_icon_html(spell_id, label, icons, school)}{esc(label)}</span>')

        ally_ids = {int(k) for k in healing}
        cast_rows = ""
        for side, title in SPELL_SIDES:  # offensifs, puis sur les alliés (soins, absorptions)
            mine = [r for r in casts if spell_side(r[0], spell_info, ally_ids) == side]
            if mine:
                cast_rows += (f'<tr class="sgroup"><th colspan="3">{esc(title)} '
                              f'<small>{_n(sum(r[2] for r in mine))} lancers</small></th></tr>')
                cast_rows += "".join(
                    f"<tr><td>{slabel(r[0], r[1])}</td><td class=\"num\">{_n(r[2])}</td>"
                    f"<td class=\"num\">{r[2] / minutes:.1f}</td></tr>"
                    for r in sorted(mine, key=lambda r: -r[2])
                )
        kinds = {"buff": "Buff", "debuff": "Débuff", "proc": "Proc"}
        aura_rows = "".join(
            f"<tr><td>{slabel(r[0], r[1])}</td><td>{kinds.get(r[2], esc(r[2]))}</td><td class=\"num\">{_n(r[3])}</td>"
            f'<td class="num"><span class="up"><i style="width:{min(1, r[4] / sel.seconds):.0%}"></i></span>'
            f"{min(1, r[4] / sel.seconds):.0%}</td></tr>"
            for r in sorted(auras, key=lambda r: (r[2] != "proc", -r[4]))
        )
        taken_rows = "".join(
            f"<tr><td>{esc(r[1])}</td><td>{esc(r[0])}</td><td class=\"num\">{_n(r[2])}</td>"
            f"<td class=\"num\">{r[2] / taken_total:.0%}</td><td class=\"num\">{_n(r[3])}</td>"
            f"<td class=\"num\">{_n(r[2] / r[3] if r[3] else 0)}</td></tr>"
            for r in sorted(taken, key=lambda r: -r[2])
        )
        empty = '<p class="muted">Rien dans cette sélection.</p>'
        table = '<div class="table-wrap"><table><thead><tr>{}</tr></thead><tbody>{}</tbody></table></div>'
        death_list = "".join(f"<li>{self._when(d['ts']):%H:%M:%S} · tué(e) par {esc(d.get('by') or '?')}</li>"
                             for d in deaths)
        main_kind = "healing" if p.get("role") == "heal" else "damage"
        my_deaths = [(d["ts"], name) for d in deaths]
        timeline = (cast_timeline_html(sel.chosen, events, spans, spell_info, icons, my_deaths, ally_ids)
                    if events or spans else "")
        tabs = [
            ("timeline", "⏱ Timeline des sorts", timeline or empty),
            ("degats", "⚔️ Dégâts", (sel.timeline("damage", "DPS", my_deaths, guid)
                                    + spell_table(damage, dmg, True, icons, spell_info)) if dmg else empty),
            ("soins", "✚ Soins", (sel.timeline("healing", "HPS", my_deaths, guid)
                                 + spell_table(healing, heal, True, icons, spell_info)) if heal else empty),
            ("sorts", f"Sorts lancés ({sum(r[2] for r in casts)})",
             table.format("<th>Sort</th><th class=\"num\">Lancers</th><th class=\"num\">Par minute</th>", cast_rows)
             if cast_rows else empty),
            ("effets", "Buffs et procs",
             table.format("<th>Effet</th><th>Type</th><th class=\"num\">Applications</th>"
                          "<th class=\"num\">Temps actif</th>", aura_rows) if aura_rows else empty),
            ("subis", "Dégâts subis",
             table.format("<th>Capacité</th><th>Source</th><th class=\"num\">Total</th><th class=\"num\">Part</th>"
                          "<th class=\"num\">Coups</th><th class=\"num\">Moyenne</th>", taken_rows)
             if taken_rows else empty),
            ("morts", f"Morts ({len(deaths)})", f"<ul>{death_list}</ul>" if death_list
             else '<p class="muted">Pas mort dans cette sélection. 🎉</p>'),
            ("talents", "🌳 Talents", self._talents_html(p, wow_class)),
            ("equipement", "🛡️ Équipement", self._gear_html(p)),
        ]
        member = (f'<a href="/perso/{c.id}">fiche du perso</a>' if c else "hors guilde")
        body = f"""{self._head(run, sel, back=True)}
<div class="phead"><h2 style="color:{color}">{class_icon(wow_class)}{esc(name)}</h2>
<span class="muted">{esc(full)} · {esc(" ".join(x for x in (p.get("spec") or "", CLASS_NAMES.get(wow_class, "")) if x))}
· {role_icon(p.get("role"), True)}{f" · niveau {p['level']}" if p.get("level") else ""} · niveau d'objet {p.get("ilvl") or "—"}{f" · {trees}" if trees else ""}
· {member}</span></div>
<div class="kpis"><div class="kpi"><small>Dégâts</small><b>{_n(dmg)}</b><small>{_n(dmg / sel.seconds)} DPS · {dmg / group_dmg:.0%} du groupe</small></div>
<div class="kpi"><small>Soins</small><b>{_n(heal)}</b><small>{_n(heal / sel.seconds)} HPS · {heal / group_heal:.0%} du groupe</small></div>
<div class="kpi"><small>Dégâts subis</small><b>{_n(taken_total)}</b><small>{_n(taken_total / sel.seconds)} par seconde</small></div>
<div class="kpi"><small>Sorts lancés</small><b>{_n(sum(r[2] for r in casts))}</b><small>{sum(r[2] for r in casts) / minutes:.1f} par minute</small></div>
<div class="kpi"><small>Morts</small><b>{len(deaths)}</b></div></div>
{page_tabs(tabs, "Combat du joueur", "timeline" if timeline else "soins" if main_kind == "healing" else "degats")}"""
        return self.pages._render(request, f"{name} · {run['zone']}", "journaux",
                                  f'{CAST_TIMELINE_STYLE}{SPELL_TIP_STYLE}<div class="combat">{body}</div>{tips}',
                                  PAGE_TABS_SCRIPT + KEEP_TAB_SCRIPT + CAST_TIMELINE_SCRIPT + SPELL_TIP_SCRIPT)

    # ------------------------------------------------------------ morceaux communs

    def _head(self, run: dict[str, Any], sel: Selection, back: bool = False) -> str:
        total = run["end_ts"] - run["start_ts"]
        demo = ('<div class="demo-banner">Données inventées (démo du rendu) : les vrais chiffres arriveront avec les '
                "journaux de Forever.</div>" if sel.details.get("demo") else "")
        link = (f'<a href="{sel.href(run, sel.wanted)}">← {esc(run["zone"])}</a>' if back
                else '<a href="/journaux">← Journaux de combat</a>')
        title = f'<p class="run-title"><b>{esc(run["zone"])}</b></p>' if back else f'<h1 class="title">{esc(run["zone"])}</h1>'
        return f"""{STYLE}{TIMELINE_STYLE}
{demo}<p>{link}</p>
<span class="kind {esc(run['kind'])}">{esc(run['kind'])}</span>
{title}
<p class="sub">{self._day(run['start_ts'])}, de {self._when(run['start_ts']):%H:%M} à {self._when(run['end_ts']):%H:%M}
({self._duration(total)}) · {len(run['uploaders'])} enregistrement(s) fusionné(s).</p>
<nav class="sections" aria-label="Sections du run">{sel.chips(run)}</nav>"""

    def _spell_tips(self, sel: Selection, ids: set[int]) -> str:
        """Bulles des sorts : nom, école, incantation et durée lues dans le journal, description de Blizzard."""
        spell_info = sel.details.get("spell_info") or {}
        facts = spell_facts(sel.details.get("events") or {})
        return spell_tips_json(ids, spell_info, self.site.db.spell_descriptions(ids), facts)

    def _color(self, sel: Selection, guid: str, guild: dict[str, Any]) -> str:
        c = guild.get(combatlog.player_name(sel.names.get(guid, "?")).lower())
        return CLASS_COLORS.get(sel.info(guid).get("class") or (c.wow_class if c else ""), "#888")

    def _name(self, run: dict[str, Any], sel: Selection, guid: str, guild: dict[str, Any]) -> str:
        """Nom du joueur : lien vers son combat, bulle (spé, talents, niveau d'objet) au survol."""
        full = sel.names.get(guid, "?")
        name = combatlog.player_name(full)
        p, c = sel.info(guid), guild.get(name.lower())
        wow_class = p.get("class") or (c.wow_class if c else "")
        color = CLASS_COLORS.get(wow_class, "inherit")
        points = p.get("points") or []
        trees = "".join(
            f'<span class="{"top" if n == max(points) and n else ""}">{esc(t)}</span><span>{n}</span>'
            for t, n in zip(TALENT_TREES.get(wow_class, ("Arbre 1", "Arbre 2", "Arbre 3")), points)
        )
        spec = " · ".join(x for x in (esc(p.get("spec") or ""), esc(CLASS_NAMES.get(wow_class, ""))) if x)
        href = f"/journaux/{run['id']}/joueur/{quote(guid)}" + (f"?section={sel.wanted}" if sel.wanted != "tout" else "")
        level = f'Niveau <b>{p["level"]}</b> · ' if p.get("level") else ""
        return (f'{class_icon(wow_class)}<span class="pname"><a href="{href}" style="color:{color}">{esc(name)}</a>'
                f'<span class="pcard">'
                f'<b style="color:{color}">{esc(full)}</b><br><small>{spec or "classe inconnue"}'
                f' · {"membre de la guilde" if c else "hors guilde"}</small>'
                f'{f"<div class=tree>{trees}</div>" if trees else ""}'
                f'<small>{level}Niveau d\'objet : <b>{p.get("ilvl") or "—"}</b></small><br>'
                f'<small class="muted">{"Talents et équipement du journal de combat. " if p.get("nodes") else "Spé, talents et niveau d’objet : armurerie Blizzard. " if p else ""}'
                "Clique pour tout son combat.</small></span></span>")

    @staticmethod
    def _role(player: dict[str, Any], guild: dict[str, Any]) -> str:
        c = guild.get(combatlog.player_name(player["name"]).lower())
        return role_icon(c.preferred_role, True) if c is not None and c.preferred_role else "—"



# ================================================================ détails d'un run : sélection et calculs


def player_talents(info: dict[str, Any], trees: list[dict[str, Any]]) -> dict[str, Any]:
    """Complète la fiche d'un joueur d'après ses talents et les arbres du jeu (talent_trees) : classe, points par
    arbre, spé (l'arbre le plus rempli) et « ranks » (talent → rang, pour dessiner les arbres). Talents du journal
    (« nodes » : nœuds de l'arbre, COMBATANT_INFO) avant ceux de l'armurerie (« talent_ids »)."""
    by_class: dict[str, list[dict[str, Any]]] = {}
    for t in trees:
        by_class.setdefault(t.get("class") or "", []).append(t)
    nodes = {int(n): int(r) for n, r in info.get("nodes") or []}
    if nodes:
        # La classe : celle dont les arbres contiennent ces nœuds.
        wow_class = max(by_class, default=None, key=lambda k: sum(
            1 for t in by_class[k] for n in t["nodes"] if n["id"] in nodes))
        if wow_class is None or not any(n["id"] in nodes for t in by_class[wow_class] for n in t["nodes"]):
            return info
        ranks = {n["talent"]: nodes[n["id"]] for t in by_class[wow_class] for n in t["nodes"] if n["id"] in nodes}
    elif info.get("talent_ids") and info.get("class") in by_class:
        wow_class = info["class"]
        ranks = {int(t): int(r) for t, r in info["talent_ids"]}
    else:
        return info
    class_trees = by_class[wow_class]
    points = [sum(ranks.get(n["talent"], 0) for n in t["nodes"]) for t in class_trees]
    out = {**info, "class": wow_class, "points": points, "ranks": ranks}
    if any(points):
        out["spec"] = class_trees[points.index(max(points))]["name"]
    return out


HEAL_SPECS = ("sacre", "discipline", "restauration")
TANK_CLASSES = {"guerrier", "paladin", "druide"}
HEALER_SHARE = 0.25  # part des soins du groupe au-delà de laquelle un joueur qui soigne plus qu'il ne frappe soigne


def infer_role(info: dict[str, Any], guid: str, details: dict[str, Any]) -> str | None:
    """Rôle tenu pendant le run (le journal ne le dit pas, l'API non plus) : d'abord ce que le joueur a fait (soigne
    plus qu'il ne frappe, pour une bonne part des soins du groupe : heal), puis sa spé (Protection : tank ; druide en
    Combat farouche : tank s'il est resté plus longtemps en ours qu'en félin), puis les coups encaissés (guerrier,
    paladin ou druide qui en prend bien plus que les autres : tank), sinon DPS. None sans rien pour juger."""
    def per_player(kind: str) -> dict[str, float]:
        out: dict[str, float] = {}
        for seg in (details.get(kind) or {}).values():
            for g, rows in seg.items():
                out[g] = out.get(g, 0) + sum(r[2] for r in rows)
        return out

    damage, healing, taken = per_player("damage"), per_player("healing"), per_player("taken")
    dmg, heal = damage.get(guid, 0), healing.get(guid, 0)
    if heal > dmg and heal >= HEALER_SHARE * sum(healing.values()):
        return "heal"
    spec, wow_class = normalize(info.get("spec") or ""), info.get("class")
    if "protection" in spec:
        return "tank"
    if wow_class == "druide" and "farouche" in spec:
        forms = {"ours": 0.0, "felin": 0.0}
        for seg in (details.get("auras") or {}).values():
            for row in seg.get(guid) or []:
                name = normalize(str(row[1]).replace("’", "'"))
                for form in forms:
                    if name.startswith(f"forme d'{form}") or name.startswith(f"forme de {form}"):
                        forms[form] += row[4]
        return "tank" if forms["ours"] > forms["felin"] else "dps"
    if wow_class in TANK_CLASSES and taken.get(guid):
        others = sorted((v for g, v in taken.items() if g != guid), reverse=True)
        if not others or taken[guid] > 1.5 * others[0]:
            return "tank"
    return "dps" if dmg or heal or spec else None


def spell_sum(spells: dict[int, list[Any]]) -> float:
    return sum(r[2] for r in spells.values())


def spell_table(spells: dict[int, list[Any]], total: float, open_: bool = False, icons: dict[int, str] | None = None,
                spell_info: dict[str, Any] | None = None) -> str:
    """Détail par sort : total, part, coups, moyenne, plus gros coup, critiques."""
    icons, spell_info = icons or {}, spell_info or {}

    def label(r: list[Any]) -> str:
        school = (spell_info.get(str(r[0])) or {}).get("school", "")
        return (f'<span class="slabel" data-spell="{int(r[0])}">'
                f'{spell_icon_html(r[0], r[1], icons, school)}{esc(r[1])}</span>')

    rows = "".join(
        f'<tr><td>{label(r)}</td><td class="num">{_n(r[2])}</td><td class="num">{(r[2] / total if total else 0):.1%}</td>'
        f'<td class="num">{_n(r[3])}</td><td class="num">{_n(r[2] / r[3] if r[3] else 0)}</td>'
        f'<td class="num">{_n(r[5]) if r[5] else "—"}</td>'
        f'<td class="num">{(r[4] / r[3] if r[3] else 0):.0%}</td></tr>'
        for r in sorted(spells.values(), key=lambda r: -r[2])
    )
    cls = "spells wide" if open_ else "spells"
    return (f'<div class="{cls}"><table><thead><tr><th>Sort</th><th class="num">Total</th><th class="num">Part</th>'
            '<th class="num">Coups</th><th class="num">Moyenne</th><th class="num">Max</th>'
            f'<th class="num">Critiques</th></tr></thead><tbody>{rows}</tbody></table></div>')


class Selection:
    """Les sections d'un run choisies dans l'adresse (?section=tout|boss|trash|<clé>) et ce qu'on en tire."""

    def __init__(self, run: dict[str, Any], wanted: str, guid: str | None = None):
        self.details = run["details"]
        self.guid = guid
        segments = self.details.get("segments") or []
        self.bosses = [s for s in segments if s["kind"] == "boss"]
        self.zones = trash_zones(segments)
        zone = next((z for z in self.zones if z["key"] == wanted), None)
        if wanted == "boss":
            chosen = self.bosses
        elif wanted == "trash":
            chosen = [s for s in segments if s["kind"] == "trash"]
        elif zone is not None:
            chosen = zone["segments"]
        else:
            chosen = [s for s in segments if s["key"] == wanted]
            if not chosen:
                chosen, wanted = segments, "tout"
        self.wanted, self.chosen = wanted, chosen
        self.keys = {s["key"] for s in chosen}
        self.seconds = max(1.0, sum(s["end"] - s["start"] for s in chosen))
        self.names = {p["guid"]: p["name"] for p in run["players"]}
        self.boss_names = {s["name"] for s in self.bosses}
        self.kills = len({s["name"] for s in self.bosses if s.get("success")})
        self.wipes = sum(1 for s in self.bosses if s.get("success") is False)
        self.deaths = [d for d in self.details.get("deaths") or []
                       if any(s["start"] <= d["ts"] <= s["end"] for s in chosen)]
        self.party_wipes = self._party_wipes()

    def _party_wipes(self) -> list[dict[str, Any]]:
        """Moments où plus personne du groupe n'est en vie : {"ts", "segment", "deaths"}. Un joueur mort le reste
        jusqu'à sa prochaine action (lancer de sort) ou jusqu'à la fin du combat (après un wipe, tout le monde revient
        pour le suivant) : pas de limite de temps, seule compte la condition « plus aucun vivant »."""
        everyone = set(self.names)
        all_events = self.details.get("events") or {}
        out = []
        for seg in self.chosen:
            in_seg = sorted((d for d in self.deaths if seg["start"] <= d["ts"] <= seg["end"]), key=lambda d: d["ts"])
            if not everyone or len({d["guid"] for d in in_seg}) < len(everyone):
                continue
            seg_events = all_events.get(seg["key"]) or {}
            dead_until = []  # (mort, retour à la vie : prochaine action, sinon fin du combat)
            for d in in_seg:
                later = [seg["start"] + e[0] for e in seg_events.get(d["guid"], []) if seg["start"] + e[0] > d["ts"]]
                dead_until.append((d, min(later, default=seg["end"])))
            for d in in_seg:
                down = [x for x, until in dead_until if x["ts"] <= d["ts"] < until]
                if {x["guid"] for x in down} >= everyone:
                    out.append({"ts": d["ts"], "segment": seg, "deaths": down})
                    break  # un wipe par combat : la suite, c'est le retour en courant
        return out

    def info(self, guid: str) -> dict[str, Any]:
        return (self.details.get("players") or {}).get(guid) or {}

    def href(self, run: dict[str, Any], key: str) -> str:
        base = f"/journaux/{run['id']}" + (f"/joueur/{quote(self.guid)}" if self.guid else "")
        return base + ("" if key == "tout" else f"?section={key}")

    def chips(self, run: dict[str, Any]) -> str:
        def chip(key: str, label: str) -> str:
            return f'<a href="{self.href(run, key)}" class="{"active" if key == self.wanted else ""}">{label}</a>'

        out = chip("tout", "Tout le run") + chip("boss", "Boss") + chip("trash", "Trash")
        # Le run dans l'ordre : chaque tronçon de trash (ses paquets réunis), puis le boss qui le suit.
        steps: list[tuple[float, str]] = [(z["segments"][0]["start"], chip(z["key"], z["label"]).replace(
            "<a ", '<a data-kind="trash" title="' + esc(z["title"]) + '" ', 1)) for z in self.zones]
        steps += [(s["start"], chip(s["key"], f'{esc(s["name"])} '
                                    f'{"✔" if s.get("success") else "✖" if s.get("success") is False else ""}'))
                  for s in self.bosses]
        if len(steps) > 1:
            out += '<span class="sep"></span>' + "".join(html for _, html in sorted(steps, key=lambda x: x[0]))
        return out

    def spells(self, kind: str) -> dict[str, dict[int, list[Any]]]:
        """Dégâts ou soins des sections choisies, par joueur puis par sort : [id, nom, total, coups, critiques, max]."""
        out: dict[str, dict[int, list[Any]]] = {}
        for key, by_player in (self.details.get(kind) or {}).items():
            if key not in self.keys:
                continue
            for guid, spells in by_player.items():
                mine = out.setdefault(guid, {})
                for spell_id, name, amount, hits, crits, *rest in spells:
                    row = mine.setdefault(spell_id, [spell_id, name, 0, 0, 0, 0])
                    row[2] += amount
                    row[3] += hits
                    row[4] += crits
                    row[5] = max(row[5], rest[0] if rest else 0)
        return out

    def rows(self, kind: str) -> dict[str, list[list[Any]]]:
        """Sorts lancés, effets ou dégâts subis des sections choisies, par joueur, lignes de même nom additionnées
        (sauf le type d'un effet). casts : [id, nom, lancers] ; auras : [id, nom, type, applications, secondes] ;
        taken : [source, capacité, total, coups]."""
        fixed = 3 if kind == "auras" else 2  # colonnes qui identifient la ligne ; les suivantes s'additionnent
        out: dict[str, dict[tuple, list[Any]]] = {}
        for key, by_player in (self.details.get(kind) or {}).items():
            if key not in self.keys:
                continue
            for guid, rows in by_player.items():
                mine = out.setdefault(guid, {})
                for r in rows:
                    cur = mine.setdefault(tuple(r[:fixed]), list(r[:fixed]) + [0] * (len(r) - fixed))
                    for i in range(fixed, len(r)):
                        cur[i] += r[i]
        return {g: list(m.values()) for g, m in out.items()}

    def player_events(self, guid: str) -> tuple[dict[str, list[list[Any]]], dict[str, list[list[Any]]]]:
        """Lancers et périodes des effets d'un joueur, par section choisie (voir combatview.cast_timeline_html)."""
        events = {k: v.get(guid, []) for k, v in (self.details.get("events") or {}).items() if k in self.keys}
        spans = {k: v.get(guid, []) for k, v in (self.details.get("aura_spans") or {}).items() if k in self.keys}
        return events, spans

    def timeline(self, kind: str, unit: str, deaths: list[tuple[float, str]], guid: str | None = None,
                 players: dict[str, tuple[str, str]] | None = None,
                 wipes: list[tuple[float, list[str]]] = ()) -> str:
        """Timeline d'un joueur (colonnes simples) ou du groupe (colonnes empilées par joueur si `players` donne
        GUID → (nom, couleur)) sur les sections choisies."""
        tl = self.details.get("timeline") or {}
        step = float(tl.get("step") or 5)
        per_player = tl.get(kind) or {}
        series: dict[str, list[float]] = {}
        for g, by_seg in per_player.items():
            if guid is not None and g != guid:
                continue
            for key, values in by_seg.items():
                if key in self.keys:
                    acc = series.setdefault(key, [])
                    acc.extend([0.0] * (len(values) - len(acc)))
                    for i, v in enumerate(values):
                        acc[i] += v
        if not series:
            return ""
        label = "Dégâts" if kind == "damage" else "Soins"
        layers = None
        if guid is None and players:
            layers = [(*players.get(g, (g, "#888")), {k: v for k, v in by_seg.items() if k in self.keys})
                      for g, by_seg in per_player.items()]
        return timeline_svg(self.chosen, series, step, unit, deaths, label, layers, wipes)

def trash_zones(segments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Tronçons de trash : les paquets entre deux combats de boss, réunis. {"key": "z1", "label", "title",
    "segments"}. Libellé d'après le boss qui suit (« Trash → Roccor »), ou le dernier tué pour la fin du run."""
    zones: list[dict[str, Any]] = []
    packs: list[dict[str, Any]] = []
    last_boss = ""

    def close(next_boss: str) -> None:
        if not packs:
            return
        if next_boss and next_boss == last_boss:
            label = f"Trash avant un nouvel essai sur {next_boss}"
        elif next_boss:
            label = f"Trash → {next_boss}"
        elif last_boss:
            label = f"Trash après {last_boss}"
        else:
            label = "Trash"
        count = len(packs)
        minutes = sum(p["end"] - p["start"] for p in packs) / 60
        zones.append({"key": f"z{len(zones) + 1}", "label": esc(label) + f' <small>{count}</small>',
                      "title": f"{count} paquet(s) de trash, {minutes:.0f} min de combat",
                      "segments": list(packs)})
        packs.clear()

    for seg in sorted(segments, key=lambda s: s["start"]):
        if seg["kind"] == "trash":
            packs.append(seg)
        else:
            close(seg["name"])
            last_boss = seg["name"]
    close("")
    return zones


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
