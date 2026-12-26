"""Client de l'API Blizzard pour l'armurerie de WoW Forever.

Rien n'est documenté officiellement pour Forever (novembre 2026). D'après les tests de la
communauté :
- espaces de noms `profile-forever-{region}` (persos), `dynamic-forever-{region}`,
  `static-forever-{region}` ;
- pas de serveur dans l'adresse : un perso s'adresse par `prénom-nom` en minuscules,
  ex. /profile/wow/character/grommash-hurlenfer?namespace=profile-forever-eu ;
- un perso n'apparaît qu'à partir du niveau 10, après une déconnexion, parfois avec
  plusieurs heures de retard ;
- jeton « client credentials » (application) suffisant pour les données publiques.

Tout peut changer sans préavis : les appelants doivent supporter les erreurs (ArmoryError).
"""
from __future__ import annotations

import asyncio
import base64
import re
import time
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import quote

import aiohttp

from .gamedata import BLIZZARD_CLASS_IDS, BLIZZARD_PROFESSION_IDS, BLIZZARD_RACE_IDS, TALENT_TREES
from .recipes import normalize as _plain

TOKEN_URL = "https://oauth.battle.net/token"
# Les données d'un perso changent à sa déconnexion : inutile de les redemander à chaque commande.
CACHE_SECONDS = 600
# Réponses 429 (plus de 100 requêtes/s) : on réessaie après une petite pause.
RATE_LIMIT_RETRIES = 3
LOCALES = {"eu": "fr_FR", "us": "en_US", "kr": "ko_KR", "tw": "zh_TW"}

# Sous-ressources d'un perso testées par la communauté (« » = la fiche elle-même).
CHARACTER_ENDPOINTS = (
    "",
    "/statistics",
    "/equipment",
    "/professions",
    "/specializations",
    "/character-media",
    "/reputations",
    "/achievements",
)


class ArmoryError(Exception):
    def __init__(self, status: int, url: str, detail: str = ""):
        self.status = status
        self.url = url
        super().__init__(f"HTTP {status} sur {url}" + (f" : {detail}" if detail else ""))


def character_slug(name: str) -> str:
    """« Grommash Hurlenfer » → « grommash-hurlenfer » (forme des adresses de l'armurerie)."""
    return "-".join(name.strip().lower().split())


@dataclass
class ArmoryClient:
    session: aiohttp.ClientSession
    client_id: str
    client_secret: str
    region: str = "eu"
    timeout: float = 15
    # Modifiables pour les tests (faux serveur local).
    base_url: str = ""
    token_url: str = TOKEN_URL

    def __post_init__(self) -> None:
        self.region = self.region.lower()
        self.locale = LOCALES.get(self.region, "en_US")
        self.base_url = self.base_url or f"https://{self.region}.api.blizzard.com"
        self._token: str | None = None
        self._cache: dict[str, tuple[float, ArmorySheet]] = {}
        self._token_expires = 0.0

    # ------------------------------------------------------------------ jeton

    async def get_token(self) -> str:
        """Jeton d'application (client credentials), réutilisé jusqu'à une minute avant expiration."""
        if self._token and time.monotonic() < self._token_expires - 60:
            return self._token
        basic = base64.b64encode(f"{self.client_id}:{self.client_secret}".encode()).decode()
        async with self.session.post(
            self.token_url,
            data={"grant_type": "client_credentials"},
            headers={"Authorization": f"Basic {basic}"},
            timeout=aiohttp.ClientTimeout(total=self.timeout),
        ) as resp:
            if resp.status != 200:
                raise ArmoryError(resp.status, self.token_url, "identifiants Blizzard refusés ?")
            payload = await resp.json()
        self._token = payload["access_token"]
        self._token_expires = time.monotonic() + float(payload.get("expires_in", 3600))
        return self._token

    # ---------------------------------------------------------------- requêtes

    async def get(self, path: str, namespace: str, all_locales: bool = False) -> dict[str, Any]:
        """GET brut sur l'API. `namespace` sans la région, ex. « profile-forever ». all_locales : textes dans toutes
        les langues ({"fr_FR": …, "en_US": …}) au lieu de celle de la région."""
        token = await self.get_token()
        url = f"{self.base_url}{path}"
        params = {"namespace": f"{namespace}-{self.region}"}
        if not all_locales:
            params["locale"] = self.locale
        for attempt in range(RATE_LIMIT_RETRIES + 1):
            async with self.session.get(
                url,
                params=params,
                headers={"Authorization": f"Bearer {token}"},
                timeout=aiohttp.ClientTimeout(total=self.timeout),
            ) as resp:
                if resp.status == 429 and attempt < RATE_LIMIT_RETRIES:
                    pass  # trop de requêtes : on souffle un peu et on réessaie
                elif resp.status != 200:
                    detail = (await resp.text())[:200]
                    raise ArmoryError(resp.status, f"{url}?namespace={params['namespace']}", detail)
                else:
                    return await resp.json()
            await asyncio.sleep(1 + attempt)
        raise AssertionError("unreachable")

    async def get_dated(self, path: str, namespace: str) -> tuple[dict[str, Any], float | None]:
        """Comme get(), plus la date de mise à jour des données (en-tête Last-Modified, timestamp unix)."""
        token = await self.get_token()
        url = f"{self.base_url}{path}"
        params = {"namespace": f"{namespace}-{self.region}", "locale": self.locale}
        for attempt in range(RATE_LIMIT_RETRIES + 1):
            async with self.session.get(
                url, params=params, headers={"Authorization": f"Bearer {token}"},
                timeout=aiohttp.ClientTimeout(total=max(self.timeout, 60)),
            ) as resp:
                if resp.status == 429 and attempt < RATE_LIMIT_RETRIES:
                    pass
                elif resp.status != 200:
                    raise ArmoryError(resp.status, f"{url}?namespace={params['namespace']}", (await resp.text())[:200])
                else:
                    modified = resp.headers.get("Last-Modified")
                    stamp = None
                    if modified:
                        try:
                            stamp = parsedate_to_datetime(modified).timestamp()
                        except (TypeError, ValueError):
                            stamp = None
                    return await resp.json(), stamp
            await asyncio.sleep(1 + attempt)
        raise AssertionError("unreachable")

    async def auctions(self, ruleset: int, house: int, commodities: bool) -> tuple[dict[str, Any], float | None]:
        """Annonces d'un hôtel des ventes de Forever : objets uniques, ou ressources (prix à l'unité).

        Forever n'a pas de royaumes dans l'API : les hôtels des ventes sont rangés sous les règles de jeu
        (/data/wow/ruleset/{n}/auctions/ en donne la liste, la même pour toutes les règles)."""
        path = f"/data/wow/ruleset/{ruleset}/auctions/{house}" + ("/commodities" if commodities else "")
        return await self.get_dated(path, "dynamic-forever")

    async def search_items(self, from_id: int) -> list[dict[str, Any]]:
        """Jusqu'à 1000 objets de Forever d'identifiant >= from_id, par identifiant croissant (base des objets)."""
        token = await self.get_token()
        url = f"{self.base_url}/data/wow/search/item"
        params = {
            "namespace": f"static-forever-{self.region}", "orderby": "id", "_pageSize": "1000", "id": f"[{from_id},]",
        }
        async with self.session.get(
            url, params=params, headers={"Authorization": f"Bearer {token}"},
            timeout=aiohttp.ClientTimeout(total=max(self.timeout, 60)),
        ) as resp:
            if resp.status != 200:
                raise ArmoryError(resp.status, url, (await resp.text())[:200])
            payload = await resp.json()
        return [r.get("data") or {} for r in payload.get("results") or []]

    async def search_items_named(self, name: str, page: int = 1) -> tuple[list[dict[str, Any]], int]:
        """Objets de Forever dont le nom français contient `name` (100 par page) : (objets, nombre de pages)."""
        token = await self.get_token()
        params = {"namespace": f"static-forever-{self.region}", "name.fr_FR": name, "orderby": "id",
                  "_pageSize": "100", "_page": str(page)}
        async with self.session.get(
            f"{self.base_url}/data/wow/search/item", params=params, headers={"Authorization": f"Bearer {token}"},
            timeout=aiohttp.ClientTimeout(total=max(self.timeout, 60)),
        ) as resp:
            if resp.status != 200:
                raise ArmoryError(resp.status, f"{self.base_url}/data/wow/search/item", (await resp.text())[:200])
            payload = await resp.json()
        return [r.get("data") or {} for r in payload.get("results") or []], int(payload.get("pageCount") or 1)

    async def character(self, name: str, endpoint: str = "") -> dict[str, Any]:
        """Fiche d'un perso (endpoint vide) ou une sous-ressource : « /statistics », « /professions »…"""
        slug = quote(character_slug(name))
        return await self.get(f"/profile/wow/character/{slug}{endpoint}", "profile-forever")

    async def recipe(self, recipe_id: int) -> dict[str, Any]:
        """Détail d'une recette (nom localisé, composants). Donnée statique : à mettre en cache."""
        return await self.get(f"/data/wow/recipe/{recipe_id}", "static-forever")

    async def item(self, item_id: int, namespace: str = "static-forever", all_locales: bool = False) -> dict[str, Any]:
        """Objet (stats, effets…) depuis les données statiques de Forever ; « static-classic1x » a les objets que
        celles de Forever n'ont pas (voir le catalogue de l'HdV)."""
        return await self.get(f"/data/wow/item/{item_id}", namespace, all_locales)

    async def talent_tree_index(self) -> dict[str, Any]:
        return await self.get("/data/wow/talent-tree/index", "static-forever")

    async def talent_tree(self, tree_id: int, spec_id: int) -> dict[str, Any]:
        """Arbre d'une spé : talents, positions dans la grille, rangs et descriptions."""
        return await self.get(f"/data/wow/talent-tree/{tree_id}/playable-specialization/{spec_id}", "static-forever")

    async def achievement_index(self) -> dict[str, Any]:
        """Liste des hauts faits de Forever (id et nom), voir parse_achievement."""
        return await self.get("/data/wow/achievement/index", "static-forever")

    async def achievement(self, achievement_id: int) -> dict[str, Any]:
        """Détail d'un haut fait : catégorie, description, critères (avec leurs montants visés), récompense."""
        return await self.get(f"/data/wow/achievement/{achievement_id}", "static-forever")

    async def achievement_category_index(self) -> dict[str, Any]:
        return await self.get("/data/wow/achievement-category/index", "static-forever")

    async def achievement_category(self, category_id: int) -> dict[str, Any]:
        """Catégorie de hauts faits : nom, catégorie parente, ordre d'affichage, hauts faits."""
        return await self.get(f"/data/wow/achievement-category/{category_id}", "static-forever")

    async def spell_icon(self, spell_id: int, name: str = "") -> str | None:
        return (await self.spell_media(spell_id, name))[0]

    async def _spell_description(self, spell_id: int) -> str | None:
        try:
            data = await self.get(f"/data/wow/spell/{spell_id}", "static")
        except ArmoryError as exc:
            if exc.status != 404:
                raise
            return None
        desc = data.get("description")
        if isinstance(desc, dict):
            desc = desc.get(self.locale)
        return desc.strip() or None if isinstance(desc, str) else None

    async def spell_media(self, spell_id: int, name: str = "") -> tuple[str | None, str | None]:
        """(icône, description) d'un sort vu dans un journal de combat. Forever n'a ni les médias ni les textes de
        ses sorts : on prend ceux du jeu actuel, qui garde les mêmes identifiants pour les sorts de base ; à défaut
        (ancien rang, sort retiré), le sort du même nom exact. La description est celle du jeu actuel : ses valeurs
        chiffrées ne sont pas celles de Forever. None : introuvable."""
        for namespace in ("static-forever", "static"):
            try:
                data = await self.get(f"/data/wow/media/spell/{spell_id}", namespace)
            except ArmoryError as exc:
                if exc.status != 404:
                    raise
                continue
            url = next((a.get("value") for a in data.get("assets", []) if a.get("key") == "icon"), None)
            if url:
                return icon_url(url), await self._spell_description(spell_id)
        if not name:
            return None, None
        wanted = _spell_key(name)
        found = await self.get(f"/data/wow/search/spell?name.{self.locale}={quote(name)}&_pageSize=20", "static")
        for result in found.get("results") or []:
            data = result.get("data") or {}
            label = data.get("name") or ""
            if _spell_key(label.get(self.locale, "") if isinstance(label, dict) else str(label)) == wanted:
                try:
                    media = await self.get(f"/data/wow/media/spell/{data['id']}", "static")
                except ArmoryError as exc:
                    if exc.status != 404:
                        raise
                    continue
                url = next((a.get("value") for a in media.get("assets", []) if a.get("key") == "icon"), None)
                if url:
                    return icon_url(url), await self._spell_description(int(data["id"]))
        return None, None

    async def icon(self, kind: str, media_id: int) -> str | None:
        """Icône d'un sort (« spell ») ou d'une spé (« playable-specialization »), hébergée par Blizzard."""
        data = await self.get(f"/data/wow/media/{kind}/{media_id}", "static-forever")
        return icon_url(next((a.get("value") for a in data.get("assets", []) if a.get("key") == "icon"), None))

    # ------------------------------------------------------------ fiche complète

    async def sheet(self, name: str, max_age: float = CACHE_SECONDS) -> ArmorySheet:
        """Fiche + stats, équipement, métiers, spé et image, en parallèle et avec cache.

        Lève ArmoryError si la fiche elle-même est introuvable (404 : perso < niv. 10, jamais
        déconnecté, ou faute de frappe). Les sous-ressources qui échouent valent None.
        """
        slug = character_slug(name)
        cached = self._cache.get(slug)
        if cached and time.monotonic() - cached[0] < max_age:
            return cached[1]

        async def part(endpoint: str) -> dict[str, Any] | None:
            try:
                return await self.character(name, endpoint)
            except (ArmoryError, aiohttp.ClientError, asyncio.TimeoutError):
                return None

        (profile, statistics, equipment, professions, specializations, media, reputations,
         achievements) = await asyncio.gather(
            self.character(name), part("/statistics"), part("/equipment"),
            part("/professions"), part("/specializations"), part("/character-media"), part("/reputations"),
            part("/achievements"),
        )
        result = ArmorySheet(profile, statistics, equipment, professions, specializations, media, reputations,
                             achievements)
        self._cache[slug] = (time.monotonic(), result)
        return result


@dataclass
class ArmorySheet:
    """Réponses brutes de l'armurerie pour un perso, avec des accesseurs pratiques."""

    profile: dict[str, Any]
    statistics: dict[str, Any] | None = None
    equipment: dict[str, Any] | None = None
    professions: dict[str, Any] | None = None
    specializations: dict[str, Any] | None = None
    media: dict[str, Any] | None = None
    reputations: dict[str, Any] | None = None
    achievements: dict[str, Any] | None = None

    @property
    def achievement_list(self) -> list[dict[str, Any]] | None:
        """Hauts faits du perso, voir parse_character_achievements. None si la ressource n'a pas pu être lue."""
        return None if self.achievements is None else parse_character_achievements(self.achievements)

    @property
    def full_name(self) -> str:
        return " ".join(p for p in (self.profile.get("name"), self.profile.get("surname")) if p)

    @property
    def level(self) -> int | None:
        return self.profile.get("level")

    @property
    def class_key(self) -> str | None:
        return BLIZZARD_CLASS_IDS.get((self.profile.get("character_class") or {}).get("id"))

    @property
    def race_key(self) -> str | None:
        return BLIZZARD_RACE_IDS.get((self.profile.get("race") or {}).get("id"))

    def label(self, field: str) -> str | None:
        """Nom localisé d'un champ du profil (race, character_class, faction…)."""
        value = self.profile.get(field)
        return value.get("name") if isinstance(value, dict) else None

    @property
    def talents(self) -> list[dict[str, Any]] | None:
        """Talents choisis, par groupe (double spé) : [{"active", "specs": [{"spec_id", "name", "points",
        "talents": [[id talent, nom, rang, description], …]}]}]. None si la ressource n'a pas pu être lue."""
        if self.specializations is None:
            return None
        groups = []
        for group in self.specializations.get("specialization_groups") or []:
            specs = []
            for s in group.get("specializations") or []:
                spec = s.get("specialization") or {}
                talents = [
                    [
                        (t.get("talent") or {}).get("id"),
                        (t.get("talent") or {}).get("name") or (t.get("spell_tooltip") or {}).get("spell", {}).get("name"),
                        t.get("talent_rank") or 0,
                        (t.get("spell_tooltip") or {}).get("description"),
                    ]
                    for t in s.get("talents") or []
                ]
                specs.append({
                    "spec_id": spec.get("id"),
                    "name": spec.get("name") or s.get("specialization_name"),
                    "points": s.get("spent_points") or 0,
                    "talents": [t for t in talents if t[0]],
                })
            groups.append({"active": bool(group.get("is_active")), "specs": specs})
        return groups

    def combat_info(self, item_levels: dict[int, int] | None = None) -> dict[str, Any]:
        """Résumé pour les journaux de combat : {"class", "spec" (arbre le plus rempli), "ilvl" (moyenne de
        l'équipement porté), "points" (par arbre, dans l'ordre du jeu), "level"} ; les champs inconnus sont absents.
        `item_levels` : niveau des objets (catalogue), que Forever ne donne pas avec l'équipement."""
        info: dict[str, Any] = {}
        if self.class_key:
            info["class"] = self.class_key
        ilvl = (self.profile.get("equipped_item_level") or self.profile.get("average_item_level")
                or self.worn_ilvl(item_levels))
        if isinstance(ilvl, (int, float)) and ilvl > 0:
            info["ilvl"] = int(round(ilvl))
        if isinstance(self.level, int):
            info["level"] = self.level
        groups = self.talents or []
        group = next((g for g in groups if g["active"]), groups[0] if groups else None)
        specs = [s for s in (group or {}).get("specs") or [] if s.get("name")]
        ranks = [[t[0], t[2]] for s in specs for t in s.get("talents") or [] if t[0] and t[2]]
        if ranks:
            info["talent_ids"] = ranks  # (talent, rang) : arbre complet sur la page du joueur
        if specs:
            best = max(specs, key=lambda s: int(s["points"] or 0))
            if int(best["points"] or 0) > 0:
                info["spec"] = best["name"]
            # L'armurerie ne liste que les arbres où il y a des points, et sous leur nom complet (« Magie de
            # l'ombre ») : rangés dans l'ordre du jeu d'après le nom court (« Ombre »).
            trees = TALENT_TREES.get(self.class_key or "")
            if trees:
                points = [0, 0, 0]
                for s in specs:
                    key = _plain(s["name"])
                    n = next((i for i, t in enumerate(trees) if _plain(t) == key), None)
                    if n is None:
                        n = next((i for i, t in enumerate(trees) if _plain(t) in key), None)
                    if n is not None:
                        points[n] += int(s["points"] or 0)
                info["points"] = points
        return info

    def worn_item_ids(self) -> list[int]:
        """Objets portés comptés dans le niveau d'objet (sans chemise ni tabard)."""
        return [i["item"]["id"] for i in self._worn() if isinstance((i.get("item") or {}).get("id"), int)]

    def _worn(self) -> list[dict[str, Any]]:
        return [i for i in (self.equipment or {}).get("equipped_items") or []
                if (i.get("slot") or {}).get("type") not in (None, "SHIRT", "TABARD")]

    def worn_ilvl(self, item_levels: dict[int, int] | None = None) -> float | None:
        """Niveau d'objet moyen de l'équipement porté (sans chemise ni tabard ; une arme à deux mains compte deux
        fois quand la main gauche est vide, comme dans le jeu). Forever ne donne pas le niveau des objets portés :
        `item_levels` (catalogue des objets) le complète."""
        def level(i: dict[str, Any]) -> float | None:
            value = (i.get("level") or {}).get("value") or (item_levels or {}).get((i.get("item") or {}).get("id"))
            return value if isinstance(value, (int, float)) and value > 0 else None

        items = self._worn()
        levels = [v for v in (level(i) for i in items) if v is not None]
        if not levels:
            return None
        slots = {(i.get("slot") or {}).get("type") for i in items}
        main = next((i for i in items if (i.get("slot") or {}).get("type") == "MAIN_HAND"), None)
        if (main is not None and (main.get("inventory_type") or {}).get("type") == "TWOHWEAPON"
                and "OFF_HAND" not in slots and level(main) is not None):
            levels.append(level(main))
        return sum(levels) / len(levels)

    @property
    def reputation_list(self) -> list[dict[str, Any]] | None:
        """Réputations : [{"id", "name", "tier" (0 Détesté … 7 Exalté), "rank" (nom du rang), "value", "max"}],
        valeur et plafond dans le rang en cours. None si la ressource n'a pas pu être lue."""
        if self.reputations is None:
            return None
        out = []
        for r in self.reputations.get("reputations") or []:
            faction, standing = r.get("faction") or {}, r.get("standing") or {}
            if not isinstance(faction.get("id"), int) or not faction.get("name"):
                continue
            tier = standing.get("tier")
            out.append({
                "id": faction["id"], "name": str(faction["name"]),
                "tier": tier if isinstance(tier, int) else None, "rank": standing.get("name"),
                "value": standing.get("value"), "max": standing.get("max"),
            })
        return out

    @property
    def avatar_url(self) -> str | None:
        return self.asset("avatar")

    @property
    def render_url(self) -> str | None:
        """Rendu du perso en pied, fond transparent."""
        return self.asset("main-raw") or self.asset("main")

    def asset(self, key: str) -> str | None:
        """URL d'une image : « avatar », « main-raw »…"""
        return next((a.get("value") for a in (self.media or {}).get("assets", []) if a.get("key") == key), None)

    def profession_skills(self) -> dict[str, tuple[int | None, int | None]] | None:
        """{clé métier : (niveau, plafond actuel)}. None si les métiers n'ont pas pu être lus."""
        if self.professions is None:
            return None
        skills: dict[str, tuple[int | None, int | None]] = {}
        for kind in ("primaries", "secondaries"):
            for p in self.professions.get(kind, []):
                key = BLIZZARD_PROFESSION_IDS.get((p.get("profession") or {}).get("id"))
                if key is None:
                    continue
                tiers = p.get("tiers") or [{}]
                skill = p.get("skill_points", tiers[0].get("skill_points"))
                maxi = p.get("max_skill_points", tiers[0].get("max_skill_points"))
                skills[key] = (skill, maxi)
        return skills

    def known_recipes(self) -> dict[str, list[tuple[int, str]]] | None:
        """{clé métier : [(id recette, nom anglais), …]}. None si les métiers n'ont pas pu être lus."""
        if self.professions is None:
            return None
        recipes: dict[str, list[tuple[int, str]]] = {}
        for kind in ("primaries", "secondaries"):
            for p in self.professions.get(kind, []):
                key = BLIZZARD_PROFESSION_IDS.get((p.get("profession") or {}).get("id"))
                if key is None:
                    continue
                for tier in p.get("tiers") or []:
                    for r in tier.get("known_recipes") or []:
                        if isinstance(r.get("id"), int):
                            recipes.setdefault(key, []).append((r["id"], r.get("name") or f"#{r['id']}"))
        return recipes


@dataclass
class RecipeDetails:
    name: str
    reagents: list[tuple[int, str, int | None]]  # (quantité, composant, id de l'objet)
    crafted_item_id: int | None  # objet fabriqué (None : enchantement, etc.)
    crafted_quantity: float  # objets obtenus par fabrication
    description: str | None = None  # effet de la recette (enchantements, qui ne créent pas d'objet)


def parse_recipe(data: dict[str, Any]) -> RecipeDetails:
    """Détail d'une recette depuis /data/wow/recipe/{id}."""
    reagents = [
        (
            int(r.get("quantity") or 1),
            (r.get("reagent") or {}).get("name") or "?",
            (r.get("reagent") or {}).get("id"),
        )
        for r in data.get("reagents") or []
    ]
    crafted = data.get("crafted_item") or data.get("alliance_crafted_item") or data.get("horde_crafted_item") or {}
    quantity = (data.get("crafted_quantity") or {}).get("value") or 1
    return RecipeDetails(
        data.get("name") or "?", reagents, crafted.get("id"), float(quantity), data.get("description") or None
    )


def _spell_key(name: str) -> str:
    """Nom de sort comparable : apostrophes et espaces insécables de Blizzard ramenés aux caractères simples."""
    return " ".join(name.replace("’", "'").replace(" ", " ").replace(" ", " ").lower().split())


def icon_url(url: str | None) -> str | None:
    """Le CDN « forever » de Blizzard n'a pas toutes les icônes (403) ; celui du jeu principal les a toutes,
    avec les mêmes identifiants de fichier : …/forever-eu/icons/56/135463.jpg → …/eu/icons/56/135463.jpg."""
    return re.sub(r"/forever-([a-z]+)/icons/", r"/\1/icons/", url) if url else url


def parse_talent_index(data: dict[str, Any]) -> list[tuple[int, int]]:
    """(id d'arbre, id de spé) de chaque arbre, dans l'ordre du jeu, depuis /data/wow/talent-tree/index."""
    result = []
    for t in data.get("spec_talent_trees") or []:
        m = re.search(r"/talent-tree/(\d+)/playable-specialization/(\d+)", (t.get("key") or {}).get("href", ""))
        if m:
            result.append((int(m.group(1)), int(m.group(2))))
    return result


def parse_talent_tree(data: dict[str, Any]) -> dict[str, Any]:
    """Arbre d'une spé, réduit à ce qu'affiche le site. Gardé tel quel en base (JSON)."""
    nodes = []
    for n in data.get("spec_talent_nodes") or []:
        ranks = n.get("ranks") or []
        if not ranks:
            continue
        first = ranks[0].get("tooltip") or {}
        spell = first.get("spell_tooltip") or {}
        nodes.append({
            "id": n.get("id"),
            "talent": (first.get("talent") or {}).get("id"),
            "spell": (spell.get("spell") or {}).get("id"),
            "name": (first.get("talent") or {}).get("name") or (spell.get("spell") or {}).get("name") or "?",
            "row": n.get("display_row") or 1,
            "col": n.get("display_col") or 0,
            "max": len(ranks),
            "ranks": [((r.get("tooltip") or {}).get("spell_tooltip") or {}).get("description") or "" for r in ranks],
            "cast": spell.get("cast_time"),
            "cost": spell.get("power_cost"),
            "range": spell.get("range"),
            "cooldown": spell.get("cooldown"),
            "requires": [x for x in n.get("locked_by") or [] if isinstance(x, int)],
            "icon": None,
        })
    return {
        "tree_id": data.get("id"),
        "spec_id": (data.get("playable_specialization") or {}).get("id"),
        "name": data.get("name") or (data.get("playable_specialization") or {}).get("name") or "?",
        "class": BLIZZARD_CLASS_IDS.get((data.get("playable_class") or {}).get("id")),
        "icon": None,
        "nodes": nodes,
    }


def parse_item(data: dict[str, Any]) -> dict[str, Any]:
    """Infobulle d'un objet depuis /data/wow/item/{id} : {"quality": "RARE", "lines": [[genre, texte], …]}.

    Genres : type (emplacement · sous-type), bind, armor, weapon, stat, bag, effect (Utiliser / Équipé),
    flavor (texte d'ambiance), req (niveau requis). Gardé tel quel en base (JSON)."""
    p = data.get("preview_item") or data
    lines: list[list[str]] = []

    def add(kind: str, text: Any) -> None:
        if isinstance(text, str) and text.strip():
            lines.append([kind, text.strip()])

    slot = p.get("inventory_type") or {}
    slot_name = slot.get("name") if slot.get("type") not in (None, "NON_EQUIP") else None
    if slot_name:  # consommables : le type (« Élixirs », « Autre ») n'apprend rien
        add("type", " · ".join(x for x in (slot_name, (p.get("item_subclass") or {}).get("name")) if x))
    add("bind", (p.get("binding") or {}).get("name"))
    add("armor", ((p.get("armor") or {}).get("display") or {}).get("display_string"))
    weapon = p.get("weapon") or {}
    if weapon:
        parts = [
            (weapon.get("damage") or {}).get("display_string"),
            (weapon.get("attack_speed") or {}).get("display_string"),
            (weapon.get("dps") or {}).get("display_string"),
        ]
        add("weapon", " · ".join(x for x in parts if x))
    for stat in p.get("stats") or []:
        add("stat", (stat.get("display") or {}).get("display_string"))
    add("bag", (p.get("container_slots") or {}).get("display_string"))
    for spell in p.get("spells") or []:
        add("effect", spell.get("description"))
    add("flavor", p.get("description"))
    add("req", ((p.get("requirements") or {}).get("level") or {}).get("display_string"))
    item_class = data.get("item_class") or p.get("item_class") or {}
    subclass = data.get("item_subclass") or p.get("item_subclass") or {}
    def number(*values: Any) -> int | None:
        """Premier nombre trouvé : entier direct, ou {"value": …} de l'aperçu d'objet."""
        for value in values:
            if isinstance(value, dict):
                value = value.get("value")
            if isinstance(value, int) and not isinstance(value, bool):
                return value
        return None

    required = number(data.get("required_level"), ((p.get("requirements") or {}).get("level")))
    return {
        "quality": (p.get("quality") or {}).get("type"), "lines": lines,
        # Pour classer les recettes : composants d'artisanat, consommables, armure par emplacement…
        "class": item_class.get("id"), "class_name": item_class.get("name"), "subclass_name": subclass.get("name"),
        "slot": slot.get("type"), "slot_name": slot.get("name"),
        # Pour l'équipement conseillé : type exact (tissu, mailles, épée à une main…), niveaux requis et d'objet.
        "subclass": subclass.get("id"),
        "req_level": required,
        "ilvl": number(data.get("level"), p.get("level")),
    }


# ------------------------------------------------------------------ hauts faits d'héritage
#
# Forever n'a que ses propres hauts faits (176 en décembre 2026), presque tous « Vous gagnez 1 point d'héritage » et
# partagés sur le compte de jeu. L'API ne donne aucun total de points (points et total_points valent 0) : un point
# par haut fait obtenu dont la récompense parle d'héritage. Les explorations de zone (sans récompense) ne sont que
# des étapes des hauts faits d'exploration.
# Deux séries presque identiques (mêmes noms, critères différents) : la seconde (ids 63969 et plus) est très
# probablement celle du mode Hardcore (voir weblegacy).
SECOND_SERIES_FIRST_ID = 63969


def _text(value: Any) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def parse_achievement_category(data: dict[str, Any]) -> dict[str, Any] | None:
    """Catégorie depuis /data/wow/achievement-category/{id} : {"id", "name", "parent_id", "position"}."""
    if not isinstance(data.get("id"), int):
        return None
    parent = (data.get("parent_category") or {}).get("id")
    order = data.get("display_order")
    return {
        "id": data["id"], "name": _text(data.get("name")), "parent_id": parent if isinstance(parent, int) else None,
        "position": order if isinstance(order, int) else 0,
    }


def parse_achievement(data: dict[str, Any]) -> dict[str, Any] | None:
    """Haut fait depuis /data/wow/achievement/{id}, réduit à ce qu'affiche le site :
    {"id", "name", "category_id", "description", "reward", "legacy" (rapporte un point d'héritage), "series"
    (1 ou 2 pour ceux qui rapportent un point, 0 sinon), "position", "criteria": {"id", "description", "amount",
    "operator" (AND, COMPLETE_AT_LEAST… ou None), "children": [{"id", "description", "amount", "achievement_id",
    "faction" (HORDE / ALLIANCE ou None)}]}}."""
    if not isinstance(data.get("id"), int) or not _text(data.get("name")):
        return None
    reward = _text(data.get("reward_description"))
    legacy = bool(reward and "héritage" in reward.lower())
    criteria = data.get("criteria") or {}
    children = []
    for c in criteria.get("child_criteria") or []:
        if not isinstance(c.get("id"), int):
            continue
        sub = (c.get("achievement") or {}).get("id")
        children.append({
            "id": c["id"], "description": _text(c.get("description")),
            "amount": c.get("amount") if isinstance(c.get("amount"), int) else 0,
            "achievement_id": sub if isinstance(sub, int) else None,
            "faction": (c.get("faction") or {}).get("type"),
        })
    category = (data.get("category") or {}).get("id")
    order = data.get("display_order")
    return {
        "id": data["id"], "name": _text(data["name"]),
        "category_id": category if isinstance(category, int) else None,
        "description": _text(data.get("description")), "reward": reward, "legacy": legacy,
        "series": (2 if data["id"] >= SECOND_SERIES_FIRST_ID else 1) if legacy else 0,
        "position": order if isinstance(order, int) else 0,
        "criteria": {
            "id": criteria.get("id"), "description": _text(criteria.get("description")),
            "amount": criteria.get("amount") if isinstance(criteria.get("amount"), int) else 0,
            "operator": (criteria.get("operator") or {}).get("type"), "children": children,
        },
    }


def parse_character_achievements(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Hauts faits d'un perso depuis /profile/wow/character/{slug}/achievements : obtenus et en cours.
    [{"id", "completed_at" (timestamp unix en secondes, ou None), "done" (critères du perso remplis),
    "amount", "children": [[id critère, montant, rempli], …]}]. Les noms (en anglais ici) viennent du catalogue."""
    out = []
    for a in data.get("achievements") or []:
        aid = a.get("id") if isinstance(a.get("id"), int) else (a.get("achievement") or {}).get("id")
        if not isinstance(aid, int):
            continue
        stamp = a.get("completed_timestamp")
        criteria = a.get("criteria") or {}
        children = []
        for c in criteria.get("child_criteria") or []:
            if isinstance(c.get("id"), int):
                amount = c.get("amount")
                children.append([c["id"], amount if isinstance(amount, (int, float)) else 0, bool(c.get("is_completed"))])
        amount = criteria.get("amount")
        out.append({
            "id": aid,
            "completed_at": int(stamp // 1000) if isinstance(stamp, (int, float)) and stamp > 0 else None,
            "done": bool(criteria.get("is_completed")),
            "amount": amount if isinstance(amount, (int, float)) else 0,
            "children": children,
        })
    return out
