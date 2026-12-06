"""Fenêtre principale de l'addon (Hub.lua) : /wp et les onglets Quêtes, Métiers, Commerce, Hôtel des ventes, Récolte."""
from __future__ import annotations

from test_addon import run_addon
from test_gather import MAP_API


def test_main_window_tabs():
    lua = run_addon(None, MAP_API)
    g = lua.globals()
    g.fire("ADDON_LOADED", "WowPlanner")
    g.fire("PLAYER_LOGIN")
    windows = ("WowPlannerJournal", "WowPlannerTrade", "WowPlannerCommerce", "WowPlannerAuctionWindow",
               "WowPlannerGatherWindow")

    def opened():
        return [name for name in windows if g[name] is not None and g[name].shown]

    g.SlashCmdList.WOWPLANNER("")  # premier lancement : onglet Quêtes
    assert opened() == ["WowPlannerJournal"] and g.WowPlannerTabs.shown
    tabs = {b.tab.key: b for b in g.WowPlannerTabs.buttons.values()}
    assert list(tabs) == ["quetes", "metiers", "commerce", "hdv", "recolte", "reglages"]
    assert "|cffffd100Quêtes" in tabs["quetes"].text.label

    for key, window in (("metiers", "WowPlannerTrade"), ("commerce", "WowPlannerCommerce"),
                        ("hdv", "WowPlannerAuctionWindow"), ("recolte", "WowPlannerGatherWindow")):
        tabs[key].scripts.OnClick(tabs[key])
        assert opened() == [window], key
        assert g.WowPlannerDB.settings.hubTab == key
    # HdV : le panneau de l'hôtel des ventes y est rangé, même HdV fermé.
    assert g.WowPlannerAuctionPanel is not None and g.WowPlannerAuctionPanel.inside

    # Une commande directe passe aussi par les onglets ; /wp ferme puis rouvre le dernier onglet.
    g.SlashCmdList.WOWPLANNER("metiers")
    assert opened() == ["WowPlannerTrade"] and "|cffffd100Métiers" in tabs["metiers"].text.label
    g.SlashCmdList.WOWPLANNER("")
    assert opened() == []
    g.SlashCmdList.WOWPLANNER("")
    assert opened() == ["WowPlannerTrade"]
    # L'aide reste sous /wp aide.
    g.SlashCmdList.WOWPLANNER("aide")
    assert any("/wp aide" in line for line in g.printed.values())
