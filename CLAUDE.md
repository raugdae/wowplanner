# CLAUDE.md — WoW Planner

Contexte pour Claude Code. Le README.md (≈70 Ko, en français) est la documentation de référence : le lire par
section (`grep -n '^#' README.md`) plutôt qu'en entier. Projet perso, sans lien avec le travail chez Bell.

## Ce que c'est

Bot Discord + site web pour une guilde de **World of Warcraft: Forever** (version classique, niveau 60) :
sorties donjon/raid avec inscriptions par rôle, persos et métiers lus dans l'armurerie Blizzard, hôtel des ventes
(relevés toutes les 20 min, courbes, écarts avec l'HdV neutre), rentabilité des métiers, réputation Commerce,
journaux de combat, atelier (commandes entre persos), Conseiller IA (serveur **MCP** sur `POST /mcp`, utilisé par
le connecteur claude.ai « wow »). Plus un **addon WoW** (Lua) et un **client local** (Python, PyInstaller) qui fait
le lien addon ↔ site.

- Dépôt : https://github.com/raugdae/wowplanner (branche `main`), licence MIT.
- Version : `wowplanner/__init__.py` → `__version__` (1.69.0 au 2026-12-29 ; addon 1.21.0, client 1.16.0). Le `version` de `pyproject.toml`
  (1.35.1) n'est **pas** tenu à jour.
- Messages de commit en français, se terminant par la version, ex. `… (v1.51.0)`.

## Stack

- Python ≥ 3.11 (Docker : `python:3.12-slim`). Dépendances (`requirements.txt`) : `discord.py>=2.4,<3`,
  `python-dotenv`, `tzdata`. Le site web est servi par le bot lui-même (aiohttp, fourni par discord.py), pas de
  framework web. Base **SQLite** (`DATA_DIR/wowplanner.db`), tout l'accès dans `wowplanner/db.py`.
- Tests : pytest (`tests/`, `pythonpath = ["."]` dans pyproject).
- Addon : Lua, `addon/WowPlanner/` (interface 16001). `Dungeons.lua` et `zone-*.tga` sont **générés** par
  `tools/addon_dungeons.py --images` ; un test vérifie qu'ils sont à jour.
- Client : `client/wowplanner_client.py`, construit en .exe/.app par `.github/workflows/client.yml` au push d'un tag
  `client-vX.Y.Z` (release GitHub ; le client s'auto-met à jour depuis la dernière release `client-v*`).

## Arborescence (voir README > « Structure » pour le détail fichier par fichier)

```
wowplanner/            paquet principal (python -m wowplanner)
  bot.py, config.py    client Discord, lecture du .env
  cogs/                commandes slash, sorties, persos, armurerie, HdV, synchro de nuit, pont site→bot
  web*.py              pages du site (webui.py = mise en page commune, web.py = serveur/routes)
  assistant.py         outils MCP du Conseiller IA (lecture seule) ; webassistant.py = endpoint /mcp
  static/              CSS, cartes, zones, captures de l'aide (≈13 Mo)
addon/WowPlanner/      addon WoW (Lua)
client/                client local Windows/macOS
deploy/                wowplanner.service (systemd), backup-nas.sh (+ .conf.example)
tools/                 scripts annexes : addon_dungeons.py, combat_demo.py (démo journaux, port 8767),
                       aide/ (demo_build, demo_server, captures Playwright), cartes/icônes/loot wiki, travel_map.py (page Vols),
                       exploration_map.py (sous-zones des hauts faits d'exploration)
tests/                 pytest
```

## Lancer en local (Windows)

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt pytest lupa   # lupa : tests de l'addon (sautés sans lui)
python -m pytest
python -m wowplanner          # nécessite un .env (DISCORD_TOKEN au minimum)
python -m wowplanner.armory_probe "Nom Perso"   # test des clés Blizzard
```

Outils de l'aide : `pip install playwright pillow aiohttp` + `playwright install chromium` (ou `CHROME_PATH`).

## Configuration (.env, jamais commité — modèle : `.env.example`)

Noms seulement : `DISCORD_TOKEN`, `DISCORD_CLIENT_ID`, `DISCORD_CLIENT_SECRET`, `GUILD_ID`, `EVENT_CHANNEL_IDS`,
`TIMEZONE`, `DATA_DIR`, `EMOJI_TANK/HEAL/DPS`, `REMINDER_MINUTES`, `VOICE_CHANNEL_MINUTES`, `VOICE_CATEGORY_ID`,
`BLIZZARD_CLIENT_ID`, `BLIZZARD_CLIENT_SECRET`, `BLIZZARD_REGION`, `AUCTION_HOUSE_ID`, `AUCTION_RULESET`,
`NEUTRAL_AUCTION_HOUSE_ID`, `WEB_PORT`, `WEB_URL`, `WEB_DOMAIN`, `GUEST_KEY`, `GUEST_PASSWORD`, `GUEST_AS`,
`COMPOSE_FILE`, `TRAEFIK_NETWORK`, `TRAEFIK_ENTRYPOINT`, `TRAEFIK_CERTRESOLVER`.
Test du client : `WOWPLANNER_RELEASES_API`.

Le `.env` présent sur ce PC (daté du 2026-11-20) contient de vrais secrets (token du bot, secrets OAuth Discord
et Blizzard) et semble être une copie de celui du serveur (à vérifier) ; il est plus ancien que `.env.example`
(il lui manque notamment les variables `GUEST_*` et `WEB_PORT`).

## Déploiement

Sur un VPS Linux avec Docker (`docker compose up -d --build`, dossier `./data` en 1000:1000), site derrière
**Traefik** via `docker-compose.traefik.yml` (activé par `COMPOSE_FILE` dans le .env). Alternative sans Docker :
systemd (`deploy/wowplanner.service`, `/opt/wowplanner`). Sauvegarde : copie SQLite chaque nuit dans
`data/backups/` (14 gardées) + `deploy/backup-nas.sh` (SFTP/FTP vers un NAS, config `deploy/backup-nas.conf`).
L'adresse du VPS et le domaine ne sont pas dans le dépôt (seulement dans le .env).

## Pièges

- `*.sh` doivent rester en fins de ligne LF (`.gitattributes`), sinon bash échoue sur le serveur.
- Penser à régénérer l'addon (`tools/addon_dungeons.py --images`) quand les données de donjons changent.
- Bumper `__version__` dans `wowplanner/__init__.py` (sert au cache-busting des assets et au serveur MCP).
- Python n'est pas installé sur le PC de travail actuel (seul l'alias Microsoft Store existe) : l'installer avant.

## Fichiers hors git à copier à la main

- `.env` (secrets — à transférer de façon sûre, ou à reprendre du serveur).
- `deploy/backup-nas.conf` s'il existe (absent sur ce PC).
- `tools/combat_demo.db*` : base de démo, recréée à chaque lancement de `combat_demo.py` → inutile de la copier.
- `combatlog-samples/` (vide ici), `data/` (absent ici : la vraie base est sur le serveur).
- Pas de `.venv` ici ; `__pycache__/` à ne pas copier.
