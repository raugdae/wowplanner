-- WoW Planner : page de réglages (menu Options du jeu → AddOns → WoW Planner, ou /wp reglages).
--
-- Journal de combat : le jeu l'écrit dans Logs/WoWCombatLog*.txt (dossier de la version du jeu) quand il est activé
-- (/combatlog). L'addon peut l'activer tout le temps, ou seulement en donjon et en raid (activé à l'entrée, coupé à la
-- sortie) ; le client WoW Planner envoie ensuite ces journaux au site (page Journaux de combat). Le journal « avancé »
-- (réglage du jeu advancedCombatLogging) ajoute l'équipement, les talents et les points de vie : il faut l'activer
-- pour voir les niveaux d'objet et les talents sur le site.

local ADDON, ns = ...
ns = ns or {}

local MODES = { off = true, instances = true, always = true }
local panel, page, body, category, widgets = nil, nil, nil, nil, {}
local MODULES_HEIGHT = 190  -- section « Modules » en haut de la page ; le reste (body) est placé dessous
local PAGE_HEIGHT = 800
local COOLDOWN_TOP, COOLDOWN_ROW = -768, 26

local function say(text)
  if ns.say then ns.say(text) else DEFAULT_CHAT_FRAME:AddMessage("WoW Planner : " .. text) end
end

local function settings()
  WowPlannerDB = WowPlannerDB or {}
  WowPlannerDB.settings = WowPlannerDB.settings or { tooltip = true }
  local s = WowPlannerDB.settings
  if not MODES[s.combatLog or ""] then s.combatLog = "off" end
  return s
end

-- ------------------------------------------------------------------ journal de combat

local function inGroupInstance()
  if not IsInInstance then return false end
  local inside, kind = IsInInstance()
  return inside and (kind == "party" or kind == "raid") or false
end

local function isLogging()
  return LoggingCombat and LoggingCombat() and true or false
end

local function deadOrGhost()
  return UnitIsDeadOrGhost and UnitIsDeadOrGhost("player") and true or false
end

-- Forever ignore les demandes de journal quelques secondes après le chargement d'un donjon (une dizaine en Gouffre de
-- Ragefeu) : on réessaie toutes les 2 secondes pendant 30 secondes avant d'abandonner.
local RETRY_DELAY, RETRY_MAX = 2, 15
local attempt = 0  -- numéro de la série d'essais en cours (une nouvelle demande annule la précédente)

local function setLogging(want, quiet, tries, serie)
  if serie ~= attempt then return end
  if isLogging() == want then return end
  LoggingCombat(want)
  if isLogging() == want then
    if not quiet then
      say(want and "journal de combat |cff7fff7factivé|r (Logs/WoWCombatLog)." or "journal de combat |cffff7f7farrêté|r.")
    end
  elseif tries < RETRY_MAX and C_Timer and C_Timer.After then
    C_Timer.After(RETRY_DELAY, function() setLogging(want, quiet, tries + 1, serie) end)
  elseif not quiet then
    say("le jeu a refusé " .. (want and "d'activer" or "d'arrêter") .. " le journal de combat : tape /combatlog.")
  end
end

-- Met le journal de combat dans l'état voulu par le réglage. Mode « off » : l'addon n'y touche plus (un /combatlog
-- tapé à la main reste respecté), sauf juste après avoir quitté un autre mode (il coupe alors ce qu'il avait lancé).
-- Mode « donjons » : un mort qui court vers son corps depuis l'entrée garde son journal (le run continue).
local function wanted(s)
  if s.combatLog == "always" then return true end
  if s.combatLog == "instances" then return inGroupInstance() or (deadOrGhost() and isLogging()) end
  return nil
end

function ns.applyCombatLog(quiet)
  if not LoggingCombat then return end
  local s = settings()
  local want = wanted(s)
  if want == nil then
    if not s.managedLog then return end
    want = false
  end
  s.managedLog = s.combatLog ~= "off" or nil
  attempt = attempt + 1
  setLogging(want, quiet, 1, attempt)
end

-- Forever coupe parfois le journal quelques secondes après le chargement d'un donjon, sans rien écrire ni prévenir
-- (vu au Monastère écarlate : 25 minutes de run perdues). L'addon revérifie donc après chaque chargement et au
-- début de chaque combat, et relance le journal s'il le faut. Il ne fait que relancer : jamais d'arrêt ici.
local WATCH_DELAYS = { 5, 15, 30, 60 }
local watchSerie = 0

function ns.checkCombatLog()
  if not LoggingCombat or isLogging() then return end
  if wanted(settings()) then
    attempt = attempt + 1
    setLogging(true, not inGroupInstance(), 1, attempt)
  end
end

local function watchCombatLog()
  if not (C_Timer and C_Timer.After) or settings().combatLog == "off" then return end
  watchSerie = watchSerie + 1
  local serie = watchSerie
  for _, delay in ipairs(WATCH_DELAYS) do
    C_Timer.After(delay, function() if serie == watchSerie then ns.checkCombatLog() end end)
  end
end

function ns.advancedLog()
  return GetCVar and GetCVar("advancedCombatLogging") == "1" or false
end

function ns.setAdvancedLog(on)
  if SetCVar then SetCVar("advancedCombatLogging", on and "1" or "0") end
end

function ns.setCombatLogMode(mode)
  if not MODES[mode] then return end
  settings().combatLog = mode
  ns.applyCombatLog()
end

-- ------------------------------------------------------------------ page de réglages

local function label(parent, text, template, x, y)
  local f = parent:CreateFontString(nil, "ARTWORK", template or "GameFontHighlight")
  f:SetPoint("TOPLEFT", x or 16, y)
  f:SetJustifyH("LEFT")
  if f.SetWidth then f:SetWidth(560) end
  f:SetText(text)
  return f
end

local function checkbox(parent, text, help, x, y, onClick)
  local box = CreateFrame("CheckButton", nil, parent, "UICheckButtonTemplate")
  box:SetPoint("TOPLEFT", x, y)
  local caption = box:CreateFontString(nil, "ARTWORK", "GameFontHighlight")
  caption:SetPoint("LEFT", box, "RIGHT", 4, 1)
  caption:SetText(text)
  box.caption = caption
  if help then label(parent, help, "GameFontDisableSmall", x + 30, y - 24) end
  box:SetScript("OnClick", function(self) onClick(self:GetChecked() and true or false) end)
  return box
end

-- Une case par recette à temps de recharge (tous les persos) ; la page s'allonge d'autant.
local function refreshCooldowns()
  if not (body and widgets.cooldownRows and ns.cooldownList) then return end
  local list, now, rows = ns.cooldownList(), time(), widgets.cooldownRows
  for i, cd in ipairs(list) do
    local row = rows[i]
    if not row then
      row = checkbox(body, "", nil, 16, COOLDOWN_TOP - (i - 1) * COOLDOWN_ROW, function(on)
        local r = rows[i]
        if r.cd and ns.setCooldownMuted then ns.setCooldownMuted(r.cd.key, r.cd.name, not on) end
      end)
      rows[i] = row
    end
    row.cd = cd
    local when = cd.ready <= now and "|cff7fff7fprête|r"
      or ("prête dans " .. (ns.cooldownLeft and ns.cooldownLeft(cd.ready - now) or "?"))
    row.caption:SetText(cd.who .. " — " .. cd.name .. "  |cff9d9d9d(" .. when .. "|cff9d9d9d)|r")
    row:SetChecked(not cd.entry.mute)
    row:Show()
  end
  for i = #list + 1, #rows do rows[i]:Hide() end
  widgets.cooldownHelp:SetText(#list == 0
    and "Aucune recette notée : ouvre une fois la fenêtre du métier (alchimie, couture…) de chaque perso."
    or "Recette par recette (décoche pour ne plus avoir de rappel) :")
  local bottom = COOLDOWN_TOP - #list * COOLDOWN_ROW - 12
  widgets.commands:ClearAllPoints()
  widgets.commands:SetPoint("TOPLEFT", 16, bottom)
  local height = math.max(PAGE_HEIGHT, 60 - bottom)
  body:SetHeight(height)
  page:SetHeight(height + MODULES_HEIGHT)
end

local function refresh()
  local s = settings()
  for key, box in pairs(widgets.modules or {}) do box:SetChecked(ns.on(key)) end
  pcall(refreshCooldowns)
  if widgets.tradeBeside and ns.tradeBesideOption then widgets.tradeBeside:SetChecked(ns.tradeBesideOption()) end
  if widgets.log then widgets.log:SetChecked(s.combatLog ~= "off") end
  if widgets.instances then
    widgets.instances:SetChecked(s.combatLog == "instances")
    if widgets.instances.SetEnabled then widgets.instances:SetEnabled(s.combatLog ~= "off") end
  end
  if widgets.advanced then widgets.advanced:SetChecked(ns.advancedLog()) end
  if widgets.tooltip then widgets.tooltip:SetChecked(s.tooltip ~= false) end
  if ns.gatherOption then
    if widgets.gatherMap then widgets.gatherMap:SetChecked(ns.gatherOption("map")) end
    if widgets.gatherMinimap then widgets.gatherMinimap:SetChecked(ns.gatherOption("minimap")) end
    for kind, box in pairs(widgets.gatherKinds or {}) do box:SetChecked(ns.gatherOption(kind)) end
  end
  if widgets.flightTimer and ns.flightOption then widgets.flightTimer:SetChecked(ns.flightOption()) end
  if widgets.cooldownAlerts and ns.cooldownOption then
    widgets.cooldownAlerts:SetChecked(ns.cooldownOption("alerts"))
    widgets.cooldownAlts:SetChecked(ns.cooldownOption("alts"))
  end
  if widgets.spells and ns.spellsToRead then
    local n = #ns.spellsToRead()
    widgets.spellsState:SetText(ns.spellsReading() and "Lecture en cours…"
      or n > 0 and ("%d sort(s) demandé(s) par le site."):format(n)
      or "Rien à lire pour l'instant : les sorts vus en combat sont lus tout seuls.")
    if widgets.spells.SetEnabled then widgets.spells:SetEnabled(n > 0 and not ns.spellsReading()) end
  end
  if widgets.state then
    widgets.state:SetText("En ce moment : journal de combat " .. (isLogging() and "|cff7fff7factif|r" or "|cffaaaaaaarrêté|r")
      .. (inGroupInstance() and " (tu es en donjon ou en raid)." or "."))
  end
end

ns.refreshSettings = function() pcall(refresh) end

local function build()
  panel = CreateFrame("Frame")
  panel.name = "WoW Planner"
  -- La page dépasse la hauteur du cadre des options : elle défile (molette ou barre à droite).
  local scrollFrame = CreateFrame("ScrollFrame", "WowPlannerSettingsScroll", panel, "UIPanelScrollFrameTemplate")
  scrollFrame:SetPoint("TOPLEFT", panel, "TOPLEFT", 0, -4)
  scrollFrame:SetPoint("BOTTOMRIGHT", panel, "BOTTOMRIGHT", -28, 4)
  page = CreateFrame("Frame", nil, scrollFrame)
  page:SetSize(600, PAGE_HEIGHT + MODULES_HEIGHT)
  scrollFrame:SetScrollChild(page)
  widgets.scroll = scrollFrame
  label(page, "|cffac7fd9WoW|r |cff7fc0e3Planner|r", "GameFontNormalLarge", 16, -16)
  label(page, "Réglages de l'addon de la guilde. Ils sont gardés pour tous tes persos de ce compte.",
    "GameFontHighlightSmall", 16, -40)

  -- Modules : chaque partie de l'addon peut être coupée (WowPlanner.lua, ns.on).
  label(page, "Modules", "GameFontNormal", 16, -72)
  label(page, "Décoche une partie de l'addon pour la couper complètement. Pris en compte partout au prochain /reload.",
    "GameFontDisableSmall", 16, -90)
  widgets.modules = {}
  for i, m in ipairs(ns.MODULES or {}) do
    local box = checkbox(page, m.label, nil, i % 2 == 1 and 16 or 300, -108 - floor((i - 1) / 2) * 26, function(on)
      ns.setModule(m.key, on)
    end)
    box.tooltipText = m.help
    if box.SetScript and GameTooltip then
      box:SetScript("OnEnter", function(self)
        GameTooltip:SetOwner(self, "ANCHOR_RIGHT")
        GameTooltip:AddLine(m.label)
        GameTooltip:AddLine(m.help, 0.8, 0.8, 0.8, true)
        GameTooltip:Show()
      end)
      box:SetScript("OnLeave", function() GameTooltip:Hide() end)
    end
    widgets.modules[m.key] = box
  end
  widgets.reload = CreateFrame("Button", nil, page, "UIPanelButtonTemplate")
  widgets.reload:SetPoint("TOPLEFT", 16, -218)
  widgets.reload:SetSize(220, 22)
  widgets.reload:SetText("Recharger l'interface (/reload)")
  widgets.reload:SetScript("OnClick", function() ReloadUI() end)

  body = CreateFrame("Frame", nil, page)
  body:SetPoint("TOPLEFT", page, "TOPLEFT", 0, -MODULES_HEIGHT)
  body:SetSize(600, PAGE_HEIGHT)

  label(body, "Journal de combat", "GameFontNormal", 16, -72)
  widgets.log = checkbox(body, "Enregistrer le journal de combat",
    "Le jeu écrit tes combats dans Logs/WoWCombatLog. Le client WoW Planner les envoie au site (Journaux de combat).",
    16, -90, function(on)
      ns.setCombatLogMode(on and (widgets.instances:GetChecked() and "instances" or "always") or "off")
      refresh()
    end)
  widgets.instances = checkbox(body, "Seulement en donjon et en raid",
    "Activé en entrant dans un donjon ou un raid, arrêté en sortant : pas de journal inutile en extérieur.",
    46, -140, function(on)
      if settings().combatLog ~= "off" then ns.setCombatLogMode(on and "instances" or "always") end
      refresh()
    end)
  widgets.advanced = checkbox(body, "Journal de combat avancé (recommandé)",
    "Ajoute équipement, talents et points de vie : niveaux d'objet et talents visibles sur le site.",
    16, -190, function(on)
      ns.setAdvancedLog(on)
      refresh()
    end)
  widgets.state = label(body, "", "GameFontHighlightSmall", 16, -240)

  label(body, "Infobulles", "GameFontNormal", 16, -276)
  widgets.tooltip = checkbox(body, "Prix de l'hôtel des ventes dans les infobulles", nil, 16, -294, function(on)
    settings().tooltip = on
  end)

  label(body, "Sorts des journaux de combat", "GameFontNormal", 16, -334)
  label(body, "Le site affiche le texte des sorts au survol. Blizzard ne publie pas ceux de Forever : l'addon note "
    .. "tout seul les sorts vus en combat et lit leur texte hors combat ; le bouton lit tout de suite ceux que le site "
    .. "demande. Le client les envoie après /reload ou à la déconnexion.",
    "GameFontDisableSmall", 16, -352)
  widgets.spells = CreateFrame("Button", nil, body, "UIPanelButtonTemplate")
  widgets.spells:SetPoint("TOPLEFT", 16, -398)
  widgets.spells:SetSize(240, 24)
  widgets.spells:SetText("Lire les descriptions des sorts")
  widgets.spells:SetScript("OnClick", function()
    if ns.readSpells then ns.readSpells(refresh) end
    refresh()
  end)
  widgets.spellsState = label(body, "", "GameFontHighlightSmall", 270, -404)
  if widgets.spellsState.SetWidth then widgets.spellsState:SetWidth(320) end

  label(body, "Points de récolte", "GameFontNormal", 16, -440)
  label(body, "Chaque herbe cueillie, filon miné ou coffre ouvert est noté ; Maj + clic droit sur un point de la "
    .. "carte du monde pour l'oublier.", "GameFontDisableSmall", 16, -458)
  widgets.gatherMap = checkbox(body, "Sur la carte du monde", nil, 16, -476, function(on)
    ns.setGatherOption("map", on)
  end)
  widgets.gatherMinimap = checkbox(body, "Sur la minimap", nil, 220, -476, function(on)
    ns.setGatherOption("minimap", on)
  end)
  widgets.gatherKinds = {}
  for i, kind in ipairs(ns.gatherKinds and ns.gatherKinds.order or {}) do
    widgets.gatherKinds[kind] = checkbox(body, ns.gatherKinds.kinds[kind].label, nil, 16 + (i - 1) * 140, -504,
      function(on) ns.setGatherOption(kind, on) end)
  end

  label(body, "Vols", "GameFontNormal", 16, -544)
  label(body, "Chaque vol est chronométré ; la durée s'affiche au survol des destinations chez le maître de vol.",
    "GameFontDisableSmall", 16, -562)
  widgets.flightTimer = checkbox(body, "Compteur pendant les vols (temps écoulé et restant)", nil, 16, -580,
    function(on) if ns.setFlightOption then ns.setFlightOption(on) end end)

  label(body, "Métiers", "GameFontNormal", 16, -616)
  widgets.tradeBeside = checkbox(body, "Ouvrir le suivi des métiers à côté de la fenêtre de métier du jeu", nil, 16,
    -634, function(on) if ns.setTradeBeside then ns.setTradeBeside(on) end end)

  label(body, "Recettes à temps de recharge (transmutations, étoffe lunaire…)", "GameFontNormal", 16, -672)
  widgets.cooldownAlerts = checkbox(body, "Rappel quand une recette est prête (puis toutes les 15 min)", nil, 16, -690,
    function(on) if ns.setCooldownOption then ns.setCooldownOption("alerts", on) end end)
  widgets.cooldownAlts = checkbox(body, "Aussi pour mes autres persos", nil, 16, -716,
    function(on) if ns.setCooldownOption then ns.setCooldownOption("alts", on) end end)
  widgets.cooldownHelp = label(body, "Recette par recette (décoche pour ne plus avoir de rappel) :",
    "GameFontDisableSmall", 16, -750)
  widgets.cooldownRows = {}
  widgets.commands = label(body, "Commandes : /wp (aide), /wp module, /wp quetes, /wp recolte, /wp cd, /wp vol, /wp reglages, "
    .. "/wp sorts, /wp maj (prendre les derniers prix).", "GameFontDisableSmall", 16, -760)

  panel:SetScript("OnShow", refresh)
  if Settings and Settings.RegisterCanvasLayoutCategory and Settings.RegisterAddOnCategory then
    category = Settings.RegisterCanvasLayoutCategory(panel, "WoW Planner")
    Settings.RegisterAddOnCategory(category)
  elseif InterfaceOptions_AddCategory then
    InterfaceOptions_AddCategory(panel)
  end
end

function ns.openSettings()
  if Settings and Settings.OpenToCategory and category then
    Settings.OpenToCategory(category.GetID and category:GetID() or category.ID)
  elseif InterfaceOptionsFrame_OpenToCategory then
    InterfaceOptionsFrame_OpenToCategory(panel)
    InterfaceOptionsFrame_OpenToCategory(panel)  -- deux fois : contournement connu du premier affichage
  else
    say("réglages : /wp journal on | donjons | off, /wp avance on | off.")
  end
end

build()

-- ------------------------------------------------------------------ événements

local events = CreateFrame("Frame")
events:RegisterEvent("PLAYER_ENTERING_WORLD")
events:RegisterEvent("ZONE_CHANGED_NEW_AREA")
events:RegisterEvent("PLAYER_ALIVE")    -- ressuscité (sorti de l'état de fantôme ou relevé sur place)
events:RegisterEvent("PLAYER_UNGHOST")
events:RegisterEvent("PLAYER_REGEN_DISABLED")  -- début d'un combat : le journal tourne-t-il toujours ?
events:SetScript("OnEvent", function(_, event)
  if event == "PLAYER_REGEN_DISABLED" then
    ns.checkCombatLog()
    return
  end
  -- Changement de zone : un message seulement en donjon ou en raid (en extérieur, le jeu relance son journal à chaque
  -- zone en mode « tout le temps » : rien à dire). Un changement de réglage, lui, est toujours annoncé.
  ns.applyCombatLog(not inGroupInstance())
  watchCombatLog()
  if panel and panel.IsShown and panel:IsShown() then refresh() end
end)
