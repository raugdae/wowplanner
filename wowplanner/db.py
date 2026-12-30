"""Persistance SQLite des sorties et des inscriptions (survit aux redémarrages du bot)."""
from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .roles import ROLES

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    message_id   INTEGER PRIMARY KEY,
    guild_id     INTEGER NOT NULL,
    channel_id   INTEGER NOT NULL,
    creator_id   INTEGER NOT NULL,
    instance     TEXT    NOT NULL,
    kind         TEXT    NOT NULL,
    levels       TEXT,
    starts_at    INTEGER NOT NULL,
    tank_cap     INTEGER NOT NULL,
    heal_cap     INTEGER NOT NULL,
    dps_cap      INTEGER NOT NULL,
    description  TEXT,
    cancelled    INTEGER NOT NULL DEFAULT 0,
    created_at   INTEGER NOT NULL,
    reminder_sent    INTEGER NOT NULL DEFAULT 0,
    voice_channel_id INTEGER
);
CREATE INDEX IF NOT EXISTS idx_events_guild_start ON events (guild_id, starts_at);

CREATE TABLE IF NOT EXISTS characters (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL,
    name       TEXT    NOT NULL,
    wow_class  TEXT    NOT NULL,
    race       TEXT    NOT NULL,
    preferred_role TEXT,
    created_at INTEGER NOT NULL,
    UNIQUE (user_id, name COLLATE NOCASE)
);

CREATE TABLE IF NOT EXISTS character_professions (
    character_id INTEGER NOT NULL REFERENCES characters (id) ON DELETE CASCADE,
    profession   TEXT    NOT NULL,
    skill        INTEGER,
    PRIMARY KEY (character_id, profession)
);

-- Recettes vues dans l'armurerie. Nom français et composants récupérés une seule fois (données statiques).
CREATE TABLE IF NOT EXISTS recipes (
    id         INTEGER PRIMARY KEY,
    profession TEXT    NOT NULL,
    name_en    TEXT    NOT NULL,
    name       TEXT,
    reagents   TEXT,
    fetched_at INTEGER
);

CREATE TABLE IF NOT EXISTS character_recipes (
    character_id INTEGER NOT NULL REFERENCES characters (id) ON DELETE CASCADE,
    recipe_id    INTEGER NOT NULL REFERENCES recipes (id),
    PRIMARY KEY (character_id, recipe_id)
);

CREATE TABLE IF NOT EXISTS players (
    user_id    INTEGER PRIMARY KEY,
    battletag  TEXT,
    updated_at INTEGER NOT NULL
);

-- Joueurs vus sur chaque serveur : les listes (BattleTag, métiers) ne montrent que les membres du serveur.
CREATE TABLE IF NOT EXISTS guild_members (
    guild_id INTEGER NOT NULL,
    user_id  INTEGER NOT NULL,
    PRIMARY KEY (guild_id, user_id)
);

CREATE TABLE IF NOT EXISTS signups (
    message_id INTEGER NOT NULL REFERENCES events (message_id) ON DELETE CASCADE,
    user_id    INTEGER NOT NULL,
    role       TEXT    NOT NULL,
    signed_at  REAL    NOT NULL,
    display_name TEXT,
    character_id INTEGER REFERENCES characters (id) ON DELETE SET NULL,
    PRIMARY KEY (message_id, user_id)
);

-- Commandes d'objets à fabriquer, passées à un perso qui connaît la recette.
CREATE TABLE IF NOT EXISTS orders (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id         INTEGER NOT NULL,
    requester_id     INTEGER NOT NULL,
    requester_name   TEXT    NOT NULL,
    recipe_id        INTEGER NOT NULL,
    recipe_name      TEXT    NOT NULL,
    quantity         INTEGER NOT NULL,
    reagents_text    TEXT,
    note             TEXT,
    crafter_character_id INTEGER REFERENCES characters (id) ON DELETE SET NULL,
    crafter_name     TEXT    NOT NULL,
    crafter_user_id  INTEGER NOT NULL,
    status           TEXT    NOT NULL DEFAULT 'pending',
    created_at       INTEGER NOT NULL,
    updated_at       INTEGER NOT NULL,
    crafter_dm_channel_id INTEGER,
    crafter_dm_message_id INTEGER
);
CREATE INDEX IF NOT EXISTS idx_orders_requester ON orders (requester_id);

-- Icônes des objets (hébergées par Blizzard), une seule demande par objet. url NULL : pas d'icône.
CREATE TABLE IF NOT EXISTS item_icons (
    item_id INTEGER PRIMARY KEY,
    url     TEXT
);
-- Infobulle du jeu d'un objet (armory.parse_item, JSON), pour l'infobulle des objets de l'HdV ; data NULL : objet
-- inconnu des données de Forever et de Classic (redemandé plus tard).
CREATE TABLE IF NOT EXISTS item_tooltips (
    item_id    INTEGER PRIMARY KEY,
    data       TEXT,
    fetched_at INTEGER NOT NULL
);

-- Priorités de stats relues chaque nuit dans le guide (clé : spé, ou « hit_caps »), voir statsource.
CREATE TABLE IF NOT EXISTS stat_priorities (
    key        TEXT    PRIMARY KEY,
    value      TEXT    NOT NULL,
    updated_at INTEGER NOT NULL
);

-- Arbres de talents de Forever (données de jeu, pas de perso), redemandés de temps en temps.
CREATE TABLE IF NOT EXISTS talent_trees (
    spec_id    INTEGER PRIMARY KEY,
    class      TEXT,
    position   INTEGER NOT NULL,
    data       TEXT    NOT NULL,
    fetched_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_orders_crafter ON orders (crafter_user_id);

-- Hôtel des ventes (voir auctions.py) : base locale des objets de Forever (recherche d'objets de l'API).
CREATE TABLE IF NOT EXISTS ah_items (
    id             INTEGER PRIMARY KEY,
    name           TEXT    NOT NULL,
    search         TEXT    NOT NULL,
    quality        TEXT,
    class_id       INTEGER,
    class_name     TEXT,
    subclass_id    INTEGER,
    subclass_name  TEXT,
    level          INTEGER,
    required_level INTEGER,
    sell_price     INTEGER,
    stackable      INTEGER NOT NULL DEFAULT 0
    -- + purchase_price, purchase_quantity, name_en, search_en, source, checked_at (voir _migrate)
);
CREATE INDEX IF NOT EXISTS idx_ah_items_class ON ah_items (class_id, subclass_id);
-- Dernier relevé de chaque objet en vente (gardé si l'API ne répond plus : le site montre alors ces prix-là).
CREATE TABLE IF NOT EXISTS ah_latest (
    item_id      INTEGER PRIMARY KEY,
    ts           INTEGER NOT NULL,
    min_price    INTEGER NOT NULL,
    median_price INTEGER NOT NULL,
    quantity     INTEGER NOT NULL,
    listings     INTEGER NOT NULL
);
-- Historique des prix : un relevé par heure pendant 7 jours, puis un par jour (ts à minuit UTC).
CREATE TABLE IF NOT EXISTS ah_prices (
    item_id      INTEGER NOT NULL,
    ts           INTEGER NOT NULL,
    min_price    INTEGER NOT NULL,
    median_price INTEGER NOT NULL,
    quantity     INTEGER NOT NULL,
    listings     INTEGER NOT NULL,
    PRIMARY KEY (item_id, ts)
) WITHOUT ROWID;
-- Hôtel des ventes neutre (Baie-du-Butin), comparé au premier : dernier relevé et historique (même règle que ah_prices).
CREATE TABLE IF NOT EXISTS ah_neutral_latest (
    item_id      INTEGER PRIMARY KEY,
    ts           INTEGER NOT NULL,
    min_price    INTEGER NOT NULL,
    median_price INTEGER NOT NULL,
    quantity     INTEGER NOT NULL,
    listings     INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS ah_neutral_prices (
    item_id      INTEGER NOT NULL,
    ts           INTEGER NOT NULL,
    min_price    INTEGER NOT NULL,
    median_price INTEGER NOT NULL,
    quantity     INTEGER NOT NULL,
    listings     INTEGER NOT NULL,
    PRIMARY KEY (item_id, ts)
) WITHOUT ROWID;
-- Dernier relevé fait en jeu par l'addon (toute la liste de l'HdV d'un coup), par hôtel (« alliance », « neutral ») :
-- plus récent que celui de l'API, son prix le plus bas passe devant dans l'addon et sur la fiche des objets.
CREATE TABLE IF NOT EXISTS ah_ingame (
    house        TEXT    NOT NULL,
    item_id      INTEGER NOT NULL,
    ts           INTEGER NOT NULL,
    min_price    INTEGER NOT NULL,
    quantity     INTEGER NOT NULL,
    PRIMARY KEY (house, item_id)
) WITHOUT ROWID;
-- Points de récolte de la guilde (gather.py) : position de 0 à 1 sur la carte (UiMap) ; hits = relevés reçus.
CREATE TABLE IF NOT EXISTS gather_nodes (
    id        INTEGER PRIMARY KEY,
    map       INTEGER NOT NULL,
    x         REAL    NOT NULL,
    y         REAL    NOT NULL,
    kind      TEXT    NOT NULL,
    name      TEXT    NOT NULL,
    hits      INTEGER NOT NULL DEFAULT 1,
    first_ts  INTEGER NOT NULL,
    last_ts   INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS gather_nodes_map ON gather_nodes (map, name);
-- Butin des récoltes par membre et par nom de point (dernier envoi : totaux cumulés du compte) ; items = JSON
-- {objet: [quantité totale, récoltes où il est tombé]}. Additionné pour la guilde (gather.loot_rates).
CREATE TABLE IF NOT EXISTS gather_loot (
    user_id     INTEGER NOT NULL,
    name        TEXT    NOT NULL,
    kind        TEXT    NOT NULL DEFAULT '',
    n           INTEGER NOT NULL,
    items       TEXT    NOT NULL,
    updated_at  INTEGER NOT NULL,
    PRIMARY KEY (user_id, name)
) WITHOUT ROWID;
-- Récoltes datées (addon 1.19 ou plus, gather.Harvest) : une ligne par récolte ; items = JSON {objet: quantité}.
-- La clé (membre, heure, point) empêche de recompter une récolte renvoyée par une synchro suivante.
CREATE TABLE IF NOT EXISTS gather_harvests (
    user_id  INTEGER NOT NULL,
    t        INTEGER NOT NULL,
    name     TEXT    NOT NULL,
    kind     TEXT    NOT NULL DEFAULT '',
    map      INTEGER NOT NULL DEFAULT 0,
    items    TEXT    NOT NULL,
    PRIMARY KEY (user_id, t, name)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS gather_harvests_t ON gather_harvests (t);
-- Sessions de farm (farm.py), privées : une ligne par session et par membre (clé : id donné par l'addon), mise à
-- jour tant qu'elle est en cours. data : JSON (zones, objets, récoltes, or, valeur affichée en jeu…) ; frozen_* :
-- valeur au relevé de l'HdV le plus proche de la fin (calculée une fois la session terminée).
CREATE TABLE IF NOT EXISTS farm_sessions (
    user_id      INTEGER NOT NULL,
    id           TEXT    NOT NULL,
    character    TEXT    NOT NULL,
    start        INTEGER NOT NULL,
    stop         INTEGER,
    last         INTEGER NOT NULL,
    active       INTEGER NOT NULL,
    running      INTEGER NOT NULL,
    note         TEXT,
    data         TEXT    NOT NULL,
    frozen_value INTEGER,
    frozen_ts    INTEGER,
    frozen_data  TEXT,
    updated_at   INTEGER NOT NULL,
    PRIMARY KEY (user_id, id)
) WITHOUT ROWID;
-- Durée des vols de la guilde (flights.py) : une ligne par trajet, sans garder qui a volé. noted_at : date du vol
-- chronométré (horloge du jeu) ; un envoi plus récent remplace la durée.
CREATE TABLE IF NOT EXISTS flight_times (
    origin      TEXT    NOT NULL,
    dest        TEXT    NOT NULL,
    seconds     INTEGER NOT NULL,
    length      REAL,
    continent   INTEGER NOT NULL DEFAULT 0,
    samples     INTEGER NOT NULL DEFAULT 1,
    noted_at    INTEGER NOT NULL DEFAULT 0,
    updated_at  INTEGER NOT NULL,
    PRIMARY KEY (origin, dest)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS ah_favorites (
    user_id INTEGER NOT NULL,
    item_id INTEGER NOT NULL,
    PRIMARY KEY (user_id, item_id)
);
-- Ventes estimées (voir auctions.estimate_sales) : quantité vendue par objet et par heure (7 jours), puis par jour.
-- ah_sales_cover : heures où l'estimation a pu se faire (hours = 1 par heure, nombre d'heures couvertes par jour) ;
-- un objet sans ligne pour une heure couverte n'a rien vendu.
CREATE TABLE IF NOT EXISTS ah_sales (
    item_id INTEGER NOT NULL,
    ts      INTEGER NOT NULL,
    sold    INTEGER NOT NULL,
    PRIMARY KEY (item_id, ts)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS ah_sales_cover (
    ts    INTEGER PRIMARY KEY,
    hours INTEGER NOT NULL
);
-- Petits réglages persistants (date des dernières données de l'hôtel des ventes…).
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
-- Addon WoW : jeton personnel du client local (seule son empreinte SHA-256 est gardée), un par joueur.
CREATE TABLE IF NOT EXISTS addon_tokens (
    user_id      INTEGER PRIMARY KEY,
    token_hash   TEXT    NOT NULL UNIQUE,
    created_at   INTEGER NOT NULL,
    last_used_at INTEGER,
    checked_at   INTEGER  -- dernière vérification que le joueur est toujours membre du serveur
);
-- Assistant IA (serveur MCP du site) : jeton personnel, en lecture seule, distinct de celui de l'addon.
CREATE TABLE IF NOT EXISTS assistant_tokens (
    user_id      INTEGER PRIMARY KEY,
    token_hash   TEXT    NOT NULL UNIQUE,
    created_at   INTEGER NOT NULL,
    last_used_at INTEGER,
    checked_at   INTEGER  -- dernière vérification que le joueur est toujours membre du serveur
);
-- Addon WoW : sacs et banque vus en jeu (la banque n'est relevée qu'à son ouverture).
CREATE TABLE IF NOT EXISTS game_inventory (
    character_id INTEGER PRIMARY KEY REFERENCES characters (id) ON DELETE CASCADE,
    updated_at   INTEGER NOT NULL,  -- dernier relevé des sacs en jeu
    bank_at      INTEGER,           -- dernière ouverture de la banque (NULL : jamais vue)
    money        INTEGER
);
CREATE TABLE IF NOT EXISTS game_items (
    character_id INTEGER NOT NULL REFERENCES characters (id) ON DELETE CASCADE,
    item_id      INTEGER NOT NULL,
    bags         INTEGER NOT NULL DEFAULT 0,
    bank         INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (character_id, item_id)
) WITHOUT ROWID;
-- Addon WoW : grimoire d'un perso (addon.parse_spellbook, JSON), relu à chaque connexion et déconnexion.
CREATE TABLE IF NOT EXISTS game_spellbook (
    character_id INTEGER PRIMARY KEY REFERENCES characters (id) ON DELETE CASCADE,
    read_at      INTEGER NOT NULL,
    data         TEXT    NOT NULL
);
-- Addon WoW : hauts faits d'exploration lus en jeu (addon.parse_exploration, JSON), remplacés à chaque envoi, et
-- vitesse mesurée sur sa monture (mètres par seconde).
CREATE TABLE IF NOT EXISTS game_exploration (
    character_id INTEGER PRIMARY KEY REFERENCES characters (id) ON DELETE CASCADE,
    read_at      INTEGER,
    data         TEXT,
    mount_speed  REAL,
    mount_at     INTEGER
);
-- Addon WoW : équipement d'un perso (addon.parse_gear, JSON) : pièces portées, dans les sacs et à la banque, avec le
-- texte de leur infobulle. La banque est gardée tant qu'elle n'est pas relue.
CREATE TABLE IF NOT EXISTS game_gear (
    character_id INTEGER PRIMARY KEY REFERENCES characters (id) ON DELETE CASCADE,
    read_at      INTEGER NOT NULL,
    bank_at      INTEGER,
    data         TEXT    NOT NULL
);
-- Addon WoW : recettes vues dans la fenêtre de métier en jeu (gardées quand l'armurerie remplace les siennes).
CREATE TABLE IF NOT EXISTS game_recipes (
    character_id INTEGER NOT NULL REFERENCES characters (id) ON DELETE CASCADE,
    recipe_id    INTEGER NOT NULL REFERENCES recipes (id),
    PRIMARY KEY (character_id, recipe_id)
) WITHOUT ROWID;
-- Quêtes (API Blizzard, namespace static-forever) : celles des zones de donjon, et celles de leurs suites.
CREATE TABLE IF NOT EXISTS quests (
    id          INTEGER PRIMARY KEY,
    title       TEXT,
    area_id     INTEGER,
    kind        TEXT,
    faction     TEXT,     -- « alliance » / « horde » quand Blizzard le précise
    description TEXT,
    xp          INTEGER,
    money       INTEGER,
    items       TEXT,     -- JSON [[id, nom], …]
    fetched_at  INTEGER NOT NULL,
    rep_only    INTEGER   -- 1 : ne rapporte que de la réputation ; NULL : lue avant que ce soit noté (à relire)
);
-- Chasse au trésor : ce que les membres ont vu en jeu (addon), fusionné quête par quête.
CREATE TABLE IF NOT EXISTS quest_givers (
    quest_id    INTEGER PRIMARY KEY,
    title       TEXT,     -- titre vu en jeu (en attendant celui de Blizzard)
    source      TEXT,     -- « npc », « object », « item »
    npc_id      INTEGER,
    npc_name    TEXT,
    map_id      INTEGER,  -- carte du jeu (UiMapID) des coordonnées
    zone        TEXT,
    x           REAL,
    y           REAL,
    quest_level INTEGER,
    min_level   INTEGER,  -- plus bas niveau de joueur à qui elle a été proposée
    factions    TEXT,     -- factions des joueurs qui l'ont vue (« alliance,horde »)
    found_by    TEXT,     -- perso qui l'a repérée en premier
    found_at    INTEGER NOT NULL,
    updated_at  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS quest_links (
    prev_id  INTEGER NOT NULL,
    next_id  INTEGER NOT NULL,
    found_at INTEGER NOT NULL,
    PRIMARY KEY (prev_id, next_id)
) WITHOUT ROWID;
-- Quêtes qui ont avancé dans un donjon (monstre tué, objet ramassé…) : quête de ce donjon, même hors de sa zone Blizzard.
CREATE TABLE IF NOT EXISTS quest_places (
    quest_id   INTEGER NOT NULL,
    group_name TEXT NOT NULL,  -- groupe de quêtes (quests.GROUPS) : nom du donjon
    found_at   INTEGER NOT NULL,
    PRIMARY KEY (quest_id, group_name)
) WITHOUT ROWID;
-- Butin des boss : relevé en jeu (chasse au butin) ou lu dans le journal des rencontres de Blizzard.
CREATE TABLE IF NOT EXISTS boss_loot (
    group_name TEXT NOT NULL,     -- donjon (quests.GROUPS)
    boss       TEXT NOT NULL,     -- nom du boss, tel que vu en jeu ou chez Blizzard
    item_id    INTEGER NOT NULL,
    source     TEXT NOT NULL,     -- « hunt » ou « blizzard »
    seen       INTEGER NOT NULL DEFAULT 1,  -- nombre de fois relevé (chasse)
    found_by   TEXT,
    found_at   INTEGER NOT NULL,
    PRIMARY KEY (group_name, boss, item_id)
) WITHOUT ROWID;
-- Droits du site confiés par un admin du serveur (« Gérer le serveur ») à un membre : rights = "persos,sorties".
CREATE TABLE IF NOT EXISTS site_delegations (
    guild_id   INTEGER NOT NULL,
    user_id    INTEGER NOT NULL,
    rights     TEXT    NOT NULL,
    granted_by INTEGER NOT NULL,
    granted_at INTEGER NOT NULL,
    PRIMARY KEY (guild_id, user_id)
);
-- Journaux de combat envoyés par le client local : fichier brut compressé (gardé 90 jours) et son analyse.
CREATE TABLE IF NOT EXISTS combat_uploads (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id        INTEGER NOT NULL,
    sha256         TEXT    NOT NULL UNIQUE,  -- empreinte du fichier d'origine (non compressé) : doublons
    file_name      TEXT    NOT NULL,
    raw_size       INTEGER NOT NULL,
    stored_size    INTEGER NOT NULL,
    path           TEXT    NOT NULL,         -- relatif à DATA_DIR
    tz_offset      INTEGER NOT NULL DEFAULT 0,  -- minutes à l'est d'UTC, sur le PC qui a enregistré
    file_mtime     INTEGER NOT NULL DEFAULT 0,
    uploaded_at    INTEGER NOT NULL,
    status         TEXT    NOT NULL DEFAULT 'pending',  -- pending, done, error
    message        TEXT,
    build          TEXT,
    advanced       INTEGER,
    first_ts       INTEGER,
    last_ts        INTEGER,
    runs           INTEGER NOT NULL DEFAULT 0,
    raw_deleted_at INTEGER,
    analysis       INTEGER  -- version de l'analyse (COMBAT_ANALYSIS) ; plus ancienne : relancée au démarrage
);
CREATE INDEX IF NOT EXISTS combat_uploads_user ON combat_uploads (user_id, file_name);
-- Un run de donjon ou de raid ; plusieurs membres du groupe peuvent l'avoir enregistré : un seul run, plusieurs sources.
CREATE TABLE IF NOT EXISTS combat_runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    instance_id INTEGER NOT NULL,
    zone        TEXT    NOT NULL,
    kind        TEXT    NOT NULL,  -- donjon, raid
    difficulty  INTEGER NOT NULL,
    start_ts    REAL    NOT NULL,
    end_ts      REAL    NOT NULL,
    players     TEXT    NOT NULL DEFAULT '[]',  -- JSON : [{guid, name}]
    encounters  TEXT    NOT NULL DEFAULT '[]',  -- JSON : [{id, name, start, end, success, …}]
    details     TEXT,  -- JSON : sections, joueurs (classe, spé, ilvl), dégâts et soins par section (voir webcombat.py)
    tracks      TEXT,  -- JSON : positions des joueurs et des monstres pour l'onglet Carte (combatdetails._tracks)
    updated_at  INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS combat_runs_start ON combat_runs (start_ts);
CREATE TABLE IF NOT EXISTS combat_run_sources (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id    INTEGER NOT NULL REFERENCES combat_runs (id) ON DELETE CASCADE,
    upload_id INTEGER NOT NULL REFERENCES combat_uploads (id) ON DELETE CASCADE,
    start_ts  REAL    NOT NULL,
    end_ts    REAL    NOT NULL,
    lines     INTEGER NOT NULL,
    data      TEXT    NOT NULL  -- JSON : le run tel que l'analyse de ce fichier l'a vu
);
CREATE INDEX IF NOT EXISTS combat_run_sources_run ON combat_run_sources (run_id);
CREATE INDEX IF NOT EXISTS combat_run_sources_upload ON combat_run_sources (upload_id);
-- Icônes des sorts vus dans les journaux de combat (API Blizzard), demandées une fois ; url NULL : pas trouvée.
CREATE TABLE IF NOT EXISTS spell_icons (
    spell_id   INTEGER PRIMARY KEY,
    name       TEXT,
    url        TEXT,
    checked_at INTEGER,  -- NULL : pas encore demandée
    description TEXT,    -- texte du jeu actuel (les valeurs chiffrées diffèrent de Forever)
    -- Lu en jeu par l'addon (/wp sorts), envoyé par le client : le vrai texte de Forever.
    game_name TEXT,
    game_description TEXT,
    game_locale TEXT,
    game_read_at INTEGER  -- NULL : pas encore lu en jeu ; lu mais vide : sort inconnu du jeu
);
-- Joueurs vus dans les journaux de combat, lus dans l'armurerie (classe, spé, niveau d'objet, points par arbre) :
-- complète les pages des runs, y compris pour les joueurs hors guilde. found = 0 : introuvable (redemandé plus tard).
CREATE TABLE IF NOT EXISTS combat_players (
    guid       TEXT    PRIMARY KEY,
    name       TEXT    NOT NULL,
    found      INTEGER NOT NULL,
    info       TEXT,  -- JSON : {"class", "spec", "ilvl", "points": [arbre 1, 2, 3], "level"}
    fetched_at INTEGER NOT NULL
);
-- Niveau de chaque joueur au moment d'un run : le journal ne le donne pas (le dernier champ du bloc avancé est le
-- niveau d'objet), l'armurerie seulement le niveau actuel : relevé juste après le run, puis gardé.
CREATE TABLE IF NOT EXISTS combat_run_levels (
    run_id INTEGER NOT NULL,
    guid   TEXT    NOT NULL,
    level  INTEGER NOT NULL,
    PRIMARY KEY (run_id, guid)
) WITHOUT ROWID;
-- Commissions d'artisan (réputation Administration commerciale d'Azeroth, voir commerce.py) : API Blizzard, objet
-- demandé retrouvé par son nom ; quantité (et objet exact) relevés en jeu par l'addon (target_seen = 1).
-- Hauts faits de Forever (données de jeu, voir armory.parse_achievement), relus chaque semaine comme les talents.
CREATE TABLE IF NOT EXISTS achievement_categories (
    id         INTEGER PRIMARY KEY,
    name       TEXT,
    parent_id  INTEGER,
    position   INTEGER NOT NULL DEFAULT 0,
    fetched_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS achievements (
    id          INTEGER PRIMARY KEY,
    category_id INTEGER,
    name        TEXT    NOT NULL,
    description TEXT,
    reward      TEXT,
    legacy      INTEGER NOT NULL DEFAULT 0,  -- rapporte un point d'héritage
    series      INTEGER NOT NULL DEFAULT 0,  -- 1 ou 2 (deux séries presque identiques), 0 : sans point
    position    INTEGER NOT NULL DEFAULT 0,
    icon        TEXT,
    criteria    TEXT,                        -- JSON : critères et montants visés
    fetched_at  INTEGER NOT NULL
);
-- Hauts faits d'un perso (armurerie, /achievements) : obtenus (date) et en cours (critères, JSON), remplacés à
-- chaque lecture.
CREATE TABLE IF NOT EXISTS character_achievements (
    character_id   INTEGER NOT NULL REFERENCES characters (id) ON DELETE CASCADE,
    achievement_id INTEGER NOT NULL,
    completed_at   INTEGER,
    done           INTEGER NOT NULL DEFAULT 0,  -- critères remplis par ce perso (le haut fait vaut pour le compte)
    progress       TEXT,                        -- JSON : {"amount", "children": [[critère, montant, rempli], …]}
    PRIMARY KEY (character_id, achievement_id)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS commerce_writs (
    item_id     INTEGER PRIMARY KEY,
    quest_id    INTEGER,
    name        TEXT    NOT NULL,
    rank        TEXT,
    rep         INTEGER,
    target_id   INTEGER,
    target_qty  INTEGER NOT NULL DEFAULT 1,
    target_seen INTEGER NOT NULL DEFAULT 0,
    fetched_at  INTEGER NOT NULL,
    seen_at     INTEGER
);
"""


@dataclass
class Event:
    message_id: int
    guild_id: int
    channel_id: int
    creator_id: int
    instance: str
    kind: str  # "dungeon" | "raid" | "custom"
    levels: str | None
    starts_at: int  # timestamp unix
    caps: dict[str, int]
    description: str | None = None
    cancelled: bool = False
    created_at: int = field(default_factory=lambda: int(time.time()))
    reminder_sent: bool = False
    # None : pas encore créé · 0 : supprimé ou création impossible · >0 : ID du salon vocal
    voice_channel_id: int | None = None
    # Pseudo de l'organisateur (pour le site, qui n'affiche pas les mentions Discord).
    creator_name: str | None = None

    @property
    def size(self) -> int:
        return sum(self.caps.values())


@dataclass(frozen=True)
class Delegation:
    """Droits du site confiés à un membre par un admin du serveur."""
    user_id: int
    rights: frozenset[str]
    granted_by: int
    granted_at: int


@dataclass
class Signup:
    user_id: int
    role: str
    signed_at: float
    display_name: str | None = None
    character_id: int | None = None
    character_name: str | None = None
    character_class: str | None = None


@dataclass
class Character:
    id: int
    user_id: int
    name: str
    wow_class: str
    race: str
    preferred_role: str | None = None
    # métier -> niveau (None si non renseigné)
    professions: dict[str, int | None] = field(default_factory=dict)
    # Dernière synchro réussie avec l'armurerie (timestamp), None si jamais trouvé.
    armory_synced_at: int | None = None
    # Lus dans l'armurerie : niveau, portrait et rendu en pied (images hébergées par Blizzard).
    level: int | None = None
    avatar_url: str | None = None
    render_url: str | None = None
    # Talents choisis, voir ArmorySheet.talents.
    talents: list | None = None
    # Caractéristiques et objets portés, voir gear.parse_stats / gear.parse_equipment.
    stats: dict | None = None
    equipment: list | None = None
    # Réputations, voir ArmorySheet.reputation_list.
    reputations: list | None = None
    # Où le perso a été déclaré : « web » (vérifié dans l'armurerie à l'ajout), sinon Discord.
    source: str | None = None
    created_at: int | None = None
    # Perso préféré du joueur (un seul) : proposé en premier pour s'inscrire.
    favorite: bool = False


# Persos ajoutés depuis le site (les autres viennent de Discord).
SOURCE_WEB = "web"


# Version du format des détails de recette ; une recette plus ancienne est redemandée à Blizzard.
# 2 : identifiants des composants et de l'objet fabriqué (pour relier les sous-recettes).
# 3 : effet de la recette et infobulle de l'objet fabriqué (stats, effets), pour le site.
# 4 : type de l'objet fabriqué (composant d'artisanat, consommable, armure…), pour classer les recettes.
# 5 : sous-type exact, niveau requis et niveau d'objet, pour l'équipement conseillé sur la fiche perso.
RECIPE_DETAILS_VERSION = 5


@dataclass
class GuildRecipe:
    id: int
    name: str
    reagents: list[tuple[int, str, int | None]] | None  # (qté, nom, id objet) ; None : pas encore récupérés
    crafters: list[str]  # noms des persos qui la connaissent
    crafted_item_id: int | None = None
    crafted_quantity: float = 1.0
    description: str | None = None  # effet de la recette (enchantements)
    item: dict | None = None  # infobulle de l'objet fabriqué, voir armory.parse_item


@dataclass
class Crafter:
    """Un perso d'un membre du serveur qui connaît une recette."""
    character_id: int
    name: str
    user_id: int
    wow_class: str


ORDER_ACTIVE = ("pending", "accepted")


@dataclass
class Order:
    guild_id: int
    requester_id: int
    requester_name: str
    recipe_id: int
    recipe_name: str
    quantity: int
    crafter_character_id: int | None
    crafter_name: str
    crafter_user_id: int
    reagents_text: str | None = None
    note: str | None = None
    status: str = "pending"  # pending | accepted | done | refused | cancelled
    created_at: int = field(default_factory=lambda: int(time.time()))
    updated_at: int = field(default_factory=lambda: int(time.time()))
    crafter_dm_channel_id: int | None = None
    crafter_dm_message_id: int | None = None
    id: int = 0

    @property
    def active(self) -> bool:
        return self.status in ORDER_ACTIVE


class Database:
    def __init__(self, path: Path):
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA journal_mode = WAL")
        self.conn.executescript(SCHEMA)
        self._migrate()
        self.conn.commit()

    def _migrate(self) -> None:
        # v1.0 → v1.1 : pseudo affiché des inscrits.
        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(signups)")}
        if "display_name" not in columns:
            self.conn.execute("ALTER TABLE signups ADD COLUMN display_name TEXT")
        # v1.2 → v1.3 : personnage joué.
        if "character_id" not in columns:
            self.conn.execute(
                "ALTER TABLE signups ADD COLUMN character_id INTEGER REFERENCES characters (id) ON DELETE SET NULL"
            )
        # v1.1 → v1.2 : rappel en MP et salon vocal automatique.
        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(events)")}
        if "reminder_sent" not in columns:
            self.conn.execute("ALTER TABLE events ADD COLUMN reminder_sent INTEGER NOT NULL DEFAULT 0")
        if "voice_channel_id" not in columns:
            self.conn.execute("ALTER TABLE events ADD COLUMN voice_channel_id INTEGER")
        # v1.13 → v1.14 : sorties créées depuis le site.
        if "creator_name" not in columns:
            self.conn.execute("ALTER TABLE events ADD COLUMN creator_name TEXT")
        # v1.3 → v1.4 : synchro des métiers depuis l'armurerie.
        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(characters)")}
        if "armory_synced_at" not in columns:
            self.conn.execute("ALTER TABLE characters ADD COLUMN armory_synced_at INTEGER")
        # v1.5 → v1.6 : niveau et images du perso.
        for column in (
            "level INTEGER", "avatar_url TEXT", "render_url TEXT", "talents TEXT", "stats TEXT", "equipment TEXT",
            "source TEXT",  # v1.13 → v1.14 : persos ajoutés depuis le site
            "favorite INTEGER NOT NULL DEFAULT 0",  # v1.14 → v1.15 : perso préféré
            "reputations TEXT",  # v1.35 → v1.36 : réputations de l'armurerie
        ):
            if column.split()[0] not in columns:
                self.conn.execute(f"ALTER TABLE characters ADD COLUMN {column}")
        # v1.4 → v1.5 : liens entre recettes (composant fabriqué par une autre recette).
        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(recipes)")}
        for column in (
            "crafted_item_id INTEGER", "crafted_qty REAL", "details_version INTEGER",
            "description TEXT", "item_info TEXT",  # v1.5 → v1.6 : ce que fait l'objet
        ):
            if column.split()[0] not in columns:
                self.conn.execute(f"ALTER TABLE recipes ADD COLUMN {column}")
        # v1.17 → v1.18 : prix d'achat chez les marchands (page Rentabilité).
        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(ah_items)")}
        for column in ("purchase_price INTEGER", "purchase_quantity INTEGER NOT NULL DEFAULT 1",
                       # v1.62 → v1.63 : nom anglais (recherche), source de la fiche, date de la dernière vérification
                       "name_en TEXT", "search_en TEXT", "source TEXT", "checked_at INTEGER"):
            if column.split()[0] not in columns:
                self.conn.execute(f"ALTER TABLE ah_items ADD COLUMN {column}")
        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(quests)")}
        if "rep_only" not in columns:  # relues à la prochaine synchro (quests_to_fetch) pour noter la réputation
            self.conn.execute("ALTER TABLE quests ADD COLUMN rep_only INTEGER")
        columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(combat_runs)")}
        if "details" not in columns:  # v1.38 → v1.39 : dégâts et soins des runs
            self.conn.execute("ALTER TABLE combat_runs ADD COLUMN details TEXT")
        if "tracks" not in columns:  # v1.43 : positions (onglet Carte)
            self.conn.execute("ALTER TABLE combat_runs ADD COLUMN tracks TEXT")
        if "analysis" not in {row["name"] for row in self.conn.execute("PRAGMA table_info(combat_uploads)")}:
            self.conn.execute("ALTER TABLE combat_uploads ADD COLUMN analysis INTEGER")
        spell_columns = {row["name"] for row in self.conn.execute("PRAGMA table_info(spell_icons)")}
        for column, kind in (("description", "TEXT"), ("game_name", "TEXT"), ("game_description", "TEXT"),
                             ("game_locale", "TEXT"), ("game_read_at", "INTEGER")):
            if column not in spell_columns:
                self.conn.execute(f"ALTER TABLE spell_icons ADD COLUMN {column} {kind}")
        # Les joueurs déjà inscrits à des sorties sont membres du serveur de ces sorties.
        self.conn.execute(
            """INSERT OR IGNORE INTO guild_members (guild_id, user_id)
               SELECT DISTINCT e.guild_id, s.user_id FROM signups s JOIN events e ON e.message_id = s.message_id"""
        )

    def close(self) -> None:
        self.conn.close()

    # ------------------------------------------------------------------ events

    @staticmethod
    def _row_to_event(row: sqlite3.Row) -> Event:
        return Event(
            message_id=row["message_id"],
            guild_id=row["guild_id"],
            channel_id=row["channel_id"],
            creator_id=row["creator_id"],
            instance=row["instance"],
            kind=row["kind"],
            levels=row["levels"],
            starts_at=row["starts_at"],
            caps={"tank": row["tank_cap"], "heal": row["heal_cap"], "dps": row["dps_cap"]},
            description=row["description"],
            cancelled=bool(row["cancelled"]),
            created_at=row["created_at"],
            reminder_sent=bool(row["reminder_sent"]),
            voice_channel_id=row["voice_channel_id"],
            creator_name=row["creator_name"],
        )

    def create_event(self, ev: Event) -> None:
        with self.conn:
            self.conn.execute(
                """INSERT INTO events (message_id, guild_id, channel_id, creator_id, instance, kind, levels,
                                       starts_at, tank_cap, heal_cap, dps_cap, description, cancelled, created_at,
                                       creator_name)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    ev.message_id, ev.guild_id, ev.channel_id, ev.creator_id, ev.instance, ev.kind, ev.levels,
                    ev.starts_at, ev.caps["tank"], ev.caps["heal"], ev.caps["dps"], ev.description,
                    int(ev.cancelled), ev.created_at, ev.creator_name,
                ),
            )

    def last_event_channel(self, guild_id: int) -> int | None:
        """Salon de la dernière sortie créée sur le serveur (pour le site, sans EVENT_CHANNEL_IDS)."""
        row = self.conn.execute(
            "SELECT channel_id FROM events WHERE guild_id = ? ORDER BY created_at DESC LIMIT 1", (guild_id,)
        ).fetchone()
        return row["channel_id"] if row else None

    def get_event(self, message_id: int) -> Event | None:
        row = self.conn.execute("SELECT * FROM events WHERE message_id = ?", (message_id,)).fetchone()
        return self._row_to_event(row) if row else None

    def upcoming_events(self, guild_id: int, after: int) -> list[Event]:
        rows = self.conn.execute(
            "SELECT * FROM events WHERE guild_id = ? AND cancelled = 0 AND starts_at >= ? ORDER BY starts_at",
            (guild_id, after),
        ).fetchall()
        return [self._row_to_event(r) for r in rows]

    def active_events(self, after: int) -> list[Event]:
        rows = self.conn.execute(
            "SELECT * FROM events WHERE cancelled = 0 AND starts_at >= ? ORDER BY starts_at", (after,)
        ).fetchall()
        return [self._row_to_event(r) for r in rows]

    def set_cancelled(self, message_id: int) -> None:
        with self.conn:
            self.conn.execute("UPDATE events SET cancelled = 1 WHERE message_id = ?", (message_id,))

    def events_to_remind(self, now: int, lead: int) -> list[Event]:
        """Sorties qui commencent dans moins de `lead` secondes et dont le rappel n'est pas parti."""
        rows = self.conn.execute(
            """SELECT * FROM events WHERE cancelled = 0 AND reminder_sent = 0
                   AND starts_at > ? AND starts_at <= ? ORDER BY starts_at""",
            (now, now + lead),
        ).fetchall()
        return [self._row_to_event(r) for r in rows]

    def mark_reminded(self, message_id: int) -> None:
        with self.conn:
            self.conn.execute("UPDATE events SET reminder_sent = 1 WHERE message_id = ?", (message_id,))

    def events_needing_voice(self, now: int, lead: int, late: int) -> list[Event]:
        """Sorties qui commencent dans moins de `lead` secondes (ou ont commencé il y a moins de
        `late` secondes, pour rattraper un redémarrage) et n'ont pas encore de salon vocal."""
        rows = self.conn.execute(
            """SELECT * FROM events WHERE cancelled = 0 AND voice_channel_id IS NULL
                   AND starts_at > ? AND starts_at <= ? ORDER BY starts_at""",
            (now - late, now + lead),
        ).fetchall()
        return [self._row_to_event(r) for r in rows]

    def events_with_voice(self) -> list[Event]:
        rows = self.conn.execute("SELECT * FROM events WHERE voice_channel_id > 0").fetchall()
        return [self._row_to_event(r) for r in rows]

    def set_voice_channel(self, message_id: int, channel_id: int) -> None:
        with self.conn:
            self.conn.execute(
                "UPDATE events SET voice_channel_id = ? WHERE message_id = ?", (channel_id, message_id)
            )

    def delete_event(self, message_id: int) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM events WHERE message_id = ?", (message_id,))

    # ----------------------------------------------------------------- signups

    def get_signups(self, message_id: int) -> list[Signup]:
        rows = self.conn.execute(
            """SELECT s.user_id, s.role, s.signed_at, s.display_name, s.character_id,
                      c.name AS character_name, c.wow_class AS character_class
               FROM signups s LEFT JOIN characters c ON c.id = s.character_id
               WHERE s.message_id = ? ORDER BY s.signed_at""",
            (message_id,),
        ).fetchall()
        return [
            Signup(
                r["user_id"], r["role"], r["signed_at"], r["display_name"],
                r["character_id"], r["character_name"], r["character_class"],
            )
            for r in rows
            if r["role"] in ROLES
        ]

    def upsert_signup(
        self, message_id: int, user_id: int, role: str, display_name: str | None, character_id: int | None = None
    ) -> None:
        """Inscrit ou met à jour. Changer seulement de perso garde la place dans l'ordre d'inscription."""
        with self.conn:
            self.conn.execute(
                """INSERT INTO signups (message_id, user_id, role, signed_at, display_name, character_id)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT (message_id, user_id) DO UPDATE SET
                       signed_at = CASE WHEN role = excluded.role THEN signed_at ELSE excluded.signed_at END,
                       role = excluded.role,
                       display_name = excluded.display_name,
                       character_id = excluded.character_id""",
                (message_id, user_id, role, time.time(), display_name, character_id),
            )

    def delete_signup(self, message_id: int, user_id: int) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM signups WHERE message_id = ? AND user_id = ?", (message_id, user_id))

    # -------------------------------------------------------------- characters

    def _load_characters(self, rows: list[sqlite3.Row]) -> list[Character]:
        characters = [
            Character(
                r["id"], r["user_id"], r["name"], r["wow_class"], r["race"], r["preferred_role"],
                armory_synced_at=r["armory_synced_at"],
                level=r["level"], avatar_url=r["avatar_url"], render_url=r["render_url"],
                talents=json.loads(r["talents"]) if r["talents"] else None,
                stats=json.loads(r["stats"]) if r["stats"] else None,
                equipment=json.loads(r["equipment"]) if r["equipment"] else None,
                reputations=json.loads(r["reputations"]) if r["reputations"] else None,
                source=r["source"], created_at=r["created_at"], favorite=bool(r["favorite"]),
            )
            for r in rows
        ]
        if characters:
            by_id = {c.id: c for c in characters}
            marks = ",".join("?" * len(by_id))
            for p in self.conn.execute(
                f"SELECT * FROM character_professions WHERE character_id IN ({marks}) ORDER BY profession",
                tuple(by_id),
            ):
                by_id[p["character_id"]].professions[p["profession"]] = p["skill"]
        return characters

    def add_character(
        self, user_id: int, name: str, wow_class: str, race: str, preferred_role: str | None = None,
        source: str | None = None,
    ) -> Character:
        """Lève sqlite3.IntegrityError si le joueur a déjà un perso de ce nom."""
        now = int(time.time())
        with self.conn:
            cur = self.conn.execute(
                """INSERT INTO characters (user_id, name, wow_class, race, preferred_role, created_at, source)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (user_id, name, wow_class, race, preferred_role, now, source),
            )
        return Character(cur.lastrowid, user_id, name, wow_class, race, preferred_role, source=source, created_at=now)

    def set_preferred_role(self, character_id: int, role: str | None) -> None:
        with self.conn:
            self.conn.execute("UPDATE characters SET preferred_role = ? WHERE id = ?", (role, character_id))

    def set_favorite(self, user_id: int, character_id: int | None) -> None:
        """Perso préféré du joueur (un seul) ; None : plus aucun."""
        with self.conn:
            self.conn.execute("UPDATE characters SET favorite = 0 WHERE user_id = ?", (user_id,))
            if character_id is not None:
                self.conn.execute(
                    "UPDATE characters SET favorite = 1 WHERE id = ? AND user_id = ?", (character_id, user_id)
                )

    def last_display_name(self, user_id: int) -> str | None:
        """Dernier pseudo connu du joueur (vu à son inscription à une sortie)."""
        row = self.conn.execute(
            """SELECT display_name FROM signups WHERE user_id = ? AND display_name IS NOT NULL
               ORDER BY signed_at DESC LIMIT 1""",
            (user_id,),
        ).fetchone()
        return row["display_name"] if row else None

    def guild_member_ids(self, guild_id: int) -> list[int]:
        return [r["user_id"] for r in self.conn.execute(
            "SELECT user_id FROM guild_members WHERE guild_id = ? ORDER BY user_id", (guild_id,)
        )]

    def get_characters(self, user_id: int) -> list[Character]:
        rows = self.conn.execute(
            "SELECT * FROM characters WHERE user_id = ? ORDER BY name COLLATE NOCASE", (user_id,)
        ).fetchall()
        return self._load_characters(rows)

    def get_character(self, character_id: int) -> Character | None:
        rows = self.conn.execute("SELECT * FROM characters WHERE id = ?", (character_id,)).fetchall()
        found = self._load_characters(rows)
        return found[0] if found else None

    def delete_character(self, user_id: int, character_id: int) -> list[int]:
        """Supprime le perso et renvoie les sorties où il était inscrit (pour mettre leur message à jour)."""
        with self.conn:
            rows = self.conn.execute(
                "SELECT DISTINCT message_id FROM signups WHERE character_id = ?", (character_id,)
            ).fetchall()
            self.conn.execute("DELETE FROM characters WHERE id = ? AND user_id = ?", (character_id, user_id))
        return [r["message_id"] for r in rows]

    # --------------------------------------------------------------- métiers

    def characters_with_profession(self, guild_id: int, profession: str) -> list[tuple[Character, int | None]]:
        """Persos des membres du serveur qui ont ce métier, du plus haut niveau au plus bas."""
        rows = self.conn.execute(
            """SELECT c.*, p.skill FROM characters c
               JOIN character_professions p ON p.character_id = c.id
               JOIN guild_members m ON m.user_id = c.user_id AND m.guild_id = ?
               WHERE p.profession = ?
               ORDER BY p.skill IS NULL, p.skill DESC, c.name COLLATE NOCASE""",
            (guild_id, profession),
        ).fetchall()
        return [(c, r["skill"]) for c, r in zip(self._load_characters(rows), rows)]

    # ------------------------------------------------------- joueurs / serveurs

    def touch_member(self, guild_id: int, user_id: int) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT OR IGNORE INTO guild_members (guild_id, user_id) VALUES (?, ?)", (guild_id, user_id)
            )

    def set_battletag(self, user_id: int, battletag: str | None) -> None:
        with self.conn:
            self.conn.execute(
                """INSERT INTO players (user_id, battletag, updated_at) VALUES (?, ?, ?)
                   ON CONFLICT (user_id) DO UPDATE SET battletag = excluded.battletag,
                                                       updated_at = excluded.updated_at""",
                (user_id, battletag, int(time.time())),
            )

    def get_battletag(self, user_id: int) -> str | None:
        row = self.conn.execute("SELECT battletag FROM players WHERE user_id = ?", (user_id,)).fetchone()
        return row["battletag"] if row else None

    def battletags(self, guild_id: int) -> list[tuple[int, str]]:
        rows = self.conn.execute(
            """SELECT p.user_id, p.battletag FROM players p
               JOIN guild_members m ON m.user_id = p.user_id AND m.guild_id = ?
               WHERE p.battletag IS NOT NULL ORDER BY p.battletag COLLATE NOCASE""",
            (guild_id,),
        ).fetchall()
        return [(r["user_id"], r["battletag"]) for r in rows]

    # -------------------------------------------------------------- armurerie

    def replace_professions(self, character_id: int, skills: dict[str, int | None]) -> None:
        """Remplace tous les métiers du perso (ceux de l'armurerie font foi) et note la synchro."""
        with self.conn:
            self.conn.execute("DELETE FROM character_professions WHERE character_id = ?", (character_id,))
            self.conn.executemany(
                "INSERT INTO character_professions (character_id, profession, skill) VALUES (?, ?, ?)",
                [(character_id, p, s) for p, s in skills.items()],
            )
            self.conn.execute(
                "UPDATE characters SET armory_synced_at = ? WHERE id = ?", (int(time.time()), character_id)
            )

    def set_armory_look(
        self, character_id: int, level: int | None, avatar_url: str | None, render_url: str | None,
        talents: list | None = None,
        stats: dict | None = None,
        equipment: list | None = None,
        reputations: list | None = None,
    ) -> None:
        """Niveau, images, talents, stats, équipement et réputations lus dans l'armurerie (on garde l'ancien si
        l'armurerie n'en donne pas)."""
        dump = lambda v: json.dumps(v, ensure_ascii=False) if v is not None else None  # noqa: E731
        with self.conn:
            self.conn.execute(
                """UPDATE characters SET level = COALESCE(?, level), avatar_url = COALESCE(?, avatar_url),
                                         render_url = COALESCE(?, render_url), talents = COALESCE(?, talents),
                                         stats = COALESCE(?, stats), equipment = COALESCE(?, equipment),
                                         reputations = COALESCE(?, reputations)
                   WHERE id = ?""",
                (level, avatar_url, render_url, dump(talents), dump(stats), dump(equipment), dump(reputations),
                 character_id),
            )

    # ------------------------------------------------------------ item tooltips

    def item_tooltip(self, item_id: int) -> tuple[dict | None, int] | None:
        """(infobulle du jeu ou None si Blizzard ne connaît pas l'objet, date de lecture) ; None : jamais demandée."""
        row = self.conn.execute("SELECT data, fetched_at FROM item_tooltips WHERE item_id = ?", (item_id,)).fetchone()
        if row is None:
            return None
        return (json.loads(row["data"]) if row["data"] else None), int(row["fetched_at"])

    def store_item_tooltip(self, item_id: int, data: dict | None, fetched_at: int) -> None:
        with self.conn:
            self.conn.execute(
                """INSERT INTO item_tooltips (item_id, data, fetched_at) VALUES (?, ?, ?)
                   ON CONFLICT (item_id) DO UPDATE SET data = excluded.data, fetched_at = excluded.fetched_at""",
                (item_id, json.dumps(data, ensure_ascii=False) if data else None, fetched_at),
            )

    # ------------------------------------------------------------ item icons

    def item_icons(self, item_ids: set[int] | list[int]) -> dict[int, str]:
        ids = [i for i in item_ids if isinstance(i, int)]
        if not ids:
            return {}
        rows = self.conn.execute(
            f"SELECT item_id, url FROM item_icons WHERE item_id IN ({','.join('?' * len(ids))})", ids
        ).fetchall()
        return {r["item_id"]: r["url"] for r in rows if r["url"]}

    def set_item_icons(self, icons: dict[int, str | None]) -> None:
        with self.conn:
            self.conn.executemany(
                "INSERT OR REPLACE INTO item_icons (item_id, url) VALUES (?, ?)", list(icons.items())
            )

    # ------------------------------------------------------------ stat priorities

    def set_stat_priorities(self, specs: dict[str, list[str]], caps: dict[str, float]) -> None:
        now = int(time.time())
        rows = [(spec, json.dumps(tokens), now) for spec, tokens in specs.items()]
        if caps:
            rows.append(("hit_caps", json.dumps(caps), now))
        with self.conn:
            self.conn.executemany(
                "INSERT OR REPLACE INTO stat_priorities (key, value, updated_at) VALUES (?, ?, ?)", rows
            )

    def stat_priorities(self) -> tuple[dict[str, list[str]], dict[str, float], int | None]:
        """(priorités par spé, caps de toucher, date de la dernière lecture réussie du guide)."""
        specs: dict[str, list[str]] = {}
        caps: dict[str, float] = {}
        last = None
        for r in self.conn.execute("SELECT key, value, updated_at FROM stat_priorities"):
            if r["key"] == "hit_caps":
                caps = json.loads(r["value"])
            else:
                specs[r["key"]] = json.loads(r["value"])
            last = max(last or 0, r["updated_at"])
        return specs, caps, last

    # ------------------------------------------------------------ talent trees

    def replace_talent_trees(self, trees: list[dict]) -> None:
        """Remplace tous les arbres (dans l'ordre du jeu), voir armory.parse_talent_tree."""
        now = int(time.time())
        with self.conn:
            self.conn.execute("DELETE FROM talent_trees")
            self.conn.executemany(
                "INSERT OR REPLACE INTO talent_trees (spec_id, class, position, data, fetched_at) VALUES (?, ?, ?, ?, ?)",
                [(t["spec_id"], t["class"], i, json.dumps(t, ensure_ascii=False), now) for i, t in enumerate(trees)],
            )

    def talent_trees(self, wow_class: str | None = None) -> list[dict]:
        rows = self.conn.execute(
            "SELECT data FROM talent_trees" + (" WHERE class = ?" if wow_class else "") + " ORDER BY position",
            (wow_class,) if wow_class else (),
        ).fetchall()
        return [json.loads(r["data"]) for r in rows]

    def talent_trees_age(self) -> float | None:
        """Secondes depuis la dernière récupération des arbres, None s'il n'y en a pas."""
        row = self.conn.execute("SELECT MIN(fetched_at) AS t FROM talent_trees").fetchone()
        return time.time() - row["t"] if row and row["t"] else None

    # ------------------------------------------------------------ hauts faits

    def replace_achievement_catalog(self, categories: list[dict], achievements: list[dict]) -> None:
        """Remplace le catalogue des hauts faits, voir armory.parse_achievement_category / parse_achievement
        (champ "icon" en plus)."""
        now = int(time.time())
        with self.conn:
            self.conn.execute("DELETE FROM achievement_categories")
            self.conn.execute("DELETE FROM achievements")
            self.conn.executemany(
                "INSERT OR REPLACE INTO achievement_categories (id, name, parent_id, position, fetched_at)"
                " VALUES (?, ?, ?, ?, ?)",
                [(c["id"], c.get("name"), c.get("parent_id"), c.get("position") or 0, now) for c in categories],
            )
            self.conn.executemany(
                """INSERT OR REPLACE INTO achievements (id, category_id, name, description, reward, legacy, series,
                                                       position, icon, criteria, fetched_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [(a["id"], a.get("category_id"), a["name"], a.get("description"), a.get("reward"),
                  int(bool(a.get("legacy"))), a.get("series") or 0, a.get("position") or 0, a.get("icon"),
                  json.dumps(a.get("criteria"), ensure_ascii=False) if a.get("criteria") is not None else None, now)
                 for a in achievements],
            )

    def achievement_catalog_age(self) -> float | None:
        """Secondes depuis la dernière lecture du catalogue des hauts faits, None s'il est vide."""
        row = self.conn.execute("SELECT MIN(fetched_at) AS t FROM achievements").fetchone()
        return time.time() - row["t"] if row and row["t"] else None

    def achievement_catalog(self) -> tuple[list[dict], list[dict]]:
        """(catégories, hauts faits), dans l'ordre du jeu ; mêmes champs que replace_achievement_catalog."""
        categories = [dict(r) for r in self.conn.execute(
            "SELECT id, name, parent_id, position FROM achievement_categories ORDER BY position, id")]
        achievements = []
        for r in self.conn.execute(
            """SELECT id, category_id, name, description, reward, legacy, series, position, icon, criteria
               FROM achievements ORDER BY position, id"""
        ):
            a = dict(r)
            a["legacy"] = bool(a["legacy"])
            a["criteria"] = json.loads(a["criteria"]) if a["criteria"] else None
            achievements.append(a)
        return categories, achievements

    def replace_character_achievements(self, character_id: int, achievements: list[dict]) -> None:
        """Remplace les hauts faits du perso, voir armory.parse_character_achievements."""
        with self.conn:
            self.conn.execute("DELETE FROM character_achievements WHERE character_id = ?", (character_id,))
            self.conn.executemany(
                """INSERT OR REPLACE INTO character_achievements (character_id, achievement_id, completed_at, done,
                                                                 progress) VALUES (?, ?, ?, ?, ?)""",
                [(character_id, a["id"], a.get("completed_at"), int(bool(a.get("done"))),
                  json.dumps({"amount": a.get("amount") or 0, "children": a.get("children") or []}))
                 for a in achievements],
            )

    def member_achievements(self, user_id: int) -> list[dict]:
        """Hauts faits de tous les persos d'un membre (lien par l'id Discord) : une ligne par perso et haut fait,
        {"character_id", "character_name", "wow_class", "achievement_id", "completed_at", "done", "progress"}.
        Le regroupement (un haut fait compté une fois) se fait dans weblegacy.merge_member_achievements."""
        rows = self.conn.execute(
            """SELECT c.id AS character_id, c.name AS character_name, c.wow_class, a.achievement_id, a.completed_at,
                      a.done, a.progress
               FROM character_achievements a JOIN characters c ON c.id = a.character_id
               WHERE c.user_id = ? ORDER BY c.id""",
            (user_id,),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["done"] = bool(d["done"])
            d["progress"] = json.loads(d["progress"]) if d["progress"] else {}
            out.append(d)
        return out

    def all_characters(self) -> list[Character]:
        return self._load_characters(self.conn.execute("SELECT * FROM characters ORDER BY id").fetchall())

    def guild_characters(self, guild_id: int) -> list[Character]:
        rows = self.conn.execute(
            """SELECT c.* FROM characters c
               JOIN guild_members m ON m.user_id = c.user_id AND m.guild_id = ?
               ORDER BY c.name COLLATE NOCASE""",
            (guild_id,),
        ).fetchall()
        return self._load_characters(rows)

    # ---------------------------------------------------------------- recettes

    def replace_character_recipes(self, character_id: int, known: dict[str, list[tuple[int, str]]]) -> None:
        """Remplace les recettes connues du perso (armurerie) ; crée les recettes encore inconnues."""
        with self.conn:
            self.conn.executemany(
                "INSERT OR IGNORE INTO recipes (id, profession, name_en) VALUES (?, ?, ?)",
                [(rid, prof, name) for prof, items in known.items() for rid, name in items],
            )
            self.conn.execute("DELETE FROM character_recipes WHERE character_id = ?", (character_id,))
            self.conn.executemany(
                "INSERT OR IGNORE INTO character_recipes (character_id, recipe_id) VALUES (?, ?)",
                [(character_id, rid) for items in known.values() for rid, _ in items],
            )
            # Les recettes vues en jeu (addon) restent : l'armurerie n'en montre qu'une partie.
            self.conn.execute(
                """INSERT OR IGNORE INTO character_recipes (character_id, recipe_id)
                   SELECT character_id, recipe_id FROM game_recipes WHERE character_id = ?""",
                (character_id,),
            )

    def recipes_missing_details(self, profession: str | None = None) -> list[int]:
        """Recettes dont le nom français et les composants n'ont pas encore été récupérés
        (ou l'ont été dans un ancien format)."""
        sql = "SELECT id FROM recipes WHERE (details_version IS NULL OR details_version < ?)"
        args: tuple = (RECIPE_DETAILS_VERSION,)
        if profession:
            sql += " AND profession = ?"
            args += (profession,)
        return [r["id"] for r in self.conn.execute(sql + " ORDER BY id", args)]

    def all_recipe_ids(self) -> list[int]:
        """Toutes les recettes connues (pour /admin sync, qui redemande tous les détails)."""
        return [r["id"] for r in self.conn.execute("SELECT id FROM recipes ORDER BY id")]

    def set_recipe_details(
        self,
        recipe_id: int,
        name: str,
        reagents: list[tuple[int, str, int | None]],
        crafted_item_id: int | None = None,
        crafted_quantity: float = 1.0,
        description: str | None = None,
        item_info: dict | None = None,
    ) -> None:
        with self.conn:
            self.conn.execute(
                """UPDATE recipes SET name = ?, reagents = ?, crafted_item_id = ?, crafted_qty = ?, description = ?,
                                      item_info = ?, details_version = ?, fetched_at = ? WHERE id = ?""",
                (
                    name, json.dumps(reagents, ensure_ascii=False), crafted_item_id, crafted_quantity, description,
                    json.dumps(item_info, ensure_ascii=False) if item_info else None,
                    RECIPE_DETAILS_VERSION, int(time.time()), recipe_id,
                ),
            )

    def guild_recipes(self, guild_id: int, profession: str | None = None) -> list[GuildRecipe]:
        """Recettes (d'un métier, ou de tous) connues par au moins un perso d'un membre du serveur."""
        rows = self.conn.execute(
            """SELECT r.id, r.name, r.name_en, r.reagents, r.crafted_item_id, r.crafted_qty,
                      r.description, r.item_info, c.name AS character_name
               FROM recipes r
               JOIN character_recipes cr ON cr.recipe_id = r.id
               JOIN characters c ON c.id = cr.character_id
               JOIN guild_members m ON m.user_id = c.user_id AND m.guild_id = ?
               WHERE (? IS NULL OR r.profession = ?)
               ORDER BY c.name COLLATE NOCASE""",
            (guild_id, profession, profession),
        ).fetchall()
        by_id: dict[int, GuildRecipe] = {}
        for r in rows:
            recipe = by_id.get(r["id"])
            if recipe is None:
                reagents = None
                if r["reagents"]:
                    # Ancien format : (qté, nom) sans id d'objet.
                    reagents = [(x[0], x[1], x[2] if len(x) > 2 else None) for x in json.loads(r["reagents"])]
                recipe = by_id[r["id"]] = GuildRecipe(
                    r["id"], r["name"] or r["name_en"], reagents, [],
                    r["crafted_item_id"], r["crafted_qty"] or 1.0,
                    r["description"], json.loads(r["item_info"]) if r["item_info"] else None,
                )
            if r["character_name"] not in recipe.crafters:
                recipe.crafters.append(r["character_name"])
        return list(by_id.values())

    # ---------------------------------------------------------------- site web

    def character_recipe_ids(self, character_id: int) -> set[int]:
        rows = self.conn.execute("SELECT recipe_id FROM character_recipes WHERE character_id = ?", (character_id,))
        return {r["recipe_id"] for r in rows}

    def known_guild_ids(self) -> list[int]:
        return [r["guild_id"] for r in self.conn.execute("SELECT DISTINCT guild_id FROM guild_members ORDER BY guild_id")]

    def recipe_crafters(self, guild_id: int) -> dict[int, list[Crafter]]:
        """recette -> persos des membres du serveur qui la connaissent (triés par nom)."""
        rows = self.conn.execute(
            """SELECT cr.recipe_id, c.id, c.name, c.user_id, c.wow_class
               FROM character_recipes cr
               JOIN characters c ON c.id = cr.character_id
               JOIN guild_members m ON m.user_id = c.user_id AND m.guild_id = ?
               ORDER BY c.name COLLATE NOCASE""",
            (guild_id,),
        )
        result: dict[int, list[Crafter]] = {}
        for r in rows:
            result.setdefault(r["recipe_id"], []).append(Crafter(r["id"], r["name"], r["user_id"], r["wow_class"]))
        return result

    # --------------------------------------------------------------- réglages

    def get_setting(self, key: str) -> str | None:
        row = self.conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None

    def set_setting(self, key: str, value: str) -> None:
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, value))

    # ---------------------------------------------------------- hôtel des ventes

    def upsert_ah_items(self, items: list, now: int | None = None) -> None:
        """Objets de la base locale (auctions.ItemRecord), remplacés s'ils existent déjà ; sauf un nom lu en jeu,
        gardé face à un nom seulement anglais de Blizzard (les autres données de Blizzard sont prises)."""
        now = int(time.time()) if now is None else now
        with self.conn:
            self.conn.executemany(
                """INSERT INTO ah_items (id, name, search, quality, class_id, class_name, subclass_id,
                                        subclass_name, level, required_level, sell_price, stackable,
                                        purchase_price, purchase_quantity, name_en, search_en, source, checked_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT (id) DO UPDATE SET
                     name = CASE WHEN keep THEN ah_items.name ELSE excluded.name END,
                     search = CASE WHEN keep THEN ah_items.search ELSE excluded.search END,
                     source = CASE WHEN keep THEN ah_items.source ELSE excluded.source END,
                     quality = excluded.quality, class_id = excluded.class_id, class_name = excluded.class_name,
                     subclass_id = excluded.subclass_id, subclass_name = excluded.subclass_name,
                     level = excluded.level, required_level = excluded.required_level,
                     sell_price = excluded.sell_price, stackable = excluded.stackable,
                     purchase_price = excluded.purchase_price, purchase_quantity = excluded.purchase_quantity,
                     name_en = excluded.name_en, search_en = excluded.search_en, checked_at = excluded.checked_at"""
                .replace("keep", "(ah_items.source = 'jeu' AND excluded.source IN ('anglais', 'aucun'))"),
                [
                    (i.id, i.name, i.search, i.quality, i.class_id, i.class_name, i.subclass_id, i.subclass_name,
                     i.level, i.required_level, i.sell_price, int(i.stackable), i.purchase_price, i.purchase_quantity,
                     i.name_en, i.search_en, i.source, now)
                    for i in items
                ],
            )

    def store_game_item_names(self, items: list) -> int:
        """Objets nommés par le jeu (auctions.game_item) : remplissent les fiches absentes, provisoires ou seulement
        en anglais, jamais celles de Blizzard en français. Vérifiées auprès de Blizzard au prochain relevé de l'HdV
        (checked_at = 0). Renvoie le nombre de fiches créées ou nommées."""
        before = self.conn.total_changes
        with self.conn:
            self.conn.executemany(
                """INSERT INTO ah_items (id, name, search, quality, class_id, class_name, subclass_id, subclass_name,
                                        stackable, source, checked_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, 'jeu', 0)
                   ON CONFLICT (id) DO UPDATE SET
                     name = excluded.name, search = excluded.search, source = 'jeu',
                     quality = COALESCE(ah_items.quality, excluded.quality),
                     class_id = COALESCE(ah_items.class_id, excluded.class_id),
                     class_name = COALESCE(ah_items.class_name, excluded.class_name),
                     subclass_id = COALESCE(ah_items.subclass_id, excluded.subclass_id),
                     subclass_name = COALESCE(ah_items.subclass_name, excluded.subclass_name)
                   WHERE ah_items.source IN ('aucun', 'anglais')
                      OR (ah_items.source = 'jeu' AND ah_items.name <> excluded.name)""",
                [(i.id, i.name, i.search, i.quality, i.class_id, i.class_name, i.subclass_id, i.subclass_name)
                 for i in items],
            )
        return self.conn.total_changes - before

    def touch_ah_items(self, item_ids: list[int], now: int) -> None:
        """Fiches vérifiées auprès de Blizzard sans rien de nouveau : redemandées dans une semaine."""
        with self.conn:
            self.conn.executemany("UPDATE ah_items SET checked_at = ? WHERE id = ?", [(now, i) for i in item_ids])

    def ah_class_names(self) -> dict[tuple[int, int], tuple[str | None, str | None]]:
        """(type, sous-type) → noms français, d'après les fiches de Blizzard du catalogue."""
        rows = self.conn.execute(
            """SELECT class_id, subclass_id, MAX(class_name), MAX(subclass_name) FROM ah_items
               WHERE class_id IS NOT NULL AND subclass_id IS NOT NULL AND class_name IS NOT NULL
                 AND COALESCE(source, 'forever') IN ('forever', 'classic', 'anglais')
               GROUP BY class_id, subclass_id""")
        return {(r[0], r[1]): (r[2], r[3]) for r in rows}

    def ah_unnamed_on_sale(self, examples: int = 5) -> tuple[int, list[int]]:
        """Objets en vente sans nom (pas de fiche, ou fiche provisoire « Objet 123 ») : (nombre, quelques numéros)."""
        sql = """FROM ah_latest l LEFT JOIN ah_items i ON i.id = l.item_id
                 WHERE i.id IS NULL OR i.source = 'aucun'"""
        count = self.conn.execute(f"SELECT COUNT(*) {sql}").fetchone()[0]
        ids = [r[0] for r in self.conn.execute(f"SELECT l.item_id {sql} ORDER BY l.listings DESC LIMIT ?", (examples,))]
        return count, ids

    def ah_items_map(self, item_ids: set[int] | list[int]) -> dict[int, sqlite3.Row]:
        """Objets du catalogue (nom, qualité, prix marchands, icône) avec leur dernier prix à l'HdV s'il est en
        vente (min_price, median_price, quantity, listings ; NULL sinon)."""
        ids = sorted({i for i in item_ids if isinstance(i, int)})
        result: dict[int, sqlite3.Row] = {}
        for start in range(0, len(ids), 500):  # limite de paramètres de SQLite
            chunk = ids[start:start + 500]
            rows = self.conn.execute(
                f"""SELECT i.*, l.min_price, l.median_price, l.quantity, l.listings, ic.url AS icon
                    FROM ah_items i LEFT JOIN ah_latest l ON l.item_id = i.id
                    LEFT JOIN item_icons ic ON ic.item_id = i.id
                    WHERE i.id IN ({','.join('?' * len(chunk))})""",
                chunk,
            )
            result.update({r["id"]: r for r in rows})
        return result

    def ah_tradeskill_on_sale(self, subclass_id: int) -> list[sqlite3.Row]:
        """Matières premières (artisanat, ce sous-type) en vente à l'HdV, avec prix marchand de revente."""
        return self.conn.execute(
            """SELECT l.*, i.name, i.quality, i.sell_price, ic.url AS icon
               FROM ah_latest l JOIN ah_items i ON i.id = l.item_id
               LEFT JOIN item_icons ic ON ic.item_id = l.item_id
               WHERE i.class_id = 7 AND i.subclass_id = ? ORDER BY l.min_price DESC""",
            (subclass_id,),
        ).fetchall()

    def ah_item_count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM ah_items").fetchone()[0]

    def ah_unknown_items(self, limit: int, recheck_before: int = 0) -> list[int]:
        """Objets vus à l'HdV (en vente, à l'hôtel neutre, en jeu ou dans l'historique) sans fiche, puis ceux dont la
        fiche est incertaine (nom du jeu, anglais ou provisoire) et vérifiée avant `recheck_before` : à demander un par
        un à Blizzard. Les objets sans fiche d'abord, les plus vendus en tête."""
        rows = self.conn.execute(
            """SELECT x.item_id FROM (SELECT item_id FROM ah_latest UNION SELECT item_id FROM ah_neutral_latest
                                      UNION SELECT item_id FROM ah_ingame UNION SELECT item_id FROM ah_prices) x
               LEFT JOIN ah_items i ON i.id = x.item_id LEFT JOIN ah_latest l ON l.item_id = x.item_id
               WHERE i.id IS NULL OR (i.source IN ('jeu', 'anglais', 'aucun') AND COALESCE(i.checked_at, 0) < ?)
               ORDER BY i.id IS NOT NULL, l.listings IS NULL, l.listings DESC, x.item_id LIMIT ?""",
            (recheck_before, limit),
        )
        return [r[0] for r in rows]

    def ah_missing_icons(self, limit: int) -> list[int]:
        rows = self.conn.execute(
            """SELECT l.item_id FROM ah_latest l LEFT JOIN item_icons ic ON ic.item_id = l.item_id
               WHERE ic.item_id IS NULL ORDER BY l.listings DESC LIMIT ?""",
            (limit,),
        )
        return [r[0] for r in rows]

    def store_ah_snapshot(self, ts: int, points: dict, neutral: bool = False) -> None:
        """Relevé complet (objet → auctions.PricePoint) : historique, et remplace la liste des objets en vente.
        neutral : relevé de l'hôtel des ventes neutre (tables ah_neutral_…)."""
        prices, latest = ("ah_neutral_prices", "ah_neutral_latest") if neutral else ("ah_prices", "ah_latest")
        rows = [(item_id, ts, p.min_price, p.median_price, p.quantity, p.listings) for item_id, p in points.items()]
        with self.conn:
            self.conn.executemany(
                f"""INSERT OR REPLACE INTO {prices} (item_id, ts, min_price, median_price, quantity, listings)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                rows,
            )
            self.conn.execute(f"DELETE FROM {latest}")
            self.conn.executemany(
                f"""INSERT INTO {latest} (item_id, ts, min_price, median_price, quantity, listings)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                rows,
            )

    def store_ingame_scan(self, house: str, ts: int, items: dict[int, tuple[int, int]]) -> bool:
        """Relevé complet fait en jeu : remplace le précédent du même hôtel s'il est plus récent. False : ignoré."""
        if ts <= (self.ah_ingame_time(house) or 0):
            return False
        with self.conn:
            self.conn.execute("DELETE FROM ah_ingame WHERE house = ?", (house,))
            self.conn.executemany(
                "INSERT INTO ah_ingame (house, item_id, ts, min_price, quantity) VALUES (?, ?, ?, ?, ?)",
                [(house, item, ts, price, qty) for item, (price, qty) in items.items()],
            )
        return True

    def store_gather_nodes(self, nodes: list[Any], now: int) -> int:
        """Points de récolte reçus (gather.Node) : un point du même nom à moins de 15 mètres est le même (relevé une
        fois de plus), sinon il est ajouté. Renvoie le nombre de nouveaux points."""
        from .gather import close

        new = 0
        with self.conn:
            known: dict[tuple[int, str], list[sqlite3.Row]] = {}
            for n in nodes:
                key = (n.map, n.name)
                if key not in known:
                    known[key] = list(self.conn.execute(
                        "SELECT id, x, y FROM gather_nodes WHERE map = ? AND name = ?", key))
                when = min(n.t or now, now)
                match = next((r for r in known[key] if close(n.map, r["x"], r["y"], n.x, n.y)), None)
                if match is not None:
                    self.conn.execute("UPDATE gather_nodes SET hits = hits + 1, last_ts = MAX(last_ts, ?) WHERE id = ?",
                                      (when, match["id"]))
                    continue
                cur = self.conn.execute(
                    "INSERT INTO gather_nodes (map, x, y, kind, name, first_ts, last_ts) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (n.map, n.x, n.y, n.kind, n.name, when, when))
                known[key].append(self.conn.execute("SELECT id, x, y FROM gather_nodes WHERE id = ?",
                                                    (cur.lastrowid,)).fetchone())
                new += 1
        return new

    def store_gather_loot(self, user_id: int, entries: list[Any], now: int) -> int:
        """Butin des récoltes d'un membre (gather.GatherLoot, totaux de son compte) : remplace son envoi précédent
        pour chaque point. Renvoie le nombre de points dont les chiffres ont changé."""
        changed = 0
        with self.conn:
            for e in entries:
                items = json.dumps({str(k): list(v) for k, v in sorted(e.items.items())}, separators=(",", ":"))
                row = self.conn.execute("SELECT n, items FROM gather_loot WHERE user_id = ? AND name = ?",
                                        (user_id, e.name)).fetchone()
                if row is not None and row["n"] == e.n and row["items"] == items:
                    continue
                self.conn.execute(
                    """INSERT INTO gather_loot (user_id, name, kind, n, items, updated_at) VALUES (?, ?, ?, ?, ?, ?)
                       ON CONFLICT (user_id, name) DO UPDATE SET kind = excluded.kind, n = excluded.n,
                       items = excluded.items, updated_at = excluded.updated_at""",
                    (user_id, e.name, e.kind, e.n, items, now))
                changed += 1
        return changed

    def gather_loot(self) -> list[Any]:
        """Butin de tous les membres (gather.GatherLoot), à additionner avec gather.loot_rates."""
        from .gather import GatherLoot

        out = []
        for r in self.conn.execute("SELECT name, kind, n, items FROM gather_loot"):
            try:
                items = {int(k): (int(v[0]), int(v[1])) for k, v in json.loads(r["items"]).items()}
            except (ValueError, TypeError, IndexError):
                continue
            out.append(GatherLoot(r["name"], r["kind"], r["n"], items))
        return out

    def store_gather_harvests(self, user_id: int, harvests: list[Any]) -> int:
        """Récoltes datées d'un membre (gather.Harvest) ; celles déjà reçues sont ignorées. Renvoie le nombre de
        nouvelles."""
        before = self.conn.total_changes
        with self.conn:
            self.conn.executemany(
                "INSERT OR IGNORE INTO gather_harvests (user_id, t, name, kind, map, items) VALUES (?, ?, ?, ?, ?, ?)",
                [(user_id, h.t, h.name, h.kind, h.map,
                  json.dumps({str(k): v for k, v in sorted(h.items.items())}, separators=(",", ":")))
                 for h in harvests])
        return self.conn.total_changes - before

    def gather_harvests(self, start: int | None = None, end: int | None = None) -> list[Any]:
        """Récoltes datées de toute la guilde (gather.Harvest), entre start (inclus) et end (exclu)."""
        from .gather import Harvest

        out = []
        for r in self.conn.execute(
                "SELECT t, name, kind, map, items FROM gather_harvests WHERE t >= ? AND t < ? ORDER BY t",
                (start if start is not None else 0, end if end is not None else 2 ** 62)):
            try:
                items = {int(k): int(v) for k, v in json.loads(r["items"]).items()}
            except (ValueError, TypeError, AttributeError):
                continue
            out.append(Harvest(r["t"], r["name"], r["kind"], r["map"], items))
        return out

    def store_farm_sessions(self, user_id: int, sessions: list[Any], now: int, freeze: Callable[[Any], Any],
                            complete: bool = True) -> tuple[int, int]:
        """Sessions de farm d'un membre (farm.FarmSession) : ajoutées, ou mises à jour si elles ont changé (une
        session renvoyée telle quelle ne change rien). freeze(session) -> farm.Valuation au relevé le plus proche de
        la fin, calculée quand une session se termine. complete : l'envoi contient la session en cours ; une session
        encore « en cours » ici mais absente de l'envoi a été terminée en jeu (sans gain depuis) : terminée à son
        dernier gain. Renvoie (nouvelles, mises à jour)."""
        from .farm import FarmSession, frozen_to_json

        new = updated = 0
        sent = set()
        with self.conn:
            for s in sessions:
                sent.add(s.id)
                row = self.conn.execute("SELECT * FROM farm_sessions WHERE user_id = ? AND id = ?",
                                        (user_id, s.id)).fetchone()
                data = s.data()
                if row is not None and (row["data"], row["stop"], bool(row["running"]), row["note"], row["active"],
                                        row["last"]) == (data, s.stop, s.running, s.note, s.active, s.last):
                    continue
                frozen = None
                if not s.running:
                    same_loot = row is not None and row["frozen_data"] and row["stop"] == s.stop and \
                        json.loads(row["data"]).get("items") == json.loads(data).get("items") and \
                        json.loads(row["data"]).get("money") == json.loads(data).get("money")
                    if same_loot:
                        frozen = (row["frozen_value"], row["frozen_ts"], row["frozen_data"])
                    else:
                        v = freeze(s)
                        frozen = (v.value, v.price_ts, frozen_to_json(v))
                self.conn.execute(
                    """INSERT INTO farm_sessions (user_id, id, character, start, stop, last, active, running, note, data,
                           frozen_value, frozen_ts, frozen_data, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                       ON CONFLICT (user_id, id) DO UPDATE SET character = excluded.character, start = excluded.start,
                           stop = excluded.stop, last = excluded.last, active = excluded.active,
                           running = excluded.running, note = excluded.note, data = excluded.data,
                           frozen_value = excluded.frozen_value, frozen_ts = excluded.frozen_ts,
                           frozen_data = excluded.frozen_data, updated_at = excluded.updated_at""",
                    (user_id, s.id, s.character, s.start, s.stop, s.last, s.active, int(s.running), s.note, data,
                     *(frozen or (None, None, None)), now))
                if row is None:
                    new += 1
                else:
                    updated += 1
            if complete:
                for row in self.conn.execute("SELECT * FROM farm_sessions WHERE user_id = ? AND running = 1",
                                             (user_id,)).fetchall():
                    if row["id"] in sent:
                        continue
                    s = FarmSession.from_row(row)
                    s.running, s.stop = False, s.last
                    v = freeze(s)
                    self.conn.execute(
                        """UPDATE farm_sessions SET running = 0, stop = ?, frozen_value = ?, frozen_ts = ?,
                               frozen_data = ?, updated_at = ? WHERE user_id = ? AND id = ?""",
                        (s.stop, v.value, v.price_ts, frozen_to_json(v), now, user_id, s.id))
                    updated += 1
        return new, updated

    def farm_sessions(self, user_id: int, start: int | None = None, end: int | None = None) -> list[sqlite3.Row]:
        """Sessions de farm d'un membre (les siennes seulement), commencées entre start (inclus) et end (exclu), la
        plus récente d'abord."""
        return list(self.conn.execute(
            "SELECT * FROM farm_sessions WHERE user_id = ? AND start >= ? AND start < ? ORDER BY start DESC",
            (user_id, start if start is not None else 0, end if end is not None else 2 ** 62)))

    def ah_prices_near(self, item_ids: list[int], ts: int, window: int) -> dict[int, tuple[int, int]]:
        """Prix le plus bas de chaque objet au relevé de l'HdV le plus proche de ts (à window secondes au plus) :
        objet -> (prix, date du relevé). Absent : pas en vente autour de ts."""
        out: dict[int, tuple[int, int]] = {}
        ids = sorted(set(item_ids))
        for begin in range(0, len(ids), 500):
            chunk = ids[begin:begin + 500]
            marks = ",".join("?" * len(chunk))
            for r in self.conn.execute(
                    f"SELECT item_id, ts, min_price FROM ah_prices WHERE item_id IN ({marks}) AND ts BETWEEN ? AND ?",
                    (*chunk, ts - window, ts + window)):
                best = out.get(r["item_id"])
                if r["min_price"] and (best is None or abs(r["ts"] - ts) < abs(best[1] - ts)):
                    out[r["item_id"]] = (r["min_price"], r["ts"])
        return out

    def store_flights(self, entries: list[Any], now: int) -> int:
        """Durées de vol envoyées par un membre (flights.Flight) : nouveau trajet, ou durée notée plus récemment que
        celle du site. Renvoie le nombre de trajets ajoutés ou changés."""
        changed = 0
        with self.conn:
            for e in entries:
                row = self.conn.execute("SELECT seconds, length, samples, noted_at FROM flight_times "
                                        "WHERE origin = ? AND dest = ?", (e.origin, e.dest)).fetchone()
                if row is None:
                    self.conn.execute(
                        """INSERT INTO flight_times (origin, dest, seconds, length, continent, samples, noted_at,
                           updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                        (e.origin, e.dest, e.seconds, e.length, e.continent, e.samples, e.noted_at, now))
                    changed += 1
                elif e.noted_at > row["noted_at"] and (e.seconds != row["seconds"] or e.samples > row["samples"]
                                                       or (row["length"] is None and e.length is not None)):
                    self.conn.execute(
                        """UPDATE flight_times SET seconds = ?, length = COALESCE(?, length), continent = ?,
                           samples = MAX(samples, ?), noted_at = ?, updated_at = ? WHERE origin = ? AND dest = ?""",
                        (e.seconds, e.length, e.continent, e.samples, e.noted_at, now, e.origin, e.dest))
                    changed += 1
        return changed

    def flights(self) -> list[sqlite3.Row]:
        return list(self.conn.execute(
            "SELECT origin, dest, seconds, length, continent, samples, noted_at FROM flight_times "
            "ORDER BY continent, origin, dest"))

    def flights_version(self) -> str:
        row = self.conn.execute("SELECT COUNT(*), COALESCE(MAX(updated_at), 0) FROM flight_times").fetchone()
        return f"{row[0]}.{row[1]}"

    def gather_loot_version(self) -> str:
        """Change dès qu'une récolte datée ou un total de butin arrive (Data.lua : taux des composants rares)."""
        harvests = self.conn.execute("SELECT COUNT(*), COALESCE(MAX(t), 0) FROM gather_harvests").fetchone()
        loot = self.conn.execute("SELECT COUNT(*), COALESCE(MAX(updated_at), 0) FROM gather_loot").fetchone()
        return f"{harvests[0]}.{harvests[1]}.{loot[0]}.{loot[1]}"

    def gather_version(self) -> str:
        row = self.conn.execute("SELECT COUNT(*), COALESCE(SUM(hits), 0) FROM gather_nodes").fetchone()
        return f"{row[0]}.{row[1]}"

    def gather_nodes(self, map_id: int | None = None) -> list[sqlite3.Row]:
        if map_id is None:
            return list(self.conn.execute("SELECT * FROM gather_nodes ORDER BY map, kind, name, id"))
        return list(self.conn.execute("SELECT * FROM gather_nodes WHERE map = ? ORDER BY kind, name, id", (map_id,)))

    def ah_items_by_name(self, names: set[str]) -> dict[str, sqlite3.Row]:
        """Objets du catalogue par nom exact (sans tenir compte de la casse) : nom en minuscules -> ligne."""
        wanted = sorted({n.lower() for n in names if n})
        out: dict[str, sqlite3.Row] = {}
        for start in range(0, len(wanted), 500):
            chunk = wanted[start:start + 500]
            marks = ",".join("?" * len(chunk))
            for r in self.conn.execute(
                    f"""SELECT i.id, i.name, i.quality, ic.url AS icon FROM ah_items i
                        LEFT JOIN item_icons ic ON ic.item_id = i.id WHERE lower(i.name) IN ({marks}) ORDER BY i.id""",
                    chunk):
                out.setdefault(r["name"].lower(), r)
        return out

    def gather_summary(self) -> list[sqlite3.Row]:
        """Nombre de points par ressource et par carte (page Récolte)."""
        return list(self.conn.execute(
            """SELECT name, kind, map, COUNT(*) AS nodes, SUM(hits) AS hits, MAX(last_ts) AS last_ts
               FROM gather_nodes GROUP BY name, kind, map"""))

    def ah_ingame_time(self, house: str) -> int | None:
        row = self.conn.execute("SELECT MAX(ts) FROM ah_ingame WHERE house = ?", (house,)).fetchone()
        return row[0] if row and row[0] else None

    def ah_ingame(self, item_id: int) -> dict[str, sqlite3.Row]:
        """Dernier relevé en jeu d'un objet, par hôtel (absent : pas en vente lors du relevé, ou jamais relevé)."""
        return {r["house"]: r for r in self.conn.execute("SELECT * FROM ah_ingame WHERE item_id = ?", (item_id,))}

    def ah_neutral_snapshot_time(self) -> int | None:
        row = self.conn.execute("SELECT MAX(ts) FROM ah_neutral_latest").fetchone()
        return row[0] if row and row[0] else None

    def ah_neutral(self, item_id: int) -> sqlite3.Row | None:
        """Dernier relevé d'un objet à l'hôtel des ventes neutre (None : pas en vente)."""
        return self.conn.execute("SELECT * FROM ah_neutral_latest WHERE item_id = ?", (item_id,)).fetchone()

    def ah_neutral_history(self, item_id: int, since: int,
                           until: int | None = None) -> list[tuple[int, int, int, int, int]]:
        rows = self.conn.execute(
            """SELECT ts, min_price, median_price, quantity, listings FROM ah_neutral_prices
               WHERE item_id = ? AND ts >= ? AND ts <= ? ORDER BY ts""", (item_id, since, until or 2**62))
        return [tuple(r) for r in rows]

    def ah_gaps(self, buy_neutral: bool, cuts: tuple[float, float], min_gain: int, limit: int) -> list[sqlite3.Row]:
        """Objets à acheter sur un hôtel des ventes et revendre sur l'autre, du plus rentable (à l'unité, au prix le
        plus bas de chaque côté, commission de l'hôtel où l'on revend déduite) au moins rentable. buy_neutral : acheter
        au neutre, revendre au premier ; cuts : (commission du premier, commission du neutre)."""
        buy, sell, cut = ("n", "l", cuts[0]) if buy_neutral else ("l", "n", cuts[1])
        return self.conn.execute(
            f"""SELECT i.id AS item_id, i.name, i.quality, i.class_name, i.subclass_name, ic.url AS icon,
                      {buy}.min_price AS buy_price, {buy}.quantity AS buy_quantity,
                      {sell}.min_price AS sell_price, {sell}.quantity AS sell_quantity,
                      CAST({sell}.min_price * (1 - ?) AS INTEGER) - {buy}.min_price AS gain,
                      COALESCE(s.sold, 0) AS sold
               FROM ah_latest l JOIN ah_neutral_latest n ON n.item_id = l.item_id
               JOIN ah_items i ON i.id = l.item_id LEFT JOIN item_icons ic ON ic.item_id = l.item_id
               LEFT JOIN (SELECT item_id, SUM(sold) AS sold FROM ah_sales WHERE ts >= ? GROUP BY item_id) s
                 ON s.item_id = l.item_id
               WHERE CAST({sell}.min_price * (1 - ?) AS INTEGER) - {buy}.min_price >= ?
               ORDER BY gain DESC LIMIT ?""",
            (cut, int(time.time()) - 86400, cut, min_gain, limit),
        ).fetchall()

    def compact_ah_prices(self, now: int, hourly_days: int = 7, keep_days: int = 90) -> None:
        """Au-delà de `hourly_days`, un relevé par jour (plus bas prix du jour, moyennes du reste) ; au-delà de
        `keep_days`, plus rien."""
        cutoff = (now - hourly_days * 86400) // 86400 * 86400
        with self.conn:
            self.conn.execute(
                """INSERT OR REPLACE INTO ah_prices (item_id, ts, min_price, median_price, quantity, listings)
                   SELECT item_id, ts / 86400 * 86400, MIN(min_price), CAST(AVG(median_price) AS INTEGER),
                          CAST(AVG(quantity) AS INTEGER), CAST(AVG(listings) AS INTEGER)
                   FROM ah_prices WHERE ts < ? AND ts % 86400 != 0 GROUP BY item_id, ts / 86400""",
                (cutoff,),
            )
            self.conn.execute("DELETE FROM ah_prices WHERE ts < ? AND ts % 86400 != 0", (cutoff,))
            self.conn.execute("DELETE FROM ah_prices WHERE ts < ?", (now - keep_days * 86400,))
            # Même règle pour l'hôtel des ventes neutre.
            self.conn.execute(
                """INSERT OR REPLACE INTO ah_neutral_prices (item_id, ts, min_price, median_price, quantity, listings)
                   SELECT item_id, ts / 86400 * 86400, MIN(min_price), CAST(AVG(median_price) AS INTEGER),
                          CAST(AVG(quantity) AS INTEGER), CAST(AVG(listings) AS INTEGER)
                   FROM ah_neutral_prices WHERE ts < ? AND ts % 86400 != 0 GROUP BY item_id, ts / 86400""",
                (cutoff,),
            )
            self.conn.execute("DELETE FROM ah_neutral_prices WHERE ts < ? AND ts % 86400 != 0", (cutoff,))
            self.conn.execute("DELETE FROM ah_neutral_prices WHERE ts < ?", (now - keep_days * 86400,))

    def store_ah_sales(self, ts: int, sold: dict[int, int]) -> None:
        """Ventes estimées sur l'heure `ts` (plusieurs relevés dans la même heure s'additionnent)."""
        with self.conn:
            self.conn.executemany(
                """INSERT INTO ah_sales (item_id, ts, sold) VALUES (?, ?, ?)
                   ON CONFLICT (item_id, ts) DO UPDATE SET sold = sold + excluded.sold""",
                [(item_id, ts, n) for item_id, n in sold.items() if n > 0],
            )
            self.conn.execute("INSERT OR IGNORE INTO ah_sales_cover (ts, hours) VALUES (?, 1)", (ts,))

    def compact_ah_sales(self, now: int, hourly_days: int = 7, keep_days: int = 90) -> None:
        """Au-delà de `hourly_days`, une ligne par jour (somme des heures) ; au-delà de `keep_days`, plus rien."""
        cutoff = (now - hourly_days * 86400) // 86400 * 86400
        days = [r[0] for r in self.conn.execute(
            "SELECT DISTINCT ts / 86400 * 86400 FROM ah_sales_cover WHERE ts < ? AND ts % 86400 != 0", (cutoff,)
        )]
        with self.conn:
            for day in days:
                span = (day, day + 86400)
                self.conn.execute(
                    """INSERT OR REPLACE INTO ah_sales (item_id, ts, sold)
                       SELECT item_id, ?, SUM(sold) FROM ah_sales WHERE ts >= ? AND ts < ? GROUP BY item_id""",
                    (day, *span),
                )
                self.conn.execute(
                    """INSERT OR REPLACE INTO ah_sales_cover (ts, hours)
                       SELECT ?, SUM(hours) FROM ah_sales_cover WHERE ts >= ? AND ts < ?""",
                    (day, *span),
                )
                self.conn.execute("DELETE FROM ah_sales WHERE ts > ? AND ts < ?", span)
                self.conn.execute("DELETE FROM ah_sales_cover WHERE ts > ? AND ts < ?", span)
            self.conn.execute("DELETE FROM ah_sales WHERE ts < ?", (now - keep_days * 86400,))
            self.conn.execute("DELETE FROM ah_sales_cover WHERE ts < ?", (now - keep_days * 86400,))

    def ah_sales_history(self, item_id: int, since: int, until: int | None = None) -> list[tuple[int, int, int]]:
        """[(ts, quantité vendue, heures couvertes)] de `since` à `until` (inclus) : une ligne par heure (ou par jour
        au-delà de 7 jours) où l'estimation a pu se faire, 0 si rien ne s'est vendu."""
        rows = self.conn.execute(
            """SELECT c.ts, COALESCE(s.sold, 0), c.hours FROM ah_sales_cover c
               LEFT JOIN ah_sales s ON s.item_id = ? AND s.ts = c.ts WHERE c.ts >= ? AND c.ts <= ? ORDER BY c.ts""",
            (item_id, since, until or 2**62),
        )
        return [tuple(r) for r in rows]

    # ---------------------------------------------------- quêtes de donjon

    def upsert_quests(self, rows: list[dict[str, Any]], now: int) -> None:
        with self.conn:
            self.conn.executemany(
                """INSERT OR REPLACE INTO quests (id, title, area_id, kind, faction, description, xp, money, items,
                   fetched_at, rep_only)
                   VALUES (:id, :title, :area_id, :kind, :faction, :description, :xp, :money, :items, :now, :rep_only)""",
                [{"rep_only": None, **r, "now": now} for r in rows],
            )

    def quest_ids(self) -> set[int]:
        return {r[0] for r in self.conn.execute("SELECT id FROM quests")}

    def quests_to_fetch(self, area_quest_ids: set[int]) -> list[int]:
        """Quêtes à demander à Blizzard : celles des zones de donjon et des suites relevées en jeu, pas encore lues."""
        linked = {r[0] for r in self.conn.execute(
            "SELECT prev_id FROM quest_links UNION SELECT next_id FROM quest_links UNION SELECT quest_id FROM quest_places")}
        stale = {r[0] for r in self.conn.execute("SELECT id FROM quests WHERE rep_only IS NULL")}  # lues avant la 1.33
        return sorted(((area_quest_ids | linked) - self.quest_ids()) | (stale & (area_quest_ids | linked)))

    def store_hunt(self, sightings: list[Any], links: list[tuple[int, int]], now: int) -> tuple[list[int], int]:
        """Fusionne les relevés d'un client. Renvoie (quêtes découvertes : jamais vues ou sans donneur jusque-là,
        nombre de suites nouvelles)."""
        discovered: list[int] = []
        with self.conn:
            for s in sightings:
                row = self.conn.execute("SELECT * FROM quest_givers WHERE quest_id = ?", (s.quest_id,)).fetchone()
                if row is None:
                    self.conn.execute(
                        """INSERT INTO quest_givers (quest_id, title, source, npc_id, npc_name, map_id, zone, x, y,
                           quest_level, min_level, factions, found_by, found_at, updated_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (s.quest_id, s.title, s.source, s.npc_id, s.npc_name, s.map_id, s.zone, s.x, s.y, s.quest_level,
                         s.player_level, s.faction, s.character, now, now),
                    )
                    discovered.append(s.quest_id)
                    continue
                changes: dict[str, Any] = {}
                if s.title and not row["title"]:
                    changes["title"] = s.title
                if s.npc_name and not row["npc_name"]:
                    changes.update(npc_name=s.npc_name, npc_id=s.npc_id, source=s.source)
                if s.map_id and row["map_id"] is None:  # première position connue : gardée ensuite
                    changes.update(map_id=s.map_id, zone=s.zone, x=s.x, y=s.y)
                    if not row["npc_name"] and row["x"] is None:
                        discovered.append(s.quest_id)
                if s.quest_level and not row["quest_level"]:
                    changes["quest_level"] = s.quest_level
                if s.player_level and (row["min_level"] is None or s.player_level < row["min_level"]):
                    changes["min_level"] = s.player_level
                factions = set(filter(None, (row["factions"] or "").split(",")))
                if s.faction and s.faction not in factions:
                    changes["factions"] = ",".join(sorted(factions | {s.faction}))
                if changes:
                    changes["updated_at"] = now
                    sets = ", ".join(f"{k} = :{k}" for k in changes)
                    self.conn.execute(f"UPDATE quest_givers SET {sets} WHERE quest_id = :qid", {**changes, "qid": s.quest_id})
            before = self.conn.total_changes
            self.conn.executemany(
                "INSERT OR IGNORE INTO quest_links (prev_id, next_id, found_at) VALUES (?, ?, ?)",
                [(p, n, now) for p, n in links],
            )
            new_links = self.conn.total_changes - before
        return discovered, new_links

    def store_places(self, places: list[tuple[int, str]], now: int) -> int:
        """Quêtes vues avancer dans un donjon : (quête, groupe). Renvoie le nombre de nouvelles."""
        with self.conn:
            before = self.conn.total_changes
            self.conn.executemany(
                "INSERT OR IGNORE INTO quest_places (quest_id, group_name, found_at) VALUES (?, ?, ?)",
                [(q, g, now) for q, g in places],
            )
            return self.conn.total_changes - before

    def quest_places(self) -> dict[int, set[str]]:
        out: dict[int, set[str]] = {}
        for qid, group in self.conn.execute("SELECT quest_id, group_name FROM quest_places"):
            out.setdefault(qid, set()).add(group)
        return out

    def store_loot(self, drops: list[tuple[str, str, int]], source: str, who: str | None, now: int) -> int:
        """Butin des boss : (donjon, boss, objet). Renvoie le nombre d'objets nouveaux pour leur boss."""
        new = 0
        with self.conn:
            for group, boss, item in drops:
                known = self.conn.execute(
                    "SELECT 1 FROM boss_loot WHERE group_name = ? AND boss = ? AND item_id = ?", (group, boss, item)
                ).fetchone()
                if not known:  # le client renvoie tout son relevé à chaque envoi : un objet connu n'est pas recompté
                    self.conn.execute(
                        """INSERT INTO boss_loot (group_name, boss, item_id, source, seen, found_by, found_at)
                           VALUES (?, ?, ?, ?, 1, ?, ?)""",
                        (group, boss, item, source, who, now),
                    )
                    new += 1
        return new

    def boss_loot(self) -> dict[str, dict[str, list[int]]]:
        """Donjon -> boss -> objets (dans l'ordre où ils ont été relevés)."""
        out: dict[str, dict[str, list[int]]] = {}
        for group, boss, item in self.conn.execute(
            "SELECT group_name, boss, item_id FROM boss_loot ORDER BY group_name, boss, found_at, item_id"
        ):
            out.setdefault(group, {}).setdefault(boss, []).append(item)
        return out

    def boss_loot_by_source(self) -> dict[str, dict[str, dict[str, list[int]]]]:
        """Source (« hunt », « blizzard », « journal ») -> donjon -> boss -> objets."""
        out: dict[str, dict[str, dict[str, list[int]]]] = {}
        for source, group, boss, item in self.conn.execute(
            "SELECT source, group_name, boss, item_id FROM boss_loot ORDER BY found_at, item_id"
        ):
            out.setdefault(source, {}).setdefault(group, {}).setdefault(boss, []).append(item)
        return out

    def has_loot(self, source: str) -> bool:
        return self.conn.execute("SELECT 1 FROM boss_loot WHERE source = ? LIMIT 1", (source,)).fetchone() is not None

    def loot_version(self) -> str:
        row = self.conn.execute("SELECT COUNT(*) || '.' || COALESCE(MAX(found_at), 0) FROM boss_loot").fetchone()
        places = self.conn.execute("SELECT COUNT(*) FROM quest_places").fetchone()
        return f"{row[0]}-{places[0]}"

    def quest_links(self) -> list[tuple[int, int]]:
        return [(r[0], r[1]) for r in self.conn.execute("SELECT prev_id, next_id FROM quest_links")]

    def quest_rows(self) -> dict[int, dict[str, Any]]:
        """Toutes les quêtes connues (Blizzard et/ou vues en jeu), fusionnées : id -> champs."""
        out: dict[int, dict[str, Any]] = {}
        for r in self.conn.execute("SELECT * FROM quests"):
            out[r["id"]] = {
                "title": r["title"], "area_id": r["area_id"], "kind": r["kind"], "faction": r["faction"],
                "description": r["description"], "xp": r["xp"], "money": r["money"], "rep_only": r["rep_only"],
                "items": json.loads(r["items"]) if r["items"] else [],
            }
        for r in self.conn.execute("SELECT * FROM quest_givers"):
            q = out.setdefault(r["quest_id"], {"area_id": None, "faction": None, "items": []})
            q["title"] = q.get("title") or r["title"]
            for key in ("source", "npc_id", "npc_name", "map_id", "zone", "x", "y", "quest_level", "min_level",
                        "found_by", "found_at"):
                q[key] = r[key]
            q["factions"] = [f for f in (r["factions"] or "").split(",") if f]
        return out

    def quests_version(self) -> str:
        """Change dès qu'une quête, un relevé ou une suite change (ETag de Data.lua)."""
        row = self.conn.execute(
            """SELECT (SELECT COUNT(*) || '.' || COALESCE(MAX(fetched_at), 0) FROM quests) || '-' ||
                      (SELECT COUNT(*) || '.' || COALESCE(MAX(updated_at), 0) FROM quest_givers) || '-' ||
                      (SELECT COUNT(*) FROM quest_links)"""
        ).fetchone()
        return str(row[0])

    # ---------------------------------------------------- droits délégués (site)

    def delegations(self, guild_id: int) -> list[Delegation]:
        rows = self.conn.execute(
            "SELECT * FROM site_delegations WHERE guild_id = ? ORDER BY granted_at", (guild_id,)
        )
        return [
            Delegation(r["user_id"], frozenset(filter(None, r["rights"].split(","))), r["granted_by"], r["granted_at"])
            for r in rows
        ]

    def delegation_rights(self, guild_id: int, user_id: int) -> frozenset[str]:
        row = self.conn.execute(
            "SELECT rights FROM site_delegations WHERE guild_id = ? AND user_id = ?", (guild_id, user_id)
        ).fetchone()
        return frozenset(filter(None, row["rights"].split(","))) if row else frozenset()

    def set_delegation(self, guild_id: int, user_id: int, rights: set[str] | frozenset[str], granted_by: int,
                       now: int) -> None:
        """Droits confiés au membre (aucun : la délégation est retirée)."""
        with self.conn:
            if not rights:
                self.conn.execute("DELETE FROM site_delegations WHERE guild_id = ? AND user_id = ?", (guild_id, user_id))
                return
            self.conn.execute(
                "INSERT OR REPLACE INTO site_delegations (guild_id, user_id, rights, granted_by, granted_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (guild_id, user_id, ",".join(sorted(rights)), granted_by, now),
            )

    # ------------------------------------------------------------ addon WoW

    def set_addon_token(self, user_id: int, token_hash: str, now: int) -> None:
        """Nouveau jeton du joueur (l'ancien ne marche plus)."""
        with self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO addon_tokens (user_id, token_hash, created_at, checked_at) VALUES (?, ?, ?, ?)",
                (user_id, token_hash, now, now),
            )

    def delete_addon_token(self, user_id: int) -> bool:
        with self.conn:
            return self.conn.execute("DELETE FROM addon_tokens WHERE user_id = ?", (user_id,)).rowcount > 0

    def addon_token(self, user_id: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM addon_tokens WHERE user_id = ?", (user_id,)).fetchone()

    def addon_token_owner(self, token_hash: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM addon_tokens WHERE token_hash = ?", (token_hash,)).fetchone()

    def touch_addon_token(self, user_id: int, now: int, checked: bool = False) -> None:
        with self.conn:
            self.conn.execute(
                "UPDATE addon_tokens SET last_used_at = ?, checked_at = CASE WHEN ? THEN ? ELSE checked_at END "
                "WHERE user_id = ?",
                (now, int(checked), now, user_id),
            )

    # ------------------------------------------------------------ assistant IA (MCP)

    def set_assistant_token(self, user_id: int, token_hash: str, now: int) -> None:
        """Nouveau jeton de l'assistant IA du joueur (l'ancien ne marche plus)."""
        with self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO assistant_tokens (user_id, token_hash, created_at, checked_at) VALUES (?, ?, ?, ?)",
                (user_id, token_hash, now, now),
            )

    def delete_assistant_token(self, user_id: int) -> bool:
        with self.conn:
            return self.conn.execute("DELETE FROM assistant_tokens WHERE user_id = ?", (user_id,)).rowcount > 0

    def assistant_token(self, user_id: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM assistant_tokens WHERE user_id = ?", (user_id,)).fetchone()

    def assistant_token_owner(self, token_hash: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM assistant_tokens WHERE token_hash = ?", (token_hash,)).fetchone()

    def touch_assistant_token(self, user_id: int, now: int, checked: bool = False) -> None:
        with self.conn:
            self.conn.execute(
                "UPDATE assistant_tokens SET last_used_at = ?, checked_at = CASE WHEN ? THEN ? ELSE checked_at END "
                "WHERE user_id = ?",
                (now, int(checked), now, user_id),
            )

    @staticmethod
    def _item_match(query: str, column: str = "i.id") -> tuple[str, list[Any]]:
        """Condition de recherche d'objets : nom français ou anglais (déjà normalisée), ou numéro de l'objet."""
        like = f"%{query}%"
        if query.isdigit():
            return f"({column} = ? OR i.search LIKE ? OR i.search_en LIKE ?)", [int(query), like, like]
        return "(i.search LIKE ? OR i.search_en LIKE ?)", [like, like]

    def search_items(self, query: str, limit: int = 10) -> list[sqlite3.Row]:
        """Objets du catalogue dont le nom (français ou anglais) contient la recherche (déjà normalisée), ou de ce
        numéro ; en vente d'abord, avec leur dernier prix à l'HdV s'ils sont en vente."""
        condition, args = self._item_match(query)
        exact = int(query) if query.isdigit() else -1
        return self.conn.execute(
            f"""SELECT i.id, i.name, i.name_en, i.quality, i.class_name, i.subclass_name, i.required_level,
                       i.sell_price, l.min_price, l.median_price, l.quantity, l.listings, l.ts
                FROM ah_items i LEFT JOIN ah_latest l ON l.item_id = i.id
                WHERE {condition}
                ORDER BY i.id <> ?, l.item_id IS NULL, length(i.name), i.name LIMIT ?""",
            (*args, exact, limit),
        ).fetchall()

    def ah_sold_since(self, item_ids: list[int], since: int) -> dict[int, int]:
        """Ventes estimées par objet depuis `since`."""
        out: dict[int, int] = {}
        for start in range(0, len(item_ids), 500):
            chunk = item_ids[start:start + 500]
            for item, sold in self.conn.execute(
                f"""SELECT item_id, SUM(sold) FROM ah_sales WHERE ts >= ? AND item_id IN ({','.join('?' * len(chunk))})
                    GROUP BY item_id""",
                [since, *chunk],
            ):
                out[item] = sold or 0
        return out

    def addon_prices(self, now: int) -> list[tuple[int, int, int, int, int]]:
        """[(objet, prix le plus bas, prix médian, ventes estimées sur 24 h, prix le plus bas à l'HdV neutre ou 0)]
        du dernier relevé de l'HdV. Un relevé fait en jeu plus récent que celui de l'API donne le prix le plus bas."""
        rows = self.conn.execute(
            """SELECT l.item_id, CASE WHEN g.ts > l.ts THEN g.min_price ELSE l.min_price END, l.median_price,
                      COALESCE(s.sold, 0),
                      CASE WHEN gn.ts > COALESCE(n.ts, 0) THEN gn.min_price ELSE COALESCE(n.min_price, 0) END
               FROM ah_latest l
               LEFT JOIN (SELECT item_id, SUM(sold) AS sold FROM ah_sales WHERE ts >= ? GROUP BY item_id) s
                 ON s.item_id = l.item_id
               LEFT JOIN ah_neutral_latest n ON n.item_id = l.item_id
               LEFT JOIN ah_ingame g ON g.house = 'alliance' AND g.item_id = l.item_id
               LEFT JOIN ah_ingame gn ON gn.house = 'neutral' AND gn.item_id = l.item_id
               ORDER BY l.item_id""",
            (now - 86400,),
        )
        return [tuple(r) for r in rows]

    def recipes_of_profession(self, profession: str) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT id, name, name_en, crafted_item_id FROM recipes WHERE profession = ?", (profession,)
        ).fetchall()

    def store_game_character(
        self, character_id: int, *, level: int | None, money: int | None, updated_at: int,
        bags: dict[int, int], bank: dict[int, int] | None, bank_at: int | None,
        professions: dict[str, int | None] | None, recipe_ids: set[int] | None,
    ) -> None:
        """Ce que l'addon a vu en jeu pour un perso : niveau, argent, sacs, banque (None : jamais ouverte, on garde
        l'ancienne), métiers (None : inconnus) et recettes reconnues (None : fenêtre de métier jamais ouverte)."""
        with self.conn:
            if level:
                self.conn.execute("UPDATE characters SET level = ? WHERE id = ?", (level, character_id))
            old = self.conn.execute(
                "SELECT bank_at FROM game_inventory WHERE character_id = ?", (character_id,)
            ).fetchone()
            keep_bank = bank is None
            if keep_bank:
                bank_at = old["bank_at"] if old else None
                bank = {
                    r["item_id"]: r["bank"] for r in self.conn.execute(
                        "SELECT item_id, bank FROM game_items WHERE character_id = ? AND bank > 0", (character_id,)
                    )
                }
            self.conn.execute(
                "INSERT OR REPLACE INTO game_inventory (character_id, updated_at, bank_at, money) VALUES (?, ?, ?, ?)",
                (character_id, updated_at, bank_at, money),
            )
            self.conn.execute("DELETE FROM game_items WHERE character_id = ?", (character_id,))
            self.conn.executemany(
                "INSERT INTO game_items (character_id, item_id, bags, bank) VALUES (?, ?, ?, ?)",
                [(character_id, i, bags.get(i, 0), bank.get(i, 0)) for i in set(bags) | set(bank)],
            )
            if professions is not None:
                self.conn.execute("DELETE FROM character_professions WHERE character_id = ?", (character_id,))
                self.conn.executemany(
                    "INSERT INTO character_professions (character_id, profession, skill) VALUES (?, ?, ?)",
                    [(character_id, p, s) for p, s in professions.items()],
                )
            if recipe_ids is not None:
                self.conn.execute("DELETE FROM game_recipes WHERE character_id = ?", (character_id,))
                rows = [(character_id, rid) for rid in recipe_ids]
                self.conn.executemany("INSERT INTO game_recipes (character_id, recipe_id) VALUES (?, ?)", rows)
                self.conn.executemany(
                    "INSERT OR IGNORE INTO character_recipes (character_id, recipe_id) VALUES (?, ?)", rows
                )

    def store_game_spellbook(self, character_id: int, spellbook: dict[str, Any]) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO game_spellbook (character_id, read_at, data) VALUES (?, ?, ?)",
                (character_id, int(spellbook.get("ts") or time.time()),
                 json.dumps(spellbook["tabs"], ensure_ascii=False, separators=(",", ":"))))

    def store_game_exploration(self, character_id: int, exploration: dict[str, Any] | None,
                               mount_speed: tuple[float, int] | None) -> None:
        """Relevé d'exploration et vitesse de monture lus en jeu ; ce qui manque à l'envoi est gardé. Un relevé plus
        ancien que celui déjà connu est ignoré (renvoi du même fichier, autre client)."""
        old = self.conn.execute("SELECT read_at FROM game_exploration WHERE character_id = ?",
                                (character_id,)).fetchone()
        with self.conn:
            self.conn.execute("INSERT OR IGNORE INTO game_exploration (character_id) VALUES (?)", (character_id,))
            if exploration is not None and (old is None or (old["read_at"] or 0) <= exploration["ts"]):
                self.conn.execute(
                    "UPDATE game_exploration SET read_at = ?, data = ? WHERE character_id = ?",
                    (exploration["ts"] or int(time.time()),
                     json.dumps(exploration["achievements"], ensure_ascii=False, separators=(",", ":")),
                     character_id))
            if mount_speed is not None:
                self.conn.execute("UPDATE game_exploration SET mount_speed = ?, mount_at = ? WHERE character_id = ?",
                                  (mount_speed[0], mount_speed[1] or int(time.time()), character_id))

    def game_exploration(self, character_id: int) -> dict[str, Any]:
        """{"read_at", "achievements" (ou None), "mount_speed", "mount_at"} ; valeurs None si rien n'a été lu."""
        row = self.conn.execute("SELECT read_at, data, mount_speed, mount_at FROM game_exploration "
                                "WHERE character_id = ?", (character_id,)).fetchone()
        out: dict[str, Any] = {"read_at": None, "achievements": None, "mount_speed": None, "mount_at": None}
        if row is None:
            return out
        out.update(read_at=row["read_at"], mount_speed=row["mount_speed"], mount_at=row["mount_at"])
        try:
            out["achievements"] = json.loads(row["data"]) if row["data"] else None
        except ValueError:
            pass
        return out

    def store_game_gear(self, character_id: int, gear: dict[str, Any], bank_at: int | None = None) -> None:
        """Équipement lu en jeu ; sans "bank" (banque pas relue), celle déjà connue est gardée."""
        with self.conn:
            data = dict(gear)
            if data.get("bank") is None:
                old = self.game_gear(character_id)
                data["bank"] = old[2].get("bank") if old else None
                bank_at = old[1] if old else None
            self.conn.execute(
                "INSERT OR REPLACE INTO game_gear (character_id, read_at, bank_at, data) VALUES (?, ?, ?, ?)",
                (character_id, int(data.get("ts") or time.time()), bank_at,
                 json.dumps({k: data.get(k) for k in ("worn", "bags", "bank")}, ensure_ascii=False,
                            separators=(",", ":"))))

    def game_gear(self, character_id: int) -> tuple[int, int | None, dict[str, Any]] | None:
        """(date de lecture, date de la banque, {"worn", "bags", "bank"}) ou None."""
        row = self.conn.execute("SELECT read_at, bank_at, data FROM game_gear WHERE character_id = ?",
                                (character_id,)).fetchone()
        if row is None:
            return None
        try:
            return int(row["read_at"]), row["bank_at"], json.loads(row["data"])
        except ValueError:
            return None

    def game_spellbook(self, character_id: int) -> tuple[int, list[dict[str, Any]]] | None:
        """(date de lecture en jeu, onglets [{"name", "spells": [[id, nom, rang, passif]]}]) ou None."""
        row = self.conn.execute("SELECT read_at, data FROM game_spellbook WHERE character_id = ?",
                                (character_id,)).fetchone()
        if row is None:
            return None
        try:
            return int(row["read_at"]), json.loads(row["data"])
        except ValueError:
            return None

    def game_inventory(self, character_id: int) -> tuple[sqlite3.Row | None, dict[int, int]]:
        """(relevé : updated_at, bank_at, money ; objet -> quantité dans les sacs et la banque)."""
        meta = self.conn.execute("SELECT * FROM game_inventory WHERE character_id = ?", (character_id,)).fetchone()
        rows = self.conn.execute(
            "SELECT item_id, bags + bank AS n FROM game_items WHERE character_id = ?", (character_id,)
        )
        return meta, {r["item_id"]: r["n"] for r in rows if r["n"] > 0}

    def ah_snapshot_time(self) -> int | None:
        row = self.conn.execute("SELECT MAX(ts) FROM ah_latest").fetchone()
        return row[0] if row and row[0] else None

    def ah_classes(self) -> list[tuple[int, str, list[tuple[int, str, int]]]]:
        """Types des objets en vente : [(classe, nom, [(sous-classe, nom, nombre d'objets)])], par nombre décroissant."""
        rows = self.conn.execute(
            """SELECT i.class_id, i.class_name, i.subclass_id, i.subclass_name, COUNT(*) AS n
               FROM ah_latest l JOIN ah_items i ON i.id = l.item_id
               WHERE i.class_id IS NOT NULL GROUP BY i.class_id, i.subclass_id"""
        ).fetchall()
        classes: dict[int, tuple[str, list[tuple[int, str, int]]]] = {}
        for r in rows:
            name, subs = classes.setdefault(r["class_id"], (r["class_name"] or "?", []))
            if r["subclass_id"] is not None:
                subs.append((r["subclass_id"], r["subclass_name"] or "?", r["n"]))
        result = [(cid, name, sorted(subs, key=lambda s: -s[2])) for cid, (name, subs) in classes.items()]
        return sorted(result, key=lambda c: -sum(s[2] for s in c[2]))

    _AH_SORTS = {
        "nom": "COALESCE(i.search, '~') ASC, l.item_id",
        "prix": "l.min_price ASC", "-prix": "l.min_price DESC",
        "quantite": "l.quantity DESC", "annonces": "l.listings DESC",
    }

    def ah_listing(
        self, query: str = "", class_id: int | None = None, subclass_id: int | None = None,
        favorites_of: int | None = None, sort: str = "nom", limit: int = 50, offset: int = 0,
        item_ids: list[int] | None = None,
    ) -> tuple[list[sqlite3.Row], int]:
        """Objets en vente filtrés (recherche déjà normalisée, type, favoris), avec le prix d'il y a 24 h.
        Renvoie (lignes de la page, nombre total)."""
        where, args = ["1"], []
        if query:
            condition, extra = self._item_match(query, "l.item_id")
            where.append(condition)
            args.extend(extra)
        if class_id is not None:
            where.append("i.class_id = ?")
            args.append(class_id)
        if subclass_id is not None:
            where.append("i.subclass_id = ?")
            args.append(subclass_id)
        if favorites_of is not None:
            where.append("l.item_id IN (SELECT item_id FROM ah_favorites WHERE user_id = ?)")
            args.append(favorites_of)
        if item_ids is not None:
            where.append(f"l.item_id IN ({','.join('?' * len(item_ids)) or 'NULL'})")
            args.extend(item_ids)
        joins = "FROM ah_latest l LEFT JOIN ah_items i ON i.id = l.item_id"
        condition = " AND ".join(where)
        total = self.conn.execute(f"SELECT COUNT(*) {joins} WHERE {condition}", args).fetchone()[0]
        rows = self.conn.execute(
            f"""SELECT l.*, i.name, i.quality, i.class_name, i.subclass_name, i.sell_price, ic.url AS icon,
                       (SELECT p.min_price FROM ah_prices p WHERE p.item_id = l.item_id AND p.ts <= l.ts - 86400
                        ORDER BY p.ts DESC LIMIT 1) AS min_price_24h
                {joins} LEFT JOIN item_icons ic ON ic.item_id = l.item_id
                WHERE {condition}
                ORDER BY {self._AH_SORTS.get(sort, self._AH_SORTS['nom'])} LIMIT ? OFFSET ?""",
            [*args, limit, offset],
        ).fetchall()
        return rows, total

    def ah_item(self, item_id: int) -> sqlite3.Row | None:
        """Un objet (base locale, dernier relevé s'il est en vente, icône)."""
        return self.conn.execute(
            """SELECT x.item_id, i.name, i.quality, i.class_id, i.class_name, i.subclass_name, i.level,
                      i.required_level, i.sell_price, l.ts, l.min_price, l.median_price, l.quantity, l.listings,
                      ic.url AS icon
               FROM (SELECT ? AS item_id) x
               LEFT JOIN ah_items i ON i.id = x.item_id LEFT JOIN ah_latest l ON l.item_id = x.item_id
               LEFT JOIN item_icons ic ON ic.item_id = x.item_id
               WHERE i.id IS NOT NULL OR l.item_id IS NOT NULL""",
            (item_id,),
        ).fetchone()

    def ah_history(self, item_id: int, since: int, until: int | None = None) -> list[tuple[int, int, int, int, int]]:
        """[(ts, prix mini, médiane, quantité, annonces)] de `since` à `until` (inclus), du plus ancien au plus
        récent."""
        rows = self.conn.execute(
            """SELECT ts, min_price, median_price, quantity, listings FROM ah_prices
               WHERE item_id = ? AND ts >= ? AND ts <= ? ORDER BY ts""",
            (item_id, since, until or 2**62),
        )
        return [tuple(r) for r in rows]

    def ah_favorite_ids(self, user_id: int) -> set[int]:
        return {r[0] for r in self.conn.execute("SELECT item_id FROM ah_favorites WHERE user_id = ?", (user_id,))}

    def toggle_ah_favorite(self, user_id: int, item_id: int) -> bool:
        """Ajoute ou retire un favori ; renvoie True s'il est désormais en favori."""
        with self.conn:
            removed = self.conn.execute(
                "DELETE FROM ah_favorites WHERE user_id = ? AND item_id = ?", (user_id, item_id)
            ).rowcount
            if removed:
                return False
            self.conn.execute("INSERT INTO ah_favorites (user_id, item_id) VALUES (?, ?)", (user_id, item_id))
        return True

    # ---------------------------------------------------------------- commandes

    _ORDER_COLUMNS = (
        "guild_id", "requester_id", "requester_name", "recipe_id", "recipe_name", "quantity", "reagents_text",
        "note", "crafter_character_id", "crafter_name", "crafter_user_id", "status", "created_at", "updated_at",
        "crafter_dm_channel_id", "crafter_dm_message_id",
    )

    def create_order(self, order: Order) -> Order:
        with self.conn:
            cur = self.conn.execute(
                f"INSERT INTO orders ({', '.join(self._ORDER_COLUMNS)}) "
                f"VALUES ({', '.join('?' * len(self._ORDER_COLUMNS))})",
                tuple(getattr(order, c) for c in self._ORDER_COLUMNS),
            )
        order.id = cur.lastrowid
        return order

    def _row_to_order(self, row: sqlite3.Row) -> Order:
        return Order(**{c: row[c] for c in self._ORDER_COLUMNS}, id=row["id"])

    def get_order(self, order_id: int) -> Order | None:
        row = self.conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        return self._row_to_order(row) if row else None

    def set_order_status(self, order_id: int, status: str, expected: tuple[str, ...]) -> bool:
        """Change l'état seulement s'il est encore dans `expected` (deux clics simultanés : un seul gagne)."""
        with self.conn:
            cur = self.conn.execute(
                f"UPDATE orders SET status = ?, updated_at = ? WHERE id = ? AND status IN ({','.join('?' * len(expected))})",
                (status, int(time.time()), order_id, *expected),
            )
        return cur.rowcount == 1

    def set_order_dm(self, order_id: int, channel_id: int, message_id: int) -> None:
        with self.conn:
            self.conn.execute(
                "UPDATE orders SET crafter_dm_channel_id = ?, crafter_dm_message_id = ? WHERE id = ?",
                (channel_id, message_id, order_id),
            )

    def user_orders(self, user_id: int, closed_limit: int = 5) -> list[Order]:
        """Commandes passées ou reçues : toutes celles en cours, puis les dernières terminées."""
        base = "SELECT * FROM orders WHERE (requester_id = ? OR crafter_user_id = ?)"
        active = self.conn.execute(
            base + " AND status IN ('pending', 'accepted') ORDER BY created_at, id", (user_id, user_id)
        ).fetchall()
        closed = self.conn.execute(
            base + " AND status NOT IN ('pending', 'accepted') ORDER BY updated_at DESC, id DESC LIMIT ?",
            (user_id, user_id, closed_limit),
        ).fetchall()
        return [self._row_to_order(r) for r in [*active, *closed]]


    # ------------------------------------------------------------ journaux de combat

    COMBAT_MERGE_MARGIN = 10 * 60  # deux enregistrements du même run se chevauchent à 10 minutes près
    COMBAT_ANALYSIS = 6  # 2 : dégâts, soins, morts… (combatdetails.py) ; 3 : runs sans combat écartés ;
    # 4 : COMBATANT_INFO ; 5 : positions (onglet Carte) ; 6 : ailes du Monastère écarlate séparées

    def combat_upload_by_sha(self, sha256: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM combat_uploads WHERE sha256 = ?", (sha256,)).fetchone()

    def combat_upload(self, upload_id: int) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM combat_uploads WHERE id = ?", (upload_id,)).fetchone()

    def add_combat_upload(self, user_id: int, sha256: str, file_name: str, raw_size: int, stored_size: int,
                          path: str, tz_offset: int, file_mtime: int, now: int) -> int:
        with self.conn:
            cur = self.conn.execute(
                """INSERT INTO combat_uploads (user_id, sha256, file_name, raw_size, stored_size, path, tz_offset,
                   file_mtime, uploaded_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (user_id, sha256, file_name, raw_size, stored_size, path, tz_offset, file_mtime, now),
            )
        return int(cur.lastrowid)

    def combat_uploads_superseded(self, upload_id: int) -> list[sqlite3.Row]:
        """Envois plus petits du même fichier par le même joueur (journal envoyé pendant qu'il s'écrivait encore) :
        le nouvel envoi les remplace."""
        row = self.combat_upload(upload_id)
        if row is None:
            return []
        return self.conn.execute(
            "SELECT * FROM combat_uploads WHERE user_id = ? AND file_name = ? AND id != ? AND raw_size < ?",
            (row["user_id"], row["file_name"], upload_id, row["raw_size"]),
        ).fetchall()

    def combat_uploaded_bytes(self, user_id: int, since: int) -> int:
        row = self.conn.execute(
            "SELECT COALESCE(SUM(stored_size), 0) FROM combat_uploads WHERE user_id = ? AND uploaded_at >= ?",
            (user_id, since),
        ).fetchone()
        return int(row[0])

    def combat_pending_uploads(self) -> list[sqlite3.Row]:
        """Envois à analyser : en attente, ou analysés par une version plus ancienne (fichier brut encore là)."""
        return self.conn.execute(
            """SELECT * FROM combat_uploads WHERE raw_deleted_at IS NULL AND (status = 'pending'
               OR (status = 'done' AND COALESCE(analysis, 0) < ?)) ORDER BY id""", (self.COMBAT_ANALYSIS,)
        ).fetchall()

    def user_combat_uploads(self, user_id: int, limit: int = 10) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM combat_uploads WHERE user_id = ? ORDER BY uploaded_at DESC, id DESC LIMIT ?", (user_id, limit)
        ).fetchall()

    def set_combat_upload_status(self, upload_id: int, status: str, message: str | None = None) -> None:
        with self.conn:
            self.conn.execute("UPDATE combat_uploads SET status = ?, message = ? WHERE id = ?",
                              (status, message, upload_id))

    def store_combat_analysis(self, upload_id: int, analysis: dict[str, Any], now: int) -> list[int]:
        """Range l'analyse d'un envoi : chaque run rejoint le run déjà connu qu'il recoupe (même instance, heures qui
        se chevauchent, au moins un joueur en commun), sinon en crée un. Réanalyser un envoi remplace ses runs.
        Renvoie les runs touchés."""
        runs = analysis.get("runs") or []
        with self.conn:
            touched = self._detach_combat_upload(upload_id)
            for run in runs:
                guids = {p["guid"] for p in run.get("players") or []}
                candidates = self.conn.execute(
                    """SELECT * FROM combat_runs WHERE instance_id = ? AND zone = ? AND start_ts <= ? AND end_ts >= ?
                       ORDER BY start_ts""",
                    (run["instance_id"], run["zone"], run["end"] + self.COMBAT_MERGE_MARGIN,
                     run["start"] - self.COMBAT_MERGE_MARGIN),
                ).fetchall()
                run_id = next(
                    (int(c["id"]) for c in candidates if guids & {p["guid"] for p in json.loads(c["players"])}), None
                )
                if run_id is None:
                    run_id = int(self.conn.execute(
                        """INSERT INTO combat_runs (instance_id, zone, kind, difficulty, start_ts, end_ts, updated_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?)""",
                        (run["instance_id"], run["zone"], run["kind"], run["difficulty"], run["start"], run["end"], now),
                    ).lastrowid)
                self.conn.execute(
                    """INSERT INTO combat_run_sources (run_id, upload_id, start_ts, end_ts, lines, data)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    (run_id, upload_id, run["start"], run["end"], run.get("lines") or 0, json.dumps(run)),
                )
                touched.add(run_id)
                # Sorts vus : icône demandée à Blizzard (synchro de nuit), texte lu en jeu par l'addon (/wp sorts).
                seen = {str(k): str(v) for k, v in (run.get("spells") or {}).items()}
                for k, v in ((run.get("details") or {}).get("spell_info") or {}).items():
                    seen.setdefault(str(k), str(v.get("name") or ""))
                self.conn.executemany(
                    "INSERT OR IGNORE INTO spell_icons (spell_id, name) VALUES (?, ?)",
                    [(int(k), v[:200]) for k, v in seen.items() if k.isdigit() and int(k) > 0],
                )
            for run_id in touched:
                self._refresh_combat_run(run_id, now)
            first, last = analysis.get("first"), analysis.get("last")
            self.conn.execute(
                """UPDATE combat_uploads SET status = 'done', message = NULL, build = ?, advanced = ?, first_ts = ?,
                   last_ts = ?, runs = ? WHERE id = ?""",
                (analysis.get("build") or None, None if analysis.get("advanced") is None else int(analysis["advanced"]),
                 int(first) if first else None, int(last) if last else None, len(runs), upload_id),
            )
            self.conn.execute(
                "UPDATE combat_uploads SET analysis = ? WHERE id = ?", (self.COMBAT_ANALYSIS, upload_id)
            )
        return sorted(touched)

    def delete_combat_upload(self, upload_id: int, now: int) -> None:
        """Retire un envoi et ses runs (les runs vus aussi par d'autres membres restent, avec leurs sources)."""
        with self.conn:
            touched = self._detach_combat_upload(upload_id)
            self.conn.execute("DELETE FROM combat_uploads WHERE id = ?", (upload_id,))
            for run_id in touched:
                self._refresh_combat_run(run_id, now)

    def _detach_combat_upload(self, upload_id: int) -> set[int]:
        touched = {int(r[0]) for r in self.conn.execute(
            "SELECT DISTINCT run_id FROM combat_run_sources WHERE upload_id = ?", (upload_id,))}
        self.conn.execute("DELETE FROM combat_run_sources WHERE upload_id = ?", (upload_id,))
        return touched

    def _refresh_combat_run(self, run_id: int, now: int) -> None:
        """Recalcule un run d'après ses sources : début et fin les plus larges, tous les joueurs vus, les combats de
        boss de la source la plus complète, plus ceux que seules les autres ont vus. Sans source : supprimé."""
        sources = [json.loads(r["data"]) for r in self.conn.execute(
            "SELECT data FROM combat_run_sources WHERE run_id = ? ORDER BY lines DESC, id", (run_id,))]
        if not sources:
            self.conn.execute("DELETE FROM combat_runs WHERE id = ?", (run_id,))
            return
        players: dict[str, str] = {}
        encounters: list[dict[str, Any]] = []
        for src in sources:
            for p in src.get("players") or []:
                players.setdefault(p["guid"], p["name"])
            for e in src.get("encounters") or []:
                if not any(o["id"] == e["id"] and abs(o["start"] - e["start"]) < 60 for o in encounters):
                    encounters.append(e)
        encounters.sort(key=lambda e: e["start"])
        # Dégâts, soins… : ceux de l'enregistrement le plus complet (chacun ne voit que ce qui se passe près de lui).
        details = next((dict(s["details"]) for s in sources if s.get("details")), None)
        tracks = details.pop("tracks", None) if details else None
        self.conn.execute(
            """UPDATE combat_runs SET start_ts = ?, end_ts = ?, players = ?, encounters = ?, updated_at = ?,
               details = COALESCE(?, details), tracks = COALESCE(?, tracks) WHERE id = ?""",
            (min(s["start"] for s in sources), max(s["end"] for s in sources),
             json.dumps([{"guid": g, "name": n} for g, n in sorted(players.items(), key=lambda x: x[1])]),
             json.dumps(encounters), now, json.dumps(details) if details else None,
             json.dumps(tracks) if tracks else None, run_id),
        )

    def combat_runs(self, kind: str | None = None, limit: int = 60) -> list[dict[str, Any]]:
        """Derniers runs (les plus récents d'abord), avec la liste des membres qui les ont envoyés."""
        where, args = ("WHERE kind = ?", [kind]) if kind else ("", [])
        rows = self.conn.execute(
            f"SELECT {self._COMBAT_RUN_COLUMNS} FROM combat_runs {where} ORDER BY start_ts DESC LIMIT ?", (*args, limit)
        ).fetchall()
        return [self._combat_run_dict(r) for r in rows]

    def combat_run(self, run_id: int) -> dict[str, Any] | None:
        row = self.conn.execute(
            f"SELECT {self._COMBAT_RUN_COLUMNS} FROM combat_runs WHERE id = ?", (run_id,)).fetchone()
        return self._combat_run_dict(row) if row else None

    # Les positions (tracks) sont lourdes : lues à part, seulement pour l'onglet Carte.
    _COMBAT_RUN_COLUMNS = ("id, instance_id, zone, kind, difficulty, start_ts, end_ts, players, encounters, details, "
                           "updated_at")

    def combat_run_tracks(self, run_id: int) -> dict[str, Any] | None:
        row = self.conn.execute("SELECT tracks FROM combat_runs WHERE id = ?", (run_id,)).fetchone()
        return json.loads(row[0]) if row and row[0] else None

    def combat_instance_tracks(self, instance_id: int, limit: int = 12) -> list[dict[str, Any]]:
        """Positions des derniers runs d'une instance : leurs trajets dessinent le plan de l'onglet Carte."""
        rows = self.conn.execute(
            """SELECT tracks FROM combat_runs WHERE instance_id = ? AND tracks IS NOT NULL
               ORDER BY start_ts DESC LIMIT ?""", (instance_id, limit)).fetchall()
        return [json.loads(r[0]) for r in rows]

    def _combat_run_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        uploaders = [int(r[0]) for r in self.conn.execute(
            """SELECT DISTINCT u.user_id FROM combat_run_sources s JOIN combat_uploads u ON u.id = s.upload_id
               WHERE s.run_id = ?""", (row["id"],))]
        players = json.loads(row["players"])
        details = json.loads(row["details"]) if row["details"] else None
        if details is not None:
            # Ce que le journal ne dit pas (classe, spé, niveau d'objet, talents) : fiche de l'armurerie.
            known = details.setdefault("players", {})
            for guid, info in self.combat_player_infos([p["guid"] for p in players]).items():
                info = {k: v for k, v in info.items() if k != "level"}  # niveau actuel : pas celui du run
                known[guid] = {**info, **{k: v for k, v in (known.get(guid) or {}).items() if v}}
            for r in self.conn.execute("SELECT guid, level FROM combat_run_levels WHERE run_id = ?", (row["id"],)):
                known.setdefault(r["guid"], {})["level"] = r["level"]
        return {**dict(row), "players": players, "encounters": json.loads(row["encounters"]),
                "details": details, "uploaders": uploaders}

    # Fiches de l'armurerie des joueurs des journaux : relues au bout de COMBAT_PLAYER_MAX_AGE, les introuvables
    # (hors Forever, niveau < 10, jamais déconnecté) au bout de COMBAT_PLAYER_RETRY.
    COMBAT_PLAYER_MAX_AGE = 3 * 86400
    COMBAT_LEVEL_WINDOW = 2 * 86400  # niveau relevé pour un run terminé depuis moins longtemps (sinon : inconnu)
    COMBAT_PLAYER_RETRY = 86400

    def combat_player_infos(self, guids: list[str]) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for start in range(0, len(guids), 500):
            chunk = guids[start:start + 500]
            for r in self.conn.execute(
                f"SELECT guid, info FROM combat_players WHERE found = 1 AND guid IN ({','.join('?' * len(chunk))})",
                chunk,
            ):
                out[r["guid"]] = json.loads(r["info"]) if r["info"] else {}
        return out

    def combat_players_to_fetch(self, now: int, limit: int) -> list[tuple[str, str]]:
        """(GUID, nom du journal) des joueurs des runs, les plus récents d'abord, sans fiche ou à relire ; aussi ceux
        d'un run récent dont le niveau n'a pas encore été relevé (lus plus d'une heure avant)."""
        known = {r["guid"]: (r["found"], r["fetched_at"]) for r in self.conn.execute(
            "SELECT guid, found, fetched_at FROM combat_players")}
        leveled = {(r[0], r[1]) for r in self.conn.execute("SELECT run_id, guid FROM combat_run_levels")}
        out: list[tuple[str, str]] = []
        seen: set[str] = set()
        for row in self.conn.execute("SELECT id, end_ts, players FROM combat_runs ORDER BY start_ts DESC"):
            recent = now - row["end_ts"] < self.COMBAT_LEVEL_WINDOW
            for p in json.loads(row["players"]):
                guid = p.get("guid")
                if not guid or guid in seen:
                    continue
                seen.add(guid)
                found, at = known.get(guid, (None, 0))
                age = self.COMBAT_PLAYER_MAX_AGE if found else self.COMBAT_PLAYER_RETRY
                no_level = recent and found and (row["id"], guid) not in leveled and now - at > 3600
                if found is None or now - at > age or no_level:
                    out.append((guid, p.get("name") or ""))
                    if len(out) >= limit:
                        return out
        return out

    def store_combat_player(self, guid: str, name: str, info: dict[str, Any] | None, now: int) -> None:
        """Fiche lue (info), ou introuvable (None : l'ancienne fiche trouvée est gardée). Le niveau lu est aussi noté
        pour les runs récents de ce joueur qui ne l'ont pas encore (COMBAT_LEVEL_WINDOW)."""
        level = (info or {}).get("level")
        if isinstance(level, int) and level > 0:
            runs = [r["id"] for r in self.conn.execute(
                "SELECT id, players FROM combat_runs WHERE end_ts >= ? AND players LIKE ?",
                (now - self.COMBAT_LEVEL_WINDOW, f'%"{guid}"%'))]
            with self.conn:
                self.conn.executemany(
                    "INSERT OR IGNORE INTO combat_run_levels (run_id, guid, level) VALUES (?, ?, ?)",
                    [(run_id, guid, level) for run_id in runs])
        with self.conn:
            if info is None:
                self.conn.execute(
                    """INSERT INTO combat_players (guid, name, found, info, fetched_at) VALUES (?, ?, 0, NULL, ?)
                       ON CONFLICT (guid) DO UPDATE SET fetched_at = excluded.fetched_at""", (guid, name, now))
            else:
                self.conn.execute(
                    """INSERT INTO combat_players (guid, name, found, info, fetched_at) VALUES (?, ?, 1, ?, ?)
                       ON CONFLICT (guid) DO UPDATE SET name = excluded.name, found = 1, info = excluded.info,
                           fetched_at = excluded.fetched_at""", (guid, name, json.dumps(info), now))

    def set_combat_run_details(self, run_id: int, details: dict[str, Any] | None) -> None:
        """Range les détails d'un run (positions à part), et note les sorts qu'il cite pour aller chercher leurs
        icônes."""
        details = dict(details) if details is not None else None
        tracks = details.pop("tracks", None) if details else None
        with self.conn:
            self.conn.execute("UPDATE combat_runs SET details = ?, tracks = ? WHERE id = ?",
                              (json.dumps(details) if details is not None else None,
                               json.dumps(tracks) if tracks else None, run_id))
        if details:
            self.want_spell_icons({int(k): v.get("name", "") for k, v in (details.get("spell_info") or {}).items()})

    def combat_raw_expired(self, before: int) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM combat_uploads WHERE raw_deleted_at IS NULL AND uploaded_at < ?", (before,)
        ).fetchall()

    def mark_combat_raw_deleted(self, upload_id: int, now: int) -> None:
        with self.conn:
            self.conn.execute("UPDATE combat_uploads SET raw_deleted_at = ? WHERE id = ?", (now, upload_id))

    # ------------------------------------------------------------ icônes des sorts (journaux de combat)

    def want_spell_icons(self, spells: dict[int, str]) -> None:
        """Note les sorts dont il faudra demander l'icône (sans toucher à ceux déjà connus)."""
        with self.conn:
            self.conn.executemany("INSERT OR IGNORE INTO spell_icons (spell_id, name) VALUES (?, ?)",
                                  [(int(k), v) for k, v in spells.items() if int(k) > 0])

    def spell_icons_to_fetch(self, limit: int) -> list[tuple[int, str]]:
        rows = self.conn.execute(
            "SELECT spell_id, name FROM spell_icons WHERE checked_at IS NULL ORDER BY spell_id LIMIT ?", (limit,)
        ).fetchall()
        return [(int(r[0]), r[1] or "") for r in rows]

    def set_spell_icon(self, spell_id: int, url: str | None, now: int, description: str | None = None) -> None:
        with self.conn:
            self.conn.execute("UPDATE spell_icons SET url = ?, checked_at = ?, description = ? WHERE spell_id = ?",
                              (url, now, description, spell_id))

    def spell_descriptions(self, ids: set[int] | list[int]) -> dict[int, tuple[str, bool]]:
        """id → (texte, lu en jeu ?) : le texte de Forever lu par l'addon s'il existe, sinon celui du jeu actuel."""
        ids = [int(i) for i in ids]
        if not ids:
            return {}
        rows = self.conn.execute(
            "SELECT spell_id, game_description, description FROM spell_icons "
            "WHERE COALESCE(game_description, description) IS NOT NULL "
            f"AND spell_id IN ({','.join('?' * len(ids))})", ids,
        ).fetchall()
        return {int(r[0]): (r[1], True) if r[1] else (r[2], False) for r in rows}

    def spells_to_read(self, limit: int = 3000) -> list[int]:
        """Sorts vus dans les journaux dont l'addon n'a pas encore lu le texte en jeu (liste mise dans Data.lua)."""
        rows = self.conn.execute(
            "SELECT spell_id FROM spell_icons WHERE game_read_at IS NULL ORDER BY spell_id LIMIT ?", (limit,)
        ).fetchall()
        return [int(r[0]) for r in rows]

    # ------------------------------------------------------------------ commerce (commissions d'artisan)

    def commerce_writs(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """SELECT item_id, quest_id, name, rank, rep, target_id, target_qty, target_seen AS qty_seen, seen_at
               FROM commerce_writs ORDER BY name""").fetchall()
        return [dict(r) for r in rows]

    def commerce_writ_ids(self) -> set[int]:
        return {r[0] for r in self.conn.execute("SELECT item_id FROM commerce_writs")}

    def store_commerce_writs(self, writs: list[dict[str, Any]], now: int) -> None:
        """Commissions lues dans l'API. Ce que l'addon a relevé en jeu (objet exact, quantité) est gardé."""
        with self.conn:
            self.conn.executemany(
                """INSERT INTO commerce_writs (item_id, quest_id, name, rank, rep, target_id, fetched_at)
                   VALUES (:item_id, :quest_id, :name, :rank, :rep, :target_id, :now)
                   ON CONFLICT (item_id) DO UPDATE SET quest_id = excluded.quest_id, name = excluded.name,
                       rank = excluded.rank, rep = excluded.rep, fetched_at = excluded.fetched_at,
                       target_id = CASE WHEN target_seen THEN target_id ELSE excluded.target_id END""",
                [{**w, "now": now} for w in writs],
            )

    def item_ids_by_name(self, names: set[str], normalize: Callable[[str], str]) -> dict[str, list[int]]:
        """Objets du catalogue dont le nom normalisé est dans `names` : nom normalisé → identifiants."""
        out: dict[str, list[int]] = {}
        for item_id, name in self.conn.execute("SELECT id, name FROM ah_items"):
            key = normalize(name)
            if key in names:
                out.setdefault(key, []).append(item_id)
        return out

    def store_writ_reports(self, reports: list[tuple[int, int | None, str | None, int]], now: int,
                           normalize: Callable[[str], str]) -> int:
        """Relevés de l'addon (quête, objet, nom, quantité) : objet exact et quantité des commissions. Renvoie le nombre
        de commissions corrigées."""
        changed = 0
        with self.conn:
            for quest_id, item, name, qty in reports:
                row = self.conn.execute(
                    "SELECT item_id, target_id, target_qty, target_seen FROM commerce_writs WHERE quest_id = ?",
                    (quest_id,)).fetchone()
                if row is None:
                    continue
                target = item
                if target is None and name:
                    found = self.item_ids_by_name({normalize(name)}, normalize).get(normalize(name))
                    target = min(found) if found else row["target_id"]
                if (target, qty, 1) != (row["target_id"], row["target_qty"], row["target_seen"]):
                    changed += 1
                self.conn.execute(
                    """UPDATE commerce_writs SET target_id = ?, target_qty = ?, target_seen = 1, seen_at = ?
                       WHERE item_id = ?""", (target, qty, now, row["item_id"]))
        return changed

    def commerce_version(self) -> str:
        """Change quand les commissions changent (ETag de Data.lua)."""
        row = self.conn.execute(
            "SELECT COUNT(*) || '.' || COALESCE(MAX(fetched_at), 0) || '.' || COALESCE(MAX(seen_at), 0) "
            "FROM commerce_writs").fetchone()
        return str(row[0])

    def spells_version(self) -> str:
        """Change quand la liste des sorts à lire en jeu change (ETag de Data.lua)."""
        row = self.conn.execute(
            "SELECT COUNT(*) || '.' || SUM(game_read_at IS NULL) || '.' || COALESCE(MAX(game_read_at), 0) "
            "FROM spell_icons"
        ).fetchone()
        return str(row[0])

    def set_game_spells(self, spells: list[tuple[int, str | None, str | None]], locale: str, now: int) -> int:
        """Textes lus en jeu par l'addon : (id, nom, description), nom et description vides pour un sort que le jeu
        ne connaît pas. Un sort pas encore vu dans un journal est gardé aussi (l'addon note tout seul ceux qu'il voit
        en combat) : son icône sera demandée la nuit. Un texte en français n'est pas remplacé par un texte d'une autre
        langue. Renvoie le nombre de sorts mis à jour."""
        done = 0
        with self.conn:
            for spell_id, name, description in spells:
                if name:
                    self.conn.execute("INSERT OR IGNORE INTO spell_icons (spell_id, name) VALUES (?, ?)",
                                      (int(spell_id), name[:200]))
                cur = self.conn.execute(
                    """UPDATE spell_icons SET game_name = ?, game_description = ?, game_locale = ?, game_read_at = ?
                       WHERE spell_id = ? AND NOT (game_locale = 'frFR' AND ? != 'frFR' AND game_description IS NOT NULL)""",
                    (name or None, description or None, locale, now, int(spell_id), locale),
                )
                done += cur.rowcount
        return done

    def spell_icons(self, ids: set[int] | list[int]) -> dict[int, str]:
        """Icônes des sorts : celle du client de Forever (gameicons) d'abord, sinon celle trouvée chez Blizzard."""
        from .gameicons import spell_icon

        ids = [int(i) for i in ids]
        if not ids:
            return {}
        rows = self.conn.execute(
            f"SELECT spell_id, url FROM spell_icons WHERE url IS NOT NULL AND spell_id IN ({','.join('?' * len(ids))})",
            ids,
        ).fetchall()
        found = {int(r[0]): r[1] for r in rows}
        for spell_id in ids:
            url = spell_icon(spell_id)
            if url:
                found[spell_id] = url
        return found

