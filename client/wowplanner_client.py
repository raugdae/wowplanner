"""Client WoW Planner : fait le lien entre l'addon WowPlanner et le site (le jeu ne laisse pas les addons parler au
réseau).

- Installe l'addon dans Interface/AddOns du dossier du jeu choisi, et le met à jour quand le site en a une version
  plus récente (vérifié avec les prix ; en jeu, /reload pour la prendre).
- Toutes les 20 minutes, télécharge les prix de l'hôtel des ventes et les quêtes de donjon, et les écrit dans
  Data.lua (pris par le jeu à la connexion ou au /reload : « /wp maj » en jeu).
- Dès que le jeu enregistre ce que l'addon a vu (déconnexion, /reload), envoie l'inventaire, les métiers, les
  recettes et les relevés de la chasse au trésor (donneurs de quêtes, suites de quêtes, butin des boss) au site.
- Envoie aussi les textes des sorts que l'addon a lus en jeu (bouton de ses réglages ou /wp sorts), pour les bulles
  des journaux de combat du site.
- Si le joueur l'a coché : envoie ses journaux de combat (Logs/WoWCombatLog*.txt) au site, compressés, quelques
  minutes après la dernière écriture du jeu ; et s'il l'a coché aussi, les range ensuite dans Logs/Archives/
  (un zip par jour) à la place du fichier d'origine.

Python 3.10+, sans dépendance (tkinter pour la fenêtre). `--once` : une synchro sans fenêtre (réglages déjà
enregistrés), pour tester ou lancer depuis une tâche planifiée.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import queue
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Any, Callable

VERSION = "1.16.0"
SITE_URL = "https://wow.raug-info.ch"
REPO_URL = "https://github.com/raugdae/wowplanner"
TERMS_VERSION = "6"  # à changer si les conditions ci-dessous changent : elles sont alors redemandées
TERMS = f"""WoW Planner (client {VERSION} et addon) est gratuit, sans publicité ni abonnement, et libre : licence MIT,
tu peux l'utiliser, le copier, le modifier et le partager en gardant cette licence.

Il est fourni « tel quel », SANS AUCUNE GARANTIE. Tu l'utilises à tes risques : dans les limites permises par la
loi, l'auteur n'est responsable d'aucun dommage, perte de données ou problème lié à son utilisation, y compris avec
ton compte de jeu.

Ce que fait le client : il se met à jour tout seul depuis le dépôt GitHub du projet, il installe l'addon dans le
dossier du jeu que tu choisis et le met à jour depuis le site,
y écrit les prix de l'hôtel des ventes et les quêtes de donjon, et envoie au site, avec ton jeton, ce que l'addon
a noté pour tes persos déclarés (sacs, banque, argent, niveau, métiers, recettes) ainsi que les quêtes que les PNJ
t'ont proposées (PNJ, ta position à ce moment-là, niveaux, suites de quêtes), les quêtes qui avancent dans un
donjon et le butin des boss que tu lootes, pour la chasse au trésor de la guilde. Si tu coches « Envoyer mes journaux
de combat », il envoie aussi les journaux de combat du jeu (Logs/WoWCombatLog) : tes combats et ceux des joueurs
autour de toi (noms, sorts, dégâts, soins, et en journal avancé équipement, talents et positions). Rien d'autre ne
quitte ton ordinateur. Détails : page Confidentialité du site.

Projet de fans, sans lien avec Blizzard Entertainment ni WoW Forever.

Fait par Raugdae pour la guilde. Logo créé par ideapub (ideapub.ch).
Développé avec l'aide de l'IA : Claude Code, l'assistant de programmation d'Anthropic.

Licence complète et code source : {REPO_URL}"""
DEFAULT_SERVER = "https://wow.raug-info.ch"
PRICES_EVERY = 20 * 60
WATCH_EVERY = 15
ADDON_NAME = "WowPlanner"
# Mise à jour du client : dernière release GitHub (tag client-vX.Y.Z), vérifiée toutes les 6 heures.
RELEASES_API = (os.environ.get("WOWPLANNER_RELEASES_API")  # tests : une fausse release locale
                or "https://api.github.com/repos/raugdae/wowplanner/releases/latest")
CLIENT_ASSETS = {"win32": "WowPlanner-Windows.zip", "darwin": "WowPlanner-macOS.zip"}
CLIENT_CHECK_EVERY = 6 * 3600
MAX_CLIENT_SIZE = 80 * 1024 * 1024
MAX_ADDON_SIZE = 5 * 1024 * 1024  # garde-fou : l'addon pèse quelques dizaines de Ko (hors prix)
ADDON_FILE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")  # fichiers à plat dans WowPlanner/, sans chemin
GAME_FOLDERS = ("_classic_era_", "_classic_", "_anniversary_", "_retail_")
# Journaux de combat : envoyés quand le jeu n'y a plus écrit depuis LOG_IDLE (sauf « Envoyer maintenant »), rangés
# dans Logs/Archives après ARCHIVE_IDLE, ignorés au-delà de LOG_MAX_AGE (le site ne garde pas les fichiers plus longtemps).
LOG_PATTERN = re.compile(r"^WoWCombatLog.*\.txt$", re.IGNORECASE)
LOG_IDLE = 5 * 60
ARCHIVE_IDLE = 60 * 60
LOG_MAX_AGE = 90 * 86400
LOGS_PER_PASS = 3
MAX_LOG_UPLOAD = 300 * 1024 * 1024  # compressé, comme la limite du site


# ====================================================================== réglages


def config_dir() -> Path:
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA") or Path.home()) / "WowPlanner"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "WowPlanner"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "wowplanner"


@dataclass
class Settings:
    server: str = DEFAULT_SERVER
    token: str = ""
    game_dir: str = ""
    prices_etag: str = ""
    accepted: str = ""  # version des conditions acceptées (TERMS_VERSION)
    sent: dict[str, float] = field(default_factory=dict)  # fichier SavedVariables -> date du dernier envoi
    send_logs: bool = False  # envoyer les journaux de combat (choix du joueur)
    archive_logs: bool = False  # puis les ranger dans Logs/Archives (un zip par jour) à la place des originaux
    logs_dir: str = ""  # dossier des journaux ; vide : Logs dans le dossier du jeu
    logs_sent: dict[str, list[float]] = field(default_factory=dict)  # journal -> [taille, date] du dernier envoi

    @classmethod
    def load(cls) -> Settings:
        try:
            raw = json.loads((config_dir() / "config.json").read_text(encoding="utf-8"))
            return cls(**{k: v for k, v in raw.items() if k in cls.__dataclass_fields__})
        except (OSError, ValueError, TypeError):
            return cls()

    def save(self) -> None:
        folder = config_dir()
        folder.mkdir(parents=True, exist_ok=True)
        tmp = folder / "config.json.tmp"
        tmp.write_text(json.dumps(asdict(self), indent=2), encoding="utf-8")
        os.replace(tmp, folder / "config.json")


# ====================================================================== dossiers du jeu


def game_root(chosen: str | Path) -> Path | None:
    """Dossier de la version du jeu (celui qui contient Interface et WTF) à partir du dossier choisi : lui-même, ou
    _classic_era_ & co. dedans, ou son parent si on a choisi Interface ou AddOns."""
    path = Path(chosen).expanduser()
    if not path.is_dir():
        return None
    for candidate in (path, *(path / name for name in GAME_FOLDERS), *path.parents[:2]):
        if (candidate / "WTF").is_dir() or (candidate / "Interface").is_dir():
            return candidate
    # Jeu jamais lancé avec des addons : un dossier qui contient l'exécutable fait l'affaire.
    if any(p.suffix.lower() in (".exe", ".app") and p.name.lower().startswith("wow") for p in path.iterdir()):
        return path
    return None


def addons_dir(root: Path) -> Path:
    return root / "Interface" / "AddOns"


def logs_folder(settings: Settings, root: Path | None) -> Path | None:
    """Dossier des journaux de combat : celui choisi, sinon Logs dans le dossier du jeu."""
    if settings.logs_dir:
        return Path(settings.logs_dir).expanduser()
    return root / "Logs" if root is not None else None


def combat_logs(folder: Path) -> list[Path]:
    """Journaux de combat du dossier (pas ceux déjà rangés dans Archives), du plus ancien au plus récent."""
    try:
        files = [p for p in folder.iterdir() if p.is_file() and LOG_PATTERN.match(p.name)]
    except OSError:
        return []
    return sorted(files, key=lambda p: p.stat().st_mtime)


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def gzip_file(source: Path, target: Path) -> int:
    """Compresse source dans target (gzip), en continu ; renvoie la taille compressée."""
    import gzip

    with open(source, "rb") as src, gzip.open(target, "wb", compresslevel=6) as dst:
        shutil.copyfileobj(src, dst, 1 << 20)
    return target.stat().st_size


def tz_offset_minutes(ts: float) -> int:
    """Décalage de l'heure locale (celle qu'écrit le jeu) à cette date, en minutes à l'est d'UTC."""
    offset = datetime.fromtimestamp(ts).astimezone().utcoffset()
    return int(offset.total_seconds() // 60) if offset else 0


def archive_log(path: Path) -> Path:
    """Range un journal dans Logs/Archives/AAAA-MM-JJ.zip (date de sa dernière écriture), vérifie la copie, puis
    supprime l'original. PermissionError si le jeu l'a encore ouvert (on réessaiera plus tard)."""
    day = datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d")
    target = path.parent / "Archives" / f"{day}.zip"
    target.parent.mkdir(exist_ok=True)
    with zipfile.ZipFile(target, "a", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        if path.name not in zf.namelist():
            zf.write(path, path.name)
    with zipfile.ZipFile(target) as zf:  # relu en entier (contrôle CRC) avant de supprimer l'original
        with zf.open(path.name) as member:
            while member.read(1 << 20):
                pass
        if zf.getinfo(path.name).file_size != path.stat().st_size:
            raise OSError(f"copie de {path.name} incomplète dans {target.name}")
    path.unlink()
    return target


def saved_variables(root: Path) -> list[Path]:
    """Fichiers enregistrés par l'addon, un par compte (WTF/Account/<compte>/SavedVariables/WowPlanner.lua)."""
    return sorted((root / "WTF" / "Account").glob(f"*/SavedVariables/{ADDON_NAME}.lua"))


def bundled_addon() -> Path:
    """Dossier de l'addon livré avec le client (dans l'exécutable, ou à côté dans le dépôt)."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base / "addon" / ADDON_NAME


def bundled_file(name: str) -> Path:
    """Fichier livré avec le client (logo…), dans l'exécutable ou à côté du script."""
    base = getattr(sys, "_MEIPASS", None)
    return Path(base) / "client" / name if base else Path(__file__).resolve().parent / name


def parse_version(text: str | None) -> tuple[int, ...]:
    """« 1.0.3 » → (1, 0, 3) ; () si illisible (donc plus ancienne que tout)."""
    return tuple(int(n) for n in re.findall(r"\d+", text or "")[:4])


def addon_version(folder: Path) -> str | None:
    """Version d'un addon (ligne « ## Version: » de son .toc), None s'il n'y en a pas."""
    try:
        text = (folder / f"{ADDON_NAME}.toc").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    match = re.search(r"^## Version:\s*(\S+)", text, re.MULTILINE)
    return match.group(1) if match else None


def install_addon(root: Path, source: Path | None = None) -> bool:
    """Copie l'addon dans le jeu (sans écraser les prix déjà téléchargés). True si quelque chose a changé.

    Rien n'est fait si le jeu a déjà une version plus récente (mise à jour reçue du site) : l'addon livré avec le
    client ne doit pas la remplacer par une plus ancienne."""
    source = source or bundled_addon()
    target = addons_dir(root) / ADDON_NAME
    if parse_version(addon_version(target)) > parse_version(addon_version(source)):
        return False
    target.mkdir(parents=True, exist_ok=True)
    changed = False
    for path in source.iterdir():
        if not path.is_file():
            continue
        dest = target / path.name
        if path.name == "Data.lua" and dest.exists():
            continue
        if not dest.exists() or dest.read_bytes() != path.read_bytes():
            shutil.copyfile(path, dest)
            changed = True
    return changed


def install_addon_zip(root: Path, archive: bytes) -> bool:
    """Pose dans le jeu l'addon reçu du site (.zip avec un dossier WowPlanner/), sans écraser les prix.

    L'archive est vérifiée avant d'écrire quoi que ce soit : fichiers à plat dans WowPlanner/ uniquement (aucun
    chemin qui sortirait du dossier de l'addon), taille raisonnable, .toc présent. ValueError sinon."""
    files: dict[str, bytes] = {}
    total = 0
    with zipfile.ZipFile(io.BytesIO(archive)) as content:
        for info in content.infolist():
            if info.is_dir():
                continue
            parts = PurePosixPath(info.filename).parts
            if len(parts) != 2 or parts[0] != ADDON_NAME or not ADDON_FILE.match(parts[1]):
                raise ValueError(f"fichier inattendu dans l'archive : {info.filename}")
            total += info.file_size
            if total > MAX_ADDON_SIZE:
                raise ValueError("archive trop grosse")
            files[parts[1]] = content.read(info)
    if f"{ADDON_NAME}.toc" not in files:
        raise ValueError("archive sans fichier .toc")
    target = addons_dir(root) / ADDON_NAME
    target.mkdir(parents=True, exist_ok=True)
    changed = False
    for name, data in files.items():
        dest = target / name
        if (name == "Data.lua" and dest.exists()) or (dest.exists() and dest.read_bytes() == data):
            continue
        tmp = dest.with_name(name + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, dest)
        changed = True
    return changed


# ====================================================================== Lua


class LuaError(ValueError):
    pass


_TOKEN = re.compile(
    r"""\s*(?:--\[(=*)\[.*?\]\1\]|--[^\n]*|
    (?P<str>"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')|
    (?P<num>-?(?:0[xX][0-9a-fA-F]+|\d+\.?\d*(?:[eE][-+]?\d+)?|\.\d+(?:[eE][-+]?\d+)?))|
    (?P<name>[A-Za-z_][A-Za-z0-9_]*)|
    (?P<sym>[{}\[\]=,;]))""",
    re.S | re.X,
)
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "a": "\a", "b": "\b", "f": "\f", "v": "\v", "\\": "\\", '"': '"',
            "'": "'", "\n": "\n"}


def _unescape(body: str) -> str:
    """Contenu d'une chaîne Lua, séquences d'échappement comprises (dont les octets en décimal)."""
    data = bytearray()
    i = 0
    while i < len(body):
        ch = body[i]
        if ch != "\\":
            data += ch.encode("utf-8")
            i += 1
            continue
        nxt = body[i + 1]
        if nxt.isdigit():
            digits = re.match(r"\d{1,3}", body[i + 1:]).group()
            data.append(int(digits) & 0xFF)
            i += 1 + len(digits)
        else:
            data += _ESCAPES.get(nxt, nxt).encode("utf-8")
            i += 2
    return data.decode("utf-8", "replace")


def parse_lua_assignments(text: str) -> dict[str, Any]:
    """Variables d'un fichier SavedVariables (NOM = valeur, tables imbriquées) en objets Python : une table dont
    toutes les clés sont 1..n devient une liste, les autres des dict."""
    tokens: list[tuple[str, Any]] = []
    pos = 0
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m:
            if text[pos:].strip():
                raise LuaError(f"caractère inattendu à la position {pos}")
            break
        pos = m.end()
        if m.group("str") is not None:
            tokens.append(("v", _unescape(m.group("str")[1:-1])))
        elif m.group("num") is not None:
            raw = m.group("num")
            if raw.lower().lstrip("-").startswith("0x"):
                tokens.append(("v", int(raw, 16)))
            elif re.fullmatch(r"-?\d+", raw):
                tokens.append(("v", int(raw)))
            else:
                tokens.append(("v", float(raw)))
        elif m.group("name") is not None:
            word = m.group("name")
            tokens.append(("v", {"true": True, "false": False, "nil": None}[word]) if word in ("true", "false", "nil")
                          else ("n", word))
        elif m.group("sym") is not None:
            tokens.append(("s", m.group("sym")))
    i = 0

    def peek(kind: str, value: Any = None) -> bool:
        return i < len(tokens) and tokens[i][0] == kind and (value is None or tokens[i][1] == value)

    def expect(kind: str, value: Any = None) -> Any:
        nonlocal i
        if not peek(kind, value):
            raise LuaError(f"attendu {value or kind} (jeton {i})")
        i += 1
        return tokens[i - 1][1]

    def value() -> Any:
        nonlocal i
        if peek("v"):
            i += 1
            return tokens[i - 1][1]
        if peek("s", "{"):
            return table()
        raise LuaError(f"valeur attendue (jeton {i})")

    def table() -> Any:
        nonlocal i
        expect("s", "{")
        result: dict[Any, Any] = {}
        n = 0
        while not peek("s", "}"):
            if peek("s", "["):
                i += 1
                key = value()
                expect("s", "]")
                expect("s", "=")
                result[key] = value()
            elif peek("n") and i + 1 < len(tokens) and tokens[i + 1] == ("s", "="):
                key = tokens[i][1]
                i += 2
                result[key] = value()
            else:
                n += 1
                result[n] = value()
            if peek("s", ",") or peek("s", ";"):
                i += 1
        expect("s", "}")
        if result and all(isinstance(k, int) for k in result) and sorted(result) == list(range(1, len(result) + 1)):
            return [result[k] for k in range(1, len(result) + 1)]
        return result

    variables: dict[str, Any] = {}
    while i < len(tokens):
        name = expect("n")
        expect("s", "=")
        variables[name] = value()
    return variables


def lua_prices(data: dict[str, Any]) -> str:
    """Data.lua de l'addon à partir de la réponse de /api/addon/prix."""
    lines = [
        "-- Prix de l'hôtel des ventes, écrits par le client WoW Planner : ne pas modifier (remplacé à chaque mise à jour).",
        f"WowPlannerData = {{ ts = {int(data.get('ts') or 0)}, generated = {int(data.get('generated') or 0)}, items = {{",
    ]
    for row in data.get("items") or []:
        item, low, median, sold = (int(v) for v in row[:4])
        lines.append(f"[{item}]={{{low},{median},{sold}}},")
    lines.append("} }")
    return "\n".join(lines) + "\n"


def inventory_payload(saved: dict[str, Any]) -> dict[str, Any]:
    """Persos enregistrés par l'addon (WowPlannerDB.chars) au format attendu par /api/addon/inventaire."""
    db = saved.get("WowPlannerDB")
    chars = db.get("chars") if isinstance(db, dict) else None
    out = []
    for entry in (chars or {}).values():
        if not isinstance(entry, dict) or not entry.get("name"):
            continue
        counts = lambda raw: {str(k): v for k, v in raw.items()} if isinstance(raw, dict) else {}  # noqa: E731
        recipes = None
        if isinstance(entry.get("recipes"), dict):
            recipes = {
                prof: [r for r in (items.values() if isinstance(items, dict) else items) if isinstance(r, dict)]
                for prof, items in entry["recipes"].items()
            }
        out.append({
            "name": entry["name"], "realm": entry.get("realm"), "level": entry.get("level"),
            "money": entry.get("money"), "updated_at": entry.get("updated"), "bags": counts(entry.get("bags")),
            "bank": counts(entry["bank"]) if isinstance(entry.get("bank"), dict) else None,
            "bank_at": entry.get("bankAt"), "professions": entry.get("professions") or None, "recipes": recipes,
            "spellbook": spellbook_payload(entry.get("spellbook")),
            "gear": gear_payload(entry.get("gear")),
            "exploration": exploration_payload(entry.get("explore")),
            "mount_speed": mount_payload(entry.get("mount")),
        })
    return {"client": VERSION, "characters": out, "hunt": hunt_payload(db), "scans": scans_payload(db),
            "nodes": nodes_payload(db), "gather_loot": gather_loot_payload(db), "gather_log": gather_log_payload(db),
            "farm_sessions": farm_sessions_payload(db), "flights": flights_payload(db)}


def _lua_list(value: Any) -> list[Any]:
    """Liste Lua relue (liste, ou dict {1: …, 2: …} selon le lecteur de SavedVariables), dans l'ordre."""
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        return [value[k] for k in sorted(value, key=lambda k: int(k) if str(k).isdigit() else 0)]
    return []


def spellbook_payload(raw: Any) -> dict[str, Any] | None:
    """Grimoire d'un perso (me.spellbook = {ts, tabs = {{name, spells = {{id, n, r, p}}}}}) : {"ts", "tabs":
    [{"name", "spells": [{"id", "name", "rank", "passive"}]}]} ; None si l'addon ne l'a pas encore lu."""
    if not isinstance(raw, dict):
        return None
    tabs = []
    for tab in _lua_list(raw.get("tabs")):
        if not isinstance(tab, dict) or not tab.get("name"):
            continue
        spells = [{"id": s.get("id"), "name": s.get("n"), "rank": s.get("r"), "passive": bool(s.get("p"))}
                  for s in _lua_list(tab.get("spells")) if isinstance(s, dict) and s.get("id") and s.get("n")]
        if spells:
            tabs.append({"name": str(tab["name"]), "spells": spells})
    return {"ts": int(raw.get("ts") or 0), "tabs": tabs} if tabs else None


def gear_payload(raw: Any) -> dict[str, Any] | None:
    """Équipement d'un perso (me.gear = {ts, worn, bags, bank}, pièces {id, k, n, l, q, i, r, c, sc, s, b, tu, v, t,
    st}) : {"ts", "worn", "bags", "bank"} avec des pièces {"id", "link", "name", "slot", "quality", "ilvl",
    "req_level", "class", "subclass", "worn_slot", "bound", "trade_until", "vendor", "lines", "stats"} ; "bank" est
    None si la banque n'a jamais été lue. None sans équipement lu."""
    if not isinstance(raw, dict):
        return None

    def items(value: Any) -> list[dict[str, Any]]:
        out = []
        for g in _lua_list(value):
            if isinstance(g, dict) and g.get("id"):
                stats = g.get("st")
                out.append({"id": g.get("id"), "link": g.get("k"), "name": g.get("n"), "slot": g.get("l"),
                            "quality": g.get("q"), "ilvl": g.get("i"), "req_level": g.get("r"), "class": g.get("c"),
                            "subclass": g.get("sc"), "worn_slot": g.get("s"), "bound": bool(g.get("b")),
                            "trade_until": g.get("tu"), "vendor": g.get("v"),
                            "lines": [str(t) for t in _lua_list(g.get("t")) if isinstance(t, str)],
                            "stats": {str(k): v for k, v in stats.items() if isinstance(v, (int, float))}
                            if isinstance(stats, dict) else None})
        return out

    if not any(k in raw for k in ("worn", "bags", "bank")):
        return None
    return {"ts": int(raw.get("ts") or 0), "worn": items(raw.get("worn")), "bags": items(raw.get("bags")),
            "bank": items(raw.get("bank")) if "bank" in raw else None}


def exploration_payload(raw: Any) -> dict[str, Any] | None:
    """Hauts faits d'exploration d'un perso (me.explore = {t, a = {[haut fait] = {c, d, k = {{id, a, n, f}}}}}) :
    {"ts", "achievements": [{"id", "done", "date", "criteria": [{"id", "asset", "name", "done"}]}]} ; None si
    l'addon ne les a pas lus (pas d'API des hauts faits) ou si c'est illisible."""
    if not isinstance(raw, dict):
        return None
    table = raw.get("a")
    if isinstance(table, list):  # numéros 1, 2, 3… relus comme une liste
        table = dict(enumerate(table, 1))
    if not isinstance(table, dict):
        return None
    ints = lambda v: int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None  # noqa: E731
    out = []
    for key, ach in table.items():
        ach_id = ints(key) if not isinstance(key, str) else (int(key) if key.isdigit() else None)
        if not ach_id or not isinstance(ach, dict):
            continue
        criteria = [{"id": ints(c.get("id")), "asset": ints(c.get("a")) or 0, "name": str(c.get("n") or ""),
                     "done": bool(c.get("f"))}
                    for c in _lua_list(ach.get("k")) if isinstance(c, dict) and ints(c.get("id"))]
        if criteria:
            out.append({"id": ach_id, "done": bool(ach.get("c")), "date": ints(ach.get("d")), "criteria": criteria})
    if not out:
        return None
    out.sort(key=lambda a: a["id"])
    return {"ts": ints(raw.get("t")) or 0, "achievements": out}


def mount_payload(raw: Any) -> dict[str, Any] | None:
    """Vitesse de monture lue en jeu (me.mount = {s = m/s, t}) : {"speed", "ts"} ; None si jamais lue."""
    if not isinstance(raw, dict):
        return None
    speed, ts = raw.get("s"), raw.get("t")
    if not isinstance(speed, (int, float)) or isinstance(speed, bool) or speed <= 0:
        return None
    return {"speed": float(speed), "ts": int(ts) if isinstance(ts, (int, float)) and not isinstance(ts, bool) else 0}


def scans_payload(db: Any) -> list[dict[str, Any]]:
    """Relevés de l'HdV faits en jeu (WowPlannerDB.scans : hôtel → {ts, char, data = "objet:prix:quantité,…",
    names = "objet<tab>nom<tab>qualité" par ligne, addon 1.18 et plus})."""
    scans = db.get("scans") if isinstance(db, dict) else None
    out = []
    for house, entry in (scans or {}).items() if isinstance(scans, dict) else ():
        if isinstance(entry, dict) and isinstance(entry.get("data"), str) and entry.get("ts"):
            out.append({"house": str(house), "ts": entry["ts"], "char": entry.get("char"), "data": entry["data"],
                        "names": entry["names"] if isinstance(entry.get("names"), str) else None})
    return out


def nodes_payload(db: Any) -> list[dict[str, Any]]:
    """Points de récolte relevés en jeu (WowPlannerDB.nodes : carte → liste de {x, y, name, kind, n, t}), tous ; le
    client ne renvoie ensuite que ceux qui ont changé (t plus récent que le dernier envoi)."""
    nodes = db.get("nodes") if isinstance(db, dict) else None
    out = []
    for ui, entries in (nodes or {}).items() if isinstance(nodes, dict) else ():
        if isinstance(entries, dict):  # liste Lua -> dict selon le lecteur de SavedVariables
            entries = [entries[k] for k in sorted(entries, key=lambda k: int(k) if str(k).isdigit() else 0)]
        for n in entries or []:
            if isinstance(n, dict) and str(ui).isdigit() and n.get("name"):
                out.append({"map": int(ui), "x": n.get("x"), "y": n.get("y"), "name": n.get("name"),
                            "kind": n.get("kind"), "t": int(n.get("t") or 0)})
    return out


def gather_loot_payload(db: Any) -> list[dict[str, Any]]:
    """Butin des récoltes sans date (nom du point → {n, kind, items = {objet → {q, h}}}) : totaux du compte, envoyés
    tels quels (le site garde le dernier envoi). Avec l'addon 1.19 ou plus, ce sont les totaux figés à sa mise à jour
    (gatherLootLegacy) : les récoltes suivantes partent datées dans gather_log, sans être comptées deux fois."""
    if not isinstance(db, dict):
        return []
    loot = db["gatherLootLegacy"] if "gatherLootLegacy" in db else db.get("gatherLoot")
    out = []
    for name, entry in (loot or {}).items() if isinstance(loot, dict) else ():
        if not isinstance(entry, dict) or not isinstance(entry.get("items"), dict):
            continue
        items = [{"id": int(k), "q": int(v.get("q") or 0), "h": int(v.get("h") or 0)}
                 for k, v in entry["items"].items() if str(k).isdigit() and isinstance(v, dict)]
        if items and entry.get("n"):
            out.append({"name": str(name), "kind": entry.get("kind") or "", "n": int(entry["n"]), "items": items})
    return out


def gather_log_payload(db: Any) -> list[dict[str, Any]]:
    """Récoltes datées (WowPlannerDB.gatherLog : liste de {t, n = point, k = type, m = carte, i = {objet → quantité}}),
    toutes (l'addon en garde au plus 3 000) ; le site ignore celles déjà reçues."""
    out = []
    for entry in _lua_list(db.get("gatherLog") if isinstance(db, dict) else None):
        if not isinstance(entry, dict) or not isinstance(entry.get("i"), dict):
            continue
        items = {str(k): int(v) for k, v in entry["i"].items() if str(k).isdigit() and isinstance(v, (int, float))}
        if items and entry.get("t") and entry.get("n"):
            out.append({"t": int(entry["t"]), "name": str(entry["n"]), "kind": entry.get("k") or "",
                        "map": int(entry.get("m") or 0), "items": items})
    return out


FARM_SEND = 50  # sessions terminées envoyées à chaque fois (les plus récentes ; le site garde les autres)


def farm_sessions_payload(db: Any) -> list[dict[str, Any]]:
    """Sessions de farm (WowPlannerDB.farm : current = en cours, done = terminées) : les FARM_SEND dernières terminées
    et celle en cours. Le site ne crée pas de doublon (clé : id de la session) et met à jour celle en cours."""
    farm = db.get("farm") if isinstance(db, dict) else None
    if not isinstance(farm, dict):
        return []
    entries = [(s, False) for s in _lua_list(farm.get("done"))[-FARM_SEND:]]
    if isinstance(farm.get("current"), dict):
        entries.append((farm["current"], True))

    def pairs(raw: Any) -> list[tuple[Any, Any]]:
        return list(raw.items()) if isinstance(raw, dict) else []

    out = []
    for s, running in entries:
        if not isinstance(s, dict) or not s.get("id") or not s.get("start"):
            continue
        zones = [{"map": int(z.get("m") or 0), "name": str(z.get("n") or ""), "s": int(z.get("s") or 0)}
                 for _, z in pairs(s.get("zones")) if isinstance(z, dict)]
        items = {str(k): int(v) for k, v in pairs(s.get("items")) if str(k).isdigit() and isinstance(v, (int, float))}
        out.append({
            "id": str(s["id"]), "char": s.get("char"), "realm": s.get("realm"), "start": int(s["start"]),
            "stop": None if running or not s.get("stop") else int(s["stop"]), "last": int(s.get("last") or s["start"]),
            "active": int(s.get("active") or 0), "running": running, "zones": zones, "items": items,
            "names": {str(k): str(v) for k, v in pairs(s.get("names")) if str(k) in items},
            "nodes": {str(k): int(v) for k, v in pairs(s.get("nodes")) if isinstance(v, (int, float))},
            "harvests": int(s.get("harvests") or 0), "money": int(s.get("money") or 0), "note": s.get("note") or None,
            "value": s.get("value"), "per_hour": s.get("perHour"), "price_ts": s.get("priceTs"),
            "approx": bool(s.get("approx")),
        })
    return out


def flights_payload(db: Any) -> list[dict[str, Any]]:
    """Durée des vols chronométrés en jeu (WowPlannerDB.flights : "départ>arrivée" → {s, d, c, n, t}), tous (peu de
    données) ; le site garde la plus récente de chaque trajet."""
    flights = db.get("flights") if isinstance(db, dict) else None
    out = []
    for name, f in (flights or {}).items() if isinstance(flights, dict) else ():
        origin, sep, dest = str(name).partition(">")
        if sep and isinstance(f, dict) and f.get("s"):
            out.append({"from": origin, "to": dest, "s": f["s"], "d": f.get("d"), "c": f.get("c"),
                        "n": f.get("n") or 1, "t": int(f.get("t") or 0)})
    return out


def spells_payload(saved: dict[str, Any]) -> dict[str, Any] | None:
    """Textes des sorts lus en jeu par l'addon (WowPlannerDB.spells : id → {n = nom, d = description, l = langue}),
    au format attendu par /api/addon/sorts ; None s'il n'y en a pas. Un sort inconnu du jeu part sans nom."""
    db = saved.get("WowPlannerDB")
    spells = db.get("spells") if isinstance(db, dict) else None
    if not isinstance(spells, dict):
        return None
    by_locale: dict[str, list[dict[str, Any]]] = {}
    for key, entry in spells.items():
        if not str(key).isdigit() or not isinstance(entry, dict):
            continue
        by_locale.setdefault(str(entry.get("l") or ""), []).append(
            {"id": int(key), "n": entry.get("n") or None, "d": entry.get("d") or None})
    if not by_locale:
        return None
    locale = max(by_locale, key=lambda k: len(by_locale[k]))  # un compte = une langue du jeu, en pratique
    return {"client": VERSION, "locale": locale, "spells": by_locale[locale]}


def hunt_payload(db: Any) -> dict[str, Any]:
    """Relevés de la chasse au trésor (WowPlannerDB.hunt) : quêtes vues en jeu, suites de quêtes et butin des boss."""
    hunt = db.get("hunt") if isinstance(db, dict) else None
    if not isinstance(hunt, dict):
        return {"quests": [], "links": [], "loot": []}
    quests = []
    for qid, entry in (hunt.get("quests") or {}).items():
        if isinstance(entry, dict) and str(qid).isdigit():
            quests.append({**entry, "id": int(qid)})
    links = []
    for key in (hunt.get("links") or {}):
        prev, _, nxt = str(key).partition(">")
        if prev.isdigit() and nxt.isdigit():
            links.append([int(prev), int(nxt)])
    loot = hunt.get("loot")  # liste Lua -> liste, ou table indexée -> dict selon le lecteur de SavedVariables
    if isinstance(loot, dict):
        loot = [loot[k] for k in sorted(loot, key=lambda k: int(k) if str(k).isdigit() else 0)]
    loot = [entry for entry in loot or [] if isinstance(entry, dict)]
    for entry in loot:
        if isinstance(entry.get("items"), dict):
            entry["items"] = list(entry["items"].values())
    return {"quests": quests, "links": links, "loot": loot}


# ====================================================================== site


class ApiError(Exception):
    pass


def _ssl_context() -> ssl.SSLContext:
    try:
        import certifi  # présent dans l'exécutable (certificats à jour sur macOS)
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


class Api:
    def __init__(self, server: str, token: str):
        self.server, self.token = server.rstrip("/"), token.strip()
        self._ssl = _ssl_context()

    def request(self, method: str, path: str, body: Any = None,
                headers: dict[str, str] | None = None) -> tuple[int, dict[str, str], bytes]:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.server + path, data=data, method=method, headers={
            "Authorization": f"Bearer {self.token}", "User-Agent": f"WowPlannerClient/{VERSION}",
            "Accept-Encoding": "identity", **({"Content-Type": "application/json"} if data else {}), **(headers or {}),
        })
        try:
            with urllib.request.urlopen(req, timeout=60, context=self._ssl) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as exc:
            if exc.code == 304:
                return 304, dict(exc.headers), b""
            try:
                message = json.loads(exc.read()).get("error") or exc.reason
            except ValueError:
                message = exc.reason
            raise ApiError(f"{exc.code} : {message}") from None
        except (urllib.error.URLError, OSError) as exc:
            raise ApiError(f"site injoignable ({getattr(exc, 'reason', exc)})") from None

    def me(self) -> dict[str, Any]:
        return json.loads(self.request("GET", "/api/addon/moi")[2])

    def upload(self, path: str, packed: Path, headers: dict[str, str]) -> dict[str, Any]:
        """Envoie un fichier (corps de la requête, lu en continu) ; renvoie la réponse JSON du site."""
        with open(packed, "rb") as fh:
            req = urllib.request.Request(self.server + path, data=fh, method="POST", headers={
                "Authorization": f"Bearer {self.token}", "User-Agent": f"WowPlannerClient/{VERSION}",
                "Content-Type": "application/gzip", "Content-Length": str(packed.stat().st_size), **headers,
            })
            try:
                with urllib.request.urlopen(req, timeout=120, context=self._ssl) as resp:
                    return json.loads(resp.read())
            except urllib.error.HTTPError as exc:
                try:
                    message = json.loads(exc.read()).get("error") or exc.reason
                except ValueError:
                    message = exc.reason
                raise ApiError(f"{exc.code} : {message}") from None
            except (urllib.error.URLError, OSError) as exc:
                raise ApiError(f"site injoignable ({getattr(exc, 'reason', exc)})") from None


# ====================================================================== mise à jour du client


def frozen_target() -> Path | None:
    """Ce qu'il faut remplacer pour mettre le client à jour : l'exécutable (Windows) ou l'app (macOS). None si le
    client tourne depuis ses sources (python wowplanner_client.py) : pas de mise à jour automatique."""
    if not getattr(sys, "frozen", False):
        return None
    exe = Path(sys.executable).resolve()
    if sys.platform == "darwin":
        return next((parent for parent in exe.parents if parent.suffix == ".app"), None)
    return exe


def release_asset(release: Any, platform: str = sys.platform) -> tuple[str, str, str | None] | None:
    """(version, adresse du .zip, empreinte « sha256:… » ou None) de la dernière release GitHub du client pour ce
    système ; None si elle ne le concerne pas."""
    if not isinstance(release, dict):
        return None
    tag = str(release.get("tag_name") or "")
    if not tag.startswith("client-v"):
        return None
    wanted = CLIENT_ASSETS.get(platform)
    for asset in release.get("assets") or []:
        if isinstance(asset, dict) and asset.get("name") == wanted and asset.get("browser_download_url"):
            return tag.removeprefix("client-v"), str(asset["browser_download_url"]), asset.get("digest")
    return None


def fetch(url: str, accept: str = "application/octet-stream", limit: int = MAX_CLIENT_SIZE) -> bytes:
    req = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": f"WowPlannerClient/{VERSION}"})
    try:
        with urllib.request.urlopen(req, timeout=120, context=_ssl_context()) as resp:
            data = resp.read(limit + 1)
    except (urllib.error.URLError, OSError) as exc:
        raise ApiError(f"GitHub injoignable ({getattr(exc, 'reason', exc)})") from None
    if len(data) > limit:
        raise ApiError("fichier trop gros")
    return data


def check_digest(data: bytes, digest: str | None) -> None:
    """Vérifie l'empreinte publiée par GitHub pour le fichier (« sha256:… ») : un téléchargement abîmé ou modifié
    en route est refusé."""
    if not digest:
        return
    kind, _, value = digest.partition(":")
    if kind != "sha256" or hashlib.sha256(data).hexdigest() != value.lower():
        raise ValueError("empreinte du téléchargement incorrecte")


def apply_client_update(target: Path, archive: bytes, platform: str = sys.platform) -> Path:
    """Remplace le client par celui de l'archive de la release (WowPlanner/WowPlanner.exe ou WowPlanner.app).
    L'ancien est gardé à côté (« .old ») jusqu'au prochain lancement : un programme lancé ne peut pas s'effacer, mais
    il peut se renommer. Renvoie ce qu'il faut relancer."""
    with zipfile.ZipFile(io.BytesIO(archive)) as content:
        names = content.namelist()
        if platform == "darwin":
            if not any(n.startswith("WowPlanner/WowPlanner.app/") for n in names):
                raise ValueError("archive sans WowPlanner.app")
            with tempfile.TemporaryDirectory() as tmp:
                zipped = Path(tmp) / "client.zip"
                zipped.write_bytes(archive)
                # ditto garde les droits d'exécution et les liens de l'app (zipfile les perdrait).
                subprocess.run(["ditto", "-x", "-k", str(zipped), str(Path(tmp) / "out")], check=True)
                fresh = Path(tmp) / "out" / "WowPlanner" / "WowPlanner.app"
                old = target.with_name(target.stem + ".old.app")
                shutil.rmtree(old, ignore_errors=True)
                os.replace(target, old)
                shutil.move(str(fresh), str(target))
            return target
        member = next((n for n in names if n.replace("\\", "/").endswith("WowPlanner/WowPlanner.exe")), None)
        if member is None:
            raise ValueError("archive sans WowPlanner.exe")
        data = content.read(member)
    if not data.startswith(b"MZ"):
        raise ValueError("exécutable illisible")
    fresh = target.with_name(target.stem + ".new" + target.suffix)
    old = target.with_name(target.stem + ".old" + target.suffix)
    fresh.write_bytes(data)
    try:
        old.unlink()
    except OSError:
        pass
    os.replace(target, old)
    os.replace(fresh, target)
    return target


def remove_old_client(target: Path | None = None, tries: int = 10, pause: float = 3.0) -> None:
    """Efface l'ancienne version laissée par la dernière mise à jour (au lancement de la nouvelle ; elle peut mettre
    quelques secondes à se fermer, d'où les essais répétés)."""
    target = target or frozen_target()
    if target is None:
        return
    old = target.with_name(target.stem + ".old" + target.suffix)
    for attempt in range(tries):
        try:
            if old.is_dir():
                shutil.rmtree(old)
            elif old.exists():
                old.unlink()
            return
        except OSError:
            if attempt + 1 < tries:
                time.sleep(pause)


def relaunch(target: Path) -> None:
    """Lance la nouvelle version (environnement PyInstaller remis à zéro : elle se décompresse dans son propre
    dossier) ; l'appelant se ferme ensuite."""
    env = {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"}
    if sys.platform == "darwin":
        subprocess.Popen(["open", "-n", str(target)], env=env)
    else:
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen([str(target)], env=env, creationflags=flags, close_fds=True)


# ====================================================================== synchro


class Sync:
    """Une passe de synchro : addon, prix (si l'heure est venue), inventaire (si le jeu a enregistré)."""

    def __init__(self, settings: Settings, log: Callable[[str], None]):
        self.settings, self.log = settings, log
        self.last_prices = 0.0
        self.last_client_check = 0.0
        self.told_version: str | None = None
        self.told_logs: str | None = None
        self.logs_now = False  # « Envoyer maintenant » : aussi le journal en cours d'écriture
        # Appelé avec le client mis à jour à relancer (fenêtre) ; None : mise à jour seulement signalée (--once).
        self.restart: Callable[[Path], None] | None = None

    def update_client(self) -> bool:
        """Installe la dernière version du client si GitHub en a une plus récente. True si le client doit redémarrer."""
        self.last_client_check = time.time()
        try:
            found = release_asset(json.loads(fetch(RELEASES_API, "application/vnd.github+json", 1_000_000)), sys.platform)
        except (ApiError, ValueError):
            return False  # GitHub injoignable : on réessaiera plus tard, sans encombrer le journal
        if found is None or parse_version(found[0]) <= parse_version(VERSION):
            return False
        version, url, digest = found
        target = frozen_target()
        if target is None or self.restart is None:
            if self.told_version != version:
                self.told_version = version
                self.log(f"Nouvelle version du client disponible : {version} ({REPO_URL}/releases/latest).")
            return False
        self.log(f"Nouvelle version du client : {VERSION} → {version}, téléchargement…")
        try:
            archive = fetch(url)
            check_digest(archive, digest)
            target = apply_client_update(target, archive, sys.platform)
        except (ApiError, ValueError, OSError, zipfile.BadZipFile, subprocess.CalledProcessError) as exc:
            self.log(f"Client non mis à jour : {exc}")
            return False
        self.log(f"Client {version} installé : redémarrage…")
        self.restart(target)
        return True

    def root(self) -> Path | None:
        return game_root(self.settings.game_dir) if self.settings.game_dir else None

    def run(self, force_prices: bool = False) -> None:
        if time.time() - self.last_client_check >= CLIENT_CHECK_EVERY and self.update_client():
            return  # le client redémarre dans sa nouvelle version
        root = self.root()
        if root is None:
            self.log("Choisis le dossier du jeu.")
            return
        if not self.settings.token:
            self.log("Colle ton jeton (page Addon WoW du site).")
            return
        api = Api(self.settings.server, self.settings.token)
        try:
            if install_addon(root):
                self.log("Addon installé / mis à jour dans Interface/AddOns (en jeu : /reload).")
        except OSError as exc:
            self.log(f"Impossible d'installer l'addon : {exc}")
        if force_prices or time.time() - self.last_prices >= PRICES_EVERY:
            self.update_addon(api, root)
            self.prices(api, root, force_prices)
        self.inventory(api, root)
        self.spells(api, root)
        if self.settings.send_logs:
            now_too, self.logs_now = self.logs_now, False
            self.combat_logs(api, root, now_too)

    def combat_logs(self, api: Api, root: Path, now_too: bool = False) -> None:
        """Envoie les journaux de combat que le jeu a fini d'écrire (tous, même celui en cours, avec « Envoyer
        maintenant »), puis range dans Logs/Archives ceux déjà envoyés si le joueur l'a choisi."""
        folder = logs_folder(self.settings, root)
        if folder is None or not folder.is_dir():
            if self.told_logs != str(folder):
                self.told_logs = str(folder)
                self.log(f"Dossier des journaux de combat introuvable ({folder}) : le jeu le crée au premier "
                         "/combatlog, ou choisis-le dans « Journaux ».")
            return
        sent, now, done = self.settings.logs_sent, time.time(), 0
        files = combat_logs(folder)
        for key in [k for k in sent if not Path(k).exists()]:
            del sent[key]  # rangé ou supprimé depuis
        for path in files:
            try:
                st = path.stat()
            except OSError:
                continue
            key, mark = str(path), [float(st.st_size), st.st_mtime]
            if st.st_size == 0 or now - st.st_mtime > LOG_MAX_AGE or sent.get(key) == mark:
                continue
            if now - st.st_mtime < LOG_IDLE and not now_too:
                continue  # le jeu y écrit sans doute encore : envoyé dans quelques minutes
            if done >= LOGS_PER_PASS:
                break
            done += 1
            if not self.send_log(api, path, st):
                break  # site injoignable ou quota atteint : on réessaiera au prochain tour
            sent[key] = mark
            self.settings.save()
        if self.settings.archive_logs:
            for path in files:
                try:
                    st = path.stat()
                except OSError:
                    continue
                if sent.get(str(path)) != [float(st.st_size), st.st_mtime] or now - st.st_mtime < ARCHIVE_IDLE:
                    continue
                try:
                    target = archive_log(path)
                except PermissionError:
                    continue  # encore ouvert par le jeu
                except (OSError, zipfile.BadZipFile) as exc:
                    self.log(f"{path.name} non archivé : {exc}")
                    continue
                del sent[str(path)]
                self.settings.save()
                self.log(f"{path.name} rangé dans Archives/{target.name}.")

    def send_log(self, api: Api, path: Path, st: os.stat_result) -> bool:
        """Envoie un journal (s'il n'est pas déjà sur le site). False : réessayer plus tard."""
        try:
            sha = file_sha256(path)
            state = json.loads(api.request("GET", f"/api/addon/journaux/etat?sha256={sha}")[2])
        except ApiError as exc:
            if str(exc).startswith("404"):
                self.log("Le site ne reçoit pas encore les journaux de combat.")
            else:
                self.log(f"Journal de combat non envoyé : {exc}")
            return False
        except (OSError, ValueError) as exc:
            self.log(f"{path.name} illisible : {exc}")
            return True  # on n'insiste pas sur ce fichier tant qu'il ne change pas
        if state.get("known"):
            return True
        packed = config_dir() / "journal-envoi.txt.gz"
        try:
            packed.parent.mkdir(parents=True, exist_ok=True)
            size = gzip_file(path, packed)
            if size > MAX_LOG_UPLOAD:
                self.log(f"{path.name} trop gros pour le site ({size / 1e6:.0f} Mo compressé) : pas envoyé.")
                return True
            self.log(f"Envoi du journal de combat {path.name} ({size / 1e6:.1f} Mo compressé)…")
            result = api.upload("/api/addon/journaux", packed, {
                "X-Sha256": sha, "X-File-Name": path.name, "X-Raw-Size": str(st.st_size),
                "X-File-Mtime": str(int(st.st_mtime)), "X-Tz-Offset": str(tz_offset_minutes(st.st_mtime)),
            })
        except ApiError as exc:
            self.log(f"Journal de combat non envoyé : {exc}")
            return False
        except OSError as exc:
            self.log(f"{path.name} non envoyé : {exc}")
            return False
        finally:
            packed.unlink(missing_ok=True)
        if not result.get("duplicate"):
            self.log(f"Journal {path.name} envoyé : les runs apparaîtront sur le site (Journaux) dans un instant.")
        return True

    def update_addon(self, api: Api, root: Path) -> None:
        """Installe l'addon du site s'il est plus récent que celui du jeu."""
        try:
            remote = json.loads(api.request("GET", "/api/addon/version")[2])
        except ApiError as exc:
            if not str(exc).startswith("404"):  # site plus ancien, sans mise à jour de l'addon : rien à dire
                self.log(f"Mise à jour de l'addon non vérifiée : {exc}")
            return
        except ValueError:
            return
        installed = addon_version(addons_dir(root) / ADDON_NAME)
        if parse_version(remote.get("version")) <= parse_version(installed):
            return
        try:
            archive = api.request("GET", "/api/addon/zip")[2]
            if hashlib.sha256(archive).hexdigest() != remote.get("sha256"):
                raise ValueError("archive abîmée pendant le téléchargement")
            install_addon_zip(root, archive)
        except (ApiError, ValueError, zipfile.BadZipFile, OSError) as exc:
            self.log(f"Addon non mis à jour : {exc}")
            return
        self.log(f"Addon mis à jour : {installed or '?'} → {remote['version']} (en jeu : /reload pour le prendre).")

    def prices(self, api: Api, root: Path, force: bool = False) -> None:
        """Data.lua de l'addon (prix de l'HdV et quêtes de donjon), écrit tel que le site le prépare."""
        headers = {} if force or not self.settings.prices_etag else {"If-None-Match": self.settings.prices_etag}
        try:
            status, resp_headers, body = api.request("GET", "/api/addon/data", headers=headers)
        except ApiError as exc:
            if str(exc).startswith("404"):  # site plus ancien : prix seuls
                self.legacy_prices(api, root, force)
            else:
                self.log(f"Prix non téléchargés : {exc}")
            return
        self.last_prices = time.time()
        if status == 304:
            self.log("Prix et quêtes : rien de nouveau.")
            return
        text = body.decode("utf-8", errors="replace")
        if "WowPlannerData = {" not in text:
            self.log("Données du site illisibles : rien d'écrit.")
            return
        self.write_data(root, text)
        self.settings.prices_etag = resp_headers.get("ETag", "")
        self.settings.save()
        ts = re.search(r"ts = (\d+)", text)
        when = datetime.fromtimestamp(int(ts.group(1)) if ts else 0).strftime("%d/%m %H:%M")
        hunt = re.search(r"found = (\d+), total = (\d+)", text)
        quests = f", quêtes de donjon : {hunt.group(1)}/{hunt.group(2)} repérées" if hunt else ""
        self.log(f"Prix du {when}{quests} : en jeu, /wp maj pour les prendre.")

    @staticmethod
    def write_data(root: Path, text: str) -> None:
        target = addons_dir(root) / ADDON_NAME / "Data.lua"
        tmp = target.with_suffix(".tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, target)

    def legacy_prices(self, api: Api, root: Path, force: bool = False) -> None:
        try:
            headers = {} if force or not self.settings.prices_etag else {"If-None-Match": self.settings.prices_etag}
            status, resp_headers, body = api.request("GET", "/api/addon/prix", headers=headers)
        except ApiError as exc:
            self.log(f"Prix non téléchargés : {exc}")
            return
        self.last_prices = time.time()
        if status == 304:
            self.log("Prix : pas de nouveau relevé.")
            return
        data = json.loads(body)
        self.write_data(root, lua_prices(data))
        self.settings.prices_etag = resp_headers.get("ETag", "")
        self.settings.save()
        when = datetime.fromtimestamp(data.get("ts") or 0).strftime("%d/%m %H:%M")
        self.log(f"Prix du {when} écrits ({len(data.get('items') or [])} objets) : en jeu, /wp maj pour les prendre.")

    def spells(self, api: Api, root: Path) -> None:
        """Textes des sorts lus en jeu par l'addon, envoyés quand le jeu a enregistré son fichier."""
        for path in saved_variables(root):
            try:
                mtime = path.stat().st_mtime
            except OSError:
                continue
            key = f"sorts|{path}"
            if self.settings.sent.get(key) == mtime:
                continue
            try:
                payload = spells_payload(parse_lua_assignments(path.read_text(encoding="utf-8", errors="replace")))
            except LuaError:
                payload = None  # déjà signalé par l'envoi de l'inventaire
            if payload:
                try:
                    result = json.loads(api.request("POST", "/api/addon/sorts", payload)[2])
                except ApiError as exc:
                    if not str(exc).startswith("404"):  # site plus ancien : rien à faire
                        self.log(f"Textes des sorts non envoyés : {exc}")
                        return
                    result = {}
                if result.get("stored"):
                    self.log(f"📖 {result['stored']} texte(s) de sort envoyé(s) au site (bulles des journaux).")
            self.settings.sent[key] = mtime
            self.settings.save()

    def inventory(self, api: Api, root: Path) -> None:
        for path in saved_variables(root):
            try:
                mtime = path.stat().st_mtime
            except OSError:
                continue
            key = str(path)
            if self.settings.sent.get(key) == mtime:
                continue
            try:
                payload = inventory_payload(parse_lua_assignments(path.read_text(encoding="utf-8", errors="replace")))
            except LuaError as exc:
                self.log(f"{path.parent.parent.name} : fichier de l'addon illisible ({exc}).")
                self.settings.sent[key] = mtime
                continue
            if not payload["characters"]:
                self.settings.sent[key] = mtime
                continue
            # Un relevé de l'HdV ne part qu'une fois (il pèse plus lourd que le reste) ; les points de récolte, seulement
            # ceux qui ont changé depuis le dernier envoi.
            payload["scans"] = [s for s in payload["scans"]
                                if self.settings.sent.get(f"hdv|{s['house']}") != s["ts"]]
            nodes_since = self.settings.sent.get(f"recolte|{key}") or 0
            payload["nodes"] = [n for n in payload["nodes"] if n["t"] > nodes_since]
            try:
                result = json.loads(api.request("POST", "/api/addon/inventaire", payload)[2])
            except ApiError as exc:
                self.log(f"Inventaire non envoyé : {exc}")
                return
            self.settings.sent[key] = mtime
            for s in payload["scans"]:
                self.settings.sent[f"hdv|{s['house']}"] = s["ts"]
            if payload["nodes"]:
                self.settings.sent[f"recolte|{key}"] = max(n["t"] for n in payload["nodes"])
            self.settings.save()
            if result.get("updated"):
                self.log("Inventaire envoyé : " + ", ".join(result["updated"]) + ".")
            if result.get("unknown"):
                self.log("Persos inconnus du site (à ajouter dans Mes persos) : " + ", ".join(result["unknown"]) + ".")
            hunt = result.get("hunt") or {}
            if hunt.get("discovered"):
                dungeon = hunt.get("dungeon") or []
                extra = f" dont, pour les donjons : {', '.join(dungeon[:5])}" if dungeon else ""
                self.log(f"🔎 Chasse au trésor : {hunt['discovered']} quête(s) repérée(s) pour la première fois{extra} !")
            if hunt.get("links"):
                self.log(f"🔗 Chasse au trésor : {hunt['links']} suite(s) de quêtes découverte(s) !")
            if (result.get("scans") or {}).get("stored"):
                self.log(f"🏷️ Relevé de l'hôtel des ventes envoyé au site ({result['scans']['items']} objets).")
            if (result.get("nodes") or {}).get("received"):
                self.log(f"🌿 Points de récolte envoyés : {result['nodes']['received']}, dont "
                         f"{result['nodes']['new']} nouveau(x) pour la guilde.")
            if (result.get("gather_loot") or {}).get("changed"):
                self.log(f"🌿 Butin des récoltes envoyé : {result['gather_loot']['changed']} type(s) de point mis à jour "
                         "(taux des composants rares).")
            if (result.get("gather_log") or {}).get("new"):
                self.log(f"🌿 Récoltes datées envoyées : {result['gather_log']['new']} nouvelle(s) (moyennes par période).")
            farm = result.get("farm_sessions") or {}
            if farm.get("new") or farm.get("changed"):
                self.log(f"⏱️ Sessions de farm envoyées : {farm.get('new', 0)} nouvelle(s), {farm.get('changed', 0)} "
                         "mise(s) à jour (page Mes sessions).")
            if (result.get("flights") or {}).get("changed"):
                self.log(f"🦅 Durée des vols envoyée : {result['flights']['changed']} trajet(s) nouveau(x) ou mis à jour pour la guilde.")
            if (result.get("loot") or {}).get("new"):
                self.log(f"💎 Chasse au butin : {result['loot']['new']} objet(s) de boss relevé(s) pour la première fois !")


# ====================================================================== fenêtre


def run_window(settings: Settings) -> None:
    import tkinter as tk
    from tkinter import filedialog, ttk

    messages: queue.Queue[str] = queue.Queue()
    log = lambda text: messages.put(f"{datetime.now():%H:%M:%S}  {text}")  # noqa: E731
    sync = Sync(settings, log)

    def restart(target: Path) -> None:  # appelé par le fil de synchro : la fenêtre se ferme depuis le sien
        def go() -> None:
            try:
                relaunch(target)
            except OSError as exc:
                log(f"Relance impossible ({exc}) : relance WoW Planner à la main.")
                return
            window.destroy()
            os._exit(0)
        window.after(1500, go)

    sync.restart = restart
    wake = threading.Event()
    force = threading.Event()

    def worker() -> None:
        last = 0.0
        while True:
            wake.wait(WATCH_EVERY)
            wake.clear()
            forced = force.is_set()
            force.clear()
            if forced or time.time() - last >= WATCH_EVERY:
                try:
                    sync.run(force_prices=forced)
                except Exception as exc:  # la boucle ne doit jamais s'arrêter
                    log(f"Erreur : {exc}")
                last = time.time()

    window = tk.Tk()
    window.title(f"WoW Planner {VERSION}")
    window.minsize(640, 620)
    logo = None
    try:
        logo = tk.PhotoImage(file=str(bundled_file("logo.png")))
        window.iconphoto(True, logo)
    except (tk.TclError, OSError):
        pass

    def show_terms(first_time: bool) -> bool:
        """Conditions d'utilisation (et à propos) ; au premier lancement, il faut les accepter pour continuer."""
        import webbrowser

        dialog = tk.Toplevel(window)
        dialog.title("Conditions d'utilisation" if first_time else "À propos de WoW Planner")
        box = ttk.Frame(dialog, padding=14)
        box.pack(fill="both", expand=True)
        if logo is not None:
            small = logo.subsample(4)
            picture = ttk.Label(box, image=small)
            picture.image = small  # garder une référence
            picture.pack(anchor="w")
        ttk.Label(box, text=f"WoW Planner {VERSION}", font=("TkDefaultFont", 13, "bold")).pack(anchor="w", pady=(4, 8))
        text = tk.Text(box, width=86, height=20, wrap="word")
        text.insert("1.0", TERMS)
        text.configure(state="disabled")
        text.pack(fill="both", expand=True)
        result = {"ok": not first_time}
        row = ttk.Frame(box)
        row.pack(fill="x", pady=(10, 0))

        def close(ok: bool) -> None:
            result["ok"] = ok or not first_time
            dialog.destroy()

        ttk.Button(row, text="Code source et licence", command=lambda: webbrowser.open(REPO_URL)).pack(side="left")
        ttk.Button(row, text="Site", command=lambda: webbrowser.open(SITE_URL)).pack(side="left", padx=6)
        if first_time:
            ttk.Button(row, text="Quitter", command=lambda: close(False)).pack(side="right")
            ttk.Button(row, text="J'accepte", command=lambda: close(True)).pack(side="right", padx=6)
        else:
            ttk.Button(row, text="Fermer", command=lambda: close(True)).pack(side="right")
        dialog.protocol("WM_DELETE_WINDOW", lambda: close(False))
        dialog.grab_set()
        window.wait_window(dialog)
        return result["ok"]

    if settings.accepted != TERMS_VERSION:
        window.withdraw()
        if not show_terms(True):
            window.destroy()
            return
        settings.accepted = TERMS_VERSION
        settings.save()
        window.deiconify()

    frame = ttk.Frame(window, padding=12)
    frame.pack(fill="both", expand=True)
    frame.columnconfigure(1, weight=1)

    header = ttk.Frame(frame)
    header.grid(row=0, column=0, columnspan=3, sticky="ew", pady=(0, 10))
    if logo is not None:
        icon = logo.subsample(5)
        picture = ttk.Label(header, image=icon)
        picture.image = icon
        picture.pack(side="left", padx=(0, 10))
    titles = ttk.Frame(header)
    titles.pack(side="left")
    ttk.Label(titles, text="WoW Planner", font=("TkDefaultFont", 15, "bold"), foreground="#5f07b6").pack(anchor="w")
    ttk.Label(titles, text="Le lien entre l'addon et le site de la guilde", foreground="#666").pack(anchor="w")
    ttk.Button(header, text="À propos", command=lambda: show_terms(False)).pack(side="right")

    server = tk.StringVar(value=settings.server)
    token = tk.StringVar(value=settings.token)
    game = tk.StringVar(value=settings.game_dir)
    found = tk.StringVar()

    def show_root(*_: Any) -> None:
        root = game_root(game.get()) if game.get() else None
        if root is None:
            found.set("Dossier du jeu introuvable : choisis celui qui contient Interface et WTF.")
        else:
            accounts = len(saved_variables(root))
            found.set(f"Jeu : {root}" + (f" · {accounts} compte(s) avec l'addon" if accounts else ""))

    def browse() -> None:
        chosen = filedialog.askdirectory(title="Dossier du jeu (celui qui contient Interface et WTF)",
                                         initialdir=game.get() or None, mustexist=True)
        if chosen:
            game.set(chosen)
            show_root()

    def save_and_sync() -> None:
        settings.server, settings.token, settings.game_dir = server.get().strip(), token.get().strip(), game.get()
        settings.save()
        show_root()

        def check() -> None:
            try:
                names = Api(settings.server, settings.token).me().get("characters") or []
                log("Connecté au site. Tes persos : " + (", ".join(names) or "aucun") + ".")
            except ApiError as exc:
                log(f"Connexion au site impossible : {exc}")
            force.set()
            wake.set()

        threading.Thread(target=check, daemon=True).start()

    ttk.Label(frame, text="Site").grid(row=1, column=0, sticky="w", pady=3)
    ttk.Entry(frame, textvariable=server).grid(row=1, column=1, columnspan=2, sticky="ew", pady=3)
    ttk.Label(frame, text="Jeton").grid(row=2, column=0, sticky="w", pady=3)
    ttk.Entry(frame, textvariable=token, show="•").grid(row=2, column=1, columnspan=2, sticky="ew", pady=3)
    ttk.Label(frame, text="Dossier du jeu").grid(row=3, column=0, sticky="w", pady=3)
    ttk.Entry(frame, textvariable=game).grid(row=3, column=1, sticky="ew", pady=3)
    ttk.Button(frame, text="Parcourir…", command=browse).grid(row=3, column=2, padx=(6, 0), pady=3)
    ttk.Label(frame, textvariable=found, foreground="#666").grid(row=4, column=0, columnspan=3, sticky="w")

    # Journaux de combat : envoi (au choix du joueur), dossier, archivage.
    logs = ttk.LabelFrame(frame, text="Journaux de combat", padding=(8, 4))
    logs.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(8, 0))
    logs.columnconfigure(1, weight=1)
    send_logs = tk.BooleanVar(value=settings.send_logs)
    archive = tk.BooleanVar(value=settings.archive_logs)
    logs_dir = tk.StringVar(value=settings.logs_dir)

    def save_logs(*_: Any) -> None:
        settings.send_logs, settings.archive_logs = send_logs.get(), archive.get()
        settings.logs_dir = logs_dir.get().strip()
        settings.save()
        archive_box.configure(state="normal" if send_logs.get() else "disabled")

    def browse_logs() -> None:
        auto = logs_folder(Settings(), game_root(game.get()) if game.get() else None)
        chosen = filedialog.askdirectory(title="Dossier des journaux de combat (Logs)", mustexist=True,
                                         initialdir=logs_dir.get() or (str(auto) if auto and auto.is_dir() else None))
        if chosen:
            logs_dir.set(chosen)
            save_logs()

    def send_now() -> None:
        save_logs()
        if not send_logs.get():
            log("Coche d'abord « Envoyer mes journaux de combat ».")
            return
        sync.logs_now = True
        force.set()
        wake.set()

    ttk.Checkbutton(logs, text="Envoyer mes journaux de combat au site (page Journaux)", variable=send_logs,
                    command=save_logs).grid(row=0, column=0, columnspan=3, sticky="w")
    archive_box = ttk.Checkbutton(logs, text="Archiver les journaux envoyés (un zip par jour dans Logs/Archives, "
                                  "puis suppression de l'original)", variable=archive, command=save_logs)
    archive_box.grid(row=1, column=0, columnspan=3, sticky="w")
    ttk.Label(logs, text="Dossier").grid(row=2, column=0, sticky="w", pady=3)
    logs_entry = ttk.Entry(logs, textvariable=logs_dir)
    logs_entry.grid(row=2, column=1, sticky="ew", pady=3, padx=(6, 0))
    logs_entry.bind("<FocusOut>", save_logs)
    ttk.Button(logs, text="Parcourir…", command=browse_logs).grid(row=2, column=2, padx=(6, 0), pady=3)
    ttk.Label(logs, text="Vide : le dossier Logs du jeu. Envoyé 5 min après la fin d'un donjon ; en jeu, "
              "/wp reglages pour activer le journal.", foreground="#666").grid(row=3, column=0, columnspan=2, sticky="w")
    ttk.Button(logs, text="Envoyer maintenant", command=send_now).grid(row=3, column=2, padx=(6, 0), pady=(0, 3))
    save_logs()

    buttons = ttk.Frame(frame)
    buttons.grid(row=6, column=0, columnspan=3, sticky="w", pady=(8, 8))
    ttk.Button(buttons, text="Enregistrer et synchroniser", command=save_and_sync).pack(side="left")
    ttk.Label(buttons, text="  Prix toutes les 20 min · inventaire envoyé après chaque /reload ou déconnexion",
              foreground="#666").pack(side="left")
    journal = tk.Text(frame, height=14, wrap="word", state="disabled")
    journal.grid(row=7, column=0, columnspan=3, sticky="nsew")
    frame.rowconfigure(7, weight=1)
    ttk.Label(frame, text="Gratuit et libre (MIT), sans garantie · logo : ideapub · développé avec l'IA Claude Code",
              foreground="#888").grid(row=8, column=0, columnspan=3, sticky="w", pady=(6, 0))

    def pump() -> None:
        while not messages.empty():
            journal.configure(state="normal")
            journal.insert("end", messages.get() + "\n")
            journal.see("end")
            journal.configure(state="disabled")
        window.after(300, pump)

    show_root()
    log("Laisse cette fenêtre ouverte (ou réduite) pendant que tu joues.")
    threading.Thread(target=worker, daemon=True).start()
    if settings.token and settings.game_dir:
        force.set()
        wake.set()
    pump()
    window.mainloop()


def main() -> None:
    threading.Thread(target=remove_old_client, daemon=True).start()
    settings = Settings.load()
    if "--once" in sys.argv:
        Sync(settings, lambda text: print(text, flush=True)).run(force_prices=True)
        return
    run_window(settings)


if __name__ == "__main__":
    main()
