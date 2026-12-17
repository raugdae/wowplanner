-- WoW Planner : suivi des métiers (/wp metiers, ou le bouton WoW Planner sur la fenêtre de métier).
--
-- Relevé : à chaque ouverture d'une fenêtre de métier (C_TradeSkillUI sur le jeu actuel, dont Forever ; TradeSkill
-- et Craft, pour l'Enchantement, sur les anciens clients), les recettes
-- connues avec leur couleur (orange, jaune, vert, gris), l'objet fabriqué et les composants, gardés par perso dans
-- WowPlannerDB.chars[…].trade (métier → {rank, max, ts, r = {nom → {item, made, color, reagents = {{objet, nb}}}}}).
-- La fenêtre se consulte ensuite n'importe où.
--
-- Calculs, aux prix de l'HdV de Data.lua (relevé fait en jeu s'il est plus récent, prix du marchand pour les
-- composants qu'ils vendent, ou coût de fabrication si l'on sait fabriquer le composant pour moins cher) et avec ce
-- que le perso a dans ses sacs et à la banque :
-- - « Monter » : le coût estimé d'un point de métier (à payer, stock déduit, divisé par la chance d'un point selon la
--   couleur), le moins cher d'abord ;
-- - « Rentable » : prix de l'objet à l'HdV (commission déduite) moins le coût des composants.
-- Détail d'une recette : composants, stock, à acheter, prix ; « Ajouter aux courses » remplit l'onglet Courses du
-- panneau de l'HdV (Auction.lua) ; pour une recette à temps de recharge (Cooldowns.lua), quand elle sera prête et une
-- case pour son rappel.
--
-- Option (Réglages, activée par défaut) : la fenêtre s'ouvre toute seule collée à droite de la fenêtre de métier du
-- jeu, sur ce métier, et se ferme avec elle.

local _, ns = ...
ns = ns or {}

local PATH = "Interface\\AddOns\\WowPlanner\\"
local WIDTH, HEIGHT, LINE, LIST_WIDTH = 720, 500, 18, 330
local GOLD, GREY, WHITE, GREEN, RED = "|cffffd100", "|cff9a9a9a", "|cffffffff", "|cff7fff7f", "|cffff8080"
local AH_CUT = 0.05
-- Couleur → (rang, chance estimée d'un point de métier, couleur du texte, libellé).
local COLORS = {
  optimal = { 1, 1.0, "|cffff8040", "orange" },
  medium = { 2, 0.6, "|cffffff00", "jaune" },
  easy = { 3, 0.2, "|cff40c040", "verte" },
  trivial = { 4, 0, "|cff808080", "grise" },
}
local MAX_REAGENT_ROWS, MAX_DEPTH = 8, 2

local window, scroll, content, detail, profTabs, modeTabs, footer
local rows, used = {}, 0
local mode, profession, selected, crafts = "level", nil, nil, 1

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

local function itemName(id)
  local getInfo = (C_Item and C_Item.GetItemInfo) or GetItemInfo
  local ok, name = pcall(getInfo, id)
  if ok and not name and C_Item and C_Item.RequestLoadItemDataByID then pcall(C_Item.RequestLoadItemDataByID, id) end
  return ok and name or nil
end

local function itemLink(id)
  local getInfo = (C_Item and C_Item.GetItemInfo) or GetItemInfo
  local ok, _, link = pcall(getInfo, id)
  return ok and link or nil
end

-- Sacs et banque (le jeu garde le compte de la banque même fermée).
local function stock(id)
  local f = (C_Item and C_Item.GetItemCount) or GetItemCount
  local ok, n = pcall(f, id, true)
  return ok and tonumber(n) or 0
end

local function setColor(texture, r, g, b, a)
  if texture.SetColorTexture then texture:SetColorTexture(r, g, b, a) else texture:SetTexture(r, g, b, a) end
end

local function me() return ns.me end

-- ------------------------------------------------------------------ relevé de la fenêtre de métier

-- Fonctions du jeu pour les deux sortes de fenêtres (Craft : l'Enchantement sur les clients classiques).
local API = {
  trade = {
    line = function() return GetTradeSkillLine() end,
    num = function() return GetNumTradeSkills() end,
    info = function(i) local name, kind = GetTradeSkillInfo(i) return name, kind end,
    link = function(i) return GetTradeSkillItemLink(i) end,
    made = function(i) if GetTradeSkillNumMade then return GetTradeSkillNumMade(i) end end,
    reagents = function(i) return GetTradeSkillNumReagents(i) end,
    reagent = function(i, r)
      local _, _, count = GetTradeSkillReagentInfo(i, r)
      return itemId(GetTradeSkillReagentItemLink(i, r)), count
    end,
  },
  craft = {
    line = function() return GetCraftDisplaySkillLine() end,
    num = function() return GetNumCrafts() end,
    info = function(i) local name, _, kind = GetCraftInfo(i) return name, kind end,
    link = function(i) return GetCraftItemLink(i) end,
    made = function() return 1, 1 end,
    reagents = function(i) return GetCraftNumReagents(i) end,
    reagent = function(i, r)
      local _, _, count = GetCraftReagentInfo(i, r)
      return itemId(GetCraftReagentItemLink(i, r)), count
    end,
  },
}

-- Jeu actuel (Forever) : métier ouvert, toutes ses recettes apprises, avec leur fiche (objet fabriqué, composants).
local DIFFICULTY = { [0] = "optimal", [1] = "medium", [2] = "easy", [3] = "trivial" }

local function modernLine()
  local C = C_TradeSkillUI
  for _, f in ipairs({ C.GetBaseProfessionInfo or false, C.GetChildProfessionInfo or false }) do
    if f then
      local ok, info = pcall(f)
      if ok and type(info) == "table" and info.professionName and (info.maxSkillLevel or 0) > 0 then
        return info.professionName, info.skillLevel, info.maxSkillLevel
      end
    end
  end
  if C.GetTradeSkillLine then
    local _, name, rank, max = C.GetTradeSkillLine()
    return name, rank, max
  end
end

local function modernReagents(id)
  local C, list, item, made = C_TradeSkillUI, {}, nil, 1
  local s = C.GetRecipeSchematic and C.GetRecipeSchematic(id, false)
  if type(s) ~= "table" then return list, item, made end
  item = s.outputItemID
  made = ((s.quantityMin or 1) + (s.quantityMax or s.quantityMin or 1)) / 2
  local basic = Enum and Enum.CraftingReagentType and Enum.CraftingReagentType.Basic
  for _, slot in ipairs(s.reagentSlotSchematics or {}) do
    local r = slot.reagents and slot.reagents[1]
    -- Composants obligatoires seulement (pas les composants optionnels ou de qualité des métiers récents).
    if r and r.itemID and (slot.quantityRequired or 0) > 0 and (basic == nil or slot.reagentType == nil
      or slot.reagentType == basic) then
      list[#list + 1] = { r.itemID, slot.quantityRequired }
    end
  end
  return list, item, made
end

local function readModern()
  local C, m = C_TradeSkillUI, me()
  if not m then return end
  if (C.IsTradeSkillLinked and C.IsTradeSkillLinked()) or (C.IsTradeSkillGuild and C.IsTradeSkillGuild()) then
    return  -- métier d'un autre joueur (lien dans le chat, guilde)
  end
  local name, rank, max = modernLine()
  if not name or name == "" or not rank or rank == 0 then return end
  m.trade = m.trade or {}
  local entry = m.trade[name] or { r = {} }
  m.trade[name] = entry
  entry.rank, entry.max, entry.ts, entry.kind = rank, max, time(), "modern"
  m.recipes = m.recipes or {}  -- recettes connues, envoyées au site (voir WowPlanner.lua)
  local known = m.recipes[name] or {}
  m.recipes[name] = known
  for _, id in ipairs(C.GetAllRecipeIDs() or {}) do
    local info = C.GetRecipeInfo(id)
    if type(info) == "table" and info.learned and info.name then
      local color = info.difficulty
      if type(color) ~= "string" then color = DIFFICULTY[info.relativeDifficulty or color] end
      local list, item, made = modernReagents(id)
      entry.r[info.name] = { item = item, made = made, color = COLORS[color] and color or "trivial", reagents = list }
      known[info.name] = { item = item, spell = not item and id or nil, name = info.name }
    end
  end
  if window and window:IsShown() then ns.refreshTrade() end
end

local function readWindow(kind)
  if kind == "modern" then return readModern() end
  local api, m = API[kind], me()
  if not m then return end
  local name, rank, max = api.line()
  if not name or name == "" or name == "UNKNOWN" or not rank or rank == 0 then return end
  m.trade = m.trade or {}
  local entry = m.trade[name] or { r = {} }
  m.trade[name] = entry
  entry.rank, entry.max, entry.ts, entry.kind = rank, max, time(), kind
  for i = 1, api.num() or 0 do
    local recipe, color = api.info(i)
    if recipe and color ~= "header" and COLORS[color] then
      local low, high = api.made(i)
      local list = {}
      for r = 1, api.reagents(i) or 0 do
        local id, count = api.reagent(i, r)
        if id and count then list[#list + 1] = { id, count } end
      end
      local old = entry.r[recipe]
      entry.r[recipe] = { item = itemId(api.link(i)), made = ((low or 1) + (high or low or 1)) / 2, color = color,
        reagents = (#list > 0 or not old) and list or old.reagents }
    end
  end
  if window and window:IsShown() then ns.refreshTrade() end
end

-- ------------------------------------------------------------------ calculs

-- Prix d'un composant à l'unité : (prix, source) ou nil. Fabriqué par le perso pour moins cher : « fab. ».
local function unitCost(id, recipes, depth)
  local price, src = nil, nil
  if ns.unitPrice then price, src = ns.unitPrice(id) end
  if depth < MAX_DEPTH and recipes then
    for _, recipe in pairs(recipes) do
      if recipe.item == id and recipe.reagents and #recipe.reagents > 0 then
        local total, complete = 0, true
        for _, r in ipairs(recipe.reagents) do
          local unit = unitCost(r[1], recipes, depth + 1)
          if not unit then complete = false; break end
          total = total + unit * r[2]
        end
        local made = math.max(recipe.made or 1, 1)
        if complete and (not price or total / made < price) then price, src = total / made, "fab." end
        break
      end
    end
  end
  return price, src
end

-- Composants pour n fabrications : lignes {id, need, have, buy, unit, src}, coût total, à payer, prix inconnus.
local function plan(recipe, recipes, n)
  local lines, total, pay, unknown = {}, 0, 0, false
  for _, r in ipairs(recipe.reagents or {}) do
    local need = r[2] * n
    local have = stock(r[1])
    local buy = math.max(need - have, 0)
    local unit, src = unitCost(r[1], recipes, 0)
    if unit then
      total = total + unit * need
      pay = pay + unit * buy
    else
      unknown = true
    end
    lines[#lines + 1] = { id = r[1], need = need, have = have, buy = buy, unit = unit, src = src }
  end
  return lines, total, pay, unknown
end

local function sellPrice(recipe)
  local p = recipe.item and WowPlannerData and WowPlannerData.items and WowPlannerData.items[recipe.item]
  if not p or not p[1] or p[1] <= 0 then return nil end
  return math.floor(p[1] * math.max(recipe.made or 1, 1) * (1 - AH_CUT)), p[3]
end

-- Recettes du métier, triées selon l'onglet : {name, recipe, value, total, pay, unknown, sold}.
local function sortedRecipes(entry)
  local list = {}
  for name, recipe in pairs(entry.r or {}) do
    local _, total, pay, unknown = plan(recipe, entry.r, 1)
    local c = COLORS[recipe.color] or COLORS.trivial
    local e = { name = name, recipe = recipe, total = total, pay = pay, unknown = unknown }
    if mode == "level" then
      if c[2] > 0 then
        e.value = pay / c[2]
        list[#list + 1] = e
      end
    else
      local sell, sold = sellPrice(recipe)
      if sell then
        e.value, e.sell, e.sold = sell - total, sell, sold
        list[#list + 1] = e
      end
    end
  end
  table.sort(list, function(a, b)
    if a.unknown ~= b.unknown then return not a.unknown end
    if mode == "level" then
      if a.value ~= b.value then return a.value < b.value end
      local ca, cb = COLORS[a.recipe.color][1], COLORS[b.recipe.color][1]
      if ca ~= cb then return ca < cb end
    elseif a.value ~= b.value then
      return a.value > b.value
    end
    return a.name < b.name
  end)
  return list
end

-- ------------------------------------------------------------------ fenêtre

local function professions()
  local names = {}
  for name in pairs(me() and me().trade or {}) do names[#names + 1] = name end
  table.sort(names)
  return names
end

local function row(text, right, opts)
  used = used + 1
  local r = rows[used]
  if not r then
    r = CreateFrame("Button", nil, content)
    r:SetHeight(LINE)
    r.bg = r:CreateTexture(nil, "BACKGROUND")
    r.bg:SetAllPoints(r)
    r.text = r:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
    r.text:SetPoint("LEFT", r, "LEFT", 6, 0)
    r.text:SetJustifyH("LEFT")
    r.text:SetWidth(LIST_WIDTH - 110)
    r.right = r:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
    r.right:SetPoint("RIGHT", r, "RIGHT", -6, 0)
    r.right:SetJustifyH("RIGHT")
    r:SetHighlightTexture("Interface\\QuestFrame\\UI-QuestTitleHighlight", "ADD")
    r:SetScript("OnClick", function(self)
      if self.recipe then selected, crafts = self.recipe, 1; ns.refreshTrade() end
    end)
    rows[used] = r
  end
  r:ClearAllPoints()
  r:SetPoint("TOPLEFT", content, "TOPLEFT", 0, -(used - 1) * LINE)
  r:SetPoint("RIGHT", content, "RIGHT", 0, 0)
  r.text:SetText(text)
  r.right:SetText(right or "")
  r.recipe = opts and opts.recipe
  local on = opts and opts.recipe and opts.recipe == selected
  setColor(r.bg, 1, 0.82, 0, on and 0.2 or (used % 2 == 0 and 0.04 or 0))
  r:Show()
end

local function renderDetail(entry)
  local recipe = selected and entry and entry.r[selected]
  for _, l in ipairs(detail.lines) do l.text:SetText(""); l.right:SetText(""); l.item = nil end
  detail.totals:SetText("")
  local cd = selected and ns.cooldownEntry and ns.cooldownEntry(selected)
  if cd then  -- recette à temps de recharge : prête ou pas, rappel ou pas
    local wait = (cd.ready or 0) - time()
    detail.cooldown:SetChecked(not cd.mute)
    detail.cooldown.caption:SetText("Rappel quand elle est prête " .. GREY .. "("
      .. (wait <= 0 and (GREEN .. "prête|r" .. GREY) or ("prête dans " .. ns.cooldownLeft(wait))) .. ")|r")
    detail.cooldown:Show(); detail.cooldown.caption:Show()
  else
    detail.cooldown:Hide(); detail.cooldown.caption:Hide()
  end
  if not recipe then
    detail.title:SetText(GREY .. "Choisis une recette dans la liste.|r")
    detail.sub:SetText("")
    detail.count:SetText("")
    detail.shop:Hide(); detail.minus:Hide(); detail.plus:Hide()
    return
  end
  local c = COLORS[recipe.color] or COLORS.trivial
  detail.title:SetText(c[3] .. selected .. "|r")
  local made = recipe.made and recipe.made > 1 and (" · " .. recipe.made .. " par fabrication") or ""
  detail.sub:SetText(GREY .. "Recette " .. c[4] .. made .. "|r")
  detail.count:SetText(crafts .. " fabrication" .. (crafts > 1 and "s" or ""))
  detail.shop:Show(); detail.minus:Show(); detail.plus:Show()
  local lines, total, pay, unknown = plan(recipe, entry.r, crafts)
  for i, l in ipairs(lines) do
    local slot = detail.lines[i]
    if not slot then break end
    local name = itemName(l.id) or ("objet " .. l.id)
    local status = l.buy == 0 and (GREEN .. "en stock|r") or (WHITE .. "à acheter : " .. l.buy .. "|r")
    slot.text:SetText(l.need .. " × " .. name .. GREY .. " (tu en as " .. l.have .. ")|r")
    slot.right:SetText(status .. "  " .. (l.unit and (money(l.unit * math.max(l.buy, 0)) ..
      (l.src and l.src ~= "hdv" and (GREY .. " " .. l.src .. "|r") or "")) or (RED .. "prix ?|r")))
    slot.item = l.id
  end
  local text = "Coût des composants : " .. WHITE .. money(total) .. "|r\nÀ payer (stock déduit) : "
    .. GOLD .. money(pay) .. "|r" .. (unknown and (RED .. "  (prix inconnu pour un composant)|r") or "")
  local sell, sold = sellPrice(recipe)
  if sell then
    local profit = sell * crafts - total
    text = text .. "\nVendu à l'HdV (5 % déduits) : " .. WHITE .. money(sell * crafts) .. "|r  → "
      .. (profit >= 0 and (GREEN .. "+" .. money(profit)) or (RED .. "-" .. money(-profit))) .. "|r"
      .. (sold and sold > 0 and (GREY .. "  (~" .. sold .. " ventes / jour)|r") or "")
  end
  if c[2] > 0 then
    text = text .. "\n" .. GREY .. "Environ " .. string.format("%.0f", crafts * c[2])
      .. " point(s) de métier (recette " .. c[4] .. ").|r"
  end
  detail.totals:SetText(text)
end

function ns.refreshTrade()
  if not window or not window:IsShown() or not me() then return end
  used = 0
  local names = professions()
  if not profession or not (me().trade or {})[profession] then profession = names[1] end
  for i, b in ipairs(profTabs) do
    local name = names[i]
    if name then
      local e = me().trade[name]
      b.name = name
      b.text:SetText((name == profession and GOLD or WHITE) .. name .. " " .. GREY .. (e.rank or "?") .. "|r")
      setColor(b.bg, 1, 0.82, 0, name == profession and 0.18 or 0.05)
      b:Show()
    else
      b:Hide()
    end
  end
  for key, b in pairs(modeTabs) do
    b.text:SetText((key == mode and GOLD or WHITE) .. b.label .. "|r")
    setColor(b.bg, 1, 0.82, 0, key == mode and 0.18 or 0.05)
  end
  local entry = profession and me().trade[profession]
  if not entry then
    row(GREY .. "Ouvre une fenêtre de métier une fois : l'addon note tes recettes.|r")
  else
    local list = sortedRecipes(entry)
    for _, e in ipairs(list) do
      local c = COLORS[e.recipe.color] or COLORS.trivial
      local right
      if e.unknown then
        right = RED .. "prix ?|r"
      elseif mode == "level" then
        right = money(e.value) .. GREY .. " / pt|r"
      else
        right = (e.value >= 0 and GREEN .. "+" or RED .. "-") .. money(math.abs(e.value)) .. "|r"
      end
      row(c[3] .. e.name .. "|r", right, { recipe = e.name })
    end
    if #list == 0 then
      row(GREY .. (mode == "level" and "Plus aucune recette ne fait monter ce métier (toutes grises)."
        or "Aucune recette dont l'objet a un prix à l'HdV.") .. "|r")
    end
  end
  for i = used + 1, #rows do rows[i]:Hide() end
  content:SetHeight(math.max(used * LINE, 1))
  renderDetail(entry)
  local ts = entry and entry.ts
  footer:SetText((ts and ("Recettes vues le " .. date("%d/%m à %H:%M", ts) .. " · ") or "")
    .. (WowPlannerData and WowPlannerData.ts and ("prix de l'HdV du " .. date("%d/%m à %H:%M", WowPlannerData.ts))
      or "pas encore de prix : lance le client WoW Planner"))
end

local function tabButton(parent, width, label, onClick)
  local b = CreateFrame("Button", nil, parent)
  b:SetSize(width, 22)
  b.bg = b:CreateTexture(nil, "BACKGROUND")
  b.bg:SetAllPoints(b)
  b.text = b:CreateFontString(nil, "OVERLAY", "GameFontNormalSmall")
  b.text:SetPoint("CENTER", b, "CENTER", 0, 0)
  b.label = label
  b:SetHighlightTexture("Interface\\QuestFrame\\UI-QuestTitleHighlight", "ADD")
  b:SetScript("OnClick", onClick)
  return b
end

local function smallButton(parent, label, width, onClick)
  local b = CreateFrame("Button", nil, parent, "UIPanelButtonTemplate")
  b:SetSize(width, 22)
  b:SetText(label)
  b:SetScript("OnClick", onClick)
  return b
end

local function createWindow()
  window = CreateFrame("Frame", "WowPlannerTrade", UIParent, BackdropTemplateMixin and "BackdropTemplate" or nil)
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
  if UISpecialFrames then tinsert(UISpecialFrames, "WowPlannerTrade") end

  local logo = window:CreateTexture(nil, "ARTWORK")
  logo:SetSize(26, 26)
  logo:SetPoint("TOPLEFT", window, "TOPLEFT", 18, -14)
  logo:SetTexture(PATH .. "logo")
  local head = window:CreateFontString(nil, "OVERLAY", "GameFontNormalLarge")
  head:SetPoint("LEFT", logo, "RIGHT", 8, 0)
  head:SetText("|cffac7fd9WoW|r |cff7fc0e3Planner|r  " .. WHITE .. "· Métiers|r")
  local close = CreateFrame("Button", nil, window, "UIPanelCloseButton")
  close:SetPoint("TOPRIGHT", window, "TOPRIGHT", -6, -6)

  profTabs = {}
  for i = 1, 6 do
    local b = tabButton(window, 110, "", nil)
    b:SetPoint("TOPLEFT", window, "TOPLEFT", 18 + (i - 1) * 114, -48)
    b:SetScript("OnClick", function(self) profession, selected = self.name, nil; ns.refreshTrade() end)
    profTabs[i] = b
  end
  modeTabs = {}
  for i, t in ipairs({ { key = "level", label = "Monter le métier" }, { key = "profit", label = "Rentable" } }) do
    local b = tabButton(window, (LIST_WIDTH - 4) / 2, t.label, function() mode = t.key; ns.refreshTrade() end)
    b:SetPoint("TOPLEFT", window, "TOPLEFT", 18 + (i - 1) * (LIST_WIDTH / 2), -76)
    modeTabs[t.key] = b
  end

  scroll = CreateFrame("ScrollFrame", "WowPlannerTradeScroll", window, "UIPanelScrollFrameTemplate")
  scroll:SetPoint("TOPLEFT", window, "TOPLEFT", 16, -104)
  scroll:SetPoint("BOTTOMLEFT", window, "BOTTOMLEFT", 16, 34)
  scroll:SetWidth(LIST_WIDTH)
  content = CreateFrame("Frame", nil, scroll)
  content:SetSize(LIST_WIDTH, 1)
  scroll:SetScrollChild(content)

  detail = CreateFrame("Frame", nil, window)
  detail:SetPoint("TOPLEFT", window, "TOPLEFT", LIST_WIDTH + 48, -78)
  detail:SetPoint("BOTTOMRIGHT", window, "BOTTOMRIGHT", -18, 34)
  detail.title = detail:CreateFontString(nil, "OVERLAY", "GameFontNormalLarge")
  detail.title:SetPoint("TOPLEFT", detail, "TOPLEFT", 0, 0)
  detail.title:SetJustifyH("LEFT")
  detail.title:SetWidth(WIDTH - LIST_WIDTH - 70)
  detail.sub = detail:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
  detail.sub:SetPoint("TOPLEFT", detail.title, "BOTTOMLEFT", 0, -4)
  detail.minus = smallButton(detail, "-", 24, function()
    crafts = math.max(crafts - (IsShiftKeyDown and IsShiftKeyDown() and 10 or 1), 1); ns.refreshTrade()
  end)
  detail.minus:SetPoint("TOPLEFT", detail, "TOPLEFT", 0, -46)
  detail.count = detail:CreateFontString(nil, "OVERLAY", "GameFontHighlight")
  detail.count:SetPoint("LEFT", detail.minus, "RIGHT", 8, 0)
  detail.plus = smallButton(detail, "+", 24, function()
    crafts = crafts + (IsShiftKeyDown and IsShiftKeyDown() and 10 or 1); ns.refreshTrade()
  end)
  detail.plus:SetPoint("LEFT", detail.minus, "RIGHT", 110, 0)
  detail.lines = {}
  for i = 1, MAX_REAGENT_ROWS do
    local l = CreateFrame("Button", nil, detail)
    l:SetHeight(LINE)
    l:SetPoint("TOPLEFT", detail, "TOPLEFT", 0, -76 - (i - 1) * LINE)
    l:SetPoint("RIGHT", detail, "RIGHT", 0, 0)
    l.text = l:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
    l.text:SetPoint("LEFT", l, "LEFT", 0, 0)
    l.text:SetJustifyH("LEFT")
    l.right = l:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
    l.right:SetPoint("RIGHT", l, "RIGHT", 0, 0)
    l.right:SetJustifyH("RIGHT")
    l:SetHighlightTexture("Interface\\QuestFrame\\UI-QuestTitleHighlight", "ADD")
    l:SetScript("OnEnter", function(self)
      if not self.item then return end
      GameTooltip:SetOwner(self, "ANCHOR_RIGHT")
      GameTooltip:SetHyperlink("item:" .. self.item)
      GameTooltip:Show()
    end)
    l:SetScript("OnLeave", function() GameTooltip:Hide() end)
    l:SetScript("OnClick", function(self)
      if self.item and ns.searchAuction and not ns.searchAuction(self.item) then
        say("ouvre l'hôtel des ventes pour y chercher « " .. (itemName(self.item) or self.item) .. " ».")
      end
    end)
    detail.lines[i] = l
  end
  detail.totals = detail:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
  detail.totals:SetPoint("TOPLEFT", detail, "TOPLEFT", 0, -84 - MAX_REAGENT_ROWS * LINE)
  detail.totals:SetJustifyH("LEFT")
  detail.totals:SetWidth(WIDTH - LIST_WIDTH - 70)
  detail.shop = smallButton(detail, "Ajouter aux courses", 170, function()
    local entry = profession and me().trade[profession]
    local recipe = entry and selected and entry.r[selected]
    if not recipe then return end
    local lines = plan(recipe, entry.r, crafts)
    local added = 0
    for _, l in ipairs(lines) do
      if l.buy > 0 and ns.addShopping then ns.addShopping(l.id, l.buy); added = added + 1 end
    end
    say(added > 0 and (added .. " composant(s) ajouté(s) aux courses : onglet Courses du panneau, à l'hôtel des ventes.")
      or "tu as déjà tout ce qu'il faut.")
  end)
  detail.shop:SetPoint("BOTTOMLEFT", detail, "BOTTOMLEFT", 0, 0)
  detail.cooldown = CreateFrame("CheckButton", nil, detail, "UICheckButtonTemplate")
  detail.cooldown:SetSize(22, 22)
  detail.cooldown:SetPoint("BOTTOMLEFT", detail, "BOTTOMLEFT", 0, 28)
  detail.cooldown.caption = detail:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
  detail.cooldown.caption:SetPoint("LEFT", detail.cooldown, "RIGHT", 2, 0)
  detail.cooldown:SetScript("OnClick", function(self)
    if selected and ns.setCooldownMuted then ns.setCooldownMuted(nil, selected, not self:GetChecked()) end
    ns.refreshTrade()
  end)

  footer = window:CreateFontString(nil, "OVERLAY", "GameFontDisableSmall")
  footer:SetPoint("BOTTOMLEFT", window, "BOTTOMLEFT", 18, 14)

  window:SetScript("OnShow", ns.refreshTrade)
  local pending
  window:RegisterEvent("GET_ITEM_INFO_RECEIVED")
  window:RegisterEvent("BAG_UPDATE_DELAYED")
  window:SetScript("OnEvent", function()
    if pending or not window:IsShown() then return end
    pending = true
    if C_Timer and C_Timer.After then
      C_Timer.After(0.5, function() pending = false; ns.refreshTrade() end)
    else
      pending = false
      ns.refreshTrade()
    end
  end)
  window:Hide()
end

function ns.toggleTrade(name)
  if not ns.on("metiers") then return ns.moduleOff("metiers") end
  if not window then createWindow() end
  if name then profession, selected = name, nil end
  if window:IsShown() and not name then window:Hide() else window:Show(); ns.refreshTrade() end
end

-- ------------------------------------------------------------------ à côté de la fenêtre de métier

local function besideOption()
  WowPlannerDB = WowPlannerDB or {}
  WowPlannerDB.settings = WowPlannerDB.settings or { tooltip = true }
  local s = WowPlannerDB.settings
  if s.tradeBeside == nil then s.tradeBeside = true end
  return s.tradeBeside
end
ns.tradeBesideOption = besideOption

function ns.setTradeBeside(on)
  besideOption()
  WowPlannerDB.settings.tradeBeside = on and true or false
end

-- Ouvre le suivi collé à droite de la fenêtre de métier `parent`, sur le métier ouvert ; il se fermera avec elle.
-- Une fois par ouverture de la fenêtre du jeu : fermé à la main, il ne revient pas à la mise à jour suivante.
local function openBeside(parent, name)
  if parent.wowPlannerBeside or not besideOption() or not name or name == "" then return end
  parent.wowPlannerBeside = true
  if not parent.wowPlannerHooked and parent.HookScript then
    parent.wowPlannerHooked = true
    parent:HookScript("OnHide", function(self)
      self.wowPlannerBeside = nil
      if window and window.besideOf == self then
        window.besideOf = nil
        window:Hide()
      end
    end)
  end
  if window and window:IsShown() then
    profession, selected = name, nil
    ns.refreshTrade()
  else
    ns.toggleTrade(name)
  end
  window.besideOf = parent
  if not window.besideHooked and window.HookScript then  -- fermé à la main : plus lié à la fenêtre du jeu
    window.besideHooked = true
    window:HookScript("OnHide", function(self) self.besideOf = nil end)
  end
  window:ClearAllPoints()
  window:SetPoint("TOPLEFT", parent, "TOPRIGHT", 4, 0)
end

-- Bouton « WoW Planner » sur la fenêtre de métier du jeu : ouvre le suivi sur ce métier.
local function attachButton(frameName, kind)
  local parent = _G[frameName]
  if not parent or parent.wowPlannerButton then return end
  local b = CreateFrame("Button", nil, parent, "UIPanelButtonTemplate")
  b:SetSize(110, 20)
  b:SetText("WoW Planner")
  b:SetPoint("TOPRIGHT", parent, "TOPRIGHT", -40, -14)
  b:SetScript("OnClick", function()
    ns.toggleTrade((kind == "modern" and modernLine or API[kind].line)())
  end)
  parent.wowPlannerButton = b
end

-- ------------------------------------------------------------------ événements

local events = CreateFrame("Frame")
for _, e in ipairs({ "TRADE_SKILL_SHOW", "TRADE_SKILL_UPDATE", "TRADE_SKILL_LIST_UPDATE",
  "TRADE_SKILL_DATA_SOURCE_CHANGED", "CRAFT_SHOW", "CRAFT_UPDATE" }) do
  pcall(events.RegisterEvent, events, e)
end
local waiting = {}
local MODERN = C_TradeSkillUI and C_TradeSkillUI.GetAllRecipeIDs and C_TradeSkillUI.GetRecipeInfo and true
events:SetScript("OnEvent", function(_, event)
  local kind = event:match("^CRAFT") and "craft" or (MODERN and "modern") or "trade"
  if kind == "craft" and MODERN then return end  -- jeu actuel : l'Enchantement passe aussi par C_TradeSkillUI
  local function run()
    waiting[kind] = nil
    local ok, err = pcall(readWindow, kind)
    if not ok then ns.tradeError = tostring(err) end
    if not ns.on("metiers") then return end  -- recettes lues pour le site, mais ni bouton ni fenêtre
    for _, name in ipairs(kind == "craft" and { "CraftFrame" } or { "ProfessionsFrame", "TradeSkillFrame" }) do
      local parent = _G[name]
      if parent then
        pcall(attachButton, name, kind)
        if parent.IsShown and parent:IsShown() then
          pcall(openBeside, parent, (kind == "modern" and modernLine or API[kind].line)())
        end
        break
      end
    end
  end
  if (event:match("_SHOW$") and kind ~= "modern") or not (C_Timer and C_Timer.After) then
    run()
  elseif not waiting[kind] then  -- les mises à jour arrivent par rafales : une lecture après la rafale
    waiting[kind] = true
    C_Timer.After(0.3, run)
  end
end)
