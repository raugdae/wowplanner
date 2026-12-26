-- WoW Planner : à l'hôtel des ventes (interface du jeu actuel, C_AuctionHouse).
--
-- Panneau collé à droite de la fenêtre de l'HdV (/wp hdv pour le masquer ou le remettre) :
-- - relevé complet de l'HdV (C_AuctionHouse.ReplicateItems : une fois toutes les 15 minutes, règle du jeu), gardé
--   dans WowPlannerDB.scans (hôtel → {ts, char, data = "objet:prix:quantité,…", names = "objet\tnom\tqualité\n…"})
--   puis envoyé au site par le client : plus récent que le relevé du site, il donne le prix le plus bas à toute la
--   guilde ; les noms complètent le catalogue du site (objets que l'API de Blizzard ne nomme pas). Jamais le vendeur ;
-- - l'objet cherché ou mis en vente : le moins cher maintenant, un prix de vente conseillé, les prix du site
--   (Alliance, Baie-du-Butin, ventes estimées) et ceux du dernier relevé fait en jeu ;
-- - listes d'achat : objets demandés par les commissions Commerce, écarts avec l'autre HdV (Data.lua, bloc « gaps »),
--   courses (composants ajoutés depuis la fenêtre Métiers, WowPlannerDB.shopping : objet → quantité) ; clic :
--   recherche à l'HdV.
-- Infobulles : une ligne « relevé en jeu » quand ce relevé est plus récent que les prix du site.

local _, ns = ...
ns = ns or {}

local PATH = "Interface\\AddOns\\WowPlanner\\"
local GREY, GOLD, WHITE, GREEN, RED = "|cff9a9a9a", "|cffffd100", "|cffffffff", "|cff7fff7f", "|cffff8080"
local COLOR = "|cff9d8cff"
local WIDTH, LINE, ITEM_LINES, LIST_ROWS = 280, 16, 9, 14
local COOLDOWN = 15 * 60  -- un relevé complet toutes les 15 minutes au plus (règle du jeu)
local TIMEOUT = 90  -- sans réponse du serveur au-delà : relevé abandonné
local CHUNK = 2000  -- annonces lues par image : le jeu ne gèle pas pendant la lecture
local LOW_WARNING = 0.7  -- prix conseillé sous 70 % du médian du site : prévenir
-- Hôtels neutres (cartel Gentepression : un seul HdV pour les trois villes, appelé « Baie-du-Butin » sur le site).
local NEUTRAL_ZONES = { ["Baie-du-Butin"] = true, ["Booty Bay"] = true, ["Gadgetzan"] = true,
  ["Long-guet"] = true, ["Everlook"] = true }
local HOUSE_NAMES = { alliance = "Alliance", horde = "Horde", neutral = "Baie-du-Butin" }

local panel, scan, current, listTab = nil, nil, nil, "writs"
local refresh  -- défini plus bas
local cache = {}  -- hôtel → {ts, items = {[objet] = {prix, quantité}}}, lu une fois depuis WowPlannerDB.scans

-- ------------------------------------------------------------------ outils

local function say(text) if ns.say then ns.say(text) end end

local function money(copper)
  copper = math.floor((copper or 0) + 0.5)
  if GetCoinTextureString then return GetCoinTextureString(copper) end
  local g, s, c = math.floor(copper / 10000), math.floor(copper / 100) % 100, copper % 100
  return (g > 0 and g .. "po " or "") .. ((g > 0 or s > 0) and s .. "pa " or "") .. c .. "pc"
end

local function itemId(link)
  return type(link) == "string" and tonumber(link:match("item:(%d+)")) or nil
end

local function itemInfo(id)
  local getInfo = (C_Item and C_Item.GetItemInfo) or GetItemInfo
  local ok, name, link, _, _, _, _, _, _, _, _, sell = pcall(getInfo, id)
  if not ok then return nil end
  if not name and C_Item and C_Item.RequestLoadItemDataByID then pcall(C_Item.RequestLoadItemDataByID, id) end
  return name, link, tonumber(sell)
end

local function ago(ts)
  local minutes = math.max(0, math.floor((time() - ts) / 60))
  if minutes < 60 then return minutes .. " min" end
  return math.floor(minutes / 60) .. " h " .. string.format("%02d", minutes % 60)
end

local function setColor(texture, r, g, b, a)
  if texture.SetColorTexture then texture:SetColorTexture(r, g, b, a) else texture:SetTexture(r, g, b, a) end
end

local function currentHouse()
  for _, f in ipairs({ GetMinimapZoneText or false, GetSubZoneText or false, GetZoneText or false,
    GetRealZoneText or false }) do
    if f then
      local ok, zone = pcall(f)
      if ok and zone and NEUTRAL_ZONES[zone] then return "neutral" end
    end
  end
  local faction = UnitFactionGroup and UnitFactionGroup("player")
  return faction == "Horde" and "horde" or "alliance"
end

-- Dernier relevé fait en jeu pour un hôtel : (table des objets, entrée de WowPlannerDB.scans) ou nil.
local function scanned(house)
  local saved = WowPlannerDB and WowPlannerDB.scans and WowPlannerDB.scans[house]
  if type(saved) ~= "table" or type(saved.data) ~= "string" then return nil end
  local c = cache[house]
  if not c or c.ts ~= saved.ts then
    c = { ts = saved.ts, items = {} }
    for id, price, qty in saved.data:gmatch("(%d+):(%d+):(%d+)") do
      c.items[tonumber(id)] = { tonumber(price), tonumber(qty) }
    end
    cache[house] = c
  end
  return c.items, saved
end
ns.auctionScanned = scanned

-- Prix d'achat d'un objet à l'unité : (prix, source) ou nil. Marchand pour les composants qu'ils vendent (Data.lua,
-- bloc « vendor »), sinon le plus bas de l'HdV : relevé fait en jeu s'il est plus récent que les prix du site.
function ns.unitPrice(id)
  local d = WowPlannerData
  local vendor = d and d.vendor and d.vendor[id]
  if vendor then return vendor, "marchand" end
  local items, saved = scanned("alliance")
  if items and items[id] and (saved.ts or 0) > (d and d.ts or 0) then return items[id][1], "relevé" end
  local p = d and d.items and d.items[id]
  if p and p[1] and p[1] > 0 then return p[1], "hdv" end
  return nil
end

-- Courses : objets à acheter, ajoutés par la fenêtre Métiers (quantités cumulées).
function ns.addShopping(id, qty)
  if not WowPlannerDB then return end
  WowPlannerDB.shopping = WowPlannerDB.shopping or {}
  WowPlannerDB.shopping[id] = (WowPlannerDB.shopping[id] or 0) + qty
  if refresh then refresh() end
end

-- Recherche à l'HdV ouvert (interface actuelle, puis l'ancienne) ; false s'il est fermé ou le nom inconnu.
function ns.searchAuction(id, name)
  name = name or (id and itemInfo(id))
  if not name then return false end
  local frame = AuctionHouseFrame
  if frame and frame:IsShown() and frame.SearchBar and frame.SearchBar.SearchBox then
    if frame.SetDisplayMode and AuctionHouseFrameDisplayMode and AuctionHouseFrameDisplayMode.Buy then
      pcall(frame.SetDisplayMode, frame, AuctionHouseFrameDisplayMode.Buy)
    end
    frame.SearchBar.SearchBox:SetText(name)
    local bar = frame.SearchBar
    if bar.StartSearch then
      pcall(bar.StartSearch, bar)
    elseif bar.SearchButton then
      bar.SearchButton:Click()
    end
    return true
  end
  if BrowseName and AuctionFrame and AuctionFrame:IsShown() then
    BrowseName:SetText(name)
    if AuctionFrameBrowse_Search then pcall(AuctionFrameBrowse_Search) end
    return true
  end
  return false
end

-- ------------------------------------------------------------------ relevé complet

local function status(text)
  if panel then panel.status:SetText(text) end
end

local function cooldownLeft()
  local last = WowPlannerDB and WowPlannerDB.lastReplicate or 0
  return math.max(0, last + COOLDOWN - time())
end

local function scanStatus()
  if scan then return end
  local _, saved = scanned(currentHouse())
  local text = saved and ("Dernier relevé ici : il y a " .. ago(saved.ts) .. " (" .. (saved.items or "?") .. " objets).")
    or "Pas encore de relevé de cet HdV."
  local wait = cooldownLeft()
  if wait > 0 then text = text .. "\n" .. GREY .. "Prochain possible dans " .. math.ceil(wait / 60) .. " min.|r" end
  status(text)
end

local function finish()
  local parts, kinds, names = {}, 0, {}
  for id, e in pairs(scan.items) do
    parts[#parts + 1] = id .. ":" .. e[1] .. ":" .. e[2]
    kinds = kinds + 1
  end
  for id, e in pairs(scan.names) do names[#names + 1] = id .. "\t" .. e end
  WowPlannerDB.scans = WowPlannerDB.scans or {}
  WowPlannerDB.scans[scan.house] = { ts = time(), char = UnitName("player"), n = scan.n, items = kinds,
    data = table.concat(parts, ","), names = table.concat(names, "\n") }
  say("relevé de l'HdV (" .. HOUSE_NAMES[scan.house] .. ") : " .. kinds .. " objets, " .. scan.n .. " annonces."
    .. (scan.house == "horde" and "" or " Le client l'envoie au site après un /reload ou à la déconnexion."))
  scan = nil
  if refresh then refresh() end
end

local function replicateEntry(i)
  local info = { C_AuctionHouse.GetReplicateItemInfo(i) }
  local count, buyout, id = info[3], info[10], info[17]
  if not id and C_AuctionHouse.GetReplicateItemLink then id = itemId(C_AuctionHouse.GetReplicateItemLink(i)) end
  return id, count, buyout, info[1], info[4]
end

local function readChunk()
  if not scan then return end
  local last = math.min(scan.i + CHUNK - 1, scan.last)
  for i = scan.i, last do
    local ok, id, count, buyout, name, quality = pcall(replicateEntry, i)
    -- Nom de l'objet (pas encore chargé : vide, lu sur une autre annonce ou au prochain relevé).
    if ok and id and not scan.names[id] and type(name) == "string" and name ~= "" then
      scan.names[id] = name:gsub("[\t\n]", " ") .. "\t" .. (tonumber(quality) or 1)
    end
    -- Prix d'achat immédiat de toute l'annonce : ramené à l'unité. Sans achat immédiat (enchère seule) : ignorée.
    if ok and id and (count or 0) > 0 and (buyout or 0) > 0 then
      local unit = math.floor(buyout / count + 0.5)
      local e = scan.items[id]
      if not e then
        scan.items[id] = { unit, count }
      else
        if unit < e[1] then e[1] = unit end
        e[2] = e[2] + count
      end
    end
  end
  scan.i = last + 1
  if scan.i > scan.last then
    finish()
  else
    status("Lecture… " .. (scan.i - scan.first) .. " / " .. scan.n .. " annonces")
    C_Timer.After(0, readChunk)
  end
end

local function onReplicate()
  if not scan or scan.reading then return end
  scan.reading = true
  local n = C_AuctionHouse.GetNumReplicateItems() or 0
  if n == 0 then
    scan = nil
    status("Le serveur n'a renvoyé aucune annonce.")
    return
  end
  -- Annonces numérotées à partir de 0 sur le jeu actuel ; à partir de 1 si la n° 0 n'existe pas.
  local first = 0
  local ok, probe = pcall(replicateEntry, 0)
  if not ok or not probe then first = 1 end
  scan.n, scan.first, scan.i, scan.last = n, first, first, first + n - 1
  readChunk()
end

function ns.startAuctionScan()
  if scan then return end
  if not (C_AuctionHouse and C_AuctionHouse.ReplicateItems) then
    say("relevé complet impossible avec ce client du jeu.")
    return
  end
  local wait = cooldownLeft()
  if wait > 0 then
    say("le jeu n'autorise un relevé complet que toutes les 15 minutes : encore " .. math.ceil(wait / 60) .. " min.")
    return
  end
  local started = time()
  scan = { house = currentHouse(), items = {}, names = {}, started = started }
  WowPlannerDB.lastReplicate = started
  C_AuctionHouse.ReplicateItems()
  status("Relevé demandé au serveur…")
  if C_Timer and C_Timer.After then
    C_Timer.After(TIMEOUT, function()
      if scan and scan.started == started and not scan.reading then
        scan = nil
        status("Pas de réponse du serveur : réessaie dans 15 minutes.")
      end
    end)
  end
end

-- ------------------------------------------------------------------ objet regardé

-- Moins cher maintenant (hors tes annonces), quantité en vente, ton annonce la moins chère.
local function lowestNow()
  if not current or not C_AuctionHouse then return nil end
  local best, qty, mine
  if current.key and C_AuctionHouse.GetNumItemSearchResults then
    for i = 1, math.min(C_AuctionHouse.GetNumItemSearchResults(current.key) or 0, 100) do
      local r = C_AuctionHouse.GetItemSearchResultInfo(current.key, i)
      if r and (r.buyoutAmount or 0) > 0 then
        qty = (qty or 0) + (r.quantity or 1)
        if r.containsOwnerItem then
          mine = math.min(mine or r.buyoutAmount, r.buyoutAmount)
        elseif not best or r.buyoutAmount < best then
          best = r.buyoutAmount
        end
      end
    end
  elseif C_AuctionHouse.GetNumCommoditySearchResults then
    for i = 1, math.min(C_AuctionHouse.GetNumCommoditySearchResults(current.id) or 0, 100) do
      local r = C_AuctionHouse.GetCommoditySearchResultInfo(current.id, i)
      if r and r.unitPrice then
        qty = (qty or 0) + (r.quantity or 0)
        if r.containsOwnerItem then
          mine = mine or r.unitPrice
        elseif not best then
          best = r.unitPrice  -- résultats rangés du moins cher au plus cher
        end
      end
    end
    if C_AuctionHouse.GetCommoditySearchResultsQuantity then
      qty = C_AuctionHouse.GetCommoditySearchResultsQuantity(current.id) or qty
    end
  end
  return best, qty, mine
end

local function itemLines()
  local out = {}
  if not current then
    out[1] = { GREY .. "Clique sur un objet de l'HdV (ou mets-en un en vente) pour voir ses prix.|r" }
    return out
  end
  local id, house = current.id, currentHouse()
  local name, link, sell = itemInfo(id)
  out[#out + 1] = { link or name or ("objet " .. id) }
  local best, qty, mine = lowestNow()
  local p = WowPlannerData and WowPlannerData.items and WowPlannerData.items[id]
  if best then
    out[#out + 1] = { "Moins cher maintenant", money(best) .. (qty and (GREY .. " (" .. qty .. ")|r") or "") }
  end
  if mine and (not best or mine <= best) then
    out[#out + 1] = { "Conseil", GREEN .. "ton annonce est la moins chère|r" }
  elseif best then
    local advice = math.max(best - 1, 1)
    local warn = p and p[2] and p[2] > 0 and advice < p[2] * LOW_WARNING
    out[#out + 1] = { "Prix de vente conseillé", (warn and RED or GREEN) .. money(advice) .. "|r" }
    if warn then
      out[#out + 1] = { RED .. "Bien sous le prix habituel|r", GREY .. "médian " .. money(p[2]) .. "|r" }
    end
  elseif p and p[2] then
    out[#out + 1] = { "Personne d'autre n'en vend", GREY .. "médian du site " .. money(p[2]) .. "|r" }
  end
  if p then
    local here = house == "neutral" and "Alliance" or "Ici"
    out[#out + 1] = { here .. " (site), plus bas", money(p[1]) }
    if p[4] and p[4] > 0 then
      out[#out + 1] = { (house == "neutral" and "Ici" or "Baie-du-Butin") .. " (site)", money(p[4]) }
    end
    if p[3] and p[3] > 0 then out[#out + 1] = { "Ventes estimées", "~" .. p[3] .. " / jour" } end
  end
  local items, saved = scanned(house)
  if items and items[id] then
    out[#out + 1] = { "Ton relevé (" .. ago(saved.ts) .. ")", money(items[id][1]) .. GREY .. " (" .. items[id][2] .. ")|r" }
  end
  if sell and sell > 0 then out[#out + 1] = { "Marchand", money(sell) } end
  return out
end

-- ------------------------------------------------------------------ listes d'achat

local function doneToday(questId)
  if not questId then return false end
  local f = (C_QuestLog and C_QuestLog.IsQuestFlaggedCompleted) or IsQuestFlaggedCompleted
  return f and f(questId) and true or false
end

-- {texte, droite, objet à chercher, nom à chercher, objet du clic droit}
local function listEntries()
  local out = {}
  if listTab == "writs" then
    for _, o in ipairs(ns.commerceOptions and ns.commerceOptions() or {}) do
      if o.kind == "writ" and o.target and not doneToday(o.quest) then
        local name = itemInfo(o.target)
        out[#out + 1] = { (o.qty or 1) .. " × " .. (name or ("objet " .. o.target)), money(o.total), o.target, name, o.id }
      end
      if #out >= LIST_ROWS then break end
    end
  elseif listTab == "shop" then
    local ids = {}
    for id in pairs(WowPlannerDB and WowPlannerDB.shopping or {}) do ids[#ids + 1] = id end
    table.sort(ids)
    for _, id in ipairs(ids) do
      local qty, name = WowPlannerDB.shopping[id], itemInfo(id)
      local unit = ns.unitPrice(id)
      out[#out + 1] = { qty .. " × " .. (name or ("objet " .. id)), unit and money(unit * qty) or (GREY .. "?|r"),
        id, name, nil, true }
      if #out >= LIST_ROWS then break end
    end
  else
    local house = currentHouse()
    local gaps = WowPlannerData and WowPlannerData.gaps
    local list = gaps and (house == "neutral" and gaps.n or house == "alliance" and gaps.a) or {}
    for _, g in ipairs(list) do
      out[#out + 1] = { g[5] or ("objet " .. g[1]), GREEN .. "+" .. money(g[4]) .. "|r", g[1], g[5] }
      if #out >= LIST_ROWS then break end
    end
  end
  return out
end

local function listTitle()
  if listTab == "writs" then
    return GREY .. "Objets demandés par les commissions (coût d'une commission). Clic droit : la commission.|r"
  elseif listTab == "shop" then
    return GREY .. "Composants ajoutés depuis /wp metiers. Clic : chercher ; clic droit : rayer de la liste.|r"
  end
  local house = currentHouse()
  if house == "horde" then return GREY .. "Pas de comparaison pour l'HdV de la Horde.|r" end
  return GREY .. "À acheter ici, à revendre " .. (house == "neutral" and "à l'Alliance" or "à Baie-du-Butin")
    .. " (gain à l'unité, commission déduite).|r"
end

-- ------------------------------------------------------------------ panneau

refresh = function()
  if not panel or not panel:IsShown() then return end
  scanStatus()
  panel.scanButton:SetEnabled(scan == nil and cooldownLeft() == 0)
  local lines = itemLines()
  for i, l in ipairs(panel.itemLines) do
    local entry = lines[i]
    l.left:SetText(entry and entry[1] or "")
    l.right:SetText(entry and entry[2] or "")
  end
  for key, b in pairs(panel.tabs) do
    b.text:SetText((key == listTab and GOLD or WHITE) .. b.label .. "|r")
    setColor(b.bg, 1, 0.82, 0, key == listTab and 0.18 or 0.05)
  end
  panel.listTitle:SetText(listTitle())
  local entries = listEntries()
  for i, r in ipairs(panel.rows) do
    local e = entries[i]
    r.text:SetText(e and e[1] or "")
    r.right:SetText(e and e[2] or "")
    r.item, r.name, r.alt, r.shop = e and e[3], e and e[4], e and e[5], e and e[6]
    if r.EnableMouse then r:EnableMouse(e ~= nil) end
  end
  if #entries == 0 then panel.rows[1].text:SetText(GREY .. "Rien pour l'instant.|r") end
  local ts = WowPlannerData and WowPlannerData.ts
  panel.footer:SetText(ts and ("Prix du site du " .. date("%d/%m à %H:%M", ts)) or "Pas encore de prix du site.")
end
ns.refreshAuctionPanel = refresh

local function fontString(parent, template)
  local fs = parent:CreateFontString(nil, "OVERLAY", template or "GameFontHighlightSmall")
  fs:SetJustifyH("LEFT")
  return fs
end

-- Place le panneau : à droite de la fenêtre de l'HdV, ou dans la fenêtre « Hôtel des ventes » de WoW Planner (Hub.lua)
-- quand l'HdV est fermé (listes d'achat, courses, dernier relevé).
local function dock(parent, inside)
  panel:SetParent(parent)
  panel:ClearAllPoints()
  if inside then
    panel:SetPoint("TOPLEFT", parent, "TOPLEFT", 10, -10)
    panel:SetPoint("BOTTOMRIGHT", parent, "BOTTOMRIGHT", -10, 10)
  else
    panel:SetWidth(WIDTH)
    panel:SetPoint("TOPLEFT", parent, "TOPRIGHT", 4, 0)
    panel:SetPoint("BOTTOMLEFT", parent, "BOTTOMRIGHT", 4, 0)
  end
  panel.inside = inside
end

local function createPanel(host)
  local parent = host or AuctionHouseFrame or AuctionFrame
  panel = CreateFrame("Frame", "WowPlannerAuctionPanel", parent, BackdropTemplateMixin and "BackdropTemplate" or nil)
  dock(parent, host ~= nil)
  if panel.SetBackdrop then
    panel:SetBackdrop({
      bgFile = "Interface\\Tooltips\\UI-Tooltip-Background", edgeFile = "Interface\\Tooltips\\UI-Tooltip-Border",
      tile = true, tileSize = 16, edgeSize = 16, insets = { left = 4, right = 4, top = 4, bottom = 4 },
    })
    panel:SetBackdropColor(0.05, 0.06, 0.12, 0.95)
  end

  local logo = panel:CreateTexture(nil, "ARTWORK")
  logo:SetSize(20, 20)
  logo:SetPoint("TOPLEFT", panel, "TOPLEFT", 12, -10)
  logo:SetTexture(PATH .. "logo")
  local head = fontString(panel, "GameFontNormal")
  head:SetPoint("LEFT", logo, "RIGHT", 6, 0)
  head:SetText("|cffac7fd9WoW|r |cff7fc0e3Planner|r " .. WHITE .. "· Hôtel des ventes|r")

  panel.scanButton = CreateFrame("Button", nil, panel, "UIPanelButtonTemplate")
  panel.scanButton:SetSize(WIDTH - 24, 22)
  panel.scanButton:SetPoint("TOPLEFT", panel, "TOPLEFT", 12, -36)
  panel.scanButton:SetText("Relever tout l'HdV")
  panel.scanButton:SetScript("OnClick", function() ns.startAuctionScan() end)
  panel.scanButton:SetScript("OnEnter", function(self)
    GameTooltip:SetOwner(self, "ANCHOR_RIGHT")
    GameTooltip:SetText("Relever tout l'HdV", 1, 0.82, 0)
    GameTooltip:AddLine("Lit toutes les annonces d'un coup (le jeu l'autorise une fois toutes les 15 minutes). "
      .. "Les prix servent tout de suite dans tes infobulles, et le client les envoie au site pour toute la guilde.",
      1, 1, 1, true)
    GameTooltip:Show()
  end)
  panel.scanButton:SetScript("OnLeave", function() GameTooltip:Hide() end)
  panel.status = fontString(panel)
  panel.status:SetPoint("TOPLEFT", panel.scanButton, "BOTTOMLEFT", 2, -4)
  panel.status:SetWidth(WIDTH - 28)

  local y = -96
  panel.itemLines = {}
  for i = 1, ITEM_LINES do
    local l = {}
    l.left = fontString(panel, i == 1 and "GameFontNormal" or nil)
    l.left:SetPoint("TOPLEFT", panel, "TOPLEFT", 14, y)
    l.left:SetWidth(i == 1 and WIDTH - 28 or 150)
    l.right = fontString(panel)
    l.right:SetPoint("TOPRIGHT", panel, "TOPRIGHT", -14, y)
    l.right:SetJustifyH("RIGHT")
    panel.itemLines[i] = l
    y = y - (i == 1 and LINE + 4 or LINE)
  end

  y = y - 8
  panel.tabs = {}
  for i, t in ipairs({ { key = "writs", label = "Commissions" }, { key = "gaps", label = "Écarts" },
    { key = "shop", label = "Courses" } }) do
    local b = CreateFrame("Button", nil, panel)
    b:SetSize((WIDTH - 32) / 3, 20)
    b:SetPoint("TOPLEFT", panel, "TOPLEFT", 12 + (i - 1) * ((WIDTH - 32) / 3 + 4), y)
    b.bg = b:CreateTexture(nil, "BACKGROUND")
    b.bg:SetAllPoints(b)
    b.text = fontString(b, "GameFontNormalSmall")
    b.text:SetPoint("CENTER", b, "CENTER", 0, 0)
    b.label = t.label
    b:SetHighlightTexture("Interface\\QuestFrame\\UI-QuestTitleHighlight", "ADD")
    b:SetScript("OnClick", function() listTab = t.key; refresh() end)
    panel.tabs[t.key] = b
  end
  y = y - 24
  panel.listTitle = fontString(panel)
  panel.listTitle:SetPoint("TOPLEFT", panel, "TOPLEFT", 14, y)
  panel.listTitle:SetWidth(WIDTH - 28)
  y = y - 26

  panel.rows = {}
  for i = 1, LIST_ROWS do
    local r = CreateFrame("Button", nil, panel)
    r:SetHeight(LINE)
    r:SetPoint("TOPLEFT", panel, "TOPLEFT", 10, y)
    r:SetPoint("RIGHT", panel, "RIGHT", -10, 0)
    r.bg = r:CreateTexture(nil, "BACKGROUND")
    r.bg:SetAllPoints(r)
    setColor(r.bg, 1, 0.82, 0, i % 2 == 0 and 0.04 or 0)
    r.text = fontString(r)
    r.text:SetPoint("LEFT", r, "LEFT", 4, 0)
    r.text:SetWidth(WIDTH - 110)
    r.right = fontString(r)
    r.right:SetPoint("RIGHT", r, "RIGHT", -4, 0)
    r.right:SetJustifyH("RIGHT")
    r:SetHighlightTexture("Interface\\QuestFrame\\UI-QuestTitleHighlight", "ADD")
    if r.RegisterForClicks then r:RegisterForClicks("LeftButtonUp", "RightButtonUp") end
    r:SetScript("OnClick", function(self, button)
      if button == "RightButton" and self.shop then
        WowPlannerDB.shopping[self.item] = nil
        refresh()
      elseif button == "RightButton" and self.alt then
        ns.searchAuction(self.alt)
      elseif self.item then
        ns.searchAuction(self.item, self.name)
      end
    end)
    r:SetScript("OnEnter", function(self)
      if not self.item then return end
      GameTooltip:SetOwner(self, "ANCHOR_RIGHT")
      GameTooltip:SetHyperlink("item:" .. self.item)
      GameTooltip:Show()
    end)
    r:SetScript("OnLeave", function() GameTooltip:Hide() end)
    panel.rows[i] = r
    y = y - LINE
  end

  panel.footer = fontString(panel, "GameFontDisableSmall")
  panel.footer:SetPoint("BOTTOMLEFT", panel, "BOTTOMLEFT", 14, 10)
  panel:SetScript("OnShow", refresh)
end

-- Fenêtre « Hôtel des ventes » de WoW Planner : le panneau y est montré quand l'HdV du jeu est fermé.
function ns.dockAuctionPanel(host)
  local ah = AuctionHouseFrame or AuctionFrame
  if ah and ah.IsShown and ah:IsShown() then return false end  -- HdV ouvert : le panneau reste à côté
  if not panel then createPanel(host) else dock(host, true) end
  panel:Show()
  refresh()
  return true
end

function ns.toggleAuctionPanel()
  if not ns.on("hdv") then return ns.moduleOff("hdv") end
  local settings = WowPlannerDB and WowPlannerDB.settings
  if not settings then return end
  settings.auctionPanel = settings.auctionPanel == false
  say(settings.auctionPanel and "panneau de l'hôtel des ventes affiché." or "panneau de l'hôtel des ventes masqué.")
  if panel then
    if settings.auctionPanel and panel:GetParent():IsShown() then panel:Show(); refresh() else panel:Hide() end
  end
end

-- ------------------------------------------------------------------ infobulles

-- Ligne « relevé en jeu » sous les prix du site, si ce relevé est plus récent (appelé par WowPlanner.lua).
function ns.scanLines(tooltip, id)
  local siteTs = WowPlannerData and WowPlannerData.ts or 0
  local known = WowPlannerData and WowPlannerData.items and WowPlannerData.items[id]
  for _, house in ipairs({ "alliance", "neutral" }) do
    local items, saved = scanned(house)
    if items and (saved.ts or 0) > siteTs and time() - saved.ts < 86400 and (items[id] or known) then
      local e = items[id]
      tooltip:AddDoubleLine(COLOR .. "Relevé en jeu, " .. HOUSE_NAMES[house] .. " (" .. ago(saved.ts) .. ")|r",
        e and money(e[1]) or "pas en vente", 1, 1, 1, 1, 1, 1)
    end
  end
end

-- ------------------------------------------------------------------ événements

local events = CreateFrame("Frame")
for _, e in ipairs({ "AUCTION_HOUSE_SHOW", "AUCTION_HOUSE_CLOSED", "REPLICATE_ITEM_LIST_UPDATE",
  "COMMODITY_SEARCH_RESULTS_UPDATED", "ITEM_SEARCH_RESULTS_UPDATED", "GET_ITEM_INFO_RECEIVED" }) do
  pcall(events.RegisterEvent, events, e)  -- un événement inconnu de ce client du jeu : ignoré
end
local pending
events:SetScript("OnEvent", function(_, event, arg)
  if not ns.on("hdv") then return end
  if event == "AUCTION_HOUSE_SHOW" then
    current = nil
    local settings = WowPlannerDB and WowPlannerDB.settings
    if settings and settings.auctionPanel == false then return end
    local function show()
      local parent = AuctionHouseFrame or AuctionFrame
      if not panel and parent then createPanel() end
      if panel and parent and panel.inside then
        if ns.hideHubWindow then ns.hideHubWindow("hdv") end
        dock(parent, false)
      end
      if panel then panel:Show(); refresh() end
    end
    -- La fenêtre de l'HdV (Blizzard_AuctionHouseUI) est chargée à la première ouverture, parfois juste après cet
    -- événement : on réessaie à l'image suivante.
    if (AuctionHouseFrame or AuctionFrame) or not (C_Timer and C_Timer.After) then show() else C_Timer.After(0, show) end
  elseif event == "AUCTION_HOUSE_CLOSED" then
    if panel and not panel.inside then panel:Hide() end
  elseif event == "REPLICATE_ITEM_LIST_UPDATE" then
    local ok, err = pcall(onReplicate)
    if not ok then scan = nil; status("Relevé interrompu : " .. tostring(err)) end
  elseif event == "COMMODITY_SEARCH_RESULTS_UPDATED" then
    current = { id = arg }
    refresh()
  elseif event == "ITEM_SEARCH_RESULTS_UPDATED" then
    if type(arg) == "table" and arg.itemID then current = { id = arg.itemID, key = arg } end
    refresh()
  elseif event == "GET_ITEM_INFO_RECEIVED" then
    if pending or not panel or not panel:IsShown() then return end
    pending = true
    C_Timer.After(0.5, function() pending = false; refresh() end)
  end
end)
