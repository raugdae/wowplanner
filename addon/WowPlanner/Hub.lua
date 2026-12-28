-- WoW Planner : fenêtre principale. Les fenêtres de l'addon (Quêtes, Métiers, Commerce, Hôtel des ventes, Récolte)
-- deviennent les onglets d'une seule : une rangée d'onglets est collée sous la fenêtre ouverte (comme ceux de la
-- fiche du personnage), et un clic ouvre l'autre fenêtre au même endroit en fermant la précédente. « Réglages » ouvre
-- la page de l'addon dans les options du jeu.
--
-- Ouverture : /wp, ou clic sur le bouton de la minimap (dernier onglet utilisé). Les commandes directes (/wp metiers,
-- /wp quetes…) et le bouton posé sur la fenêtre de métier passent aussi par ici.

local ADDON, ns = ...
ns = ns or {}

local PATH = "Interface\\AddOns\\WowPlanner\\"
local WHITE, GREY = "|cffffffff", "|cff9d9d9d"
local SMALL_W, SMALL_H = 340, 500  -- fenêtres Hôtel des ventes et Récolte

local bar, current
local windows = {}  -- fenêtres créées ici (hdv, recolte)

local function settings()
  WowPlannerDB = WowPlannerDB or {}
  WowPlannerDB.settings = WowPlannerDB.settings or { tooltip = true }
  return WowPlannerDB.settings
end

-- ------------------------------------------------------------------ petites fenêtres (HdV, Récolte)

local function newWindow(name, title)
  local w = CreateFrame("Frame", name, UIParent, BackdropTemplateMixin and "BackdropTemplate" or nil)
  w:SetSize(SMALL_W, SMALL_H)
  w:SetPoint("CENTER")
  w:SetFrameStrata("HIGH")
  w:SetToplevel(true)
  w:SetMovable(true)
  w:SetClampedToScreen(true)
  w:EnableMouse(true)
  w:RegisterForDrag("LeftButton")
  w:SetScript("OnDragStart", w.StartMoving)
  w:SetScript("OnDragStop", w.StopMovingOrSizing)
  if w.SetBackdrop then
    w:SetBackdrop({
      bgFile = "Interface\\Tooltips\\UI-Tooltip-Background", edgeFile = "Interface\\DialogFrame\\UI-DialogBox-Border",
      tile = true, tileSize = 16, edgeSize = 32, insets = { left = 8, right = 8, top = 8, bottom = 8 },
    })
    w:SetBackdropColor(0.05, 0.06, 0.12, 0.97)
  end
  if UISpecialFrames then tinsert(UISpecialFrames, name) end
  if title then
    local logo = w:CreateTexture(nil, "ARTWORK")
    logo:SetSize(26, 26)
    logo:SetPoint("TOPLEFT", w, "TOPLEFT", 18, -14)
    logo:SetTexture(PATH .. "logo")
    local head = w:CreateFontString(nil, "OVERLAY", "GameFontNormalLarge")
    head:SetPoint("LEFT", logo, "RIGHT", 8, 0)
    head:SetText("|cffac7fd9WoW|r |cff7fc0e3Planner|r  " .. WHITE .. "· " .. title .. "|r")
  end
  local close = CreateFrame("Button", nil, w, "UIPanelCloseButton")
  close:SetPoint("TOPRIGHT", w, "TOPRIGHT", -6, -6)
  w:Hide()
  return w
end

-- Hôtel des ventes : le panneau de l'HdV (Auction.lua), avec ses listes d'achat et les courses, même HdV fermé.
local function auctionWindow()
  if not windows.hdv then
    windows.hdv = newWindow("WowPlannerAuctionWindow", nil)
    windows.hdv:SetScript("OnShow", function(self)
      if ns.dockAuctionPanel and ns.dockAuctionPanel(self) == false then
        self:Hide()
        if ns.say then ns.say("l'hôtel des ventes est ouvert : le panneau WoW Planner est à côté de sa fenêtre.") end
      end
    end)
  end
  return windows.hdv
end

-- Récolte : points notés, réglages d'affichage, session de farm (rentabilité, nom ou note) et taux des composants rares.
local gather = {}
local GATHER_W, GATHER_H = 380, 680

-- Montant en po/pa/pc (texte, lisible dans toutes les polices).
local function coins(copper)
  copper = math.floor(copper or 0)
  local g, s, c = math.floor(copper / 10000), math.floor(copper / 100) % 100, copper % 100
  return (g > 0 and g .. "po " or "") .. ((g > 0 or s > 0) and s .. "pa " or "") .. c .. "pc"
end

local function duration(seconds)
  local m = math.floor((seconds or 0) / 60)
  if m < 60 then return m .. " min" end
  return math.floor(m / 60) .. " h " .. string.format("%02d", m % 60)
end

local function sessionText()
  local r = ns.gatherSessionReport()
  if r.nodes == 0 and r.quantity == 0 and r.money == 0 then
    return GREY .. (r.running and "Session démarrée : tout ce que tu ramasses à partir de maintenant compte."
      or "Pas de session : elle démarre toute seule à la prochaine récolte (ou avec « Démarrer »).") .. "|r"
  end
  local zone = r.zones and r.zones[1]
  local lines = {
    WHITE .. r.nodes .. " récolte(s)|r, " .. WHITE .. r.quantity .. "|r objet(s) en " .. duration(r.elapsed) .. " actives"
      .. (r.running and "" or GREY .. " (terminée)|r") .. (zone and zone.n and (GREY .. " · " .. zone.n .. "|r") or ""),
    "Valeur (HdV 5 % déduits ou marchand" .. (r.money > 0 and (", dont " .. coins(r.money) .. " ramassés") or "") .. ") : "
      .. WHITE .. coins(r.value) .. "|r",
    (r.perNode and ("Par récolte : " .. WHITE .. coins(r.perNode) .. "|r   ·   ") or "")
      .. (r.perHour and ("par heure : |cff7fff7f" .. coins(r.perHour) .. "|r") or GREY .. "par heure : après 1 min|r"),
  }
  for i, item in ipairs(r.items) do
    if i > 6 then lines[#lines + 1] = GREY .. "…|r" break end
    lines[#lines + 1] = "  " .. item[2] .. " × " .. item[3] .. "  " .. GREY .. (item[4] > 0 and coins(item[4]) or "sans prix") .. "|r"
  end
  if #r.unpriced > 0 then lines[#lines + 1] = GREY .. "Sans prix (non comptés) : " .. table.concat(r.unpriced, ", ") .. "|r" end
  return table.concat(lines, "\n")
end

-- Taux par type de point : ceux de la zone actuelle d'abord (avec leur nombre de points connus), puis les autres
-- déjà récoltés, du plus récolté au moins.
local function ratesText(here)
  local names, seen = {}, {}
  for _, r in ipairs(here) do
    if not seen[r[1]] then seen[r[1]] = true; names[#names + 1] = { r[1], r[3] } end
  end
  local others = {}
  for name, entry in pairs(WowPlannerDB and WowPlannerDB.gatherLoot or {}) do
    if not seen[name] then others[#others + 1] = { name, nil, entry.n or 0 } end
  end
  table.sort(others, function(a, b) return a[3] > b[3] end)
  for _, o in ipairs(others) do names[#names + 1] = o end
  local lines, shown = {}, 0
  for _, entry in ipairs(names) do
    local rates = ns.gatherRates(entry[1])
    if rates or entry[2] then
      shown = shown + 1
      if shown > 9 then lines[#lines + 1] = GREY .. "…|r" break end
      local head = WHITE .. entry[1] .. "|r" .. (entry[2] and (GREY .. " · " .. entry[2] .. " point(s) ici|r") or "")
      if not rates then
        lines[#lines + 1] = head .. GREY .. " · pas encore récolté|r"
      else
        local parts = {}
        for _, l in ipairs(rates.list) do
          if l[5] then
            parts[#parts + 1] = string.format("%.1f/récolte", l[3])
          else
            parts[#parts + 1] = "|cff4fc3ff" .. l[2] .. " " .. math.floor(l[4] * 100 + 0.5) .. " %|r"
          end
        end
        lines[#lines + 1] = head .. GREY .. " (" .. rates.n .. ")|r : " .. table.concat(parts, ", ")
      end
    end
  end
  if shown == 0 then lines[1] = GREY .. "Récolte une herbe ou un filon : le butin de chaque point est noté ici.|r" end
  return table.concat(lines, "\n")
end

local function refreshGather()
  local w = windows.recolte
  if not (w and w:IsShown() and ns.gatherStats) then return end
  local s = ns.gatherStats()
  local kinds = ns.gatherKinds
  local parts = {}
  for _, kind in ipairs(kinds.order) do parts[#parts + 1] = (s.by[kind] or 0) .. " " .. kinds.kinds[kind].label:lower() end
  gather.summary:SetText(WHITE .. s.total .. " point(s) notés par ton compte|r : " .. table.concat(parts, ", ")
    .. ".\n" .. WHITE .. s.guild .. " point(s) de la guilde|r reçus du site (liseré gris sur la carte).")
  for key, box in pairs(gather.boxes) do box:SetChecked(ns.gatherOption(key)) end
  gather.session:SetText(sessionText())
  local report = ns.gatherSessionReport()
  gather.stop:SetText(report.running and "Arrêter" or "Démarrer")
  if gather.note and not (gather.note.HasFocus and gather.note:HasFocus()) then gather.note:SetText(report.note or "") end
  gather.ratesTitle:SetText("|cffffd100Butin par point|r" .. GREY .. "  (récolte principale, puis composants rares en %"
    .. (s.zone and (" ; zone : " .. s.zone) or "") .. ")|r")
  gather.rates:SetText(ratesText(s.here))
end
ns.refreshGatherWindow = refreshGather

local function text(w, y, template)
  local fs = w:CreateFontString(nil, "OVERLAY", template or "GameFontHighlightSmall")
  fs:SetPoint("TOPLEFT", w, "TOPLEFT", 20, y)
  fs:SetWidth(GATHER_W - 40)
  fs:SetJustifyH("LEFT")
  return fs
end

local function gatherWindow()
  if windows.recolte then return windows.recolte end
  local w = newWindow("WowPlannerGatherWindow", "Récolte")
  w:SetSize(GATHER_W, GATHER_H)
  windows.recolte = w
  gather.summary = text(w, -50)
  gather.boxes = {}
  local options = { { "map", "Carte du monde" }, { "minimap", "Minimap" }, { "guild", "Points de la guilde" } }
  for _, kind in ipairs(ns.gatherKinds and ns.gatherKinds.order or {}) do
    options[#options + 1] = { kind, ns.gatherKinds.kinds[kind].label }
  end
  for i, o in ipairs(options) do
    local box = CreateFrame("CheckButton", nil, w, "UICheckButtonTemplate")
    box:SetSize(24, 24)
    box:SetPoint("TOPLEFT", w, "TOPLEFT", 18 + ((i - 1) % 2) * 170, -86 - math.floor((i - 1) / 2) * 24)
    local caption = box:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
    caption:SetPoint("LEFT", box, "RIGHT", 2, 1)
    caption:SetText(o[2])
    box:SetScript("OnClick", function(self)
      ns.setGatherOption(o[1], self:GetChecked() and true or false)
      refreshGather()
    end)
    gather.boxes[o[1]] = box
  end

  text(w, -166, "GameFontNormal"):SetText("Session de farm")
  gather.reset = CreateFrame("Button", nil, w, "UIPanelButtonTemplate")
  gather.reset:SetSize(120, 20)
  gather.reset:SetPoint("TOPRIGHT", w, "TOPRIGHT", -20, -162)
  gather.reset:SetText("Nouvelle session")
  gather.reset:SetScript("OnClick", function() ns.resetGatherSession(); refreshGather() end)
  gather.stop = CreateFrame("Button", nil, w, "UIPanelButtonTemplate")
  gather.stop:SetSize(80, 20)
  gather.stop:SetPoint("RIGHT", gather.reset, "LEFT", -4, 0)
  gather.stop:SetText("Arrêter")
  gather.stop:SetScript("OnClick", function()
    if ns.gatherSessionReport().running then ns.stopGatherSession() else ns.startFarmSession() end
    refreshGather()
  end)
  local noteLabel = text(w, -192)
  noteLabel:SetText("Nom / note :")
  gather.note = CreateFrame("EditBox", nil, w, "InputBoxTemplate")
  gather.note:SetSize(GATHER_W - 130, 20)
  gather.note:SetPoint("TOPLEFT", w, "TOPLEFT", 100, -187)
  gather.note:SetAutoFocus(false)
  gather.note:SetMaxLetters(80)
  local function saveNote(box)
    ns.setFarmNote(box:GetText())
    if box.ClearFocus then box:ClearFocus() end
  end
  gather.note:SetScript("OnEnterPressed", saveNote)
  gather.note:SetScript("OnEditFocusLost", function(box) ns.setFarmNote(box:GetText()) end)
  gather.note:SetScript("OnEscapePressed", function(box) if box.ClearFocus then box:ClearFocus() end end)
  gather.session = text(w, -216)

  gather.ratesTitle = text(w, -392)
  gather.rates = text(w, -410)

  local foot = w:CreateFontString(nil, "OVERLAY", "GameFontDisableSmall")
  foot:SetPoint("BOTTOMLEFT", w, "BOTTOMLEFT", 20, 16)
  foot:SetWidth(GATHER_W - 40)
  foot:SetJustifyH("LEFT")
  foot:SetText("Carte de tous les points et butin par période : page Récolte du site ; tes sessions : page Mes sessions.")
  w:SetScript("OnShow", refreshGather)
  w:RegisterEvent("ZONE_CHANGED_NEW_AREA")
  w:SetScript("OnEvent", refreshGather)
  local elapsed = 0
  w:SetScript("OnUpdate", function(_, dt)  -- durée et gain par heure de la session en cours
    elapsed = elapsed + (dt or 0)
    if elapsed < 5 then return end
    elapsed = 0
    refreshGather()
  end)
  return w
end

-- ------------------------------------------------------------------ onglets

local TABS = {
  { key = "quetes", label = "Quêtes", frame = "WowPlannerJournal", toggle = "toggleQuests", module = "quetes" },
  { key = "metiers", label = "Métiers", frame = "WowPlannerTrade", toggle = "toggleTrade", module = "metiers" },
  { key = "commerce", label = "Commerce", frame = "WowPlannerCommerce", toggle = "toggleCommerce", module = "commerce" },
  { key = "hdv", label = "Hôtel des ventes", frame = "WowPlannerAuctionWindow", create = auctionWindow, module = "hdv" },
  { key = "recolte", label = "Récolte", frame = "WowPlannerGatherWindow", create = gatherWindow, module = "recolte" },
  { key = "reglages", label = "Réglages", action = function() if ns.openSettings then ns.openSettings() end end },
}
local byKey = {}
for _, t in ipairs(TABS) do byKey[t.key] = t end

-- Onglet d'un module coupé (Réglages → Modules) : absent de la rangée.
local function available(tab)
  return not tab.module or not ns.on or ns.on(tab.module)
end

-- Premier onglet disponible (Réglages si tous les modules sont coupés).
local function firstAvailable()
  for _, t in ipairs(TABS) do
    if available(t) then return t end
  end
end

local function frameOf(tab)
  return tab.frame and _G[tab.frame]
end

local function updateTabs()
  if not bar then return end
  for _, b in ipairs(bar.buttons) do
    local active = b.tab.key == current
    b.text:SetText((active and "|cffffd100" or WHITE) .. b.tab.label .. "|r")
    if b.bg.SetColorTexture then
      if active then b.bg:SetColorTexture(0.25, 0.2, 0.45, 0.95) else b.bg:SetColorTexture(0.08, 0.09, 0.16, 0.95) end
    end
  end
end

local function createBar()
  bar = CreateFrame("Frame", "WowPlannerTabs", UIParent)
  bar:SetSize(10, 26)
  bar:SetFrameStrata("HIGH")
  bar.buttons = {}
  for _, t in ipairs(TABS) do
    local b = CreateFrame("Button", nil, bar, BackdropTemplateMixin and "BackdropTemplate" or nil)
    b.width = t.key == "hdv" and 130 or (18 + 7 * #t.label)
    b:SetSize(b.width, 24)
    b.bg = b:CreateTexture(nil, "BACKGROUND")
    b.bg:SetAllPoints(b)
    if b.SetBackdrop then
      b:SetBackdrop({ edgeFile = "Interface\\Tooltips\\UI-Tooltip-Border", edgeSize = 10,
        insets = { left = 2, right = 2, top = 2, bottom = 2 } })
      b:SetBackdropBorderColor(0.5, 0.45, 0.7, 1)
    end
    b.text = b:CreateFontString(nil, "OVERLAY", "GameFontNormalSmall")
    b.text:SetPoint("CENTER", b, "CENTER", 0, 0)
    b:SetHighlightTexture("Interface\\QuestFrame\\UI-QuestTitleHighlight", "ADD")
    b.tab = t
    b:SetScript("OnClick", function() ns.openHub(t.key) end)
    bar.buttons[#bar.buttons + 1] = b
  end
  bar:Hide()
end

-- Place les onglets des modules actifs, côte à côte ; ceux des modules coupés sont masqués.
local function layoutBar()
  local x = 0
  for _, b in ipairs(bar.buttons) do
    if available(b.tab) then
      b:ClearAllPoints()
      b:SetPoint("TOPLEFT", bar, "TOPLEFT", x, 0)
      b:Show()
      x = x + b.width + 2
    else
      b:Hide()
    end
  end
  bar:SetWidth(math.max(x, 10))
end

-- Colle les onglets sous la fenêtre de l'onglet `key` (déjà ouverte) et ferme les autres fenêtres de l'addon.
local function attach(key)
  local tab = byKey[key]
  local f = tab and frameOf(tab)
  if not (f and f:IsShown()) then return end
  if not bar then createBar() end
  layoutBar()
  for _, other in ipairs(TABS) do
    local o = frameOf(other)
    if other ~= tab and o and o:IsShown() then o:Hide() end
  end
  current = key
  settings().hubTab = key
  bar:SetParent(f)
  bar:ClearAllPoints()
  bar:SetPoint("TOPLEFT", f, "BOTTOMLEFT", 14, 4)
  if bar.SetFrameLevel and f.GetFrameLevel then bar:SetFrameLevel((f:GetFrameLevel() or 0) + 5) end
  bar:Show()
  updateTabs()
end

-- Ouvre l'onglet `key` (ou le dernier utilisé) à la place de la fenêtre déjà ouverte, au même endroit.
function ns.openHub(key)
  if key and byKey[key] and not available(byKey[key]) then return ns.moduleOff(byKey[key].module) end
  key = key or settings().hubTab or "quetes"
  local tab = byKey[key] or byKey.quetes
  if not available(tab) then tab = firstAvailable() end
  if tab.action then
    tab.action()
    return
  end
  local previous = current and byKey[current] and frameOf(byKey[current])
  local left, top
  if previous and previous:IsShown() and previous.GetLeft then left, top = previous:GetLeft(), previous:GetTop() end
  local f = frameOf(tab) or (tab.create and tab.create())
  if not (f and f:IsShown()) then
    if tab.toggle and ns[tab.toggle] then
      ns[tab.toggle]()
    elseif f then
      f:Show()
    end
  end
  f = frameOf(tab)
  if f and left and top and previous ~= f then
    f:ClearAllPoints()
    f:SetPoint("TOPLEFT", UIParent, "BOTTOMLEFT", left, top)
  end
  attach(tab.key)
end

-- /wp, bouton de la minimap : ouvre la fenêtre principale, ou la ferme si elle est déjà ouverte.
function ns.toggleHub()
  local f = current and byKey[current] and frameOf(byKey[current])
  if f and f:IsShown() then f:Hide() else ns.openHub() end
end

-- La fenêtre de l'onglet `key` se ferme d'elle-même (l'HdV du jeu reprend son panneau).
function ns.hideHubWindow(key)
  local f = byKey[key] and frameOf(byKey[key])
  if f and f:IsShown() then f:Hide() end
end

-- Les commandes directes (/wp metiers, bouton de la fenêtre de métier…) passent par les onglets elles aussi.
for _, t in ipairs(TABS) do
  if t.toggle and ns[t.toggle] then
    local original = ns[t.toggle]
    ns[t.toggle] = function(...)
      local previous = current and byKey[current] and frameOf(byKey[current])
      local left, top
      if previous and previous:IsShown() and previous ~= frameOf(t) and previous.GetLeft then
        left, top = previous:GetLeft(), previous:GetTop()
      end
      original(...)
      local f = frameOf(t)
      if f and f:IsShown() then
        if left and top then
          f:ClearAllPoints()
          f:SetPoint("TOPLEFT", UIParent, "BOTTOMLEFT", left, top)
        end
        attach(t.key)
      end
    end
  end
end
