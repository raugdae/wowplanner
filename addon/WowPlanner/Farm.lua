-- WoW Planner : sessions de farm. Une session compte ce qui est obtenu pendant qu'elle tourne : objets ramassés
-- (messages « Vous recevez le butin : … » du jeu : monstres, herbes, filons, dépeçage…), or ramassé, récoltes par
-- point, zones traversées et durée active ; sa valeur et ses po/h s'affichent dans la fenêtre Récolte. Les sessions
-- terminées sont gardées (KEEP au plus) et envoyées au site par le client (page « Mes sessions »).
--
-- Rien d'autre n'est compté : ni le contenu des sacs, ni la banque, le courrier, un échange, l'HdV (aucun message de
-- butin), ni un craft (« Vous créez : … ») ou une récompense de quête (« Vous recevez l'objet : … »).
--
-- Règles de temps :
-- * la session démarre toute seule à la première récolte (ou avec le bouton « Démarrer », pour farmer des monstres) ;
--   elle est à un perso : changer de perso la termine ;
-- * la durée active n'avance que connecté (rien hors ligne, même après un /reload ou une déconnexion) ;
-- * sans aucun gain pendant IDLE secondes, le chrono s'arrête ; il repart au gain suivant (une pause ne coûte donc
--   au plus que IDLE secondes) ;
-- * FORGOTTEN secondes sans gain (connecté ou non) : la session oubliée est terminée à l'heure de son dernier gain.
--
-- WowPlannerDB.farm = { current = session en cours ou nil, done = { sessions terminées, la plus ancienne d'abord } }.
-- Session : { id, char, realm, start, stop, last = dernier gain, active = secondes, zones = { [clé] = { m = carte,
-- n = nom, s = secondes } }, items = { [objet] = quantité }, names = { [objet] = nom }, nodes = { [point] = récoltes },
-- harvests, money = cuivre ramassé, note, value, perHour, priceTs = date des prix utilisés, approx }.

local ADDON, ns = ...
ns = ns or {}

local IDLE = 600
local FORGOTTEN = 7200
local KEEP = 200
local MAX_TICK = 30   -- écart plus long entre deux tops (chargement, gel du jeu) : pas compté
local AH_CUT = 0.05
local NOTE_MAX = 80

local function store()
  WowPlannerDB = WowPlannerDB or {}
  local f = WowPlannerDB.farm
  if type(f) ~= "table" then
    f = {}
    WowPlannerDB.farm = f
  end
  f.done = f.done or {}
  return f
end

local function whoAmI()
  return UnitName and UnitName("player") or "?", GetRealmName and GetRealmName() or nil
end

-- ------------------------------------------------------------------ prix

-- Meilleure vente d'un exemplaire, comme sur le site (inventaire, profit.raw_unit) : prix le plus bas à l'HdV moins
-- 5 % (relevé fait en jeu s'il est plus récent que les prix du site), ou prix du marchand s'il est meilleur. Renvoie
-- le prix, sa source (« hdv » ou « marchand ») et la date du relevé de l'HdV ; nil sans aucun prix.
function ns.farmUnitValue(id)
  local d = WowPlannerData
  local siteTs = d and d.ts or 0
  local ah, ts
  local scan = WowPlannerDB and WowPlannerDB.scans and WowPlannerDB.scans.alliance
  if scan and (scan.ts or 0) > siteTs and scan.data then
    local price = ("," .. scan.data):match("," .. id .. ":(%d+):")
    if price then ah, ts = tonumber(price), scan.ts end
  end
  if not ah then
    local p = d and d.items and d.items[id]
    if p and p[1] and p[1] > 0 then ah, ts = p[1], siteTs end
  end
  local net = ah and math.floor(ah * (1 - AH_CUT)) or 0
  local vendor = GetItemInfo and select(11, GetItemInfo(id)) or 0
  vendor = tonumber(vendor) or 0
  if vendor > 0 and vendor >= net then return vendor, "marchand", nil end
  if net > 0 then return net, "hdv", ts end
  return nil
end
ns.gatherPrice = ns.farmUnitValue

-- ------------------------------------------------------------------ bilan

local function report(s)
  if not s then return { nodes = 0, elapsed = 0, value = 0, items = {}, quantity = 0, money = 0, unpriced = {} } end
  local items, value, qty, unpriced, priceTs = {}, s.money or 0, 0, {}, nil
  for id, q in pairs(s.items or {}) do
    local unit, _, ts = ns.farmUnitValue(id)
    local name = s.names and s.names[id] or ("objet " .. id)
    if unit then
      value = value + unit * q
      if ts and ts > (priceTs or 0) then priceTs = ts end
    else
      unpriced[#unpriced + 1] = name
    end
    items[#items + 1] = { id, name, q, unit and unit * q or 0 }
    qty = qty + q
  end
  table.sort(items, function(a, b) if a[4] ~= b[4] then return a[4] > b[4] end return a[3] > b[3] end)
  table.sort(unpriced)
  local zones = {}
  for _, z in pairs(s.zones or {}) do zones[#zones + 1] = z end
  table.sort(zones, function(a, b) return (a.s or 0) > (b.s or 0) end)
  local active = s.active or 0
  local nodes = s.harvests or 0
  return { nodes = nodes, elapsed = active, value = value, items = items, quantity = qty, money = s.money or 0,
    running = s == store().current, unpriced = unpriced, zones = zones, note = s.note, priceTs = priceTs,
    perHour = active >= 60 and math.floor(value * 3600 / active) or nil,
    perNode = nodes > 0 and math.floor(value / nodes) or nil, approx = s.approx }
end

-- Valeur, po/h et date des prix gardés avec la session (ce que l'addon affichait), pour le site.
local function snapshot(s)
  local r = report(s)
  s.value, s.perHour, s.priceTs = r.value, r.perHour, r.priceTs
end

-- ------------------------------------------------------------------ cycle de vie

local function hasGains(s)
  return (s.harvests or 0) > 0 or (s.money or 0) > 0 or next(s.items or {}) ~= nil
end

local function close(at)
  local f = store()
  local s = f.current
  if not s then return end
  f.current = nil
  s.stop = math.max(s.start, at or s.last or s.start)
  s.tick = nil
  snapshot(s)
  if not hasGains(s) then return end
  f.done[#f.done + 1] = s
  while #f.done > KEEP do table.remove(f.done, 1) end
end

local function start()
  local f = store()
  if f.current then return f.current end
  local now = time()
  local char, realm = whoAmI()
  f.current = { id = now .. "-" .. math.random(100000, 999999), char = char, realm = realm, start = now, last = now,
    active = 0, tick = now, zones = {}, items = {}, names = {}, nodes = {}, harvests = 0, money = 0 }
  return f.current
end

-- Session d'un autre perso, ou oubliée : terminée (à son dernier gain).
local function maintain()
  local s = store().current
  if not s then return nil end
  if s.char ~= (whoAmI()) or time() - (s.last or s.start) > FORGOTTEN then
    close(s.last)
    return nil
  end
  return s
end

local function zoneKey()
  local map = C_Map and C_Map.GetBestMapForUnit and C_Map.GetBestMapForUnit("player")
  local info = map and C_Map.GetMapInfo and C_Map.GetMapInfo(map)
  local name = info and info.name or (GetRealZoneText and GetRealZoneText()) or nil
  if not map and not name then return nil end
  return tostring(map or name), map, name
end

-- Un top d'horloge (chaque seconde) : durée active et temps passé dans la zone, jusqu'à IDLE après le dernier gain.
local function tick()
  local s = maintain()
  if not s then return end
  local now = time()
  local from = s.tick
  s.tick = now
  if not from or now - from <= 0 or now - from > MAX_TICK then return end
  local to = math.min(now, (s.last or s.start) + IDLE)
  if to <= from then return end
  local secs = to - from
  s.active = (s.active or 0) + secs
  local key, map, name = zoneKey()
  if key then
    local z = s.zones[key] or { m = map, n = name, s = 0 }
    z.s = z.s + secs
    z.n = name or z.n
    s.zones[key] = z
  end
end
ns.farmTick = tick

local function gain(s)
  tick()   -- le temps jusqu'ici d'abord (sinon la pause avant ce gain compterait)
  s.last = time()
  s.tick = s.tick or s.last
  snapshot(s)
end

-- Récolte réussie (Gather.lua) : démarre la session au besoin, compte le point.
function ns.farmHarvest(name)
  local s = maintain() or start()
  s.harvests = (s.harvests or 0) + 1
  s.nodes[name] = (s.nodes[name] or 0) + 1
  gain(s)
end

-- ------------------------------------------------------------------ messages de butin et d'argent

local function pattern(fmt)
  if type(fmt) ~= "string" or fmt == "" then return nil end
  fmt = fmt:gsub("%%%d%$", "%%")                         -- « %1$s » des traductions
  fmt = fmt:gsub("([%(%)%.%+%-%*%?%[%]%^%$])", "%%%1")    -- caractères spéciaux des motifs Lua
  fmt = fmt:gsub("%%s", "(.+)")
  fmt = fmt:gsub("%%d", "(%%d+)")
  return "^" .. fmt .. "$"
end

local lootPatterns, moneyPatterns, coinPatterns
local function buildPatterns()
  lootPatterns = {
    { pattern(LOOT_ITEM_SELF_MULTIPLE or "You receive loot: %sx%d."), true },
    { pattern(LOOT_ITEM_SELF or "You receive loot: %s."), false },
  }
  moneyPatterns = { pattern(YOU_LOOT_MONEY or "You loot %s"), pattern(LOOT_MONEY_SPLIT or "Your share of the loot is %s.") }
  coinPatterns = {
    { (GOLD_AMOUNT or "%d Gold"):gsub("%%d", "(%%d+)"), 10000 },
    { (SILVER_AMOUNT or "%d Silver"):gsub("%%d", "(%%d+)"), 100 },
    { (COPPER_AMOUNT or "%d Copper"):gsub("%%d", "(%%d+)"), 1 },
  }
end

-- « Vous recevez le butin : [objet]x3. » -> objet, nom, quantité ; nil pour tout autre message.
function ns.parseLootMessage(msg)
  if not lootPatterns then buildPatterns() end
  for _, p in ipairs(lootPatterns) do
    if p[1] then
      local link, qty = msg:match(p[1])
      if link then
        local id = tonumber(link:match("item:(%d+)"))
        if id then return id, link:match("%[(.-)%]"), p[2] and tonumber(qty) or 1 end
      end
    end
  end
  return nil
end

-- « Vous ramassez 1 Or, 5 Argent, 3 Cuivre » -> cuivre ; nil pour tout autre message.
function ns.parseMoneyMessage(msg)
  if not moneyPatterns then buildPatterns() end
  for _, p in ipairs(moneyPatterns) do
    local text = p and msg:match(p)
    if text then
      local total = 0
      for _, c in ipairs(coinPatterns) do
        local n = text:match(c[1])
        if n then total = total + tonumber(n) * c[2] end
      end
      return total > 0 and total or nil
    end
  end
  return nil
end

-- ------------------------------------------------------------------ commandes de la fenêtre Récolte

function ns.gatherSessionReport()
  local f = store()
  local s = maintain() or f.done[#f.done]
  return report(s)
end

function ns.startFarmSession() return start() end

function ns.stopGatherSession()
  tick()
  close(time())
end

-- « Nouvelle session » : termine celle en cours et en démarre une autre tout de suite.
function ns.resetGatherSession()
  ns.stopGatherSession()
  start()
end

-- Nom ou note de la session (en cours, sinon la dernière terminée).
function ns.setFarmNote(text)
  local f = store()
  local s = f.current or f.done[#f.done]
  if not s then return end
  text = tostring(text or ""):gsub("^%s+", ""):gsub("%s+$", "")
  s.note = text ~= "" and text:sub(1, NOTE_MAX) or nil
end

-- Ancienne session de cueillette (addon 1.18 ou moins : une seule, sans durée active ni zones) : gardée comme
-- session terminée, marquée approximative.
local function migrate()
  local old = WowPlannerDB and WowPlannerDB.gatherSession
  if type(old) ~= "table" then return end
  WowPlannerDB.gatherSession = nil
  if not old.start or (old.nodes or 0) == 0 then return end
  local char, realm = whoAmI()
  local stop = old.stop or old.last or old.start
  local s = { id = "old-" .. old.start, char = char, realm = realm, start = old.start, stop = stop,
    last = old.last or stop, active = math.max(0, stop - old.start), zones = {}, items = {}, names = {}, nodes = {},
    harvests = old.nodes, money = 0, approx = true }
  for id, q in pairs(old.items or {}) do s.items[id] = q end
  for id, n in pairs(old.names or {}) do s.names[id] = n end
  snapshot(s)
  local f = store()
  table.insert(f.done, s)
end

-- ------------------------------------------------------------------ événements

local events = CreateFrame("Frame")
for _, e in ipairs({ "PLAYER_LOGIN", "PLAYER_LOGOUT", "CHAT_MSG_LOOT", "CHAT_MSG_MONEY" }) do events:RegisterEvent(e) end
events:SetScript("OnEvent", function(_, event, msg)
  if event == "PLAYER_LOGIN" then
    migrate()
    local s = maintain()
    if s then s.tick = time() end   -- le temps hors ligne (ou pendant le /reload) ne compte pas
    return
  end
  if event == "PLAYER_LOGOUT" then
    local s = store().current
    if s then tick(); snapshot(s) end
    return
  end
  if not ns.on("recolte") or type(msg) ~= "string" then return end
  local s = maintain()
  if not s then return end
  if event == "CHAT_MSG_LOOT" then
    local id, name, qty = ns.parseLootMessage(msg)
    if not id then return end
    s.items[id] = (s.items[id] or 0) + qty
    s.names[id] = name or s.names[id]
    gain(s)
  elseif event == "CHAT_MSG_MONEY" then
    local copper = ns.parseMoneyMessage(msg)
    if not copper then return end
    s.money = (s.money or 0) + copper
    gain(s)
  end
  if ns.refreshGatherWindow then ns.refreshGatherWindow() end
end)

local ticker, elapsed = CreateFrame("Frame"), 0
ticker:SetScript("OnUpdate", function(_, dt)
  elapsed = elapsed + (dt or 0)
  if elapsed < 1 then return end
  elapsed = 0
  if store().current then tick() end
end)
