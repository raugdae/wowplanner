"""Score d'équipement par spé (gearscore) : pièce fabricable meilleure, équivalente ou moins bonne que celle portée."""
from __future__ import annotations

from wowplanner.db import Character, Crafter, GuildRecipe
from wowplanner.gearcompare import priority_values as pv
from wowplanner.gearscore import spec_weights, verdict
from wowplanner.webcharacter import crafted_gear_html


def test_everything_lost_is_worse():
    """La tunique de la capture : tout en moins, rien en plus → moins bonne, pour un prêtre ombre comme sans spé."""
    tunic = pv(["Armure : 68", "+11 Intelligence", "+17 Puissance des sorts"])
    worn = pv(["Armure : 88", "+13 Intelligence", "+27 Puissance des sorts", "+5 Esprit", "+11 Endurance"])
    assert verdict(tunic, worn, spec_weights("shadow"))[0] == "worse"
    assert verdict(tunic, worn, {}) == ("worse", 0.0)  # spé inconnue : aucun gain et des pertes


def test_school_damage_counts_for_the_spec_that_casts_it():
    shadow_gear = pv(["+25 Dégâts d’ombre"])
    spell_gear = pv(["+18 Puissance des sorts"])
    for spec in ("shadow", "affliction", "demonology", "destruction"):
        assert verdict(shadow_gear, spell_gear, spec_weights(spec))[0] == "better", spec
    for spec in ("fire", "frost", "holy_priest", "arcane"):
        assert verdict(shadow_gear, spell_gear, spec_weights(spec))[0] == "worse", spec
    fire_gear = pv(["Équipé : Augmente les dégâts infligés par les sorts et effets de feu de 22 au maximum."])
    assert verdict(fire_gear, spell_gear, spec_weights("fire"))[0] == "better"
    assert verdict(fire_gear, spell_gear, spec_weights("frost"))[0] == "worse"
    assert verdict(pv(["+20 Dégâts de givre"]), spell_gear, spec_weights("frost"))[0] == "better"
    assert verdict(pv(["+20 Dégâts des arcanes"]), spell_gear, spec_weights("arcane"))[0] == "better"


def test_weights_follow_the_spec():
    rogue = spec_weights("combat")
    assert rogue["agility"] > rogue["attack_power"] > 0 and "intellect" not in rogue
    # Intelligence et esprit ne valent rien pour un voleur : la pièce de cuir agile reste meilleure.
    assert verdict(pv(["+12 Agilité"]), pv(["+10 Intelligence", "+10 Esprit", "+4 Agilité"]), rogue)[0] == "better"
    # Toucher au cap : il ne compte plus.
    assert spec_weights("shadow", hit_capped=True)["hit"] == 0
    assert verdict(pv(["+10 Toucher"]), pv(["+6 Puissance des sorts"]), spec_weights("shadow"))[0] == "better"
    assert verdict(pv(["+10 Toucher"]), pv(["+6 Puissance des sorts"]),
                   spec_weights("shadow", hit_capped=True))[0] == "worse"
    # 1 % de toucher = 10 de score (guide de Forever).
    assert verdict(pv(["Équipé : Augmente de 1 % vos chances de toucher avec les sorts."]), pv(["+10 Toucher"]),
                   spec_weights("shadow"))[0] == "equal"
    # Soins : un tiers en dégâts pour un prêtre ombre, tout pour un prêtre sacré.
    shadow, holy = spec_weights("shadow"), spec_weights("holy_priest")
    assert abs(shadow["healing"] - shadow["spell_power"] / 3) < 1e-9
    assert holy["spell_power"] >= holy["healing"]
    assert verdict(pv(["+30 Puissance des soins"]), pv(["+20 Puissance des sorts"]), shadow)[0] == "worse"
    # À moins de 3 % près : équivalent.
    assert verdict(pv(["+50 Puissance des sorts"]), pv(["+51 Puissance des sorts"]), shadow)[0] == "equal"
    assert spec_weights(None) == {} and spec_weights("inconnue") == {}


def test_craft_list_puts_worse_pieces_last_and_dimmed():
    def recipe(rid, name, stats):
        item = {"class": 4, "subclass": 1, "slot": "CHEST", "req_level": 50, "ilvl": 55, "quality": "RARE",
                "lines": [["stat", s] for s in stats]}
        return GuildRecipe(rid, name, [], ["Couturière"], item=item)

    recipes = [recipe(1, "Tunique en étoffe runique", ["Armure : 68", "+11 Intelligence", "+17 Puissance des sorts"]),
               recipe(2, "Robe ombreuse", ["Armure : 70", "+40 Dégâts d’ombre", "+12 Intelligence"]),
               recipe(3, "Robe sœur", ["Armure : 88", "+13 Intelligence", "+27 Puissance des sorts", "+5 Esprit",
                                       "+11 Endurance"])]
    worn = [["armor", "Armure : 88"], ["stat", "+13 Intelligence"], ["stat", "+27 Puissance des sorts"],
            ["stat", "+5 Esprit"], ["stat", "+11 Endurance"]]
    priest = Character(1, 10, "Ombrelune", "pretre", "mortvivant", "dps", level=60,
                       equipment=[{"slot": "CHEST", "id": 1, "name": "Robe portée", "ilvl": None, "lines": worn}])
    crafters = {r.id: [Crafter(50, "Couturière", 99, "mage")] for r in recipes}
    page = crafted_gear_html(priest, recipes, crafters, None, ["hit", "spell_power", "crit"], {},
                             spec_weights("shadow"))
    # Niveau d'objet porté inconnu : jugé sur les stats quand même.
    assert page.index("Robe ombreuse") < page.index("Robe sœur") < page.index("Tunique en étoffe runique")
    shadow_card = page[page.index("Robe ombreuse") - 120:page.index("Robe sœur")]
    assert "▲ mieux que l'objet porté (+" in shadow_card and 'data-up="1"' in shadow_card
    twin = page[page.index("Robe sœur") - 120:page.index("Tunique en étoffe runique")]
    assert "≈ équivalent" in twin and 'data-up="1"' in twin
    tunic = page[page.index("Tunique en étoffe runique") - 120:]
    assert 'class="gear-item low"' in tunic and "▼ moins bon (−" in tunic and 'data-up="0"' in tunic
