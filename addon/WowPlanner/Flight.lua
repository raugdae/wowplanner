-- WoW Planner : durée des vols. Chaque vol pris chez un maître de vol est chronométré du décollage à l'atterrissage
-- et noté pour tout le compte (WowPlannerDB.flights["départ>arrivée"] = { s = secondes, d = longueur du trajet sur la
-- carte des vols, c = continent, n = vols notés }). Sur la carte des vols, le survol d'une destination donne la durée
-- notée, ou une estimation (≈) d'après la longueur du trajet et la vitesse des vols déjà notés sur le même continent.
-- Au décollage, une barre affiche le temps écoulé et ce qu'il reste. Le client envoie les vols au site, qui les met en
-- commun : ceux de la guilde reviennent dans Data.lua (WowPlannerData.flights["départ>arrivée"] = {s, d, c}) et
-- servent quand le compte n'a pas encore pris le trajet.
--
-- Le jeu : TakeTaxiNode(i) part vers la destination i (crochet posé dessus) ; UnitOnTaxi("player") est vrai pendant le
-- vol ; GetNumRoutes(i) et TaxiGetSrcX/Y, TaxiGetDestX/Y(i, étape) donnent les étapes du trajet sur la carte des vols.

local ADDON, ns = ...
ns = ns or {}

local MIN_FLIGHT = 5     -- en dessous (déconnexion, vol annulé), le vol n'est pas noté
local TAKEOFF_WAIT = 10  -- secondes laissées au jeu pour mettre le joueur en vol après TakeTaxiNode
local CHECK_EVERY = 0.2

local origin            -- nom du maître de vol où la carte est ouverte
local flight            -- vol en cours : { from, to, d, c, asked, start, expected }

local function say(text)
  if ns.say then ns.say(text) else DEFAULT_CHAT_FRAME:AddMessage("WoW Planner : " .. text) end
end

local function db()
  WowPlannerDB = WowPlannerDB or {}
  WowPlannerDB.flights = WowPlannerDB.flights or {}
  WowPlannerDB.settings = WowPlannerDB.settings or { tooltip = true }
  if WowPlannerDB.settings.flightTimer == nil then WowPlannerDB.settings.flightTimer = true end
  return WowPlannerDB
end

local function key(from, to) return from .. ">" .. to end

-- « 2 min 05 », « 45 s »
local function duration(seconds)
  seconds = floor(seconds + 0.5)
  if seconds < 60 then return seconds .. " s" end
  return ("%d min %02d"):format(floor(seconds / 60), seconds % 60)
end
ns.flightDuration = duration

local function clock(seconds)
  seconds = math.max(0, floor(seconds + 0.5))
  return ("%d:%02d"):format(floor(seconds / 60), seconds % 60)
end

-- Continent où se trouve le joueur (les vitesses estimées ne mélangent pas Kalimdor et les Royaumes de l'Est).
local function continent()
  if not (C_Map and C_Map.GetBestMapForUnit) then return 0 end
  local map = C_Map.GetBestMapForUnit("player")
  for _ = 1, 10 do
    local info = map and C_Map.GetMapInfo and C_Map.GetMapInfo(map)
    if not info then break end
    if info.mapType and info.mapType <= 2 then return map end  -- 2 : continent (0 et 1 : cosmos, monde)
    map = info.parentMapID
  end
  return map or 0
end

-- Longueur du trajet vers la destination i : somme des étapes sur la carte des vols (coordonnées 0 à 1).
local function routeLength(i)
  if not (GetNumRoutes and TaxiGetSrcX) then return nil end
  local hops, total = GetNumRoutes(i) or 0, 0
  for hop = 1, hops do
    local dx = (TaxiGetDestX(i, hop) or 0) - (TaxiGetSrcX(i, hop) or 0)
    local dy = (TaxiGetDestY(i, hop) or 0) - (TaxiGetSrcY(i, hop) or 0)
    total = total + math.sqrt(dx * dx + dy * dy)
  end
  return total > 0 and total or nil
end

local function guildFlights()
  return WowPlannerData and type(WowPlannerData.flights) == "table" and WowPlannerData.flights or {}
end

-- Secondes par unité de trajet, d'après les vols notés sur ce continent (ceux du compte, puis ceux de la guilde).
local function pace(c)
  local s, d = 0, 0
  local own = db().flights
  for _, f in pairs(own) do
    if f.c == c and f.d and f.d > 0 and f.s then s, d = s + f.s, d + f.d end
  end
  for k, f in pairs(guildFlights()) do
    if not own[k] and f[3] == c and (f[2] or 0) > 0 and f[1] then s, d = s + f[1], d + f[2] end
  end
  return d > 0 and s / d or nil
end

-- Durée d'un vol : notée par le compte ou par la guilde (exacte), sinon estimée. Renvoie secondes, estimée
-- (vrai/faux), venue de la guilde (vrai/faux).
local function expected(from, to, length, c)
  local known = from and to and db().flights[key(from, to)]
  if known and known.s then return known.s, false end
  local guild = from and to and guildFlights()[key(from, to)]
  if guild and guild[1] then return guild[1], false, true end
  local p = length and pace(c)
  if p then return length * p, true end
  return nil
end
ns.flightTime = expected

-- ------------------------------------------------------------------ barre pendant le vol

local bar

local function buildBar()
  if bar then return bar end
  bar = CreateFrame("StatusBar", "WowPlannerFlightBar", UIParent, BackdropTemplateMixin and "BackdropTemplate" or nil)
  bar:SetSize(240, 18)
  bar:SetPoint("TOP", UIParent, "TOP", 0, -120)
  bar:SetStatusBarTexture("Interface\\TargetingFrame\\UI-StatusBar")
  bar:SetStatusBarColor(0.5, 0.75, 0.9)
  bar:SetMinMaxValues(0, 1)
  bar:SetMovable(true)
  bar:EnableMouse(true)
  bar:RegisterForDrag("LeftButton")
  bar:SetScript("OnDragStart", bar.StartMoving)
  bar:SetScript("OnDragStop", bar.StopMovingOrSizing)
  if bar.SetBackdrop then
    bar:SetBackdrop({ bgFile = "Interface\\Tooltips\\UI-Tooltip-Background",
      edgeFile = "Interface\\Tooltips\\UI-Tooltip-Border", edgeSize = 10,
      insets = { left = 2, right = 2, top = 2, bottom = 2 } })
    bar:SetBackdropColor(0, 0, 0, 0.6)
  end
  bar.title = bar:CreateFontString(nil, "OVERLAY", "GameFontNormalSmall")
  bar.title:SetPoint("BOTTOM", bar, "TOP", 0, 2)
  bar.text = bar:CreateFontString(nil, "OVERLAY", "GameFontHighlightSmall")
  bar.text:SetPoint("CENTER")
  bar:Hide()
  return bar
end

local function updateBar()
  if not (bar and flight and flight.start) then return end
  local elapsed = GetTime() - flight.start
  bar.title:SetText("Vol vers " .. flight.to)
  if flight.expected then
    local left = flight.expected - elapsed
    bar:SetValue(math.min(1, elapsed / flight.expected))
    bar.text:SetText(clock(elapsed) .. " / " .. (flight.estimated and "≈" or "") .. clock(flight.expected)
      .. (left > 0 and ("  (reste " .. clock(left) .. ")") or ""))
  else
    bar:SetValue(0)
    bar.text:SetText(clock(elapsed) .. "  (durée pas encore connue)")
  end
end

-- ------------------------------------------------------------------ vol en cours

local function landed()
  local f = flight
  flight = nil
  if bar then bar:Hide() end
  if not (f and f.start) then return end
  local seconds = GetTime() - f.start
  if seconds < MIN_FLIGHT then return end
  local flights = db().flights
  local old = flights[key(f.from, f.to)]
  flights[key(f.from, f.to)] = { s = floor(seconds + 0.5), d = f.d, c = f.c, n = (old and old.n or 0) + 1, t = time() }
  if not old then
    say("vol " .. f.from .. " → " .. f.to .. " : " .. duration(seconds) .. " (noté).")
  end
end

local watcher = CreateFrame("Frame")
local since = 0
watcher:SetScript("OnUpdate", function(_, dt)
  since = since + (dt or 0)
  if since < CHECK_EVERY or not flight then return end
  since = 0
  local onTaxi = UnitOnTaxi and UnitOnTaxi("player")
  if not flight.start then
    if onTaxi then
      flight.start = GetTime()
      if db().settings.flightTimer then
        buildBar():Show()
      end
    elseif GetTime() - flight.asked > TAKEOFF_WAIT then
      flight = nil  -- pas parti (pas assez d'argent, monture, combat…)
    end
  elseif not onTaxi then
    landed()
  end
  updateBar()
end)

local function takeTaxi(i)
  if not ns.on("vols") then return end
  if not (origin and TaxiNodeName) then return end
  local to = TaxiNodeName(i)
  if not to or to == origin then return end
  local d, c = routeLength(i), continent()
  local seconds, estimated = expected(origin, to, d, c)
  flight = { from = origin, to = to, d = d, c = c, asked = GetTime(), expected = seconds, estimated = estimated }
end
ns.takeTaxi = takeTaxi

-- ------------------------------------------------------------------ carte des vols

local function currentNode()
  for i = 1, (NumTaxiNodes and NumTaxiNodes() or 0) do
    if TaxiNodeGetType(i) == "CURRENT" then return TaxiNodeName(i) end
  end
end

-- Lignes ajoutées à l'infobulle d'une destination de la carte des vols.
local function tooltipLine(i)
  if not origin or TaxiNodeGetType(i) ~= "REACHABLE" then return nil end
  local seconds, estimated, guild = expected(origin, TaxiNodeName(i), routeLength(i), continent())
  if not seconds then return "Durée du vol : pas encore connue", 0.6, 0.6, 0.6 end
  if estimated then return "Durée du vol : ≈ " .. duration(seconds) .. " (estimation)", 0.8, 0.8, 0.5 end
  return "Durée du vol : " .. duration(seconds) .. (guild and " (guilde)" or ""), 0.5, 0.85, 1
end
ns.flightTooltipLine = tooltipLine

local function onButtonEnter(button)
  if not ns.on("vols") then return end
  local i = button and button.GetID and button:GetID()
  if not i or not GameTooltip then return end
  local text, r, g, b = tooltipLine(i)
  if text then
    GameTooltip:AddLine(text, r, g, b)
    GameTooltip:Show()
  end
end

-- Sans TaxiNodeOnButtonEnter (autre version de l'interface) : crochet sur le survol de chaque bouton de destination.
local hooked = {}
local function hookButtons()
  for i = 1, (NumTaxiNodes and NumTaxiNodes() or 0) do
    local button = _G["TaxiButton" .. i]
    if button and button.HookScript and not hooked[button] then
      hooked[button] = true
      button:HookScript("OnEnter", onButtonEnter)
    end
  end
end

local events = CreateFrame("Frame")
events:RegisterEvent("TAXIMAP_OPENED")
events:RegisterEvent("PLAYER_LOGIN")
events:SetScript("OnEvent", function(_, event)
  if not ns.on("vols") then return end
  if event == "TAXIMAP_OPENED" then
    origin = currentNode()
    if not TaxiNodeOnButtonEnter then hookButtons() end
  elseif event == "PLAYER_LOGIN" then
    db()
    if hooksecurefunc then
      hooksecurefunc("TakeTaxiNode", takeTaxi)
      if TaxiNodeOnButtonEnter then hooksecurefunc("TaxiNodeOnButtonEnter", onButtonEnter) end
    end
  end
end)

-- ------------------------------------------------------------------ options

function ns.flightOption() return db().settings.flightTimer end

function ns.setFlightOption(on)
  db().settings.flightTimer = on and true or false
  if not on and bar then bar:Hide() end
  if on and flight and flight.start then buildBar():Show() end
end

-- /wp vol : barre pendant les vols ou pas ; nombre de vols notés.
function ns.flightCommand()
  if not ns.on("vols") then return ns.moduleOff("vols") end
  local n = 0
  for _ in pairs(db().flights) do n = n + 1 end
  ns.setFlightOption(not ns.flightOption())
  say("compteur de vol " .. (ns.flightOption() and "affiché" or "masqué") .. " ; " .. n .. " trajet(s) chronométré(s).")
end
