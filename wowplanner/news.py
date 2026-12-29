"""Nouveautés du client et de l'addon WoW Planner : le toaster du site (dans un coin, « Ne plus afficher ») et la
liste de la page Addon WoW.

À chaque nouvelle version de l'addon (## Version du .toc) ou du client (VERSION de client/wowplanner_client.py),
ajouter une entrée EN TÊTE de NEWS : un test vérifie que la plus récente correspond aux versions du dépôt.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import date

# Au-delà, le toaster ne s'affiche plus (la nouveauté reste listée sur la page Addon WoW).
SHOW_DAYS = 30


@dataclass(frozen=True)
class News:
    day: date
    addon: str | None  # version de l'addon sortie avec cette nouveauté
    client: str | None  # version du client
    items: tuple[str, ...]  # résumé, une ligne par nouveauté (HTML simple autorisé)

    @property
    def key(self) -> str:
        """Identifiant gardé dans le navigateur par « Ne plus afficher »."""
        return "-".join(p for p in (f"addon{self.addon}" if self.addon else "",
                                     f"client{self.client}" if self.client else "") if p)

    @property
    def title(self) -> str:
        parts = [f"addon {self.addon}" if self.addon else "", f"client {self.client}" if self.client else ""]
        return " · ".join(p for p in parts if p)


NEWS: list[News] = [
    News(date(2026, 12, 29), "1.21.1", "1.16.0", (
        "Herbes : les composants rares s'affichent sur chaque plante survolée, plus seulement sur la première.",
    )),
    News(date(2026, 12, 29), "1.21.0", "1.16.0", (
        "Herbes : en survolant une plante, son infobulle dit quels composants rares elle peut donner (Lichen à "
        "volants, Chaperose, Stranglevigne, Lotus noir…) avec leur taux d'après les récoltes de la guilde, sinon "
        "les tiennes, sinon ce qu'en dit le wiki.",
    )),
    News(date(2026, 12, 29), "1.20.0", "1.16.0", (
        "Exploration : l'addon relève tes hauts faits d'exploration en jeu, et le client les envoie à chaque synchro. "
        "Tes découvertes du jour comptent sans attendre l'armurerie de Blizzard.",
        "Vitesse de monture : l'addon note ta vitesse quand tu es sur ta monture, pour estimer la durée des "
        "itinéraires d'exploration.",
    )),
    News(date(2026, 12, 28), "1.19.0", "1.15.0", (
        "Récolte : chaque récolte est maintenant datée. Le site calcule le butin moyen sur une période (depuis le "
        "patch du 18/12, 7 derniers jours, dates au choix) et compare avant / après le patch, composants rares compris.",
        "Sessions de farm : la session de la fenêtre Récolte compte tout ce que tu ramasses (monstres compris) et "
        "l'or, par perso, avec les zones traversées et une durée active (sans le temps hors ligne ni les longues "
        "pauses) ; nom ou note au choix, bouton « Démarrer » pour farmer des monstres.",
        "Nouvelle page <a href=\"/sessions\">Mes sessions</a> (privée) : tes sessions envoyées par le client, po/h au "
        "relevé de la fin et aux prix actuels, comparaison par zone.",
    )),
    News(date(2026, 12, 26), "1.18.0", "1.14.0", (
        "Hôtel des ventes : le relevé fait en jeu garde aussi le nom de chaque objet (jamais le vendeur) ; le site "
        "s'en sert pour nommer les objets que Blizzard ne connaît pas.",
        "Recherche d'objets sur le site et pour le Conseiller : par numéro et par nom anglais aussi.",
    )),
    News(date(2026, 12, 26), "1.17.0", "1.13.0", (
        "Équipement : l'addon lit l'infobulle de chaque pièce portée, dans les sacs et à la banque (stats, effets, "
        "suffixe, liée ou non, fin d'échange avec le groupe) ; le client l'envoie au site.",
        "Conseiller IA : outil inventaire avec un filtre (equipement, consommables, artisanat…) et une pagination ; "
        "chaque pièce d'équipement avec ses stats, si ta classe peut la porter et l'écart avec la pièce portée.",
    )),
    News(date(2026, 12, 24), "1.16.1", None, (
        "Onglet Récolte : valeur à l'HdV, par point, par heure et par objet en po/pa/pc au lieu du total en cuivre.",
    )),
    News(date(2026, 12, 24), "1.16.0", "1.12.0", (
        "Sorts de tes persos : l'addon lit le grimoire (sorts appris, par onglet, le plus haut rang de chacun) à la "
        "connexion et à la déconnexion ; le client l'envoie au site.",
        "Conseiller IA : outil fiche_perso, avec les caractéristiques, l'équipement porté, les talents (et leur "
        "effet), la spé et ses priorités de stats, et les sorts appris : pour parler équipement, talents ou rotation.",
    )),
    News(date(2026, 12, 17), "1.15.0", None, (
        "Modules : chaque partie de l'addon peut être coupée (quêtes de donjon, Commerce, suivi des métiers, panneau "
        "de l'HdV, points de récolte, durée des vols, recettes à temps de recharge). Réglages → Modules, ou "
        "<code>/wp module recolte off</code> ; un module coupé disparaît aussi des onglets. Pris en compte partout "
        "au <code>/reload</code>.",
    )),
    News(date(2026, 12, 12), "1.14.0", None, (
        "Rappels recette par recette : chaque recette à temps de recharge a sa case, dans les Réglages (tous tes persos) "
        "ou dans le détail de la recette, fenêtre Métiers.",
        "Le suivi des métiers s'ouvre de nouveau tout seul à droite de la fenêtre de métier du jeu, et se ferme avec "
        "elle (option dans les Réglages).",
        "Réglages : la page défile, plus rien ne dépasse du cadre.",
    )),
    News(date(2026, 12, 12), "1.13.0", None, (
        "Recettes à temps de recharge (transmutations d'alchimie, étoffe lunaire…) : l'addon note quand chacune sera "
        "de nouveau prête, pour tous tes persos. Rappel dans le chat et à l'écran dès qu'elle l'est, puis toutes les "
        "15 minutes tant qu'elle n'est pas refaite. <code>/wp cd</code> : la liste ; rappels à couper dans les "
        "Réglages (ou <code>/wp cd off</code>).",
    )),
    News(date(2026, 12, 12), None, "1.11.0", (
        "Durée des vols partagée : le client envoie les vols chronométrés par l'addon, le site les met en commun pour "
        "la guilde. En jeu, un trajet pris par n'importe quel membre affiche sa durée (« guilde »). Page "
        "<a href=\"/vols\">Vols</a> : tous les trajets connus, par continent.",
    )),
    News(date(2026, 12, 12), "1.12.0", None, (
        "Durée des vols : l'addon chronomètre chaque vol pris chez un maître de vol. Au survol d'une destination sur "
        "la carte des vols, la durée notée, ou une estimation (≈) d'après la longueur du trajet tant que tu ne l'as "
        "pas encore pris.",
        "Compteur en vol : une barre (déplaçable) affiche le temps écoulé et ce qu'il reste jusqu'à l'arrivée. "
        "<code>/wp vol</code> ou les Réglages pour la masquer.",
    )),
    News(date(2026, 12, 10), None, "1.10.0", (
        "Butin des récoltes sur le site : le client envoie ce que tes herbes et filons ont donné, le site l'additionne "
        "pour toute la guilde. Page <a href=\"/recolte\">Récolte</a> : butin moyen par récolte (récolte principale, "
        "composants rares et leur taux, valeur d'une récolte) ; aussi dans le conseiller IA (outil recolte).",
    )),
    News(date(2026, 12, 9), "1.11.0", None, (
        "Composants rares : l'addon note le butin de chaque herbe et filon récolté, et calcule tout seul le taux des "
        "composants rares (Chardonnerette, lichen, gemmes…) et le nombre moyen de plantes par point. Au survol d'un "
        "point sur la carte ou la minimap, et dans l'onglet Récolte de la fenêtre principale.",
        "Rentabilité de la cueillette : une session (onglet Récolte, elle démarre à la première récolte) compte les "
        "points, les objets obtenus et leur valeur à l'HdV (commission déduite), avec le gain par point et par heure.",
    )),
    News(date(2026, 12, 6), "1.10.3", None, (
        "Minimap : anneaux de récolte plus fins, plus larges que le point du pistage et à demi transparents, pour voir "
        "d'un coup d'œil si la plante ou le filon est là.",
        "Carte du monde : icônes de récolte plus petites et un peu transparentes, posées sous la flèche du joueur et "
        "les repères du jeu (quêtes, groupe) au lieu de les cacher.",
    )),
    News(date(2026, 12, 6), "1.10.2", None, (
        "Points de récolte sur la minimap : un petit anneau de couleur (vert pour les herbes, orange pour les filons, "
        "doré pour les coffres), vide au milieu, à la place de l'icône : le cercle jaune du pistage reste bien visible. "
        "Ceux de la guilde sont plus pâles.",
    )),
    News(date(2026, 12, 6), "1.10.1", None, (
        "Points de récolte : ils s'affichent enfin sur la carte du monde (ils étaient cachés sous le fond de la carte). "
        "Si ce n'est toujours pas le cas, <code>/wp recolte test</code> donne de quoi trouver la panne.",
    )),
    News(date(2026, 12, 6), "1.10.0", "1.9.0", (
        "Fenêtre principale : <code>/wp</code> (ou clic sur le bouton de la minimap) ouvre l'addon avec des onglets "
        "Quêtes, Métiers, Commerce, Hôtel des ventes (listes d'achat et courses, même loin de l'HdV), Récolte et "
        "Réglages. L'aide de l'addon passe sous <code>/wp aide</code>.",
        "Points de récolte de la guilde : le client envoie au site les herbes, filons et coffres que tu as relevés ; "
        "ceux des autres membres s'affichent aussi sur ta carte et ta minimap (liseré gris). Nouvelle page "
        "<a href=\"/recolte\">Récolte</a> : choisis une ressource pour voir les zones où la trouver, et la carte de "
        "chaque zone avec ses points.",
        "La case « Récolte » de la carte du monde passe en bas à gauche (elle cachait la recherche des quêtes), et les "
        "points de la minimap sont à demi transparents : le cercle jaune du pistage des herbes et des filons reste "
        "visible à travers.",
    )),
    News(date(2026, 12, 6), "1.9.0", None, (
        "Points de récolte : chaque herbe cueillie, filon miné ou coffre ouvert est noté et s'affiche sur la carte "
        "du monde et la minimap (pour tous tes persos du compte). Case « Récolte » sur la carte pour les afficher ou "
        "les masquer, <code>/wp recolte</code> pour choisir herbes, minerais ou coffres.",
    )),
    News(date(2026, 12, 6), "1.8.1", None, (
        "Métiers : l'addon lit enfin la fenêtre de métier de Forever (interface du jeu actuel). Tes métiers, niveaux "
        "et recettes partent au site, et <code>/wp metiers</code> se remplit à l'ouverture d'une fenêtre de métier.",
    )),
    News(date(2026, 12, 6), "1.8.0", None, (
        "<b>Suivi des métiers</b> : <code>/wp metiers</code> ou le bouton WoW Planner de la fenêtre de métier. Pour "
        "chaque métier, les meilleures recettes pour <b>monter</b> (coût estimé d'un point, d'après la couleur) ou "
        "pour <b>gagner de l'or</b> (prix à l'HdV moins les composants).",
        "Détail d'une recette : composants, ce que tu as déjà (sacs et banque), ce qu'il reste à acheter et à quel "
        "prix (HdV, marchand, ou fabriqué par toi si c'est moins cher), pour 1 ou plusieurs fabrications.",
        "<b>Ajouter aux courses</b> : les composants manquants vont dans le nouvel onglet Courses du panneau de "
        "l'HdV, clic pour les chercher.",
    )),
    News(date(2026, 12, 6), "1.7.0", "1.8.0", (
        "<b>À l'hôtel des ventes</b>, un panneau WoW Planner à droite de la fenêtre : le moins cher maintenant, un "
        "<b>prix de vente conseillé</b> (avec un avertissement s'il est bien sous le prix habituel), les prix du site "
        "et de Baie-du-Butin pour l'objet cherché ou mis en vente. <code>/wp hdv</code> le masque.",
        "Bouton <b>Relever tout l'HdV</b> (une fois toutes les 15 minutes, règle du jeu) : les prix servent tout de "
        "suite dans tes infobulles, et le client les envoie au site pour toute la guilde.",
        "Listes d'achat : objets demandés par les commissions Commerce, et meilleurs écarts avec l'autre hôtel des "
        "ventes. Clic : recherche à l'HdV (marche aussi depuis la fenêtre Commerce).",
    )),
    News(date(2026, 12, 5), "1.6.2", None, (
        "<b>Baie-du-Butin</b> : l'hôtel des ventes neutre est séparé de celui de l'Alliance. Son prix s'affiche dans "
        "les infobulles, avec l'écart en %, et la page <a href=\"/hdv/ecarts\">Écarts</a> du site montre ce qui "
        "vaut le coup d'acheter d'un côté pour revendre de l'autre.",
    )),
    News(date(2026, 12, 3), "1.6.1", None, (
        "Fenêtre Commerce, infobulles et page <a href=\"/commerce\">Commerce</a> : le coût d'<b>une</b> commission "
        "(commission + objet demandé) au lieu du coût pour 1 000 de réputation ; la plus rentable reste en haut.",
    )),
    News(date(2026, 12, 3), "1.6.0", None, (
        "<b>Réputation Commerce</b> (Administration commerciale d'Azeroth) : <code>/wp commerce</code> ou clic droit "
        "sur le bouton de la minimap, les façons les moins chères de monter la réputation aux prix de l'HdV "
        "(commissions d'artisan, faux reçu sur une caisse vide), et la page <a href=\"/commerce\">Commerce</a> du "
        "site.",
        "Infobulles des commissions et des caisses : réputation, objet demandé, coût.",
        "Prends ou rends une commission : l'addon note l'objet et la quantité demandés pour le site.",
    )),
    News(date(2026, 12, 3), "1.5.3", None, (
        "Journal de combat : le jeu le coupait parfois en silence juste après l'entrée dans un donjon (run entier "
        "perdu). L'addon revérifie après chaque chargement et au début de chaque combat, et le relance.",
    )),
    News(date(2026, 12, 3), "1.5.2", None, (
        "Journal de combat : plus de message à chaque changement de zone en extérieur, seulement en donjon et en raid.",
    )),
    News(date(2026, 12, 3), "1.5.1", None, (
        "Textes des sorts lus <b>tout seuls</b> : l'addon note les sorts vus en combat (toi et ton groupe) et lit leur "
        "texte une fois sorti du combat, plus besoin du bouton.",
        "Journaux de combat : vrais dégâts, soins, dégâts subis et morts de chaque combat, familiers comptés avec leur "
        "maître.",
    )),
    News(date(2026, 12, 3), "1.5.0", "1.7.0", (
        "<b>Journaux de combat</b> : coche la case dans le client, il envoie tes logs de donjon et de raid au site "
        "(page <a href=\"/journaux\">Journaux</a> : dégâts et soins dans le temps, détail des sorts par perso).",
        "Addon : <b>page de réglages</b> (Options → AddOns, ou <code>/wp reglages</code>), journal de combat lancé "
        "tout seul en donjon et en raid.",
        "<code>/wp sorts</code> : l'addon lit le texte des sorts en jeu pour les bulles du site.",
    )),
    News(date(2026, 11, 28), "1.3.3", "1.5.0", (
        "Onglet <b>Boss</b> : clique sur un boss pour voir son butin, survole un objet pour le comparer à ton "
        "équipement, filtre par type (tissu, cuir, bâton…).",
        "<b>Chasse au butin</b> : ce que tu lootes sur les boss complète la liste pour toute la guilde.",
        "Bouton <b>Chercher un groupe</b> pour le donjon ouvert.",
        "Quêtes rangées par aile, suites de quêtes en escalier.",
        "Fenêtre épurée : l'aide est dans le bouton <b>i</b> de la barre de titre.",
    )),
]


def latest() -> News | None:
    return NEWS[0] if NEWS else None


def current(now: float | None = None) -> News | None:
    """La nouveauté à annoncer dans le toaster : la plus récente, si elle a moins de SHOW_DAYS jours."""
    news = latest()
    if news is None:
        return None
    age = (now if now is not None else time.time()) - time.mktime(news.day.timetuple())
    return news if age < SHOW_DAYS * 86400 else None


def newest_versions() -> tuple[str | None, str | None]:
    """(addon, client) : versions les plus récentes annoncées."""
    addon = next((n.addon for n in NEWS if n.addon), None)
    client = next((n.client for n in NEWS if n.client), None)
    return addon, client
