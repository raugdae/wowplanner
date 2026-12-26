-- WoW Planner : prix de l'hôtel des ventes dans les infobulles (Data.lua, écrit par le client WoW Planner) et
-- relevé de l'inventaire, des métiers et des recettes (WowPlannerDB, enregistré par le jeu à la déconnexion ou au
-- /reload, puis envoyé au site par le client).

local ADDON, ns = ...
ADDON = ADDON or "WowPlanner"
ns = ns or {}
-- Sacs portés : le sac à dos (0), les sacs équipés, et l'emplacement « composants » des clients qui en ont un.
local NUM_BAGS = NUM_TOTAL_EQUIPPED_BAG_SLOTS or ((NUM_BAG_SLOTS or 4) + (NUM_REAGENTBAG_SLOTS or 0))
local NUM_BANK_BAGS = NUM_BANKBAGSLOTS or 6
local BANK = BANK_CONTAINER or -1
local COLOR = "|cff9d8cff"
local VERSION = "1.17.0"
local AH_CUT = 0.05  -- commission de l'hôtel des ventes sur une vente (comme la calculatrice du site)
local LOGO = "|TInterface\\AddOns\\WowPlanner\\logo:0|t"  -- logo à la taille du texte

local db, me, bankOpen, lastError

-- ------------------------------------------------------------------ outils

local function say(text)
  DEFAULT_CHAT_FRAME:AddMessage(LOGO .. " " .. COLOR .. "WoW Planner|r : " .. text)
end
ns.say = say

-- ------------------------------------------------------------------ modules

-- Parties de l'addon qu'on peut couper (Réglages → Modules, ou /wp module <nom> on | off) : un module coupé ne
-- réagit plus à rien (événements, crochets, fenêtres, onglet de la fenêtre principale). Ce qui est déjà affiché
-- (points sur la carte, panneau…) disparaît au /reload. Les prix dans les infobulles, l'inventaire, les recettes
-- envoyées au site et le journal de combat ne sont pas des modules : ils ont leurs propres réglages.
ns.MODULES = {
  { key = "quetes", label = "Quêtes de donjon", help = "fenêtre Quêtes, donneurs de quêtes repérés" },
  { key = "commerce", label = "Réputation Commerce", help = "fenêtre Commerce, commissions notées" },
  { key = "metiers", label = "Suivi des métiers", help = "fenêtre Métiers (les recettes partent toujours au site)" },
  { key = "hdv", label = "Panneau de l'hôtel des ventes", help = "relevé complet, prix conseillé, listes d'achat" },
  { key = "recolte", label = "Points de récolte", help = "carte, minimap, butin, session de cueillette" },
  { key = "vols", label = "Durée des vols", help = "durées chez le maître de vol, compteur en vol" },
  { key = "recharges", label = "Recettes à temps de recharge", help = "suivi et rappels (transmutations…)" },
}

-- Le module `key` est-il actif ? (oui tant que les réglages ne sont pas chargés)
function ns.on(key)
  local s = WowPlannerDB and WowPlannerDB.settings
  local m = s and s.modules
  return not (type(m) == "table" and m[key] == false)
end

function ns.setModule(key, on)
  WowPlannerDB = WowPlannerDB or {}
  WowPlannerDB.settings = WowPlannerDB.settings or { tooltip = true }
  local s = WowPlannerDB.settings
  s.modules = s.modules or {}
  if on then s.modules[key] = nil else s.modules[key] = false end
end

-- Message quand on demande un module coupé.
function ns.moduleOff(key)
  for _, m in ipairs(ns.MODULES) do
    if m.key == key then
      say("module « " .. m.label .. " » désactivé : Réglages → Modules (ou /wp module " .. key .. " on, puis /reload).")
      return
    end
  end
end

local function itemId(link)
  return link and tonumber(link:match("item:(%d+)"))
end

local function money(copper)
  if GetCoinTextureString then return GetCoinTextureString(copper) end
  local g, s, c = floor(copper / 10000), floor(copper / 100) % 100, copper % 100
  return (g > 0 and g .. "po " or "") .. ((g > 0 or s > 0) and s .. "pa " or "") .. c .. "pc"
end

local function slots(bag)
  if C_Container and C_Container.GetContainerNumSlots then return C_Container.GetContainerNumSlots(bag) end
  return GetContainerNumSlots(bag)
end

-- (id de l'objet, quantité, lien, lié ?) dans un emplacement de sac, nil si vide.
local function slotItem(bag, slot)
  if C_Container and C_Container.GetContainerItemInfo then
    local info = C_Container.GetContainerItemInfo(bag, slot)
    if info then return info.itemID or itemId(info.hyperlink), info.stackCount or 1, info.hyperlink, info.isBound end
    return nil
  end
  local _, count, _, _, _, _, link, _, _, id = GetContainerItemInfo(bag, slot)
  if count then return id or itemId(link), count, link end
end

-- ------------------------------------------------------------------ équipement

-- Pièces d'équipement (portées, dans les sacs, à la banque), pour que le site et le Conseiller IA comparent les
-- objets : { id, k = lien complet (suffixe aléatoire, enchantement), n = nom, l = emplacement (INVTYPE_…),
-- q = qualité, i = niveau d'objet, r = niveau requis, c / sc = classe et sous-type d'objet, s = emplacement porté
-- (1 à 19), b = liée, tu = fin de l'échange avec le groupe (heure absolue), v = prix marchand, t = lignes de
-- l'infobulle, st = stats de C_Item.GetItemStats }. L'infobulle dit tout, comme en jeu : caractéristiques, effets « Équipé : »…
-- Un objet pas encore chargé par le jeu n'est pas noté vide : on garde l'ancienne fiche et on relit plus tard.
local NOT_GEAR = { [""] = true, INVTYPE_BAG = true, INVTYPE_QUIVER = true, INVTYPE_AMMO = true,
  INVTYPE_NON_EQUIP_IGNORE = true }
local MAX_TIP_LINES = 30
local tipCache = {}    -- lien → lignes de l'infobulle (sans la ligne d'échange), le temps de la session
local tradeUntil = {}  -- lien → fin de l'échange (heure absolue), notée à la première lecture
local scanTip
local pendingItems = false  -- un objet n'était pas chargé : relecture prévue

local function cleanText(text)
  if type(text) ~= "string" then return nil end
  text = text:gsub("|c%x%x%x%x%x%x%x%x", ""):gsub("|r", ""):gsub("|T.-|t", ""):gsub("^%s+", ""):gsub("%s+$", "")
  if text == "" then return nil end
  return text:sub(1, 160)
end

-- Lignes de l'infobulle : interface actuelle (C_TooltipInfo), sinon une infobulle cachée. where : "bag" ou "inv".
local function tooltipLines(where, a, b)
  local lines = {}
  local function add(left, right)
    left, right = cleanText(left), cleanText(right)
    if left and #lines < MAX_TIP_LINES then lines[#lines + 1] = right and (left .. "  " .. right) or left end
  end
  local info = C_TooltipInfo
  local data
  if info then
    if where == "inv" and info.GetInventoryItem then
      data = info.GetInventoryItem("player", a)
    elseif where == "bag" and info.GetBagItem then
      data = info.GetBagItem(a, b)
    end
  end
  if type(data) == "table" and type(data.lines) == "table" then
    for i, line in ipairs(data.lines) do
      if i > 1 then add(line.leftText, line.rightText) end  -- ligne 1 : le nom, gardé à part
    end
    return lines
  end
  if not CreateFrame then return lines end
  scanTip = scanTip or CreateFrame("GameTooltip", "WowPlannerScanTip", nil, "GameTooltipTemplate")
  scanTip:SetOwner(WorldFrame, "ANCHOR_NONE")
  scanTip:ClearLines()
  if where == "inv" then
    scanTip:SetInventoryItem("player", a)
  elseif a == BANK and BankButtonIDToInvSlotID then
    scanTip:SetInventoryItem("player", BankButtonIDToInvSlotID(b))
  else
    scanTip:SetBagItem(a, b)
  end
  for i = 2, scanTip:NumLines() or 0 do
    local left, right = _G["WowPlannerScanTipTextLeft" .. i], _G["WowPlannerScanTipTextRight" .. i]
    add(left and left:GetText(), right and right:IsShown() and right:GetText() or nil)
  end
  scanTip:Hide()
  return lines
end

-- Ligne « échangeable avec le groupe pendant … » (BIND_TRADE_TIME_REMAINING) : durée restante en secondes, ou nil.
local TRADE_UNITS = { h = 3600, heure = 3600, heures = 3600, hour = 3600, hours = 3600, hr = 3600, hrs = 3600,
  min = 60, mins = 60, minute = 60, minutes = 60, s = 1, sec = 1, secs = 1, seconde = 1, secondes = 1, second = 1,
  seconds = 1 }
local function tradeSeconds(line)
  local template = BIND_TRADE_TIME_REMAINING
  local rest
  if type(template) == "string" and template:find("%%s") then
    local pattern = "^" .. template:gsub("([%%%(%)%.%+%-%*%?%[%]%^%$])", "%%%1"):gsub("%%%%s", "(.+)") .. "$"
    rest = line:match(pattern)
  end
  if not rest then
    local lower = line:lower()
    if not (lower:find("échanger") or lower:find("trade")) then return nil end
    rest = line
  end
  local total = 0
  for n, unit in rest:gmatch("(%d+)%s*(%a+)") do
    total = total + tonumber(n) * (TRADE_UNITS[unit:lower()] or 0)
  end
  return total > 0 and total or nil
end
ns.tradeSeconds = tradeSeconds

local function itemStats(link)
  local get = (C_Item and C_Item.GetItemStats) or GetItemStats
  local ok, stats = pcall(get or function() end, link)
  if not ok or type(stats) ~= "table" or next(stats) == nil then return nil end
  return stats
end

-- Fiche d'une pièce d'équipement ; nil si l'objet ne se porte pas, false s'il n'est pas encore chargé.
local function gearEntry(link, where, a, b, bound)
  if type(link) ~= "string" then return nil end
  local id = itemId(link)
  local instant = GetItemInfoInstant or (C_Item and C_Item.GetItemInfoInstant)
  if not id or not instant then return nil end
  local _, _, _, loc, _, class, subclass = instant(link)
  if not loc or NOT_GEAR[loc] then return nil end
  local info = GetItemInfo or (C_Item and C_Item.GetItemInfo)
  local name, _, quality, ilvl, minLevel, _, _, _, _, _, sellPrice = info(link)
  local lines = tipCache[link]
  if not lines then
    local ok, read = pcall(tooltipLines, where, a, b)
    read = ok and read or {}
    lines = {}
    for _, line in ipairs(read) do
      local left = tradeSeconds(line)
      if left then
        tradeUntil[link] = tradeUntil[link] or (time() + left)
      else
        lines[#lines + 1] = line
      end
    end
    if name and #lines > 0 then tipCache[link] = lines end
  end
  if not name or #lines == 0 then return false end  -- pas encore chargé
  if GetDetailedItemLevelInfo then ilvl = GetDetailedItemLevelInfo(link) or ilvl end
  if bound == nil then
    bound = where == "inv" or nil
    for _, line in ipairs(lines) do
      if line == (ITEM_SOULBOUND or "Lié") or line == ITEM_ACCOUNTBOUND then bound = true end
    end
  end
  return { id = id, k = link, n = name, l = loc, q = quality, i = ilvl, r = minLevel ~= 0 and minLevel or nil,
    c = class, sc = subclass, b = bound and true or nil, tu = tradeUntil[link], v = sellPrice ~= 0 and sellPrice or nil,
    t = lines, st = itemStats(link) }
end

-- Ancienne fiche de la même pièce (même lien), pour ne pas perdre un objet pas encore chargé.
local function previousGear(list, link)
  for _, g in ipairs(list or {}) do
    if g.k == link then return g end
  end
end

local function addGear(gear, old, link, where, a, b, bound)
  local entry = gearEntry(link, where, a, b, bound)
  if entry == false then
    pendingItems = true
    entry = previousGear(old, link)
  end
  if entry then gear[#gear + 1] = entry end
  return entry
end

local function scanBags(list, old)
  local found, gear = {}, {}
  for _, bag in ipairs(list) do
    for slot = 1, slots(bag) or 0 do
      local id, count, link, bound = slotItem(bag, slot)
      if id then
        found[id] = (found[id] or 0) + count
        addGear(gear, old, link, "bag", bag, slot, bound)
      end
    end
  end
  return found, gear
end

-- Pièces portées (emplacements 1 à 19 : tête … tabard).
local function scanWorn(old)
  local worn = {}
  for slot = 1, 19 do
    local link = GetInventoryItemLink and GetInventoryItemLink("player", slot)
    local entry = addGear(worn, old, link, "inv", slot, nil, true)
    if entry then entry.s = slot end
  end
  return worn
end

-- ------------------------------------------------------------------ relevés

local function carriedBags()
  local bags = {}
  for bag = 0, NUM_BAGS do bags[#bags + 1] = bag end
  return bags
end

local function bankBags()
  local bags = { BANK }
  for bag = NUM_BAGS + 1, NUM_BAGS + NUM_BANK_BAGS do bags[#bags + 1] = bag end
  return bags
end

local scanInventory, scanBank

-- Un objet n'était pas encore chargé : relecture deux secondes plus tard (trois fois au plus d'affilée).
local retries = 0
local function retryPending(again)
  if not pendingItems then retries = 0 return end
  pendingItems = false
  if retries >= 3 or not (C_Timer and C_Timer.After) then retries = 0 return end
  retries = retries + 1
  C_Timer.After(2, again)
end

function scanInventory()
  me.gear = me.gear or {}
  local bags, gear = scanBags(carriedBags(), me.gear.bags)
  me.bags = bags
  me.gear.bags = gear
  local ok, worn = pcall(scanWorn, me.gear.worn)
  if ok then me.gear.worn = worn end
  me.gear.ts = time()
  me.money = GetMoney()
  me.level = UnitLevel("player")
  me.updated = time()
  retryPending(scanInventory)
end

function scanBank()
  me.gear = me.gear or {}
  local bank, gear = scanBags(bankBags(), me.gear.bank)
  me.bank = bank
  me.gear.bank = gear
  me.bankAt = time()
  if bankOpen then retryPending(function() if bankOpen then scanBank() end end) else pendingItems = false end
end

-- Métiers et niveaux : GetProfessions (jeu actuel, dont Forever), sinon la liste des compétences (anciens clients).
-- Grimoire : sorts appris, par onglet (me.spellbook = { ts, tabs = { { name, spells = { { id, n, r, p } } } } } :
-- sort, nom, rang, passif). Un seul rang par sort (le plus haut). Interface actuelle (C_SpellBook) ou ancienne.
local function scanSpellbook()
  local tabs = {}
  local function addTab(name, list)
    local seen, spells = {}, {}
    for _, s in ipairs(list) do
      local at = seen[s.n]
      if at then spells[at] = s else seen[s.n] = #spells + 1; spells[#spells + 1] = s end  -- rang suivant : remplace
    end
    if name and #spells > 0 then tabs[#tabs + 1] = { name = name, spells = spells } end
  end
  local book = C_SpellBook
  if book and book.GetNumSpellBookSkillLines and book.GetSpellBookSkillLineInfo and book.GetSpellBookItemInfo then
    local bank = Enum and Enum.SpellBookSpellBank and Enum.SpellBookSpellBank.Player or 0
    local types = Enum and Enum.SpellBookItemType or {}
    for line = 1, book.GetNumSpellBookSkillLines() or 0 do
      local info = book.GetSpellBookSkillLineInfo(line)
      if type(info) == "table" and not info.shouldHide then
        local list, first = {}, info.itemIndexOffset or 0
        for slot = first + 1, first + (info.numSpellBookItems or 0) do
          local item = book.GetSpellBookItemInfo(slot, bank)
          if type(item) == "table" and item.spellID and item.name and item.itemType ~= types.FutureSpell
            and item.itemType ~= types.Flyout then
            list[#list + 1] = { id = item.spellID, n = item.name, r = item.subName ~= "" and item.subName or nil,
              p = item.isPassive or nil }
          end
        end
        addTab(info.name, list)
      end
    end
  elseif GetNumSpellTabs and GetSpellTabInfo and GetSpellBookItemName then
    local kind = BOOKTYPE_SPELL or "spell"
    for t = 1, GetNumSpellTabs() or 0 do
      local name, _, offset, count = GetSpellTabInfo(t)
      local list = {}
      for slot = (offset or 0) + 1, (offset or 0) + (count or 0) do
        local spell, rank = GetSpellBookItemName(slot, kind)
        local what, id = GetSpellBookItemInfo and GetSpellBookItemInfo(slot, kind)
        if spell and id and what ~= "FUTURESPELL" then
          list[#list + 1] = { id = id, n = spell, r = rank ~= "" and rank or nil,
            p = IsPassiveSpell and IsPassiveSpell(slot, kind) and true or nil }
        end
      end
      addTab(name, list)
    end
  else
    return
  end
  if #tabs > 0 then me.spellbook = { ts = time(), tabs = tabs } end
end

local function scanSkills()
  local skills = {}
  if GetProfessions and GetProfessionInfo then
    local list = { GetProfessions() }  -- métier 1, métier 2, archéologie, pêche, cuisine (des trous possibles)
    for i = 1, 6 do
      if list[i] then
        local name, _, rank = GetProfessionInfo(list[i])
        if name then skills[name] = rank end
      end
    end
  elseif GetNumSkillLines then
    for i = 1, GetNumSkillLines() do
      local name, header, _, rank = GetSkillLineInfo(i)
      if name and not header then skills[name] = rank end
    end
  end
  me.professions = skills
end

-- Recettes d'une fenêtre de métier, ajoutées à celles déjà vues (un titre replié ou un filtre en cache une partie,
-- et une recette apprise ne s'oublie pas).
local function addRecipes(profession, count, info, link)
  if not profession or profession == "" or profession == "UNKNOWN" then return end
  me.recipes = me.recipes or {}
  local known = me.recipes[profession] or {}
  me.recipes[profession] = known
  for i = 1, count do
    local name, kind = info(i)
    if name and kind ~= "header" then
      local l = link(i)
      known[name] = { item = itemId(l), spell = l and tonumber(l:match("enchant:(%d+)")), name = name }
    end
  end
end

local function scanTradeSkill()
  if not GetTradeSkillLine then return end  -- jeu actuel : recettes lues par Trade.lua (C_TradeSkillUI)
  local profession = GetTradeSkillLine()
  addRecipes(profession, GetNumTradeSkills(), GetTradeSkillInfo, GetTradeSkillItemLink)
end

local function scanCraft()  -- Enchantement (et le dressage des familiers du chasseur, sans niveau : ignoré)
  if not GetCraftDisplaySkillLine or not GetNumCrafts then return end
  local profession, rank = GetCraftDisplaySkillLine()
  if not rank or rank == 0 then return end
  addRecipes(profession, GetNumCrafts(), function(i)
    local name, _, kind = GetCraftInfo(i)
    return name, kind
  end, GetCraftItemLink)
end

-- ------------------------------------------------------------------ infobulles

-- Prix marchand d'un exemplaire (0 : le marchand n'en veut pas ; nil : objet pas encore en cache ou API absente).
-- Les clients récents n'ont plus GetItemInfo, remplacé par C_Item.GetItemInfo.
local function vendorPrice(id)
  local getInfo = (C_Item and C_Item.GetItemInfo) or GetItemInfo
  if not getInfo then return nil end
  local ok, sell = pcall(function() return select(11, getInfo(id)) end)
  return ok and tonumber(sell) or nil
end

local function priceLines(tooltip, id, count)
  if not db.settings.tooltip or not WowPlannerData or not WowPlannerData.items then return end
  local p = WowPlannerData.items[id]
  if not p then return end
  local low, sold = p[1], p[3]  -- p[2], le prix médian, n'est plus affiché
  local n = (count and count > 1) and count or 1
  tooltip:AddDoubleLine(LOGO .. " " .. COLOR .. "HdV, plus bas (l'unité)|r", money(low), 1, 1, 1, 1, 1, 1)
  if n > 1 then
    tooltip:AddDoubleLine(COLOR .. "HdV, les " .. n .. "|r", money(low * n), 1, 1, 1, 1, 1, 1)
  end
  local neutral = p[4]  -- plus bas à l'HdV neutre de Baie-du-Butin (séparé de celui de l'Alliance)
  if neutral and neutral > 0 then
    local diff = math.floor((neutral - low) / low * 100 + 0.5)
    local r, g = diff > 0 and 1 or 0.3, diff > 0 and 0.55 or 1
    tooltip:AddDoubleLine(COLOR .. "Baie-du-Butin (l'unité)|r", money(neutral) .. " ("
      .. (diff > 0 and "+" or "") .. diff .. " %)", 1, 1, 1, r, g, 0.4)
  end
  -- Le jeu affiche le prix marchand de toute la pile : on donne celui d'un exemplaire, puis ce que rapporte l'HdV
  -- au plus bas actuel (moins la commission de 5 %) par rapport au marchand.
  local sell = vendorPrice(id)
  if sell and sell > 0 then
    tooltip:AddDoubleLine(COLOR .. "Marchand (l'unité)|r", money(sell), 1, 1, 1, 1, 1, 1)
    local diff = floor(low * n * (1 - AH_CUT)) - sell * n
    local label = n > 1 and ("les " .. n) or "l'unité"
    if diff >= 0 then
      tooltip:AddDoubleLine(COLOR .. "Bénéfice à l'HdV (" .. label .. ")|r", "+" .. money(diff), 1, 1, 1, 0.3, 1, 0.3)
    else
      tooltip:AddDoubleLine(COLOR .. "Perte à l'HdV (" .. label .. ")|r", "-" .. money(-diff), 1, 1, 1, 1, 0.35, 0.35)
    end
  end
  if sold and sold > 0 then
    tooltip:AddDoubleLine(COLOR .. "Ventes estimées|r", "~" .. sold .. " / jour", 1, 1, 1, 1, 1, 1)
  end
  local age = time() - (WowPlannerData.ts or 0)
  if age > 6 * 3600 then
    tooltip:AddLine("Prix du " .. date("%d/%m à %Hh", WowPlannerData.ts) .. " (lance le client, puis /wp maj)",
      0.6, 0.6, 0.6)
  end
end

-- Quantité de la pile survolée, lue sur le bouton du sac ou de la banque (sans toucher aux fonctions du jeu).
-- Boutons récents : sans nom, ils donnent leur sac (GetBagID) ; anciens : ContainerFrameNItemM, BankFrameItemN.
local function stackCount(tooltip)
  local owner = tooltip.GetOwner and tooltip:GetOwner()
  if not owner or not owner.GetID then return nil end
  local bag
  if owner.GetBagID then
    bag = owner:GetBagID()
  else
    local name = owner.GetName and owner:GetName()
    if not name then return nil end
    if name:match("^ContainerFrame%d+Item%d+$") then
      bag = owner:GetParent():GetID()
    elseif name:match("^BankFrameItem%d+$") then
      bag = BANK
    end
  end
  if not bag then return nil end
  local _, count = slotItem(bag, owner:GetID())
  return count
end

local function onItem(tooltip)
  local _, link = tooltip:GetItem()
  local id = itemId(link)
  if not id then return end
  -- Une erreur (API différente selon les clients) ne doit jamais casser l'infobulle du jeu.
  -- Erreurs gardées pour /wp (dépannage). Pile illisible : les prix s'affichent quand même, pour un exemplaire.
  local okCount, count = pcall(stackCount, tooltip)
  if not okCount then lastError, count = tostring(count), nil end
  local ok, err = pcall(priceLines, tooltip, id, count)
  if not ok then lastError = tostring(err) end
  if db.settings.tooltip and ns.scanLines then  -- relevé de l'HdV fait en jeu (Auction.lua)
    ok, err = pcall(ns.scanLines, tooltip, id)
    if not ok then lastError = tostring(err) end
  end
  if db.settings.tooltip and ns.commerceLines then  -- réputation Commerce (Commerce.lua)
    ok, err = pcall(ns.commerceLines, tooltip, id)
    if not ok then lastError = tostring(err) end
  end
end

local function hookTooltips()
  if TooltipDataProcessor and Enum and Enum.TooltipDataType then
    TooltipDataProcessor.AddTooltipPostCall(Enum.TooltipDataType.Item, function(tooltip)
      if tooltip == GameTooltip or tooltip == ItemRefTooltip then onItem(tooltip) end
    end)
  else
    GameTooltip:HookScript("OnTooltipSetItem", onItem)
    ItemRefTooltip:HookScript("OnTooltipSetItem", onItem)
  end
end

-- ------------------------------------------------------------------ commandes

SLASH_WOWPLANNER1 = "/wp"
SLASH_WOWPLANNER2 = "/wowplanner"
SlashCmdList.WOWPLANNER = function(text)
  local command = strlower(strtrim(text or ""))
  if command == "" and ns.toggleHub then
    ns.toggleHub()
  elseif command == "maj" or command == "reload" then
    ReloadUI()
  elseif command == "quetes" or command == "quêtes" or command == "donjons" then
    if ns.toggleQuests then ns.toggleQuests() end
  elseif command == "commerce" or command == "reputation" or command == "réputation" then
    if ns.toggleCommerce then ns.toggleCommerce() end
  elseif command == "metiers" or command == "métiers" or command == "metier" or command == "métier" then
    if ns.toggleTrade then ns.toggleTrade() end
  elseif command:match("^r%S-colte") then  -- « récolte » : le é peut sortir abîmé de strlower
    -- /wp recolte [herbes | minerais | coffres | carte | minimap]
    if ns.gatherCommand then ns.gatherCommand(command:match("^%S+%s+(%S+)")) end
  elseif command == "cd" or command:match("^cd%s") or command:match("^recharge") then
    -- /wp cd [on | off] : recettes à temps de recharge (transmutations…) de tous les persos, ou rappels.
    if ns.cooldownCommand then ns.cooldownCommand(command:match("^%S+%s+(%S+)")) end
  elseif command:match("^module") then
    -- /wp module : liste ; /wp module <nom> on | off : activer ou couper (pris en compte au /reload).
    local key, arg = command:match("^%S+%s+(%S+)%s*(%S*)")
    local known = false
    for _, m in ipairs(ns.MODULES) do known = known or m.key == key end
    if known and (arg == "on" or arg == "off") then
      ns.setModule(key, arg == "on")
      say("module " .. key .. (arg == "on" and " activé" or " désactivé") .. " : /reload pour l'appliquer partout.")
    else
      local parts = {}
      for _, m in ipairs(ns.MODULES) do
        parts[#parts + 1] = m.key .. (ns.on(m.key) and " (|cff7fff7factif|r)" or " (|cffff7f7fcoupé|r)")
      end
      say("modules : " .. table.concat(parts, ", ") .. ". /wp module <nom> on | off.")
    end
  elseif command == "vol" or command == "vols" then
    if ns.flightCommand then ns.flightCommand() end
  elseif command == "hdv" or command == "ah" then
    if ns.toggleAuctionPanel then ns.toggleAuctionPanel() end
  elseif command == "bouton" then
    if ns.toggleButton then ns.toggleButton() end
  elseif command == "reglages" or command == "réglages" or command == "options" then
    if ns.openSettings then ns.openSettings() end
  elseif command == "sorts" then
    -- Textes des sorts vus dans les journaux de combat, pour les bulles du site (lus à la demande, jamais au
    -- chargement : quelques centaines de sorts).
    if ns.readSpells then ns.readSpells() end
  elseif command:match("^journal") then
    -- /wp journal on | donjons | off : journal de combat tout le temps, en donjon et raid seulement, ou plus géré.
    local arg = command:match("^journal%s+(%S+)")
    local mode = ({ on = "always", donjons = "instances", donjon = "instances", off = "off" })[arg or ""]
    if mode and ns.setCombatLogMode then
      ns.setCombatLogMode(mode)
      say(({ always = "journal de combat enregistré tout le temps.",
        instances = "journal de combat enregistré en donjon et en raid seulement.",
        off = "journal de combat plus géré par l'addon." })[mode])
    else
      say("/wp journal on (tout le temps) · /wp journal donjons (donjons et raids) · /wp journal off.")
    end
  elseif command:match("^avance") or command:match("^avancé") then
    local arg = command:match("%s+(%S+)$")
    if (arg == "on" or arg == "off") and ns.setAdvancedLog then
      ns.setAdvancedLog(arg == "on")
      say("journal de combat avancé " .. (arg == "on" and "activé." or "désactivé."))
    else
      say("/wp avance on | off : journal de combat avancé (équipement, talents, points de vie).")
    end
  elseif command == "sacs" then
    -- Diagnostic : ce que l'addon lit dans chaque conteneur (y compris un cran au-delà des sacs portés).
    say("sacs portés : conteneurs 0 à " .. NUM_BAGS .. " (NUM_BAG_SLOTS=" .. tostring(NUM_BAG_SLOTS)
      .. ", NUM_REAGENTBAG_SLOTS=" .. tostring(NUM_REAGENTBAG_SLOTS) .. ").")
    for bag = 0, NUM_BAGS + 1 do
      local n, objects = slots(bag) or 0, 0
      for slot = 1, n do
        if slotItem(bag, slot) then objects = objects + 1 end
      end
      say("conteneur " .. bag .. " : " .. n .. " emplacements, " .. objects .. " occupés"
        .. (bag > NUM_BAGS and " (pas lu : au-delà des sacs portés)" or ""))
    end
    scanInventory()
    local kinds = 0
    for _ in pairs(me.bags) do kinds = kinds + 1 end
    say(kinds .. " objets différents notés dans tes sacs (envoyés au prochain /reload).")
  elseif command == "info" then
    say("version " .. VERSION .. ", par Raugdae, gratuit et libre (licence MIT, sans aucune garantie : voir "
      .. "LICENSE.txt dans le dossier de l'addon).")
    say("Logo créé par ideapub (ideapub.ch). Développé avec l'aide de l'IA Claude Code (Anthropic).")
    say("Site : wow.raug-info.ch · code : github.com/raugdae/wowplanner")
  elseif command == "off" or command == "on" then
    db.settings.tooltip = command == "on"
    say(db.settings.tooltip and "prix affichés dans les infobulles." or "prix masqués dans les infobulles.")
  else
    if WowPlannerData and WowPlannerData.ts then
      local n = 0
      for _ in pairs(WowPlannerData.items or {}) do n = n + 1 end
      say(n .. " objets, prix du " .. date("%d/%m à %H:%M", WowPlannerData.ts) .. ".")
    else
      say("pas encore de prix : lance le client WoW Planner, puis /wp maj.")
    end
    if WowPlannerData and WowPlannerData.dungeons then
      local total = WowPlannerData.total or 0
      say("quêtes de donjon : " .. total .. " connues, donneur repéré pour " .. (WowPlannerData.found or 0) .. "."
        .. (total == 0 and " Le site ne les a pas encore chargées (synchro des données)." or ""))
    else
      say("pas de quêtes de donjon dans les données : client WoW Planner 1.3 ou plus, puis /wp maj.")
    end
    say("/wp : fenêtre principale (onglets Quêtes, Métiers, Commerce, Hôtel des ventes, Récolte, Réglages) · /wp aide : cette aide · /wp quetes : quêtes de donjon (ou le bouton de la minimap) · /wp commerce : réputation Commerce au meilleur prix (clic droit sur le bouton) · /wp metiers : suivi des métiers (meilleures recettes pour monter ou pour gagner de l'or, composants, stock, prix) · /wp recolte : points de récolte (herbes, minerais, coffres) sur la carte et la minimap (/wp recolte test : diagnostic de la carte) · /wp module : modules de l'addon, à couper (/wp module recolte off) · /wp cd : recettes à temps de recharge (transmutations…) de tous tes persos, prêtes ou pas (/wp cd off : plus de rappels) · /wp vol : afficher ou masquer le compteur pendant les vols (durée des vols au survol des destinations chez le maître de vol) · /wp hdv : afficher ou masquer le panneau de l'hôtel des ventes (relevé complet, prix conseillé, listes d'achat) · /wp reglages : réglages (journal de combat…) · /wp sorts : lire le texte des sorts pour le site · /wp bouton : afficher ou masquer ce bouton · /wp maj : recharger l'interface pour prendre les derniers prix · /wp off, /wp on : prix dans les infobulles · /wp journal on | donjons | off : journal de combat · /wp sacs : ce que l'addon voit dans tes sacs · /wp info : à propos.")
    say("Banque " .. (me.bankAt and ("vue le " .. date("%d/%m à %H:%M", me.bankAt)) or "jamais ouverte : ouvre-la une fois") .. ".")
    if lastError then say("dernière erreur (à signaler) : " .. lastError) end
    if ns.tradeError then say("dernière erreur de la fenêtre de métier (à signaler) : " .. ns.tradeError) end
  end
end

-- ------------------------------------------------------------------ événements

local frame = CreateFrame("Frame")
frame:RegisterEvent("ADDON_LOADED")
frame:SetScript("OnEvent", function(_, event, arg)
  if event == "ADDON_LOADED" then
    if arg ~= ADDON then return end
    WowPlannerDB = WowPlannerDB or {}
    db = WowPlannerDB
    db.version = 1
    db.settings = db.settings or { tooltip = true }
    db.chars = db.chars or {}
    local key = UnitName("player") .. " - " .. GetRealmName()
    db.chars[key] = db.chars[key] or {}
    me = db.chars[key]
    ns.me = me
    me.name, me.realm = UnitName("player"), GetRealmName()
    me.class = select(2, UnitClass("player"))
    hookTooltips()
    for _, e in ipairs({ "PLAYER_LOGIN", "PLAYER_LOGOUT", "BAG_UPDATE", "PLAYER_MONEY", "SKILL_LINES_CHANGED",
      "BANKFRAME_OPENED", "BANKFRAME_CLOSED", "PLAYERBANKSLOTS_CHANGED", "TRADE_SKILL_SHOW", "TRADE_SKILL_UPDATE",
      "CRAFT_SHOW", "CRAFT_UPDATE" }) do
      frame:RegisterEvent(e)
    end
  elseif event == "PLAYER_LOGIN" then
    scanInventory()
    local ok, err = pcall(scanSkills)
    if not ok then lastError = tostring(err) end
    ok, err = pcall(scanSpellbook)
    if not ok then lastError = tostring(err) end
  elseif event == "PLAYER_LOGOUT" then
    scanInventory()  -- enregistré par le jeu juste après
    pcall(scanSpellbook)  -- sorts appris pendant la session
  elseif event == "BAG_UPDATE" or event == "PLAYERBANKSLOTS_CHANGED" then
    if bankOpen then scanBank() end
  elseif event == "PLAYER_MONEY" then
    me.money = GetMoney()
  elseif event == "SKILL_LINES_CHANGED" then
    pcall(scanSkills)
  elseif event == "BANKFRAME_OPENED" then
    bankOpen = true
    scanBank()
  elseif event == "BANKFRAME_CLOSED" then
    bankOpen = false
  elseif event == "TRADE_SKILL_SHOW" or event == "TRADE_SKILL_UPDATE" then
    local ok, err = pcall(scanTradeSkill)
    if not ok then lastError = tostring(err) end
  elseif event == "CRAFT_SHOW" or event == "CRAFT_UPDATE" then
    local ok, err = pcall(scanCraft)
    if not ok then lastError = tostring(err) end
  end
end)
