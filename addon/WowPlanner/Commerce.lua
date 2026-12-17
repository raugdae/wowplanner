-- WoW Planner : réputation Commerce (Administration commerciale d'Azeroth, Transports logistiques Durotar côté Horde).
--
-- Fenêtre « Commerce » (/wp commerce, ou clic droit sur le bouton de la minimap) : les façons les moins chères de
-- monter la réputation aux prix de l'hôtel des ventes (commissions d'artisan, faux reçu sur une caisse vide,
-- commissions scellées), et ce que coûte une Faveur marchande avec chaque caisse détournée. Infobulles : réputation et
-- coût sur les commissions et les caisses. Calculs faits par le site (Data.lua, bloc « commerce », voir commerce.py).
--
-- Relevé : l'objet exact et la quantité demandés par une commission (la quête ne les donne pas au site), notés quand
-- on prend la commission ou qu'on la rend, puis envoyés par le client avec la chasse au trésor (WowPlannerDB.hunt).

local _, ns = ...
ns = ns or {}

local PATH = "Interface\\AddOns\\WowPlanner\\"
local WIDTH, HEIGHT, LINE = 640, 500, 18
local GOLD, GREY, WHITE, GREEN = "|cffffd100", "|cff9a9a9a", "|cffffffff", "|cff7fff7f"
local RANKS = { [0] = "Apprenti", "Compagnon", "Expert", "Artisan" }
local RANK_COLORS = { [0] = "|cffbbbbbb", "|cff4fb34f", "|cff4a9dff", "|cffb56bff" }
local RECEIPT, RECEIPT_REP, RECEIPT_FAVOR = 262902, 50, 15
local WRIT_PREFIX = "Commission d’artisan"
local HELP = {
  "Réputation Commerce",
  "Les façons les moins chères de monter la réputation, aux prix de l'hôtel des ventes : la plus rentable en haut "
    .. "(le moins d'or par point de réputation). À droite, ce que coûte une commission (commission + objet demandé).",
  "|cffffd100Commissions|r : prends-la à l'HdV, apporte l'objet demandé au client (une fois par jour chacune). "
    .. "« fab. » : l'objet coûte moins cher fabriqué par la guilde.",
  "|cffffd100Faux reçu|r (Amical, 15 Faveurs) : posé sur une caisse vide, 50 de réputation, sans limite.",
  "|cffffd100Caisses|r : remplies, elles donnent des Faveurs marchandes (pas de réputation).",
  "Clic : chercher l'objet à l'hôtel des ventes (s'il est ouvert). Maj-clic : lien dans le chat.",
}

local window, scroll, content, footer, tabButtons
local rows, used, y = {}, 0, 0
local tab = "rep"

-- ------------------------------------------------------------------ outils

local function data() return WowPlannerData and WowPlannerData.commerce end

local function money(copper)
  copper = math.floor((copper or 0) + 0.5)
  if GetCoinTextureString then return GetCoinTextureString(copper) end
  local g, s, c = math.floor(copper / 10000), math.floor(copper / 100) % 100, copper % 100
  return (g > 0 and g .. "po " or "") .. ((g > 0 or s > 0) and s .. "pa " or "") .. c .. "pc"
end

local function itemName(id)
  local getInfo = (C_Item and C_Item.GetItemInfo) or GetItemInfo
  local ok, name = pcall(function() return (getInfo(id)) end)
  return ok and name or nil
end

local function itemLink(id)
  local getInfo = (C_Item and C_Item.GetItemInfo) or GetItemInfo
  local ok, link = pcall(function() return select(2, getInfo(id)) end)
  return ok and link or nil
end

local function count(id)
  local f = (C_Item and C_Item.GetItemCount) or GetItemCount
  local ok, n = pcall(f, id, true)
  return ok and tonumber(n) or 0
end

local function doneToday(questId)
  if not questId then return false end
  local f = (C_QuestLog and C_QuestLog.IsQuestFlaggedCompleted) or IsQuestFlaggedCompleted
  return f and f(questId) and true or false
end

-- « Commission d’artisan : kilt coloré » → « kilt coloré ».
local function wanted(name)
  return name and name:match("^" .. WRIT_PREFIX .. "%s*:%s*(.+)$")
end

-- ------------------------------------------------------------------ calculs (du site)

-- Toutes les façons d'avoir de la réputation, la moins chère d'abord : {kind, id, rank, rep, total, per (1 000)}.
function ns.commerceOptions()
  local d, list = data(), {}
  if not d then return list end
  for id, w in pairs(d.w or {}) do
    if w[5] and w[2] and w[2] > 0 then
      list[#list + 1] = { kind = "writ", id = id, rank = w[1], rep = w[2], target = w[3], qty = w[4], total = w[5],
        src = w[6], price = w[7], quest = w[8], per = w[5] * 1000 / w[2] }
    end
  end
  if d.rec and d.rec[1] then
    list[#list + 1] = { kind = "receipt", id = RECEIPT, crate = d.rec[2], rep = RECEIPT_REP, total = d.rec[1],
      per = d.rec[1] * 1000 / RECEIPT_REP }
  end
  for id, s in pairs(d.s or {}) do
    if s[3] and s[2] and s[2] > 0 then
      list[#list + 1] = { kind = "sealed", id = id, rank = s[1], rep = s[2], total = s[3], per = s[3] * 1000 / s[2] }
    end
  end
  table.sort(list, function(a, b) return a.per < b.per or (a.per == b.per and a.id < b.id) end)
  return list
end

-- Caisses, la Faveur la moins chère d'abord : {id, favor, total, item, qty, per (1 Faveur)}.
function ns.commerceCrates()
  local d, list = data(), {}
  if not d then return list end
  for id, c in pairs(d.c or {}) do
    list[#list + 1] = { id = id, favor = c[1], total = c[2], item = c[3], qty = c[4], per = c[2] and c[2] / c[1] }
  end
  table.sort(list, function(a, b)
    if (a.per == nil) ~= (b.per == nil) then return a.per ~= nil end
    return (a.per or 0) < (b.per or 0) or ((a.per or 0) == (b.per or 0) and a.id < b.id)
  end)
  return list
end

-- ------------------------------------------------------------------ infobulles

local function line(tooltip, left, right)
  tooltip:AddDoubleLine(left, right, 1, 1, 1, 1, 1, 1)
end

-- Lignes ajoutées sous les prix de l'HdV (appelé par WowPlanner.lua pour chaque objet survolé).
function ns.commerceLines(tooltip, id)
  local d = data()
  if not d then return end
  local w, c, s = d.w and d.w[id], d.c and d.c[id], d.s and d.s[id]
  local tag = "|TInterface\\AddOns\\WowPlanner\\logo:0|t |cff9d8cffCommerce|r"
  if w then
    local need = w[3] and (itemName(w[3]) or ("objet " .. w[3])) or "?"
    line(tooltip, tag, (RANK_COLORS[w[1]] or WHITE) .. (RANKS[w[1]] or "?") .. "|r · " .. w[2] .. " de réputation")
    line(tooltip, "Demande", (w[4] or 1) .. " × " .. need .. (w[6] == "f" and " (fab.)" or ""))
    if w[5] then
      line(tooltip, "Coût de la commission", money(w[5]))
      if w[7] then line(tooltip, "dont la commission à l'HdV", money(w[7])) end
    end
    if doneToday(w[8]) then tooltip:AddLine("Déjà rendue aujourd'hui", 1, 0.5, 0.5) end
  elseif c then
    line(tooltip, tag, c[1] .. " Faveurs marchandes")
    if c[3] then line(tooltip, "Lot le moins cher", (c[4] or "?") .. " × " .. (itemName(c[3]) or ("objet " .. c[3]))) end
    if c[2] then line(tooltip, "Caisse + lot", money(c[2]) .. " (" .. money(c[2] / c[1]) .. " la Faveur)") end
    if d.rec and d.rec[1] then
      tooltip:AddLine("Vide + faux reçu (Amical) : " .. RECEIPT_REP .. " de réputation", 0.8, 0.8, 0.8)
    end
  elseif s then
    line(tooltip, tag, (RANK_COLORS[s[1]] or WHITE) .. (RANKS[s[1]] or "?") .. "|r · " .. s[2] .. " de réputation")
    if s[3] then line(tooltip, "Coût moyen (au hasard)", money(s[3])) end
  elseif id == RECEIPT and d.rec and d.rec[1] then
    line(tooltip, tag, RECEIPT_REP .. " de réputation avec une caisse vide")
    line(tooltip, "Caisse + " .. RECEIPT_FAVOR .. " Faveurs", money(d.rec[1]))
  end
end

-- ------------------------------------------------------------------ relevé des commissions

local function record(questId, need)
  local hunt = ns.hunt and ns.hunt()
  if not (hunt and questId and questId > 0 and need) then return end
  hunt.quests[questId] = hunt.quests[questId] or {}
  local q = hunt.quests[questId]
  q.need, q.at = { need }, time()
  q.by = q.by or UnitName("player")
end

local function isWrit(questId, title)
  local d = data()
  if d and questId then
    for _, w in pairs(d.w or {}) do
      if w[8] == questId then return true end
    end
  end
  return wanted(title) ~= nil
end

-- Fenêtre de remise (QUEST_PROGRESS) : objet exact (lien) et quantité.
local function onProgress()
  local questId = GetQuestID and GetQuestID()
  if not (questId and GetNumQuestItems and isWrit(questId, GetTitleText and GetTitleText())) then return end
  if GetNumQuestItems() ~= 1 then return end
  local name, _, qty = GetQuestItemInfo("required", 1)
  local link = GetQuestItemLink and GetQuestItemLink("required", 1)
  local id = link and tonumber(link:match("item:(%d+)"))
  if (id or name) and qty then record(questId, { item = id, name = name, qty = qty }) end
end

-- Journal de quêtes : « Kilt coloré : 0/2 » (nom et quantité, sans lien).
local function onQuestLog()
  if not (C_QuestLog and C_QuestLog.GetQuestObjectives and GetNumQuestLogEntries and GetQuestLogTitle) then return end
  local hunt = ns.hunt and ns.hunt()
  for i = 1, GetNumQuestLogEntries() do
    local title, _, _, header, _, _, _, questId = GetQuestLogTitle(i)
    if not header and questId and isWrit(questId, title) and not (hunt and hunt.quests[questId]
        and hunt.quests[questId].need) then
      local objectives = C_QuestLog.GetQuestObjectives(questId) or {}
      local o = objectives[1]
      if #objectives == 1 and o and o.type == "item" and o.numRequired then
        local name = o.text and o.text:match("^(.-)%s*:%s*%d+%s*/%s*%d+")
        if name then record(questId, { name = name, qty = o.numRequired }) end
      end
    end
  end
end

-- ------------------------------------------------------------------ fenêtre

local function setColor(texture, r, g, b, a)
  if texture.SetColorTexture then texture:SetColorTexture(r, g, b, a) else texture:SetTexture(r, g, b, a) end
end

local function searchAuction(id)
  if ns.searchAuction then return ns.searchAuction(id) end  -- Auction.lua : interface actuelle et ancienne
  local name = itemName(id)
  if not name then return false end
  if BrowseName and AuctionFrame and AuctionFrame:IsShown() then
    BrowseName:SetText(name)
    if AuctionFrameBrowse_Search then pcall(AuctionFrameBrowse_Search) end
    return true
  end
  return false
end

local function row(text, right, opts)
  opts = opts or {}
  used = used + 1
  local r = rows[used]
  if not r then
    r = CreateFrame("Button", nil, content)
    r:SetHeight(LINE)
    r.bg = r:CreateTexture(nil, "BACKGROUND")
    r.bg:SetAllPoints(r)
    r.text = r:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
    r.text:SetPoint("LEFT", r, "LEFT", 8, 0)
    r.text:SetJustifyH("LEFT")
    r.right = r:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
    r.right:SetPoint("RIGHT", r, "RIGHT", -8, 0)
    r.right:SetJustifyH("RIGHT")
    r:SetHighlightTexture("Interface\\QuestFrame\\UI-QuestTitleHighlight", "ADD")
    r:SetScript("OnClick", function(self)
      if not self.item then return end
      if IsModifiedClick and IsModifiedClick("CHATLINK") and ChatEdit_InsertLink then
        ChatEdit_InsertLink(itemLink(self.item) or itemName(self.item) or "")
      elseif not searchAuction(self.item) then
        ns.say("ouvre l'hôtel des ventes pour y chercher « " .. (itemName(self.item) or self.item) .. " ».")
      end
    end)
    r:SetScript("OnEnter", function(self)
      if not self.item then return end
      GameTooltip:SetOwner(self, "ANCHOR_RIGHT")
      GameTooltip:SetHyperlink("item:" .. self.item)
      GameTooltip:Show()
    end)
    r:SetScript("OnLeave", function() GameTooltip:Hide() end)
    rows[used] = r
  end
  r:ClearAllPoints()
  r:SetPoint("TOPLEFT", content, "TOPLEFT", 0, -y)
  r:SetPoint("RIGHT", content, "RIGHT", 0, 0)
  r.text:SetText(text)
  r.right:SetText(right or "")
  r.item = opts.item
  setColor(r.bg, 1, 0.82, 0, opts.header and 0.12 or (used % 2 == 0 and 0.04 or 0))
  if r.EnableMouse then r:EnableMouse(opts.item ~= nil) end
  r:Show()
  y = y + (opts.height or LINE)
  return r
end

local function writLabel(o)
  local name = itemName(o.id)
  local short = wanted(name) or name or ("commission " .. o.id)
  return short
end

local function renderRep()
  local list = ns.commerceOptions()
  if #list == 0 then
    row(GREY .. "Pas encore de données : lance le client WoW Planner (le site doit avoir lu les commissions), puis "
      .. "/wp maj.|r")
    return
  end
  row(GOLD .. "Les plus rentables d'abord (le moins d'or par point de réputation)|r", GOLD .. "coût|r",
    { header = true, height = 22 })
  for n, o in ipairs(list) do
    if n > 60 then break end
    local rank = (RANK_COLORS[o.rank] or WHITE) .. (RANKS[o.rank] or "") .. "|r"
    local text, item
    if o.kind == "writ" then
      local mine = count(o.id) > 0 and (GREEN .. " (dans tes sacs)|r") or ""
      local done = doneToday(o.quest) and (GREY .. " · rendue aujourd'hui|r") or ""
      local fab = o.src == "f" and (GREY .. " · fab.|r") or ""
      text = "|TInterface\\Icons\\INV_Scroll_03:14|t " .. WHITE .. writLabel(o) .. "|r " .. rank .. GREY .. " · "
        .. o.rep .. " réput. · " .. (o.qty or 1) .. " objet(s)|r" .. fab .. mine .. done
      item = o.id
    elseif o.kind == "receipt" then
      text = "|TInterface\\Icons\\INV_Misc_Note_01:14|t " .. WHITE .. "Faux reçu + caisse vide|r" .. GREY .. " · "
        .. RECEIPT_REP .. " réput. · Amical, sans limite (" .. (itemName(o.crate) or "caisse") .. ")|r"
      item = o.crate
    else
      text = "|TInterface\\Icons\\INV_Letter_15:14|t " .. WHITE .. "Commission scellée|r " .. rank .. GREY
        .. " · " .. o.rep .. " réput. · en moyenne|r"
      item = o.id
    end
    row(text, money(o.total), { item = item })  -- une commission (ou un reçu), pas 1 000 de réputation
  end
end

local function renderCrates()
  local list = ns.commerceCrates()
  if #list == 0 then
    row(GREY .. "Pas encore de données : lance le client WoW Planner, puis /wp maj.|r")
    return
  end
  local d = data()
  if d.fav then
    row(GOLD .. "Une Faveur marchande revient à " .. money(d.fav) .. "|r", GOLD .. "par Faveur|r",
      { header = true, height = 22 })
  end
  for _, c in ipairs(list) do
    local name = itemName(c.id) or ("caisse " .. c.id)
    name = name:gsub("^Caisse détournée%s*:%s*", "")
    local lot = c.item and (GREY .. " · " .. (c.qty or "?") .. " × " .. (itemName(c.item) or ("objet " .. c.item))
      .. " · " .. c.favor .. " Faveurs|r") or (GREY .. " · lot pas en vente|r")
    row("|TInterface\\Icons\\INV_Crate_02:14|t " .. WHITE .. name .. "|r" .. lot, c.per and money(c.per) or GREY .. "—|r",
      { item = c.id })
  end
end

local function render()
  if not window then return end
  used, y = 0, 0
  if tab == "crates" then renderCrates() else renderRep() end
  for i = used + 1, #rows do rows[i]:Hide() end
  content:SetHeight(math.max(y, 1))
  for key, b in pairs(tabButtons) do
    b.text:SetText((key == tab and GOLD or WHITE) .. b.label .. "|r")
    setColor(b.bg, 1, 0.82, 0, key == tab and 0.18 or 0.05)
  end
  local ts = WowPlannerData and WowPlannerData.ts
  footer:SetText(ts and ("Prix de l'HdV du " .. date("%d/%m à %H:%M", ts) .. " · détails sur wow.raug-info.ch/commerce")
    or "Pas encore de prix : lance le client WoW Planner.")
end

local function createWindow()
  window = CreateFrame("Frame", "WowPlannerCommerce", UIParent, BackdropTemplateMixin and "BackdropTemplate" or nil)
  window:SetSize(WIDTH, HEIGHT)
  window:SetPoint("CENTER")
  window:SetFrameStrata("HIGH")
  window:SetToplevel(true)
  window:SetMovable(true)
  window:SetClampedToScreen(true)
  window:EnableMouse(true)
  window:RegisterForDrag("LeftButton")
  window:SetScript("OnDragStart", window.StartMoving)
  window:SetScript("OnDragStop", window.StopMovingOrSizing)
  if window.SetBackdrop then
    window:SetBackdrop({
      bgFile = "Interface\\Tooltips\\UI-Tooltip-Background", edgeFile = "Interface\\DialogFrame\\UI-DialogBox-Border",
      tile = true, tileSize = 16, edgeSize = 32, insets = { left = 8, right = 8, top = 8, bottom = 8 },
    })
    window:SetBackdropColor(0.05, 0.06, 0.12, 0.97)
  end
  if UISpecialFrames then tinsert(UISpecialFrames, "WowPlannerCommerce") end

  local logo = window:CreateTexture(nil, "ARTWORK")
  logo:SetSize(26, 26)
  logo:SetPoint("TOPLEFT", window, "TOPLEFT", 18, -14)
  logo:SetTexture(PATH .. "logo")
  local head = window:CreateFontString(nil, "OVERLAY", "GameFontNormalLarge")
  head:SetPoint("LEFT", logo, "RIGHT", 8, 0)
  head:SetText("|cffac7fd9WoW|r |cff7fc0e3Planner|r  " .. WHITE .. "· Réputation Commerce|r")
  local close = CreateFrame("Button", nil, window, "UIPanelCloseButton")
  close:SetPoint("TOPRIGHT", window, "TOPRIGHT", -6, -6)
  local help = CreateFrame("Button", nil, window)
  help:SetSize(20, 20)
  help:SetPoint("RIGHT", close, "LEFT", -4, 0)
  local helpIcon = help:CreateTexture(nil, "ARTWORK")
  helpIcon:SetAllPoints(help)
  helpIcon:SetTexture("Interface\\FriendsFrame\\InformationIcon")
  help:SetScript("OnEnter", function(self)
    GameTooltip:SetOwner(self, "ANCHOR_RIGHT")
    for n, text in ipairs(HELP) do
      if n == 1 then GameTooltip:SetText(text, 1, 0.82, 0) else GameTooltip:AddLine(text, 1, 1, 1, true) end
    end
    GameTooltip:Show()
  end)
  help:SetScript("OnLeave", function() GameTooltip:Hide() end)

  tabButtons = {}
  for i, t in ipairs({ { key = "rep", label = "Réputation" }, { key = "crates", label = "Caisses et Faveurs" } }) do
    local b = CreateFrame("Button", nil, window)
    b:SetSize(150, 24)
    b:SetPoint("TOPLEFT", window, "TOPLEFT", 18 + (i - 1) * 154, -48)
    b.bg = b:CreateTexture(nil, "BACKGROUND")
    b.bg:SetAllPoints(b)
    b.text = b:CreateFontString(nil, "OVERLAY", "GameFontNormal")
    b.text:SetPoint("CENTER", b, "CENTER", 0, 0)
    b.label = t.label
    b:SetHighlightTexture("Interface\\QuestFrame\\UI-QuestTitleHighlight", "ADD")
    b:SetScript("OnClick", function() tab = t.key; render() end)
    tabButtons[t.key] = b
  end

  scroll = CreateFrame("ScrollFrame", "WowPlannerCommerceScroll", window, "UIPanelScrollFrameTemplate")
  scroll:SetPoint("TOPLEFT", window, "TOPLEFT", 16, -78)
  scroll:SetPoint("BOTTOMRIGHT", window, "BOTTOMRIGHT", -36, 34)
  content = CreateFrame("Frame", nil, scroll)
  content:SetSize(WIDTH - 60, 1)
  scroll:SetScrollChild(content)
  footer = window:CreateFontString(nil, "OVERLAY", "GameFontDisableSmall")
  footer:SetPoint("BOTTOMLEFT", window, "BOTTOMLEFT", 18, 14)

  window:SetScript("OnShow", render)
  local pending
  window:RegisterEvent("GET_ITEM_INFO_RECEIVED")  -- noms des objets arrivés du serveur
  window:SetScript("OnEvent", function()
    if pending or not window:IsShown() then return end
    pending = true
    if C_Timer and C_Timer.After then
      C_Timer.After(0.5, function() pending = false; render() end)
    else
      pending = false
      render()
    end
  end)
  window:Hide()
end

function ns.toggleCommerce()
  if not ns.on("commerce") then return ns.moduleOff("commerce") end
  if not window then createWindow() end
  if window:IsShown() then window:Hide() else window:Show(); render() end
end

-- ------------------------------------------------------------------ événements

local events = CreateFrame("Frame")
events:RegisterEvent("QUEST_PROGRESS")
events:RegisterEvent("QUEST_ACCEPTED")
events:SetScript("OnEvent", function(_, event)
  if not ns.on("commerce") then return end
  if event == "QUEST_PROGRESS" then
    pcall(onProgress)
  elseif C_Timer and C_Timer.After then  -- objectifs de la quête remplis un instant après l'acceptation
    C_Timer.After(1, function() pcall(onQuestLog) end)
  else
    pcall(onQuestLog)
  end
end)
