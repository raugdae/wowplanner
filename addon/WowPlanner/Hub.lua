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

-- Récolte : points notés, réglages d'affichage et ressources de la zone actuelle.
local gather = {}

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
  local lines = { "|cffffd100Dans cette zone" .. (s.zone and (" (" .. s.zone .. ")") or "") .. "|r" }
  for i, r in ipairs(s.here) do
    if i > 14 then lines[#lines + 1] = GREY .. "…|r" break end
    lines[#lines + 1] = WHITE .. r[1] .. "|r " .. GREY .. "(" .. kinds.kinds[r[2]].label:lower() .. ")|r  × " .. r[3]
  end
  if #s.here == 0 then lines[#lines + 1] = GREY .. "Aucun point connu ici pour l'instant.|r" end
  gather.zone:SetText(table.concat(lines, "\n"))
end
ns.refreshGatherWindow = refreshGather

local function gatherWindow()
  if windows.recolte then return windows.recolte end
  local w = newWindow("WowPlannerGatherWindow", "Récolte")
  windows.recolte = w
  gather.summary = w:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
  gather.summary:SetPoint("TOPLEFT", w, "TOPLEFT", 20, -50)
  gather.summary:SetWidth(SMALL_W - 40)
  gather.summary:SetJustifyH("LEFT")
  gather.boxes = {}
  local options = { { "map", "Carte du monde" }, { "minimap", "Minimap" }, { "guild", "Points de la guilde" } }
  for _, kind in ipairs(ns.gatherKinds and ns.gatherKinds.order or {}) do
    options[#options + 1] = { kind, ns.gatherKinds.kinds[kind].label }
  end
  for i, o in ipairs(options) do
    local box = CreateFrame("CheckButton", nil, w, "UICheckButtonTemplate")
    box:SetSize(24, 24)
    box:SetPoint("TOPLEFT", w, "TOPLEFT", 18 + ((i - 1) % 2) * 150, -86 - math.floor((i - 1) / 2) * 24)
    local caption = box:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
    caption:SetPoint("LEFT", box, "RIGHT", 2, 1)
    caption:SetText(o[2])
    box:SetScript("OnClick", function(self)
      ns.setGatherOption(o[1], self:GetChecked() and true or false)
      refreshGather()
    end)
    gather.boxes[o[1]] = box
  end
  gather.zone = w:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
  gather.zone:SetPoint("TOPLEFT", w, "TOPLEFT", 20, -170)
  gather.zone:SetWidth(SMALL_W - 40)
  gather.zone:SetJustifyH("LEFT")
  local foot = w:CreateFontString(nil, "OVERLAY", "GameFontDisableSmall")
  foot:SetPoint("BOTTOMLEFT", w, "BOTTOMLEFT", 20, 16)
  foot:SetWidth(SMALL_W - 40)
  foot:SetJustifyH("LEFT")
  foot:SetText("Carte de tous les points et recherche par ressource : page Récolte du site (wow.raug-info.ch/recolte).")
  w:SetScript("OnShow", refreshGather)
  w:RegisterEvent("ZONE_CHANGED_NEW_AREA")
  w:SetScript("OnEvent", refreshGather)
  return w
end

-- ------------------------------------------------------------------ onglets

local TABS = {
  { key = "quetes", label = "Quêtes", frame = "WowPlannerJournal", toggle = "toggleQuests" },
  { key = "metiers", label = "Métiers", frame = "WowPlannerTrade", toggle = "toggleTrade" },
  { key = "commerce", label = "Commerce", frame = "WowPlannerCommerce", toggle = "toggleCommerce" },
  { key = "hdv", label = "Hôtel des ventes", frame = "WowPlannerAuctionWindow", create = auctionWindow },
  { key = "recolte", label = "Récolte", frame = "WowPlannerGatherWindow", create = gatherWindow },
  { key = "reglages", label = "Réglages", action = function() if ns.openSettings then ns.openSettings() end end },
}
local byKey = {}
for _, t in ipairs(TABS) do byKey[t.key] = t end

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
  local x = 0
  for _, t in ipairs(TABS) do
    local b = CreateFrame("Button", nil, bar, BackdropTemplateMixin and "BackdropTemplate" or nil)
    local width = 18 + 7 * #t.label
    if t.key == "hdv" then width = 130 end
    b:SetSize(width, 24)
    b:SetPoint("TOPLEFT", bar, "TOPLEFT", x, 0)
    x = x + width + 2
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
  bar:SetWidth(x)
  bar:Hide()
end

-- Colle les onglets sous la fenêtre de l'onglet `key` (déjà ouverte) et ferme les autres fenêtres de l'addon.
local function attach(key)
  local tab = byKey[key]
  local f = tab and frameOf(tab)
  if not (f and f:IsShown()) then return end
  if not bar then createBar() end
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
  key = key or settings().hubTab or "quetes"
  local tab = byKey[key] or byKey.quetes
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
