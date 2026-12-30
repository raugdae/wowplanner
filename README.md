# WoW Planner

Bot Discord pour organiser des sorties donjon / raid sur **World of Warcraft: Forever**.

- `/ajouter event` publie un message de sortie : instance, date, nombre de joueurs et places par rôle. On peut aussi créer la sortie **depuis le site** (page Sorties) : le bot poste le même message dans le salon Discord.
- Les joueurs s'inscrivent avec les boutons sous le message : 🛡️ Tank, ⛑️ Heal, ⚔️ DPS, Se désinscrire. Ou depuis le site : les deux restent synchronisés.
- Chaque joueur déclare ses persos (`/ajouter perso`, ou la page « Mes persos » du site, qui vérifie le nom dans l'armurerie pendant la saisie). À l'inscription, le bot prend le perso capable de tenir le rôle, ou demande lequel s'il y en a plusieurs.
- Quand un rôle est complet, son bouton passe en gris et les nouvelles inscriptions sont refusées.
- Chaque perso peut avoir un rôle préféré. Ses métiers et recettes sont lus dans l'armurerie Blizzard. Pour consulter les persos, métiers, recettes et donjons, il y a **le site web**. Côté Discord, `/liste battletags` donne les BattleTag de tout le monde.
- 30 minutes avant le départ, chaque inscrit reçoit un rappel en MP.
- 15 minutes avant le départ, le bot crée un salon vocal pour la sortie et ajoute son lien au message. Le salon est supprimé quand il est vide, au plus tôt 30 minutes après le début.
- La liste des donjons et raids vient de [warcraft.wiki.gg](https://warcraft.wiki.gg/wiki/World_of_Warcraft:_Forever) et se met à jour toute seule chaque nuit, avec le reste des données (voir « Synchro des données »).

## Commandes

Le bot ne garde que l'essentiel : les sorties, la déclaration des persos et l'atelier. Tout ce qui se consulte (persos, métiers, recettes, donjons, fiches d'armurerie) est sur **le site web**.

Les commandes suivent la logique **verbe + catégorie** :

| | event | perso | battletag | autre |
|---|---|---|---|---|
| **`/ajouter`** | crée une sortie | ✅ | ✅ | |
| **`/supprimer`** | annule la sortie | ✅ | ✅ | `inscrit` |
| **`/liste`** | `events` | | `battletags` | |

| Commande | Rôle |
|---|---|
| `/ajouter event instance date heure [joueurs] [tanks] [heals] [dps] [description]` | Crée une sortie. L'instance se cherche par nom ou abréviation (`brd`, `ony`, `sm cath`…). |
| `/ajouter perso nom [classe] [race] [role_prefere]` | Déclare un de tes persos. Seul le nom est obligatoire : classe et race sont lues dans l'armurerie si le perso y est (niveau 10+), sinon le bot les demande. La combinaison race/classe et le rôle préféré sont vérifiés. Un perso encore introuvable dans l'armurerie 2 jours après son ajout est retiré la nuit. Pour corriger un perso : le supprimer et le recréer (ou changer son rôle préféré sur le site). |
| `/ajouter battletag tag` | Enregistre ton BattleTag (`Nom#1234`), ou remplace l'ancien. |
| `/supprimer event sortie` | Annule la sortie après confirmation, et prévient les inscrits. Réservé à l'organisateur et aux modérateurs. |
| `/supprimer inscrit sortie joueur` | Désinscrit un joueur d'**une** sortie. Choisis la sortie d'abord : le champ `joueur` ne propose que ses inscrits. Les autres sorties du joueur ne changent pas. Réservé à l'organisateur et aux modérateurs. |
| `/supprimer perso perso` | Supprime un perso et ses métiers. Ses inscriptions en cours restent, avec ton pseudo à la place. |
| `/supprimer battletag` | Retire ton BattleTag. |
| `/liste events` | Prochaines sorties du serveur. |
| `/liste battletags` | Les BattleTag des joueurs du serveur. |

**Date** : `25/12/2026`, `25/12`, `aujourd'hui`, `demain`. **Heure** : `21:00`, `21h30`, `21h`.

**Composition** : si tu ne précises rien, le bot utilise la taille de l'instance avec une répartition classique :

| Taille | Tank | Heal | DPS |
|---|---|---|---|
| 5 (donjon) | 1 | 1 | 3 |
| 10 | 2 | 3 | 5 |
| 20 | 3 | 5 | 12 |
| 40 | 4 | 10 | 26 |

Tu peux surcharger n'importe quel rôle. Exemple : `tanks:2` sur Hyjal Summit garde 5 heals, et les DPS remplissent le reste (13). Un nom d'instance libre est accepté si tu donnes `joueurs` ou les trois rôles.

### Règles d'inscription

- Le message affiche les inscrits sous chaque rôle, dans l'ordre d'inscription : perso, classe et pseudo Discord. Sur les gros raids, le pseudo est retiré si la liste devient trop longue pour Discord.
- Un seul rôle par joueur. Cliquer sur un autre rôle te déplace, s'il reste de la place. Recliquer sur ton rôle permet de changer de perso sans perdre ta place.
- **Choix du perso** :
  - un seul de tes persos peut tenir le rôle : il est pris automatiquement ;
  - plusieurs : un menu visible seulement par toi demande lequel. Les persos dont c'est le rôle préféré ⭐ sont en tête, rien n'est présélectionné ;
  - aucun perso déclaré : tu es inscrit avec ton pseudo Discord ;
  - des persos, mais aucun pour ce rôle : inscription refusée, le bot liste ce que tes persos peuvent jouer.
- Les réponses du bot visibles seulement par toi ne s'empilent pas : à ta commande ou ton clic suivant, la précédente est effacée. Discord ne le permet que pendant 15 minutes ; au-delà, elle reste jusqu'à ce que tu la fermes ou recharges Discord.
- Si le bot redémarre, les boutons continuent de marcher. Les sorties créées avec l'ancienne version (inscription par réaction) sont converties au démarrage : les réactions sont retirées, les inscrits sont gardés.

### Classes et rôles

| Classe | Tank | Heal | DPS |
|---|:-:|:-:|:-:|
| Guerrier | ✅ | | ✅ |
| Paladin | ✅ | ✅ | ✅ |
| Druide | ✅ | ✅ | ✅ |
| Prêtre | | ✅ | ✅ |
| Chaman | | ✅ | ✅ |
| Chasseur, Voleur, Mage, Démoniste | | | ✅ |

Le Paladin tank est viable dans Forever (Seal of Fury, Consecration de base). Le Chaman n'est pas compté comme tank : l'Amélioration peut dépanner en petit groupe, mais ce n'est pas un rôle prévu. Les combinaisons race/classe suivent le [wiki](https://warcraft.wiki.gg/wiki/World_of_Warcraft:_Forever), Éolides (Skyborne) compris, sans distinction de faction. Tout est dans `wowplanner/gamedata.py`.

### Métiers et BattleTag

- Les métiers ne se saisissent plus à la main : ils viennent de l'armurerie (niveau compris), à l'ajout du perso puis à chaque synchro. Sans clés Blizzard, les persos n'ont donc pas de métiers.
- `/liste battletags` ne montre que les joueurs vus sur le serveur : ceux qui y ont utilisé une commande du bot ou se sont inscrits à une sortie. La liste s'affiche seulement pour celui qui tape la commande.

### Rappel et salon vocal

- **Rappel** (`REMINDER_MINUTES`, 30 par défaut) : un MP à chaque inscrit, avec son rôle et le lien de la sortie. Pas de rappel si la sortie a été créée moins de 30 minutes avant le départ. Les joueurs qui ont fermé leurs MP ne le reçoivent pas.
- **Salon vocal** (`VOICE_CHANNEL_MINUTES`, 15 par défaut) : créé seulement s'il y a au moins un inscrit, dans la catégorie du salon des sorties (ou `VOICE_CATEGORY_ID`), limité au nombre de joueurs de la sortie. Il est ouvert à tous ceux qui peuvent voir la catégorie. Il est supprimé dès qu'il est vide, au plus tôt 30 minutes après le début, ou dès que la sortie est annulée (s'il est vide).
- Si le bot était éteint au moment prévu, le salon vocal est quand même créé à son retour, tant que la sortie a commencé depuis moins d'une heure. Rien n'est envoyé ni créé en double.
- Mettre `0` désactive la fonction correspondante.

### Commandes d'administration (`/admin`)

Pour gérer les persos des membres (qui ont la flemme 😄). **Réservé à la permission « Gérer le serveur »** : les
autres membres ne voient même pas `/admin`. Pour l'ouvrir à un rôle (ex. « Officier ») : *Paramètres du serveur →
Intégrations → WoW Planner → `/admin`*. Le bot revérifie la permission à chaque utilisation.

| Commande | Rôle |
|---|---|
| `/admin ajouter perso joueur nom [classe] [race] [role_prefere]` | Ajoute un perso à un membre, mêmes règles que `/ajouter perso`. Le membre reçoit un MP. |
| `/admin supprimer perso joueur perso` | Supprime un perso d'un membre (choisir le membre d'abord : le champ `perso` propose ses persos). Il reçoit un MP. |
| `/admin atelier` | Poste (et épingle) le panneau de l'atelier dans le salon courant. |
| `/admin sync` | Relit **tout** maintenant, sans attendre la synchro de nuit. Voir ci-dessous. |

### Synchro des données (nuit et `/admin sync`)

Tout ce qui vient de l'extérieur est mis à jour au même endroit (`cogs/sync.py`), en 14 étapes :
1. la liste des donjons et raids (wiki) ;
2. les priorités de stats (guide stillsixty) ;
3. les arbres de talents (Blizzard) ;
4. le catalogue des **hauts faits d'héritage** : noms, descriptions, critères, catégories et icônes
   (Blizzard, relu chaque semaine) ;
5. tous les persos déclarés : métiers, recettes, équipement, stats, talents, réputations, hauts faits, images (armurerie) ;
6. le **nettoyage** des persos ajoutés depuis Discord et toujours introuvables dans l'armurerie (voir plus bas) ;
7. les détails des recettes : noms français, composants, objets fabriqués (Blizzard) ;
8. les quêtes de donjon (Blizzard) ;
9. les **commissions d'artisan** de la réputation Commerce : rang, réputation, objet demandé (Blizzard ; les nouvelles
   la nuit, toutes avec `/admin sync`) ;
10. le butin des boss (journal des rencontres Blizzard) ;
11. la suppression des **journaux de combat** bruts de plus de 90 jours (les runs restent) ;
12. les **icônes des sorts** vus dans les journaux de combat (Blizzard : par identifiant dans les données du jeu actuel,
    sinon par nom exact ; demandées une fois) ;
13. les **joueurs des journaux de combat** : classe, spé, talents et niveau d'objet lus dans l'armurerie (sans fiche ou
    fiche de plus de 3 jours, introuvables redemandés le lendemain ; aussi juste après chaque analyse) ;
14. la **sauvegarde de la base** dans `data/backups` (voir [Sauvegarde](#sauvegarde)).

**Nettoyage des persos introuvables** : un perso déclaré sur Discord (`/ajouter perso` ou `/admin ajouter perso`)
que l'armurerie ne connaît toujours pas **2 jours après son ajout** est retiré, et son joueur est prévenu en MP.
Les persos ajoutés depuis le site ne sont jamais retirés : ils ont été vérifiés dans l'armurerie à l'ajout.
Garde-fou : si l'armurerie ne trouve aucun perso du tout (panne ?), rien n'est retiré.
Seule une réponse « introuvable » compte : une armurerie qui ne répond pas ne retire rien.

- **Chaque nuit à 4 h** (fuseau `TIMEZONE`), tout seul. Les talents et le catalogue des hauts faits ne sont redemandés que s'ils ont plus d'une semaine, et seules les recettes nouvelles sont demandées. Si le bot était éteint à 4 h (ou au premier lancement), la synchro est rattrapée au démarrage dès que la dernière a plus de 20 h. Le bilan est dans les logs.
- **`/admin sync`** : la même chose tout de suite, mais en forçant les talents, le catalogue des hauts faits et **toutes** les recettes. L'avancement s'affiche étape par étape. Si ça dépasse 15 minutes, Discord ne permet plus de mettre à jour la réponse : le bilan arrive en MP.

Une étape en échec n'empêche pas les suivantes, et on garde alors les anciennes données. Sans clés Blizzard, les étapes 3 à 5, 7 à 10, 12 et 13 sont sautées. Une seule synchro à la fois.

**Quotas Blizzard** : 100 requêtes par seconde et 36 000 par heure. Le bot fait au plus 5 requêtes en parallèle et marque une pause d'une seconde entre deux persos ; s'il reçoit malgré tout un refus pour excès de requêtes, il patiente puis réessaie. Ordre de grandeur pour un `/admin sync` : environ 550 requêtes pour les talents, 380 pour le catalogue des hauts faits, 7 par perso, 2 par recette. Avec 50 persos et 1 000 recettes, ça fait environ 3 000 requêtes, moins de 10 % du quota horaire. La synchro de nuit en fait beaucoup moins (persos et recettes nouvelles seulement).

Pour voir les persos d'un membre : le site web.

## Atelier : commandes entre persos

Pour demander à un autre joueur de fabriquer un objet, sans commande à taper. Un admin poste le panneau
une fois avec `/admin atelier` ; il reste épinglé avec deux boutons :

- **🛒 Commander** : une petite fenêtre demande l'objet (un bout du nom suffit : *mangouste*), la quantité et un
  mot pour l'artisan. Le bot trouve la recette et qui sait la faire (menu si plusieurs choix), montre un récap
  avec les composants nécessaires (sous-recettes dépliées, quantités recalculées), puis envoie la commande en MP
  à l'artisan.
- **📦 Mes commandes** : commandes passées et reçues, en cours et récentes ; un menu permet d'accepter, terminer
  ou annuler.

Côté artisan, le MP a les boutons **Accepter** / **Refuser**, puis **C'est prêt** / **Abandonner**. Le client
reçoit un MP à chaque étape et peut **annuler** tant que ce n'est pas prêt. Composants et livraison se règlent
entre eux en jeu (courrier, échange).

Seules les recettes **débloquées par les persos du serveur** (vues dans l'armurerie) sont proposées, et jamais
à ses propres persos. Pas de sécurité à ajouter : Discord dit qui clique ; seul le propriétaire du perso artisan
peut accepter ou terminer, seul le client peut annuler. Les boutons marchent encore après un redémarrage du bot.

Raccourci pour les habitués : `/commander objet:… [quantite] [note]`, avec autocomplétion.

## Installation

### 1. Créer le bot sur Discord

1. Ouvre <https://discord.com/developers/applications> et clique sur **New Application**.
2. Dans l'onglet **Bot**, clique sur **Reset Token** et copie le token. Coche aussi **Server Members Intent** (*Privileged Gateway Intents*) pour que la page Administration du site propose tous les membres du serveur ; sans cette option, le bot marche, mais la liste se limite aux joueurs qu'il a déjà vus.
3. Dans l'onglet **OAuth2 → URL Generator**, coche les scopes `bot` et `applications.commands`, puis ces permissions :
   View Channel, **Manage Channels** (pour les salons vocaux des sorties), Send Messages, Embed Links, **Manage Messages** (pour garder le salon des sorties propre), Read Message History.
   Tu peux aussi utiliser directement le lien suivant, en remplaçant `CLIENT_ID` :
   `https://discord.com/oauth2/authorize?client_id=CLIENT_ID&scope=bot+applications.commands&permissions=93200`
4. Ouvre le lien et invite le bot sur ton serveur.

### 2. Configurer

```bash
cp .env.example .env
# puis renseigne DISCORD_TOKEN, et GUILD_ID pour que les commandes apparaissent tout de suite
```

Pour utiliser des émotes du serveur à la place des émotes par défaut : `EMOJI_TANK=<:tank:123456789012345678>`. Pour trouver l'ID d'une émote, tape `\:tank:` dans Discord.

### 3. Configurer le salon des sorties

L'objectif est que, dans ce salon, les joueurs ne puissent que lancer les commandes et cliquer sur les boutons. Ça se règle dans Discord : **Modifier le salon → Permissions**.

**@everyone** :

| Permission | Réglage | Pourquoi |
|---|---|---|
| Voir le salon, Voir les anciens messages | ✅ | lire les sorties |
| Utiliser les commandes de l'application | ✅ | `/ajouter event`, etc. |
| Envoyer des messages | ❌ | pas de discussion dans le salon |
| Ajouter des réactions | ❌ | pas d'émotes sur les sorties |
| Créer des fils publics / privés, Envoyer des messages dans les fils | ❌ | pas de fils de discussion |

Les boutons marchent sans aucune permission particulière, et envoyer des messages n'est pas nécessaire pour les commandes slash : c'est le bot qui poste.

**Le rôle du bot** (ajoute-le dans les permissions du salon) : ✅ Voir le salon, Envoyer des messages, Intégrer des liens, Gérer les messages, Voir les anciens messages. Sinon l'interdiction posée sur @everyone s'applique aussi à lui.

En complément, indique l'ID du salon dans `.env` (clic droit sur le salon → *Copier l'identifiant*, après avoir activé le mode développeur dans Paramètres → Avancés) :

```
EVENT_CHANNEL_IDS=123456789012345678
```

Le bot n'acceptera `/ajouter event` que dans ce salon. Il supprimera aussi tout message qu'un joueur arriverait quand même à y poster, par exemple à cause d'une permission mal réglée sur un rôle. Les messages des modérateurs (permission « Gérer les messages ») restent en place.

## Déploiement

### Avec Docker (recommandé)

```bash
mkdir -p data && sudo chown 1000:1000 data   # le conteneur tourne avec l'utilisateur 1000
docker compose up -d --build
docker compose logs -f
```

`restart: unless-stopped` relance le bot après un crash ou un redémarrage du serveur. La base SQLite et le cache des instances sont dans `./data` (voir [Sauvegarde](#sauvegarde)).

### Sans Docker (systemd, Linux)

```bash
sudo useradd --system --home /opt/wowplanner wowplanner
sudo git clone <ton-repo> /opt/wowplanner && cd /opt/wowplanner
sudo python3 -m venv .venv && sudo .venv/bin/pip install -r requirements.txt
sudo cp .env.example .env && sudo nano .env
sudo chown -R wowplanner: /opt/wowplanner
sudo cp deploy/wowplanner.service /etc/systemd/system/
sudo systemctl enable --now wowplanner
journalctl -u wowplanner -f
```

### Sauvegarde

Chaque nuit, la dernière étape de la synchro fait une **copie cohérente de la base** (API de sauvegarde de SQLite,
sûre même pendant que le bot écrit), compressée et datée : `data/backups/wowplanner-AAAA-MM-JJ.db.gz`. Les 14 dernières
sont gardées. `python -m wowplanner.backup` (ou `docker exec wowplanner python -m wowplanner.backup`) en fait une
tout de suite.

**Copie sur un NAS** : `deploy/backup-nas.sh` fait une sauvegarde fraîche et l'envoie en **SFTP** (recommandé, avec une
clé SSH) ou en **FTP/FTPS** (avec curl), sous un nom temporaire renommé à la fin ; sur le NAS, il garde les 30 dernières.

```bash
cp deploy/backup-nas.conf.example deploy/backup-nas.conf && chmod 600 deploy/backup-nas.conf
nano deploy/backup-nas.conf          # NAS_URL=sftp://moi@mon-nas:22/sauvegardes/wowplanner, DATA_DIR_HOST…
ssh-keygen -t ed25519 && ssh-copy-id -p 22 moi@mon-nas   # SFTP : connexion par clé, sans mot de passe
deploy/backup-nas.sh                 # essai
crontab -e                           # 30 5 * * * /opt/wowplanner/deploy/backup-nas.sh >> /var/log/wowplanner-backup.log 2>&1
```

`deploy/backup-nas.conf` n'est jamais commité (identifiants). Le NAS doit être joignable depuis le serveur : à la maison,
il faut en général ouvrir un port sur la box vers le NAS (SFTP sur un port non standard), ou passer par un VPN
(WireGuard, Tailscale…).

**Restaurer** : arrêter le bot, `gunzip -c wowplanner-AAAA-MM-JJ.db.gz > data/wowplanner.db`, supprimer
`data/wowplanner.db-wal` et `data/wowplanner.db-shm` s'ils existent, relancer.

### En local (développement)

Il faut Python 3.11 ou plus récent.

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows  (Linux/macOS : source .venv/bin/activate)
pip install -r requirements.txt pytest
python -m pytest
python -m wowplanner
```

## Source des donjons et raids

Blizzard ne publie pas d'API pour WoW Forever. Le bot lit donc le tableau « Dungeons and raids » de la page [World of Warcraft: Forever](https://warcraft.wiki.gg/wiki/World_of_Warcraft:_Forever) du wiki communautaire, via son API MediaWiki :

- chaque nuit, avec la synchro de nuit ;
- à la demande avec `/admin sync`.

Le résultat est mis en cache dans `data/instances_cache.json`. Une liste intégrée (`wowplanner/instances_default.json`, à jour au 11/11/2026) sert de secours si le wiki est injoignable. Si la page change de structure et que le bot ne trouve plus qu'une liste suspecte (moins de 10 donjons ou aucun raid), la mise à jour est ignorée et l'ancienne liste est conservée.

## Armurerie WoW Forever

Facultatif : sans clés Blizzard, tout le reste du bot marche normalement.

**Activer** : crée un accès sur <https://develop.battle.net> (*Create Client*, gratuit) et renseigne
`BLIZZARD_CLIENT_ID`, `BLIZZARD_CLIENT_SECRET` et `BLIZZARD_REGION` dans `.env` (jamais dans `.env.example`, qui est
versionné).

**Ce que ça apporte**

- **Persos synchronisés** : quand un perso est trouvé, ses métiers (avec niveau), recettes connues, équipement,
  stats, talents, réputations, hauts faits et images sont repris de l'armurerie, pour le site. Synchro à `/ajouter perso`,
  chaque nuit pour tous les persos, et à la demande avec `/admin sync`.
- **Hauts faits d'héritage** (nouveauté de Forever, 1 point d'héritage chacun, valables pour tout le compte de jeu) :
  `/profile/wow/character/{perso}/achievements` donne ceux de chaque perso (obtenu ou non, date, avancement de chaque
  critère, noms en anglais) ; le catalogue (`/data/wow/achievement/…`, namespace `static-forever`) donne les noms
  français, les critères et les catégories. L'onglet **Héritage** de la fiche réunit tous les persos du même membre,
  chaque haut fait compté une fois. L'API ne donne aucun total de points : le site compte les hauts faits obtenus dont
  la récompense est un point d'héritage (65 possibles ; les explorations de zone ne sont que des étapes). Le catalogue
  contient deux séries aux mêmes noms (ids 61499… et 63969…) : la seconde est très probablement celle du mode
  Hardcore (« - Hardcore » dans un critère), tous les persos lus ont la première. Une seule est affichée et comptée :
  la seconde seulement pour un membre qui n'a rien dans la première.
- **Recettes** : les recettes connues sont relues à chaque synchro. Leurs détails (nom français, composants, objet
  fabriqué) sont demandés une seule fois puis gardés en base ; `/admin sync` les redemande tous.
- **Vérification à l'ajout** : `/ajouter perso` dit si le perso existe dans l'armurerie, et prévient si la classe ou
  la race déclarée ne correspond pas. Pas bloquant sur Discord, mais un perso encore introuvable après 2 jours est
  retiré par la synchro de nuit. Sur le site (« Mes persos »), le perso **doit** exister dans l'armurerie.

**Limites** (l'API n'est pas documentée officiellement pour Forever) : un perso n'apparaît qu'à partir du **niveau
10**, après une déconnexion, parfois avec plusieurs heures de retard. Les persos s'y adressent sans serveur, par
`prénom-nom` (`/profile/wow/character/grommash-hurlenfer?namespace=profile-forever-eu`). Si l'armurerie ne répond
pas, le bot le signale et continue.

**Tester l'accès** sans lancer le bot :

```bash
# Sur le VPS, avec Docker
docker compose run --rm wowplanner python -m wowplanner.armory_probe "Grommash Hurlenfer"
# En local
python -m wowplanner.armory_probe "Grommash Hurlenfer"
```

Le script vérifie le jeton et quelques données de jeu, interroge la fiche, les stats, l'équipement, les métiers, la
spé et l'image, puis enregistre chaque réponse brute dans `data/armory_probe/*.json`.

## Site web (facultatif)

Le site du serveur, pour parcourir les persos et les métiers, et (une fois connecté avec Discord) organiser les
sorties et gérer ses persos. Il peut être réservé aux membres du Discord (voir « Connexion avec Discord » plus bas) :

- **Sorties** : les prochaines sorties avec les inscrits par rôle, comme le message Discord. Connecté, on peut
  **s'inscrire** (choix du perso, puis du rôle ; seuls les rôles que le perso peut tenir sont actifs), changer de
  rôle ou de perso, se désinscrire, et **créer une sortie** (instance à chercher dans la liste ou nom libre, date,
  heure, composition, description). L'organisateur et les modérateurs (permission « Gérer les messages » ou « Gérer
  les événements » dans le salon) peuvent **annuler** la sortie (les inscrits sont prévenus sur Discord) ou
  **retirer un inscrit**. Tout passe par le bot : le message de la sortie est mis à jour dans le salon, comme après
  un clic sur ses boutons ; rappel en MP et salon vocal fonctionnent pareil. Ce qui est fait sur Discord apparaît
  sur le site au rechargement de la page. Une sortie créée depuis le site est postée dans le salon de
  `EVENT_CHANNEL_IDS` (au choix s'il y en a plusieurs), sinon dans celui de la dernière sortie ;
- **Menu du compte** (en haut à droite) : ton pseudo, la liste de tes persos (le préféré en tête, marqué ⭐) avec un
  lien vers chacun, le choix du thème, l'administration (pour les admins) et la déconnexion ;
- **Infobulles** : toutes au même style, aux couleurs du thème (équipement, talents, stats, courbes de prix, joueurs et
  sorts des journaux) ; les attributs `title` ont la bulle du site au lieu de celle du navigateur, au survol, au focus
  clavier ou d'un toucher sur mobile (`webui.TIP_SCRIPT`, styles en fin de `static/site.css`) ;
- **Mes persos** (connecté) : tes persos, avec leur rôle préféré modifiable, un bouton pour les supprimer, ☆/★ pour
  choisir ton **perso préféré** (un seul, proposé en premier pour t'inscrire aux sorties, sur le site comme sur
  Discord), et l'ajout d'un perso. Dès 3 lettres tapées, le nom est **vérifié dans l'armurerie** pendant la saisie (classe, race
  et niveau affichés, rôles proposés selon la classe) ; le bouton « Ajouter » ne s'active que pour un perso trouvé.
  L'armurerie ne sait pas chercher un nom partiel : c'est le nom exact (prénom et nom) qui est vérifié ;
- **Atelier** (connecté) : l'atelier de Discord sur le site. On cherche un objet parmi les recettes débloquées par
  les persos des autres joueurs, on choisit l'artisan, la quantité et un mot ; l'artisan reçoit la commande **en MP
  sur Discord** avec ses boutons, comme depuis le panneau. « Mes commandes » liste celles reçues et passées, avec les
  mêmes actions (Accepter, Refuser, C'est prêt, Abandonner, Annuler) : l'autre partie est prévenue en MP et le MP de
  l'artisan se met à jour. Chaque recette des pages Métiers et chaque objet conseillé ont un lien « 🛒 Commander » ;
- **Hôtel des ventes** (avec `AUCTION_HOUSE_ID`, voir plus bas) : tous les objets en vente avec leur prix le plus
  bas et leur prix médian à l'unité, la quantité disponible, le nombre d'annonces et la variation sur 24 h ;
  recherche par nom, filtre par type et sous-type (Artisanat · Tissu, Consommable · Potion, Artisanat ·
  Enchantement…), tri, et **favoris** (☆ sur chaque ligne, case « Mes favoris »). Au survol d'un prix, une petite
  **courbe des 7 derniers jours** ; au survol du nom (liste et page Écarts), l'**infobulle de l'objet** : celle du jeu
  (type, liaison, stats, effet « Utiliser : … », texte d'ambiance, niveau requis, lue chez Blizzard dans les données de
  Forever, sinon de Classic, une fois par objet puis gardée en base et relue chaque mois, table `item_tooltips`), le
  prix marchand, et à quoi il sert dans la guilde (qui le fabrique, recettes dont il est un composant, commissions et
  caisses du commerce), utile pour les composants que le jeu ne décrit pas ; un clic ouvre la **fiche de l'objet**,
  avec la même description du jeu sous son nom : sa courbe sur 24 h, 3, 7, 30 ou 90 jours,
  ou sur une période libre (« du … au … » à l'heure près, ◀ ▶ pour la décaler de sa durée), avec les prix en or
  (plus bas en trait plein, médian en pointillé, échelle à gauche) et les ventes estimées en barres violettes dans le
  même cadre (échelle à droite) ; « Comparer à » la veille, la semaine d'avant ou la période d'avant superpose l'autre
  période alignée sur la même heure (plus bas en gris, ventes en barres grises côte à côte, écarts au survol et en
  chiffres) ; le tableau des relevés, son prix chez le
  marchand, qui le fabrique sur le serveur (avec « Commander ») et dans quelles recettes il sert ;
- **Commerce** (menu du haut) : la réputation Administration commerciale d'Azeroth / Transports logistiques Durotar au
  meilleur prix, coût d'une remise, la plus rentable d'abord : chaque commission d'artisan (commission + objet demandé, à l'HdV ou fabriqué par
  la guilde), le faux reçu sur une caisse vide, les commissions scellées, et le prix d'une Faveur marchande avec
  chaque caisse détournée. Commissions (rang, réputation, objet demandé) lues dans l'API Blizzard à la synchro de
  nuit ; contenu des caisses dans `wowplanner/commerce.py` ; quantité demandée relevée en jeu par l'addon. Aussi dans
  l'addon : `/wp commerce` et les infobulles ;
- **Rentabilité de mes métiers** (menu du compte, et lien depuis l'hôtel des ventes) : pour un de ses persos, ce que
  rapportent ses métiers aux prix de l'hôtel des ventes.
  - *Fabrication* (alchimie, forge, couture, cuisine…) : chaque recette connue, de la plus rentable à la moins
    rentable : vente à l'HdV au prix le plus bas actuel, commission de 5 % déduite ; coût des composants (prix le plus
    bas de l'HdV, ou prix du marchand pour ceux qu'il vend : fioles, fils, teintures, flux, sel, épices…, liste dans
    `wowplanner/profit.py`) ; bénéfice et marge ; revente au marchand pour comparer ; quantité déjà en vente pour
    juger de la concurrence ; détail des composants. Les enchantements, qui ne créent pas d'objet, ne sont pas comptés.
  - *Récolte* (herboristerie, minage, dépeçage, pêche) : les ressources de ce type en vente à l'HdV, celles
    récoltables au niveau du perso d'abord (du plus cher au moins cher), avec le niveau requis (valeurs de Classic,
    « ? » pour les ressources propres à Forever) et la revente au marchand.

  Blizzard donne un prix d'achat « marchand » même pour des objets qu'aucun marchand ne vend : seuls les composants
  de la liste sont comptés au prix du marchand ;
- **Calculatrice HdV** (menu du compte) : pour un de ses persos, on saisit son stock (les ressources qu'il récolte à
  son niveau, et les composants de ses recettes ; gardé dans le navigateur, par perso). La calculatrice compare la
  **vente brute** de tout le stock (au meilleur prix entre l'HdV, commission déduite, et le marchand) avec un **plan
  de fabrication** : la recette qui rapporte le plus par fabrication d'abord, autant de fois que le stock le permet,
  puis la suivante, en achetant au marchand les composants qu'il vend (fioles…), le reste vendu brut. Elle montre le
  gain du plan, chaque étape (objets vendus, achats, valeur du stock utilisé) et chaque recette prise seule (une
  même plante sert parfois à plusieurs recettes). Par exemple : vendre ses Pacifiques, ou en faire des potions ?
- **Guilde** : tableau de tous les persos du serveur (classe, race, rôles, métiers et niveaux), tri par colonne
  (clic sur son titre, aussi dans le tableau des persos de la page Administration), recherche et filtres par classe, rôle ou métier ;
- **fiche d'un perso** : façon fiche du jeu, son **équipement** autour de son rendu en pied (icônes, infobulles,
  enchantements) et ses **caractéristiques** (chacune expliquée au survol ou au toucher : à quoi elle sert, avec une
  remarque selon la classe du perso, ex. « Force : inutile pour un Mage »), avec les **stats à pousser en priorité** pour sa spé (devinée d'après
  ses talents et son rôle préféré, avec un menu pour voir les autres spés de la classe). Les priorités viennent du
  guide WoW Forever de stillsixty.com, **relu chaque nuit à 4 h** avec la synchro de nuit :
  si le guide change, le site suit ; si la page ne répond pas ou change de forme, on garde les dernières connues. Puis ses métiers en tableau, et ses recettes par **onglet de métier**, classées par type d'objet
  (composants d'artisanat, potions, armure : torse…) ;
  le portrait apparaît aussi dans les listes. Images hébergées par Blizzard, mises à jour à chaque synchro ;
  ses **talents** comme dans le jeu (les trois arbres, icônes, rangs, infobulle au survol ou au toucher, double
  spé). Les arbres sont récupérés une fois par semaine auprès de Blizzard, les talents du perso à chaque synchro ;
  et, en dépliant **« Équipement fabricable par la guilde »**, les objets que les persos du serveur savent fabriquer
  et que ce perso peut porter : armes de sa classe, armure de son type seulement (le plus lourd qu'il porte à son
  niveau, et celui qu'il portera bientôt : pas de tissu pour un voleur, mais les capes, en tissu pour tous,
  `proficiency.main_armor`), niveau requis (jusqu'à 5 niveaux au-dessus du
  sien, marqués « bientôt »), par emplacement, avec l'objet porté pour comparer : ▲ meilleur, ≈ équivalent (à 3 % près) ou ▼ moins bon
  (estompé, en fin de liste), d'après un score de la spé (`wowplanner/gearscore.py`) : chaque stat pèse selon son rang
  dans les priorités de la spé × ce qu'elle coûte sur un objet (1 Agilité = 2 Puissance d'attaque…), pourcentages
  convertis au niveau 60 (10 de toucher = 1 %, 14 de critique = 1 %, guide stillsixty), toucher à 0 au-delà du cap,
  dégâts d'une école comptés comme puissance des sorts pour la spé qui la lance (Ombre : prêtre ombre et démoniste ;
  Feu, Givre, Arcanes : mage selon la spé ; Nature : élémentaire, à moitié avec les Arcanes pour l'équilibre), un tiers
  des soins en dégâts (règle de Forever) ; effets « Équipé » non chiffrés. Sans spé connue : moins bon seulement s'il
  ne gagne rien et perd quelque chose, sinon jugé au niveau d'objet (celui de la pièce portée vient du catalogue,
  l'armurerie de Forever ne le donne pas ; inconnu : pas de ▲) ; « emplacement vide » pour une bague, un bijou ou une
  main gauche manquants ; écart de stats avec la pièce portée, gains en vert et pertes en rouge, les stats
  prioritaires de sa spé d'abord (★) puis les autres (`webcharacter.stat_gaps`) ; case « seulement ce qui est
  meilleur ou équivalent » ; qui sait le fabriquer et un lien pour le commander. Les règles par classe sont dans `wowplanner/proficiency.py` : armes d'après les maîtres d'armes
  de Forever (nouveau : haches à une main pour le Voleur, armes d'hast pour le Druide) ; armures comme dans Classic
  (mailles au niveau 40 pour Chasseur et Chaman, plaques au niveau 40 pour Guerrier et Paladin), rien d'autre
  n'ayant été annoncé pour Forever ;
  et l'onglet **Héritage** : les hauts faits d'héritage de Forever de tous les persos du membre (voir
  [Armurerie WoW Forever](#armurerie-wow-forever)), par catégorie, obtenus (perso et date), en cours (barre de
  progression) ou pas commencés, avec le total de points d'héritage ; un clic sur une tuile la déplie : hauts faits
  dont elle est faite (Exploration → Exploration d'Azeroth → royaumes de l'Est et Kalimdor → chaque zone, avec les
  zones explorées comptées sur toute la chaîne), ou ses critères cochés (sous-zones, donjons, boss, réputations) ;
  grandes sections (Classes, Artisanat, Aventure…) repliées par défaut, et partout le moins avancé d'abord, les
  terminés à la fin ;
- **Métiers** : qui a chaque métier et à quel niveau, et toutes les recettes connues sur le serveur, avec recherche
  (nom de recette, composant ou effet, ex. *agilité*) et liens vers les persos qui savent les faire. Chaque recette
  montre ce que fait l'objet, comme l'infobulle du jeu : emplacement, armure, dégâts, stats, effets « Utiliser » /
  « Équipé », niveau requis, nom coloré selon la qualité (et l'effet pour les enchantements) ;
- **Donjons** : les 35 donjons de WoW Forever (dont les 9 nouveaux) avec zone et tranche de niveau conseillée, les
  persos du serveur qui sont dans chaque tranche, et un choix de niveau (ou d'un perso) qui met en avant ce qui est à
  faire. Plus les raids (joueurs, boss, date d'ouverture). L'API Blizzard n'a pas le journal des donjons de Forever :
  la liste est dans `wowplanner/dungeons.py`, à retoucher si Blizzard change des tranches ;
- **fiche d'un donjon ou d'un raid** (clic dans la liste) : comment trouver l'entrée, ses coordonnées avec une
  commande `/way` à copier (TomTom), le **parcours des boss** numéroté (optionnels à part, avec où les trouver), les
  persos du serveur du bon niveau, la vignette Blizzard et un lien vers la carte détaillée du guide Warcraft Tavern.
  Les fiches sont dans `wowplanner/dungeon_guides.py` (noms français officiels des boss quand Blizzard les donne).
  Connecté, un bouton **« Créer une sortie »** ouvre le formulaire de la page Sorties avec ce donjon déjà choisi ;
- **Administration** (membres qui ont « Gérer le serveur » sur Discord, comme pour `/admin`) : lancer la **synchro
  complète** (comme `/admin sync`, avec son avancement), voir **tous les persos des membres** avec leur joueur, leur
  origine (site ou Discord) et ceux absents de l'armurerie (avec la date à laquelle le nettoyage de nuit les retirera),
  changer leur rôle préféré, les **supprimer** ou en **ajouter** un à un membre (comme `/admin ajouter perso` et
  `/admin supprimer perso` : le membre est prévenu en MP). Sur la page Sorties, un admin peut annuler n'importe quelle
  sortie et retirer un inscrit. Le panneau de l'atelier reste à poster depuis Discord (`/admin atelier`), dans le
  salon voulu. Le choix du membre propose tout le serveur Discord (sans les bots) si **Server Members Intent** est
  coché sur le portail développeur, sinon seulement les joueurs déjà vus par le bot.
  **Droits confiés** : un admin peut confier une partie de ces outils à un membre (raid lead, officier…) sans rien
  toucher sur Discord, en cochant *Persos des membres*, *Sorties* (annuler, retirer un inscrit, depuis le site
  seulement) et/ou *Synchro*. Le membre est prévenu en MP et ne voit que ses sections ; il ne peut pas confier de droits
  à son tour, et les perd s'il quitte le serveur (table `site_delegations`, par serveur).
- **Aide** (publique, lien dans la barre du haut et sur la page de connexion) : le mode d'emploi complet du site,
  écrit pour quelqu'un qui n'a pas l'habitude d'internet. Un chapitre par partie du site, avec un menu à gauche, une
  recherche, des captures d'écran annotées (repères numérotés : survoler ou cliquer un numéro allume la zone, clic
  sur l'image pour l'agrandir), les gestes de base, une FAQ, un lexique et deux petits outils (convertisseur
  po/pa/pc, rôles possibles par classe). Le chapitre Administration n'apparaît qu'aux admins. Voir « Page d'aide ».

**Infos personnelles** : ni identifiant Discord, ni BattleTag. Seule la page Sorties montre le pseudo des inscrits
et de l'organisateur, comme le message de la sortie sur Discord. Le site lit la même base que le bot (dans le même
conteneur), donc il est toujours à jour. Il montre les persos du serveur `GUILD_ID` (ou du seul serveur connu du bot).

**Sécurité des formulaires** : chaque action (inscription, création, suppression…) porte un jeton propre au joueur
connecté, et le site refuse les envois venus d'un autre site. Les actions demandent la connexion Discord : sans
`DISCORD_CLIENT_SECRET`, le site reste en consultation seule (aucune action possible).

### Page d'aide

Le texte est dans `wowplanner/webhelp.py` (fonctions `shot`, `steps`, `tip`… pour les blocs). Les captures sont
dans `wowplanner/static/aide/` : une image `.webp` par capture et `shots.json`, qui donne la taille de chaque image
et la zone désignée par chaque repère. Elles sont prises sur un **site de démonstration** : persos et pseudos
inventés (sauf la fiche de Hollie Tétine, lue dans l'armurerie), vraies données de jeu et vrais prix de l'HdV.
Aucune donnée du serveur n'y apparaît, car la page est publique.

Pour les refaire après un changement du site (en local, avec les clés Blizzard dans `.env`) :

```
pip install playwright pillow aiohttp
python tools/aide/demo_build.py demo.db                 # base de démonstration (1 à 2 minutes)
python tools/aide/demo_server.py demo.db 8766           # site de démo, à laisser tourner
python tools/aide/captures.py http://127.0.0.1:8766     # toutes les captures (ou : … sortie menu hdv)
```

`captures.py` utilise le Chromium de Playwright (`playwright install chromium`), ou Chrome via `CHROME_PATH`.
La liste des captures (page, zone cadrée, repères) est en bas de `captures.py`. Le test `test_help_page` vérifie que
chaque capture citée dans l'aide existe et que chaque repère de légende est placé sur son image.

### Hôtel des ventes

Il faut les clés Blizzard (voir « Armurerie WoW Forever ») et, dans `.env`, le numéro de l'hôtel des ventes à
suivre : `AUCTION_HOUSE_ID=111` (hôtel de l'Alliance de notre serveur). Sans lui, la page est désactivée.

**Baie-du-Butin** : l'hôtel des ventes neutre (« Flots noirs », ouvert aux deux factions) est séparé de celui de
l'Alliance. Il est relevé juste après lui (prix seulement, tables `ah_neutral_latest` et `ah_neutral_prices`), pour la
fiche des objets, la page `/hdv/ecarts` (acheter d'un côté, revendre de l'autre, commission de l'hôtel où l'on revend
déduite : 5 % / 15 %, taux de Classic, `auctions.FACTION_CUT` / `NEUTRAL_CUT`) et les infobulles de l'addon (4e valeur
des prix de `Data.lua`). Son numéro est trouvé tout seul (`auctions.neutral_house` : même rang que `AUCTION_HOUSE_ID`
dans sa famille, 117 pour 111) ; `NEUTRAL_AUCTION_HOUSE_ID` le force, `0` désactive la comparaison.

**Relevés faits en jeu** : l'addon relève toute la liste de l'HdV d'un coup (voir « Addon WoW et client local »), le
client l'envoie avec l'inventaire (une seule fois par relevé), le site le garde s'il vient d'un perso du membre et
qu'il est plus récent que le précédent (table `ah_ingame`, Alliance et neutre ; la Horde est ignorée). Plus récent que
le relevé de l'API, son prix le plus bas passe devant dans `Data.lua` (le médian et les ventes restent ceux de l'API) ;
la fiche d'un objet l'affiche pendant 24 h.

Forever n'a pas de royaumes dans l'API : les hôtels des ventes sont rangés sous les « règles de jeu »
(`/data/wow/ruleset/{n}/auctions/`, la même liste pour toutes les règles), 15 au total : Alliance 110, 111, 112,
119, 123 ; Horde 113, 114, 115, 120, 124 ; Flots noirs (neutre) 116, 117, 118, 121, 125. Pour trouver le sien : mettre
un objet en vente à un prix reconnaissable et chercher dans quel hôtel il apparaît.

- **Relevés** : toutes les 20 minutes, le bot demande les deux listes de Blizzard (objets uniques et ressources,
  environ 1 Mo chacune, mises à jour à peu près toutes les heures) et enregistre un relevé quand elles ont changé.
  Si l'API ne répond pas, la page garde les derniers prix connus (et le signale au bout de 3 h).
- **Base locale des objets** : tout le catalogue de Forever (nom français et anglais, type, qualité, prix chez le
  marchand) est lu au premier démarrage par la recherche d'objets de l'API (environ 20 requêtes de 1 000 objets) et
  relu chaque semaine. Les icônes arrivent petit à petit (300 par relevé, les plus vendus d'abord).
- **Objets absents des données de Forever** : la recherche de Blizzard n'a pas tous les objets de Forever (au
  26/12/2026, 3 315 des 7 991 objets en vente sur les 15 HdV, surtout des armures et armes vertes et bleues : 2244 Lame
  Krol, 16685 Ceinture de magistère…). Chaque objet vu à l'HdV (en vente, à l'hôtel neutre, en jeu ou dans
  l'historique) sans fiche est demandé un par un (300 par relevé) : `/data/wow/item/{id}` de Forever, sinon de
  Classic (`static-classic1x`, qui en a la plupart), dans toutes les langues. Faute de nom français : le nom lu en
  jeu, sinon le nom anglais. Un objet que personne ne nomme (numéros propres à Forever, de 263 000 à 288 000) a une
  fiche provisoire « Objet 123 », avec son type d'après le client du jeu (`gameicons.item_kind`, table Item de
  `tools/game_icons.py`), trouvable par son numéro. Les noms lus en jeu viennent des relevés de l'HdV de l'addon
  (1.18 et plus, champ `names`, jamais le vendeur) et de l'équipement des sacs : ils ne remplacent jamais un nom
  français de Blizzard. Source de chaque fiche : colonne `source` d'`ah_items` (`forever`, `classic`, `jeu`,
  `anglais`, `aucun`) ; les fiches incertaines (`jeu`, `anglais`, `aucun`) sont redemandées à Blizzard chaque
  semaine (`checked_at`). Contrôle : un bilan dans le journal du bot à chaque relevé qui complète des fiches, et le
  nombre d'objets en vente sans nom (avec des exemples) dans l'outil `etat_du_site` du Conseiller.
- **Recherche d'objets** (page Hôtel des ventes, `chercher_objet`) : nom français ou anglais, sans accents, ou
  numéro de l'objet.
- **Historique** : un relevé par heure pendant 7 jours, puis un par jour (plus bas prix du jour, moyennes) jusqu'à
  90 jours. Compter quelques dizaines de Mo dans la base pour ~7 000 objets.
- **Ventes estimées** : l'API ne donne pas les ventes. À chaque nouveau relevé, le bot compare les annonces avec
  celles du relevé précédent (gardées en mémoire et dans `data/ah_listing.bin`, environ 6 Mo, relu au redémarrage) : une annonce au temps restant LONG ou VERY_LONG
  (plus de 2 h) qui a disparu n'a pas pu expirer, elle a donc été achetée (ou annulée) ; une annonce dont la
  quantité baisse a été achetée en partie. Les annonces SHORT et MEDIUM qui disparaissent sont ignorées, car elles
  ont pu expirer : l'estimation est plutôt basse. Pas d'estimation si plus de 2 h séparent deux relevés (bot
  arrêté longtemps, par exemple). Les ventes sont rangées par heure (table `ah_sales`, et `ah_sales_cover`
  pour les heures où l'estimation a pu se faire), puis par jour au-delà de 7 jours. La fiche d'un objet en tire les
  barres derrière la courbe, « Vendus (24 h) » et la demande selon l'heure de la journée.
- **Quotas** : 2 requêtes toutes les 20 minutes, plus le catalogue et les icônes : très loin des 36 000 par heure.

### Connexion avec Discord

Avec `DISCORD_CLIENT_SECRET` renseigné, le site est **réservé aux membres du serveur Discord** :

| Pages | Sans connexion | Connecté (membre du serveur) |
|---|---|---|
| Sorties, Mes persos, Guilde, fiches persos, Métiers, recettes, Administration | page « Réservé aux membres » avec un bouton de connexion | ✅ |
| Donjons et fiches des donjons | ✅ sans les persos du serveur | ✅ avec les persos dans chaque tranche |

- **Connexion** : bouton « Se connecter avec Discord ». Discord demande d'autoriser le site à voir le pseudo, et rien d'autre (droit `identify` : ni serveurs, ni messages, ni e-mail). Le bot vérifie ensuite que la personne est membre du serveur. Pas besoin de l'intent « membres » : c'est une simple requête à l'API.
- **Durée** : la session dure 30 jours. L'appartenance au serveur est revérifiée une fois par jour : quelqu'un qui quitte le serveur ou qui en est exclu perd l'accès dans les 24 h.
- **Cookies** : signés, donc impossibles à falsifier, et lisibles seulement par le site (`HttpOnly`, `Secure` en HTTPS). La clé de signature est créée au premier lancement dans `data/session_secret`. La supprimer déconnecte tout le monde.
- Sans `DISCORD_CLIENT_SECRET`, le site reste ouvert à tous, et un avertissement le rappelle dans les logs au démarrage.

**Mise en place** (5 minutes) :
1. Ouvre le [portail développeur Discord](https://discord.com/developers/applications), puis l'application du bot, onglet **OAuth2**.
2. Dans **Redirects**, ajoute `https://wow.ton-domaine.fr/auth/callback` (ton adresse, suivie de `/auth/callback`). Enregistre.
3. Copie le **Client Secret** (bouton *Reset Secret* s'il n'est pas affiché) dans `.env` : `DISCORD_CLIENT_SECRET=…`. Ne le committe jamais.
4. Vérifie que `WEB_DOMAIN` (avec Traefik) ou `WEB_URL` est renseigné : c'est l'adresse de retour envoyée à Discord.
5. Lance `docker compose up -d`. Les logs doivent afficher « Site réservé aux membres du serveur ».

**Accès invité (sans Discord)** : pour montrer le site à quelqu'un qui n'est pas sur le serveur. Il ouvre un lien
caché et entre un mot de passe, puis consulte tout le site **en lecture seule** : il n'a pas de persos ni de
menu d'administration (sauf avec `GUEST_AS`, ci-dessous), et tout envoi de formulaire est refusé. Dans `.env` :

```
GUEST_KEY=une-longue-chaine-au-hasard   # 16 caractères minimum, ex. : python -c "import secrets; print(secrets.token_urlsafe(24))"
GUEST_PASSWORD=le-mot-de-passe
```

- Le lien à donner est `https://wow.ton-domaine.fr/auth/invite/<GUEST_KEY>`. Il n'apparaît nulle part sur le site, et une clé fausse renvoie une page introuvable (404).
- `GUEST_AS` (facultatif) : l'invité voit le site **comme ce joueur**, désigné par son identifiant Discord ou le nom d'un de ses persos (ex. `GUEST_AS=Hollie Tétine`). Il voit alors ses persos, sa rentabilité, ses favoris HdV et l'administration si ce joueur y a droit, toujours sans rien pouvoir modifier.
- Changer `GUEST_PASSWORD` (puis redémarrer) déconnecte les invités déjà connectés. Vider l'une des deux variables désactive l'accès.
- Au-delà de 10 mots de passe faux en 15 minutes, les essais sont refusés pendant un moment.
- L'accès invité n'existe qu'avec la connexion Discord activée : sans `DISCORD_CLIENT_SECRET`, le site est de toute façon ouvert.

L'identifiant de l'application est repris automatiquement du bot (`DISCORD_CLIENT_ID` ne sert que pour en utiliser une autre). Si le secret est renseigné mais pas l'adresse du site, le site **ne démarre pas** plutôt que de rester ouvert par erreur.

**Avec Traefik** (réseau Docker externe partagé avec Traefik) : dans `.env`,

```
COMPOSE_FILE=docker-compose.yml:docker-compose.traefik.yml
WEB_DOMAIN=wow.ton-domaine.fr
# si besoin : TRAEFIK_NETWORK=…  TRAEFIK_ENTRYPOINT=…  TRAEFIK_CERTRESOLVER=…
```

puis `docker compose up -d --build`. `docker-compose.traefik.yml` ajoute les labels Traefik (HTTPS) et lance le site
sur le port interne 8080. Sans Docker : `WEB_PORT=8080` dans `.env`, et `WEB_URL=https://…` (adresse publique) pour
que le bot renvoie vers le site dans ses messages ; avec Traefik, `WEB_DOMAIN` suffit.

### Addon WoW et client local

Le jeu interdit aux addons tout accès réseau : trois pièces travaillent ensemble.

- **Addon** `addon/WowPlanner/` (Lua, interface 16001) : prix de l'HdV dans les infobulles (plus bas à l'unité,
  valeur de la pile, prix marchand à l'unité, bénéfice ou perte à l'HdV au plus bas moins 5 % par rapport au marchand,
  ventes estimées par jour ; le prix médian, encore envoyé par le site, n'est plus affiché), lus dans `Data.lua` à la connexion ou au `/reload` (`/wp maj`).
  Il note aussi sacs, banque (à son ouverture), argent, niveau, métiers et recettes (fenêtres de métier ouvertes)
  dans `WowPlannerDB`, que le jeu enregistre à la déconnexion ou au `/reload`. `Quests.lua` : bouton de la minimap,
  waypoints (TomTom ou épingle de la carte) et relevés de la chasse au trésor
  (`WowPlannerDB.hunt` : quête proposée par un PNJ → PNJ, position du joueur, niveaux, faction ; quête rendue puis
  nouvelle quête chez le même PNJ → suite). `Journal.lua` : la fenêtre « Donjons et quêtes » (menu des donjons
  par rapport au niveau du perso, ailes séparées ; fiche avec image, onglets Quêtes / Boss / Entrée ; une carte par
  quête, suite dépliable, doublons Alliance / Horde fusionnés). `Dungeons.lua` et les images `zone-*.tga` (vignettes
  Blizzard du site en 256 × 128, hors licence MIT) sont générés par `tools/addon_dungeons.py --images` à partir des
  données du site ; un test vérifie qu'ils sont à jour. Le site écarte des listes les quêtes de travail
  (« INUTILISÉ »…) et, pour un donjon, les quêtes de type Raid de la même zone (`quests.listed`). `Commerce.lua` :
  la fenêtre « Réputation Commerce » (`/wp commerce` ou clic droit sur le bouton de la minimap ; onglets Réputation et
  Caisses et Faveurs : coût d'une remise, la plus rentable d'abord, commissions dans les sacs ou déjà rendues
  aujourd'hui, clic = recherche à l'HdV ouvert), les infobulles des commissions et des caisses, et le relevé de
  l'objet et de la quantité demandés par une commission (fenêtre de remise ou journal de quêtes : champ `need` de
  `hunt.quests`, envoyé tel quel par le client). Calculs faits par le site, bloc `commerce` de `Data.lua`.
  `Auction.lua` : panneau collé à droite de la fenêtre de l'HdV (interface `C_AuctionHouse` de Forever ; `/wp hdv`
  le masque) : bouton « Relever tout l'HdV » (`C_AuctionHouse.ReplicateItems`, une fois toutes les 15 minutes, lu par
  morceaux de 2 000 annonces ; prix d'achat immédiat le plus bas à l'unité et quantité par objet, sans les vendeurs)
  gardé dans `WowPlannerDB.scans` (hôtel `alliance` / `horde` / `neutral` d'après la zone → `{ts, char, data =
  "objet:prix:quantité,…"}`) ; l'objet cherché ou mis en vente (moins cher hors de ses annonces, prix conseillé 1 pc
  dessous, avertissement sous 70 % du médian du site, prix du site et du relevé) ; listes d'achat (objets des
  commissions, bloc `gaps` de `Data.lua` : 15 meilleurs écarts avec l'autre HdV dans chaque sens), clic = recherche.
  Infobulles : « Relevé en jeu » quand il est plus récent que les prix du site. Onglet Courses :
  `WowPlannerDB.shopping` (objet → quantité), rempli par `Trade.lua`.
  Métiers et niveaux : `GetProfessions` / `GetProfessionInfo` (Forever n'a plus `GetNumSkillLines`).
  `Trade.lua` : suivi des métiers (`/wp metiers`, ou le bouton WoW Planner posé sur la fenêtre de métier du jeu). À
  chaque ouverture d'une fenêtre de métier (Forever : interface du jeu actuel, `C_TradeSkillUI.GetAllRecipeIDs` /
  `GetRecipeInfo` / `GetRecipeSchematic`, composants obligatoires seulement ; anciens clients : TradeSkill, et Craft
  pour l'Enchantement), il note aussi les recettes connues pour le site (`recipes`) et les recettes avec leur
  couleur, l'objet fabriqué et les composants (`WowPlannerDB.chars[…].trade`, par métier). Calculs dans le jeu : prix
  d'un composant = marchand (bloc `vendor` de `Data.lua` : composants de `profit.VENDOR_REAGENTS`), sinon le plus bas
  de l'HdV (relevé fait en jeu s'il est plus récent), ou son coût de fabrication s'il est moins cher (deux niveaux) ;
  stock = sacs et banque (`GetItemCount(id, true)`). Onglet « Monter » : à payer (stock déduit) ÷ chance d'un point
  (orange 1, jaune 0,6, vert 0,2, estimations) ; onglet « Rentable » : prix de l'HdV × 0,95 − coût des composants.
  `Gather.lua` : points de récolte (`/wp recolte`). `UNIT_SPELLCAST_SENT` (sort de cueillette, de minage ou
  d'ouverture, cible = nom du point ; « Ouverture » seulement sur les coffres) puis `UNIT_SPELLCAST_SUCCEEDED` : le
  point est noté dans `WowPlannerDB.nodes[carte]` (`C_Map.GetPlayerMapPosition`, commun aux persos du compte) ; même
  nom à moins de 15 mètres (`C_Map.GetMapWorldSize`) = même point, compté une fois de plus. Affichage sur la carte du
  monde (canevas de `WorldMapFrame`, case « Récolte » en haut à droite, Maj + clic droit pour oublier un point) et sur
  la minimap (diamètre en mètres selon le zoom, dehors ou à l'intérieur, rotation avec `GetPlayerFacing` ; anneau `ring.tga` coloré selon le type, vide au milieu, pour laisser voir le pistage du jeu). Chaque
  point est envoyé au site par le client (`nodes` de l'envoi de l'inventaire, seulement les points changés depuis le dernier
  envoi) : le site les met en commun (`gather.py`, table `gather_nodes`, même fusion à 15 mètres, sans garder qui les a
  relevés) et les redonne à l'addon (bloc `nodes` de `Data.lua`), affichés avec un liseré gris ; Maj + clic droit sur
  un point de la guilde le masque pour ce compte (`WowPlannerDB.hiddenNodes`). Page **Récolte** du site
  (`webgather.py`) : choix d'une ressource → zones où la trouver ; carte d'une zone avec ses points. Cartes des zones :
  `tools/zone_maps.py` (fichiers de Classic Era via wago.tools → `static/zones/<carte>.webp` et `zones.json`, avec la
  taille de chaque zone en mètres).
  Butin des récoltes (`LOOT_OPENED` juste après la récolte) : `WowPlannerDB.gatherLoot[nom du point]` = récoltes et,
  par objet, quantité totale et nombre de récoltes où il est tombé ; l'objet le plus fréquent est la récolte
  principale, les autres sont les composants rares (taux = récoltes où il tombe ÷ récoltes).
  **Récoltes datées** (addon 1.19, client 1.15) : chaque récolte est aussi notée avec sa date
  (`WowPlannerDB.gatherLog`, 3 000 au plus : heure, point, type, carte, objets et quantités) et envoyée au site
  (`gather_log`), qui la garde une fois (table `gather_harvests`, clé membre + heure + point : une synchro renvoyée ne
  recompte rien). Les totaux d'avant, sans date, sont figés une fois à la mise à jour de l'addon
  (`gatherLootLegacy`, envoyés comme `gather_loot`, table `gather_loot`) : « période inconnue », comptés seulement
  dans la période « Tout » ; un vieil addon continue d'envoyer ses totaux, rangés de même. Calcul par période
  (`gather.make_period`, `period_rates`, `before_after`) : depuis le dernier patch de `gather.PATCHES` (libellé + date,
  le jour du patch compte « après » ; par défaut), 7 derniers jours, tout, ou dates au choix ; par point : récoltes,
  quantité moyenne de la récolte principale, taux et quantité de chaque composant rare (0 % s'il est déjà tombé sur ce
  point hors de la période), valeur d'une récolte, « peu fiable » sous 30 récoltes. Page Récolte : sélecteur de
  période et, pour une ressource, tableau avant / après le patch (récoltes datées seulement) ; outil `recolte` :
  `depuis`, `jusqua`, `periode`, recherche par objet obtenu (« Lichen »), `avant_apres_patch`.
  `Herbs.lua` : **composants rares dans l'infobulle d'une herbe** survolée dans le monde (`GameTooltip` OnShow, ni
  perso ni objet, propriétaire `UIParent`) : Lichen à volants, Chaperose, Stranglevigne (tombent en cueillant d'autres
  herbes sur Forever) et Lotus noir (herbe à part, montré s'il tombe d'une autre), puis jusqu'à 3 autres composants vus.
  Taux de la guilde (`herbRates` de Data.lua, `gather.herb_rates` : depuis le patch dès 30 récoltes, sinon tout
  l'historique ; ETag avec `gather_loot_version`), sinon du compte (`ns.gatherRates`), sinon « possible » d'après le
  wiki (table `WIKI` : herbe → composant, warcraft.wiki.gg « Forever herbalism techniques », novembre 2026 ; Hantefeuille
  et Sauge démoniaque incertaines). Herbe reconnue par le nom de l'objet récolté (sans accents) ou par la récolte
  principale du compte.
  `Farm.lua` : **sessions de farm** (`WowPlannerDB.farm` : en cours + 200 terminées). Compte seulement ce qui est
  ramassé pendant la session : messages de butin du jeu (`CHAT_MSG_LOOT`, « Vous recevez le butin : … » : monstres,
  herbes, filons, dépeçage ; pas les quêtes, crafts, banque, courrier, échanges ni l'HdV, qui n'en envoient pas) et
  or ramassé (`CHAT_MSG_MONEY`) ; récoltes par point, zones traversées (secondes par carte), durée active (un top par
  seconde, jamais hors ligne ; arrêtée 10 minutes après le dernier gain, reprise au suivant), nom ou note. Démarre
  toute seule à la première récolte (ou bouton « Démarrer ») ; une session par perso (changer de perso la termine) ;
  2 h sans gain : terminée à son dernier gain. Valeur en jeu = meilleure vente (HdV moins 5 % ou marchand, comme
  `profit.raw_unit`) + or ; l'ancienne `gatherSession` est reprise comme session « approximative ». Le client envoie
  les 50 dernières sessions terminées et celle en cours (`farm_sessions`) ; le site les garde par membre (table
  `farm_sessions`, clé membre + id : pas de doublon, celle en cours mise à jour ; absente de l'envoi alors qu'elle était
  en cours = terminée à son dernier gain), avec la valeur au relevé de l'HdV le plus proche de la fin (figée, `farm.py`)
  et aux prix actuels (recalculée) ; objets sans prix listés à part. Page privée **Mes sessions** (`webfarm.py`,
  `/sessions`, menu du compte ; pas pour l'accès invité) : liste triable, détail (avec la valeur affichée en jeu et la
  date de ses prix), comparaison par zone (po/h = valeur totale ÷ durée totale ; peu fiable : session de moins de
  15 minutes, zone de moins de 3 sessions) ; outil MCP `sessions_farm` (sessions du joueur connecté seulement).
  `Hub.lua` : fenêtre principale (`/wp`, clic sur le bouton de la minimap ; aide : `/wp aide`). Les fenêtres Quêtes,
  Métiers et Commerce, et deux nouvelles (Hôtel des ventes : le panneau de l'HdV avec ses listes, même HdV fermé ;
  Récolte : points notés, options, ressources de la zone) deviennent des onglets : une rangée d'onglets se colle sous
  la fenêtre ouverte, un clic ouvre l'autre au même endroit ; « Réglages » ouvre la page des options.
- **Vols et transports** (`webflights.py`, `travel.py`) : carte d'Azeroth où l'on clique un départ et une arrivée (ou deux
  listes de choix), par faction : durée du vol, sinon trajet le plus rapide avec bateaux, zeppelins, navires volants et
  marche. Durée exacte si la guilde a chronométré le vol avec l'addon, sinon estimée (≈) d'après la longueur de son tracé.
  Tableau des transports : traversée et fréquence, approximatives. Carte et données : `tools/travel_map.py` (fichiers de
  Forever via wago.tools → `static/travel/`), à relancer si un patch ajoute des vols ; une nouvelle ligne de bateau ou de
  zeppelin s'ajoute dans sa table `LINES`.
- **Client** `client/wowplanner_client.py` (Python, sans dépendance, fenêtre tkinter, Windows et macOS) : installe
  l'addon dans le dossier du jeu choisi et le met à jour depuis le site (`/api/addon/version`, vérifié avec les prix :
  si la version du `.toc` du site est plus récente, il télécharge `/api/addon/zip`, contrôle son SHA-256 et son contenu
  (fichiers à plat dans `WowPlanner/`), puis le pose sans écraser `Data.lua` ; l'addon livré avec le client ne remplace
  jamais une version plus récente). Pour diffuser un nouvel addon, il suffit donc d'augmenter `## Version` dans
  `WowPlanner.toc` et de déployer le site. Le client se met lui-même à jour (1.4.0 et plus) : toutes les 6 heures, il
  lit la dernière release GitHub (`client-v*`), et si elle est plus récente il télécharge le .zip de son système,
  contrôle l'empreinte SHA-256 publiée par GitHub, se renomme en `.old` (un programme lancé peut se renommer, pas
  s'effacer), pose le nouveau, le relance (`PYINSTALLER_RESET_ENVIRONMENT=1`) et se ferme ; la nouvelle version
  efface l'ancienne au démarrage. Pour diffuser un nouveau client : augmenter `VERSION` et pousser un tag
  `client-vX.Y.Z`. Test : `WOWPLANNER_RELEASES_API` pointe vers une fausse release. Il écrit `Data.lua` toutes les 20 minutes, tel que le site le prépare
  (`/api/addon/data` : prix et quêtes ; ETag : rien n'est retéléchargé sans changement) et envoie `WTF/Account/*/SavedVariables/WowPlanner.lua` au site dès qu'il change. Réglages
  dans `%APPDATA%\WowPlanner` (macOS : `~/Library/Application Support/WowPlanner`). `--once` : une synchro sans
  fenêtre.
- **Site** : page `/addon` (menu du compte) pour créer ou supprimer son jeton (seule son empreinte SHA-256 est
  gardée), télécharger l'addon seul (`/addon/WowPlanner.zip`) et voir ce qui a été reçu ; API
  `/api/addon/moi|prix|inventaire` (en-tête `Authorization: Bearer wp_…`, appartenance au serveur revérifiée chaque
  jour). L'inventaire n'est visible que par son propriétaire (calculatrice : « Remplir avec ce que l'addon a vu en
  jeu ») ; métiers et recettes vus en jeu complètent ceux de l'armurerie (les recettes du jeu restent après chaque
  synchro de l'armurerie).

**Nouveautés du client et de l'addon** (`wowplanner/news.py`) : à chaque nouvelle version, ajouter une entrée en
tête de `NEWS` (un test vérifie qu'elle annonce les versions du dépôt). Le site l'affiche 30 jours dans un toaster
(bas à droite, « Ne plus afficher » gardé dans le navigateur, par version) et toutes les entrées dans l'onglet
« Nouveautés » de la page Addon WoW.

**Conseiller IA (serveur MCP)** (`wowplanner/assistant.py`, `webassistant.py`) : chaque membre branche son
propre assistant IA (Claude : connecteur personnalisé, toutes formules ; ou tout client MCP) sur `POST /mcp`, avec un
jeton personnel `wpia_…` créé sur la page `/assistant` (en-tête `Authorization: Bearer …`, empreinte SHA-256 en base,
table `assistant_tokens`). Transport « Streamable HTTP » sans état, réponses JSON (pas de flux SSE : `GET /mcp` → 405) :
`initialize` (avec les consignes `assistant.INSTRUCTIONS`, à calibrer), `tools/list`, `tools/call`, `ping`. Dix-huit
outils, en lecture seule sauf `relire_armurerie` : `etat_du_site`, `chercher_objet`, `prix_objet` (avec l'hôtel neutre, le relevé en jeu, qui le
fabrique dans la guilde, où il sert : recettes, commissions et caisses du commerce), `historique_prix` (1 à 6 objets, jusqu'à 90 jours,
hôtel principal ou neutre : série par heure (7 jours au plus) ou par jour, tendance, volatilité, stock, jour de la
semaine, et heure par heure de la journée sur 7 jours : prix, ventes et stock moyens),
`mes_persos`, `fiche_perso` (caractéristiques, équipement et talents de l'armurerie, spé et priorités de stats,
sorts appris : grimoire lu par l'addon, table `game_spellbook`), `inventaire` (filtre `categorie`, dont `equipement` : pièces des sacs et de la banque avec l'infobulle lue en jeu par l'addon 1.17, liée ou non, fin d'échange, et écart brut de stats avec la pièce portée, `gearcompare.py`, table `game_gear` ; pagination `decalage`), `metiers_rentables`, `butin_donjon`, `commerce_marchand` (réputation des persos et reste
jusqu'à Exalté, voies les moins chères par point, commissions, caisses, Faveurs, règles), `recettes_guilde` (toutes les
recettes connues de la guilde, fabricants, bénéfice), `ecarts_hdv` (principal ↔ neutre), `objets_par_type`,
`tendances_marche` (plus fortes hausses et baisses sur 1 à 30 jours), `recolte` (zones des points de récolte, prix,
butin moyen sur une période, avant / après le patch) et `sessions_farm` (sessions de farm du joueur : durée, butin,
valeur et po/h figés et actuels, résumé par zone), `hauts_faits` (hauts faits des persos du joueur lus dans
l'armurerie : points d'héritage, avancée par catégorie, état, date, critères manquants, les plus avancés d'abord ; un
perso ou tous réunis comme l'onglet Héritage ; détail d'un haut fait avec `haut_fait`) et `exploration` (sous-zones
découvertes et manquantes d'un perso, par continent et par zone, avec leur niveau et leurs coordonnées sur la carte,
et un itinéraire : plus proche voisin puis décroisement 2-opt, à vol d'oiseau, une étape par zone, maître de vol
conseillé avant une étape lointaine, durée à pied ou à monture ; `exploration.py`). Les hauts faits d'exploration sont
reconnus à leurs critères, présents dans `static/exploration.json` : généré par `tools/exploration_map.py` depuis les
tables de Forever (wago.tools : critère de type 43 → calque de carte `WorldMapOverlay` → sous-zone `AreaTable` et son
niveau ; carte de zone par `UiMapXMapArt`, ou à défaut par la zone parente, Forever ayant refait l'image de plusieurs
cartes ; position dans le monde par `UiMapAssignment` ; maîtres de vol `TaxiNodes`), à relancer après un patch qui
ajoute des zones. Les numéros de critères de l'armurerie sont ceux de `CriteriaTree`. Deux sources réunies (une
sous-zone découverte dans l'une est découverte, date de chaque source et source de chaque découverte) : l'armurerie
(mise à jour par Blizzard après une déconnexion, parfois des heures plus tard) et le relevé de l'addon 1.20
(`Explore.lua` : hauts faits dont un critère est de type 43, trouvés en parcourant les catégories, relus à la
connexion et quelques secondes après `CRITERIA_UPDATE` / `ACHIEVEMENT_EARNED`), envoyé par le client 1.16 avec
l'inventaire (table `game_exploration`, un relevé par perso, le plus récent gagne) ; ses critères sont reconnus par
numéro de `CriteriaTree` ou de `Criteria`, par calque de carte (assetID) ou par nom. Vitesse de monture mesurée en jeu
(`GetUnitSpeed` sur sa monture, arrondie à 60 ou 100 %) pour la durée des itinéraires, paramètre `vitesse_monture`
pour l'imposer. `relire_armurerie` relit un perso tout de suite (aussi bouton 🔄 Armurerie de la page Mes persos ;
au plus une fois toutes les 10 min par perso, `cogs/webbridge.refresh_armory`). `etat_du_site` donne l'heure exacte
des données de l'HdV chez Blizzard (`ah_data_stamp`, publiées environ toutes les heures) et la dernière vérification
(`ah_checked_at`, toutes les 20 min) : le relevé est rangé à l'heure pile ; chaque réponse porte la date de ses données (`releve`), les persos sont ceux du membre seulement.
Au plus `CALLS_PER_HOUR` (120) appels par heure et par membre. Les questions passent par l'abonnement du membre : le
site ne paie rien.

**Quêtes de donjon et chasse au trésor** (`wowplanner/quests.py`, `webquests.py`, étape « Quêtes de donjon » de la
synchro) : l'API Blizzard (namespace `static-forever`) liste les quêtes par zone, dont les zones de donjon
(`GROUPS_SPEC` : zone de quêtes → donjons du site), avec titre, texte, récompenses et parfois la faction, mais ni
niveau, ni donneur, ni suite. Ce qui manque est relevé en jeu par les membres et fusionné par le site (`quest_givers` :
premier donneur et première position gardés, plus bas niveau de joueur, factions ; `quest_links` : suites). Rien n'est
repris d'une base tierce (Questie et consorts sont sous GPL) : tout reste en MIT. Les fiches de donjon du site
montrent les quêtes et leurs suites (`/way` à copier), la page Donjons le compteur de la chasse.
Tri des quêtes (`quests.listed`, `roles`) : quêtes de travail, de raid (dans un donjon) et de réputation seule
(`rep_only`, sauf `KEEP_REP_ONLY`) écartées ; introductions (moins de 20 % de l'XP médiane) et échanges répétables
(même titre sous 3 identifiants) à part ; ailes classées à la main (`WINGS`). Une quête qui avance dans un donjon
(addon : champ `inst` du relevé) y est rangée (`quest_places`). **Chasse au butin** (`addon/WowPlanner/Loot.lua`) :
au loot d'un boss en instance (cible ou dernier `ENCOUNTER_END`), les objets verts et mieux sont notés (`hunt.loot`),
envoyés par le client 1.5 et fusionnés dans `boss_loot` ; l'étape « Butin des boss » de la synchro lit aussi le
journal des rencontres de Blizzard s'il se remplit un jour pour Forever, et, une fois, celui du jeu actuel pour les
instances classiques jamais refaites (`quests.JOURNAL_NAMES`, objets classiques seulement). Troisième source :
`wowplanner/loot_wiki.json`, tiré de warcraft.wiki.gg par `tools/wiki_loot.py` (pages de donjon, section Loot ;
boss de nos guides seulement ; identifiants des versions Classic / Forever des objets). **Ce fichier est sous licence
CC BY-SA 4.0** (source et licence notées dedans), hors licence MIT. `quests.merge_loot` réunit les sources : vu en
jeu d'abord, puis wiki, puis journal ; l'addon marque « wiki » / « journal » et cache les objets que le client ne
connaît pas (`C_Item.DoesItemExistByID`).

**Journaux de combat** (`wowplanner/combatlog.py`, `webcombat.py`, `addon/WowPlanner/Settings.lua`) : en jeu,
`/wp reglages` (ou Options → AddOns → WoW Planner) active le journal de combat du jeu en donjon et en raid seulement
(ou tout le temps), et le journal avancé ; Forever ignore la demande quelques secondes après un chargement, l'addon
réessaie pendant 30 s, et garde le journal pendant un retour de fantôme. Forever coupe aussi parfois le journal en
silence juste après l'entrée dans un donjon : l'addon (1.5.3) revérifie 5, 15, 30 et 60 s après chaque chargement et
au début de chaque combat, et le relance (il ne l'arrête jamais à ce moment-là). Le client 1.6, si le joueur coche « Envoyer
mes journaux de combat », envoie chaque `Logs/WoWCombatLog*.txt` compressé (gzip) 5 minutes après la dernière écriture
(« Envoyer maintenant » : tout de suite, même celui en cours ; renvoyé plus complet, il remplace l'ancien envoi), sur
`POST /api/addon/journaux` (corps lu en continu, 300 Mo compressé au plus, 1 Go par joueur et par 24 h, doublons
repérés par l'empreinte SHA-256 du fichier d'origine). Option « Archiver » : une fois envoyé et plus écrit depuis une
heure, le journal est rangé dans `Logs/Archives/AAAA-MM-JJ.zip`, vérifié, puis l'original supprimé. Le site garde le
fichier compressé dans `data/combatlogs/` **90 jours** (étape de la synchro de nuit), l'analyse une fois dans un
processus à part et ne range en base que le résultat : les **runs** (zone, heures, joueurs du groupe d'après les
drapeaux du journal, combats de boss) ; un passage dans l'instance sans aucun combat n'est pas un run. Plusieurs
membres du même groupe : un seul run (même instance, heures qui se
chevauchent, un joueur en commun), avec toutes les sources. Page `/journaux` (membres) : une carte par run, filtre
donjons / raids ; `/journaux/<id>` : dégâts, soins, dégâts subis, morts, lancers et effets par section (`combatdetails.py`).

**Détails des runs** (`wowplanner/combatdetails.py`, place des champs vérifiée sur un vrai journal de Forever 1.60.1,
`COMBAT_LOG_VERSION` 22, journal avancé) : sections = combats de boss (`ENCOUNTER_START`/`END`) et paquets de trash
(20 s sans dégâts du groupe : paquet suivant). Bloc avancé de 19 champs sur Forever (17 sur le jeu actuel), repéré à
sa forme ; dégâts sans le dépassement, soins sans le trop-plein, `SWING_DAMAGE` + `SWING_DAMAGE_LANDED` du même coup
comptés une fois, familiers rangés sous leur maître. `UNIT_DIED` terminé par 1 (inconscient : Feindre la mort du
chasseur) n'est pas une mort. Les détails du run viennent de l'enregistrement le plus complet.
`COMBAT_ANALYSIS` (db.py) : version de l'analyse ; au démarrage, les envois analysés par une version plus ancienne et
dont le fichier est encore là sont relancés.

**Joueurs des runs** : au début de chaque combat de boss, le journal avancé écrit `COMBATANT_INFO` pour chaque joueur
(Forever : GUID, camp, force, agilité, endurance, intelligence, esprit, 16 zéros, armure, spé du jeu, `[talents
(nœud, ?, rang)]`, JcJ, `[19 emplacements (objet, niveau d'objet, …)]`, `[effets actifs]`). Le site en garde les
talents (par nœud de l'arbre : classe, spé et points en sont déduits avec les arbres de `talent_trees`), l'équipement
avec le niveau de chaque objet, la moyenne (sans chemise ni tabard), les stats et les effets. Ce que le journal ne donne
pas (run sans boss, journal non avancé) vient de l'armurerie (`combat_players` : fiche, talents, équipement ; Forever
ne donne pas le niveau des objets portés, pris dans le catalogue). Le journal passe avant l'armurerie. Page d'un
joueur : onglets **Talents** (les trois arbres complets, comme sur la fiche perso) et **Équipement** (objets, niveau
d'objet, caractéristiques). Pas encore lus : positions.

**Textes des sorts** : l'analyse relève aussi les sorts lancés ou reçus par le groupe (numéro et nom, juste après les 8
champs de base des lignes `SPELL_…` / `RANGE_…`). La synchro de nuit demande leur icône à Blizzard (et le texte du jeu
actuel, faute de mieux : Blizzard ne publie ni les sorts de Forever ni ceux de Classic). Le vrai texte vient du jeu :
`Data.lua` porte la liste des sorts pas encore lus (`WowPlannerData.spells`) ; en jeu, le bouton **Lire les
descriptions des sorts** des réglages de l'addon (ou `/wp sorts`, jamais au chargement) les lit par paquets de 25
(`Spell:ContinueOnSpellLoad`) dans `WowPlannerDB.spells` ; au `/reload` ou à la déconnexion, le client 1.7 les envoie
sur `POST /api/addon/sorts`. La bulle d'un sort sur le site montre ce texte, sinon celui du jeu actuel (signalé).

Exécutables du client : le workflow `.github/workflows/client.yml` (PyInstaller, addon inclus) les construit et
les joint à une release GitHub quand on pousse un tag `client-v1.0.0` ; la page `/addon` renvoie vers la dernière
release. Ils ne sont pas signés : Windows (SmartScreen) et macOS (Gatekeeper : clic droit → Ouvrir) préviennent au
premier lancement. Tests : `tests/test_addon.py` (l'addon y tourne avec `lupa` en simulant l'API du jeu).

### Conditions d'utilisation et confidentialité

Pages publiques `/conditions` et `/confidentialite`, liées en pied de chaque page. Les textes sont dans
`wowplanner/weblegal.py` : à mettre à jour (avec la date `UPDATED`) dès que le site enregistre de nouvelles données
ou change de fonctionnement. Dans le portail développeur Discord (onglet **General Information**), renseigner
**Terms of Service URL** et **Privacy Policy URL** avec ces deux adresses.

## Licence

Code sous licence MIT (voir `LICENSE`). Projet de fans, sans lien avec Blizzard Entertainment ni WoW Forever.

Logo (`wowplanner/static/logo.svg`, aussi servi en favicon) créé par [ideapub](https://ideapub.ch/), crédité en pied de
page et dans l'aide ; la licence MIT couvre le code, pas le logo. Ses déclinaisons : `addon/WowPlanner/logo.tga`
(icône de l'addon, 64×64), `client/logo.png` et `client/logo.ico` (fenêtre et exécutables du client).

Développé avec l'aide de l'IA : [Claude Code](https://claude.com/claude-code), l'assistant de programmation d'Anthropic, écrit une
grande partie du code sous la direction de Raugdae (mention en pied de page, dans l'aide, les conditions
d'utilisation, l'addon et le client).

L'addon et le client sont livrés avec `addon/WowPlanner/LICENSE.txt` (résumé en français : gratuit, libre, sans
aucune garantie, ce qui est envoyé au site, puis la licence MIT) ; le client demande d'accepter ces conditions au
premier lancement (`TERMS`, `TERMS_VERSION` dans `client/wowplanner_client.py`) et les remontre avec « À propos ».

## Structure

```
wowplanner/
  __main__.py          point d'entrée (python -m wowplanner)
  bot.py               client Discord : extensions, site web, connexion au site, appartenance au serveur
  config.py            lecture du .env
  db.py                SQLite : tout l'accès à la base (sorties, persos, recettes, commandes, hôtel des ventes…)
  combatlog.py         journaux de combat : lecture des lignes, découpage en runs (donjons et raids)
  combatdetails.py     journaux de combat : dégâts, soins, morts, lancers, effets, talents et équipement (COMBATANT_INFO)
  backup.py            sauvegarde de la base (chaque nuit, et python -m wowplanner.backup), rotation

  # Discord (cogs/)
  cogs/commands.py     déclaration de toutes les commandes slash (/ajouter, /supprimer, /liste, /admin, /commander)
  cogs/events.py       sorties : création, boutons d'inscription, annulation (partagé avec le site)
  cogs/characters.py   persos (/ajouter perso, /supprimer perso)
  cogs/players.py      BattleTag
  cogs/orders.py       atelier : panneau, commandes entre persos, boutons en MP (partagé avec le site)
  cogs/schedule.py     rappels en MP et salons vocaux temporaires
  cogs/armory.py       synchro armurerie : métiers, recettes, équipement, talents
  cogs/statsync.py     lecture des priorités de stats (guide stillsixty)
  cogs/auctions.py     relevé des prix de l'hôtel des ventes (toutes les 20 min), catalogue des objets
  cogs/sync.py         synchro de nuit et /admin sync : tout ce qui vient de l'extérieur, nettoyage des persos
  cogs/webbridge.py    actions du site exécutées par le bot (sorties, persos, atelier, administration)
  ephemeral.py         effacement des anciennes réponses privées du bot

  # Données et règles (sans Discord ni HTML)
  gamedata.py          classes, races, rôles et métiers de WoW Forever
  proficiency.py       armures et armes portables par classe (équipement conseillé)
  gear.py              équipement, caractéristiques, priorités de stats par spé
  gearscore.py         score d'une pièce pour une spé (meilleure, équivalente ou moins bonne que celle portée)
  statsource.py        lecture du guide des priorités de stats
  roles.py             rôles, compositions par défaut, émotes
  timeparse.py         lecture des dates et heures
  instances.py         liste des instances (wiki), pour /ajouter event
  dungeons.py          donjons et raids de Forever (tranches de niveau), pour le site
  dungeon_guides.py    fiches des donjons : entrée, coordonnées, parcours des boss
  recipes.py           recettes : recherche, regroupement, composants dépliés
  orders.py            règles des commandes de l'atelier (recettes commandables, droits, composants)
  auctions.py          hôtel des ventes : agrégation des annonces, prix, base des objets
  quests.py            quêtes de donjon : liste Blizzard et chasse au trésor relevée par l'addon
  assistant.py         Conseiller IA : outils du serveur MCP (prix, recettes, persos, butin), en lecture seule
  profit.py            rentabilité des métiers et calculatrice (recettes, récolte, prix des marchands)
  gather.py            points de récolte, butin par récolte, récoltes datées, périodes et patchs (PATCHES)
  farm.py              sessions de farm : lecture de l'envoi, valeur figée et actuelle, po/h, résumé par zone
  armory.py            client de l'API Blizzard (armurerie, hôtel des ventes, catalogue des objets)
  armory_probe.py      script de test de l'armurerie
  embeds.py            rendu du message de sortie sur Discord

  # Site web
  web.py               serveur : connexion avec Discord, contrôle d'accès, routes, feuille de style
  webauth.py           connexion au site avec Discord (OAuth2, cookies signés)
  webui.py             mise en page commune : en-tête, menu du compte, thèmes, scripts partagés
  static/site.css      feuille de style (mise en cache par le navigateur)
  webpages.py          Guilde, fiche d'un perso, Métiers, Donjons (consultation)
  webcharacter.py      blocs de la fiche perso : équipement, stats, talents, équipement fabricable
  weblegacy.py         onglet Héritage de la fiche perso (hauts faits de tous les persos du membre)
  exploration.py       hauts faits d'exploration d'un perso et itinéraire (outil MCP exploration)
  webrecipes.py        cartes de recettes (Métiers, fiche perso, atelier)
  webmember.py         Sorties, Mes persos, Atelier, Administration (formulaires des membres)
  webauction.py        Hôtel des ventes (liste, favoris, fiche avec courbe des prix et ventes estimées)
  webprofit.py         Rentabilité de mes métiers, Calculatrice HdV
  webgather.py         Récolte (zones, cartes, butin par période, avant / après un patch)
  webfarm.py           Mes sessions (sessions de farm, privées)
  commerce.py          réputation Commerce : commissions, caisses, calcul du moins cher, bloc de Data.lua
  webcommerce.py       page Commerce
  webhelp.py           page d'aide (chapitres, captures annotées, recherche)
  weblegal.py          conditions d'utilisation et politique de confidentialité
  addon.py             addon WoW : jetons, lecture de ce qu'envoie le client (inventaire, métiers, recettes)
  webaddon.py          page Addon WoW (jeton, téléchargement) et API du client local
  webcombat.py         journaux de combat : réception des fichiers du client, analyse, pages Journaux
  webquests.py         quêtes des fiches de donjon, compteur de la chasse au trésor
  webassistant.py      page Conseiller IA (jeton personnel) et serveur MCP (POST /mcp)
  static/aide/         captures de la page d'aide (+ shots.json : tailles et repères)
addon/WowPlanner/      addon WoW (Lua) : prix dans les infobulles, relevé de l'inventaire, quêtes de donjon, réputation Commerce, journal de combat
client/                client local (lien entre l'addon et le site), construit par .github/workflows/client.yml
deploy/                service systemd, envoi des sauvegardes sur un NAS (backup-nas.sh)
tools/exploration_map.py  position et niveau des sous-zones à explorer (static/exploration.json)
tools/aide/            base et site de démonstration, prise des captures de l'aide (Playwright)
tests/test_core.py
tests/test_addon.py
```
