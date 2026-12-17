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


def test_modules_can_be_switched_off():
    lua = run_addon(None, MAP_API)
    g = lua.globals()
    g.fire("ADDON_LOADED", "WowPlanner")
    g.fire("PLAYER_LOGIN")

    # Réglages → Modules : une case par module, cochée par défaut ; décocher la récolte la coupe.
    g.NS.refreshSettings()
    boxes = {f.caption.label: f for f in g.frames.values()
             if f.kind == "CheckButton" and lua.eval("rawget")(f, "caption")}
    for m in g.NS.MODULES.values():
        assert m.label in boxes, m.label
    gather = boxes["Points de récolte"]
    gather.checked = False  # en jeu, le clic décoche la case avant OnClick
    gather.Click(gather)
    assert g.WowPlannerDB.settings.modules.recolte is False and not g.NS.on("recolte") and g.NS.on("hdv")

    # Coupée : plus de relevé, plus de commande ni d'onglet.
    g.gather(2366, "Feuillargent", "Cast-1", True)
    assert not g.WowPlannerDB.nodes or len(g.WowPlannerDB.nodes) == 0
    g.printed = lua.table()
    g.SlashCmdList.WOWPLANNER("recolte")
    assert any("module « Points de récolte » désactivé" in line for line in g.printed.values())
    g.SlashCmdList.WOWPLANNER("metiers")
    tabs = {b.tab.key: b for b in g.WowPlannerTabs.buttons.values()}
    assert not tabs["recolte"].shown and tabs["metiers"].shown and tabs["hdv"].shown
    g.NS.openHub("recolte")
    assert g.WowPlannerGatherWindow is None

    # /wp module : liste, puis on remet la récolte et on coupe l'HdV.
    g.SlashCmdList.WOWPLANNER("module")
    assert any("recolte (" in line and "coupé" in line for line in g.printed.values())
    g.SlashCmdList.WOWPLANNER("module recolte on")
    g.SlashCmdList.WOWPLANNER("module hdv off")
    assert g.NS.on("recolte") and not g.NS.on("hdv")
    g.gather(2366, "Feuillargent", "Cast-2", True)
    assert len(g.WowPlannerDB.nodes[1429]) == 1
    g.SlashCmdList.WOWPLANNER("metiers")
    g.SlashCmdList.WOWPLANNER("metiers")
    assert not tabs["hdv"].shown and tabs["recolte"].shown
