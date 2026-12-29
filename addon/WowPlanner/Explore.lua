-- WoW Planner : hauts faits d'exploration et vitesse de monture, envoyés au site avec l'inventaire.
--
-- Hauts faits d'exploration : reconnus à leurs critères (type 43, explorer une zone), sans numéro en dur. Les
-- catégories sont parcourues une fois à la connexion (une par image, pour ne pas figer le jeu), puis seuls les hauts
-- faits trouvés sont relus : à la connexion, et 5 s après le dernier CRITERIA_UPDATE / ACHIEVEMENT_EARNED (au plus
-- 30 s d'attente, l'événement est très bavard). Rangé dans le perso :
--   me.explore = { t = relevé, a = { [haut fait] = { c = terminé, d = date d'obtention (midi), k = { { id = critère,
--     a = zone (assetID), n = nom, f = découvert } } } } }
-- Sans API des hauts faits (GetAchievementInfo absent), rien n'est fait.
--
-- Vitesse de monture : vitesse de course (GetUnitSpeed, m/s : 7 à pied, 11,2 monture 60 %, 14 monture 100 %) lue
-- toutes les 10 s quand le perso est monté, hors vol de taxi et nage ; la dernière lecture est gardée (pas la plus
-- haute : un bonus passager ne reste pas). me.mount = { s = vitesse, t = lecture }.

local ADDON, ns = ...
ns = ns or {}

local EXPLORE_TYPE = 43  -- critère « explorer une zone »
local DELAY = 5          -- secondes de calme avant un relevé
local MAX_WAIT = 30      -- relevé forcé après ce délai même si les événements continuent
local MOUNT_EVERY = 10
local MIN_MOUNT = 8      -- en dessous : pas une monture (à pied, ralenti)

local ids            -- hauts faits d'exploration trouvés (nil : pas encore cherchés)
local searching      -- recherche en cours
local firstEvent, lastEvent, pending

local function now() return GetTime and GetTime() or 0 end

local function after(seconds, fn)
  if C_Timer and C_Timer.After then C_Timer.After(seconds, fn) else fn() end
end

local function available()
  return GetAchievementInfo and GetAchievementNumCriteria and GetAchievementCriteriaInfo and true or false
end

-- Le haut fait a-t-il au moins un critère d'exploration ?
local function isExploration(id)
  for i = 1, GetAchievementNumCriteria(id) or 0 do
    local _, kind = GetAchievementCriteriaInfo(id, i)
    if kind == EXPLORE_TYPE then return true end
  end
  return false
end

-- Date d'obtention (année sur 2 chiffres) → horodatage à midi.
local function earned(month, day, year)
  month, day, year = tonumber(month), tonumber(day), tonumber(year)
  if not (month and day and year) or month < 1 then return nil end
  if year < 100 then year = year + 2000 end
  local ok, t = pcall(time, { year = year, month = month, day = day, hour = 12 })
  return ok and t or nil
end

local function readOne(id)
  local _, _, _, completed, month, day, year = GetAchievementInfo(id)
  local entry = { c = completed and true or false, d = completed and earned(month, day, year) or nil, k = {} }
  for i = 1, GetAchievementNumCriteria(id) or 0 do
    local name, kind, done, _, _, _, _, asset, _, criteria = GetAchievementCriteriaInfo(id, i)
    if kind == EXPLORE_TYPE then
      entry.k[#entry.k + 1] = { id = tonumber(criteria) or i, a = tonumber(asset) or 0, n = name or "",
        f = done and true or false }
    end
  end
  return entry
end

local function scan()
  local me = ns.me
  if not (me and ids and available()) then return end
  local a = {}
  for _, id in ipairs(ids) do
    local ok, entry = pcall(readOne, id)
    if ok and entry and #entry.k > 0 then a[id] = entry end
  end
  if next(a) then me.explore = { t = time(), a = a } end
end

-- Recherche des hauts faits d'exploration : une catégorie par image, puis premier relevé.
local function search()
  if ids or searching or not (available() and GetCategoryList and GetCategoryNumAchievements) then return end
  local ok, list = pcall(GetCategoryList)
  if not ok or type(list) ~= "table" then return end
  searching = true
  local found, seen, index = {}, {}, 0
  local function step()
    index = index + 1
    local cat = list[index]
    if cat == nil then
      ids, searching = found, false
      pcall(scan)
      return
    end
    pcall(function()
      for i = 1, GetCategoryNumAchievements(cat) or 0 do
        local id = GetAchievementInfo(cat, i)
        if id and not seen[id] then
          seen[id] = true
          local okKind, yes = pcall(isExploration, id)
          if okKind and yes then found[#found + 1] = id end
        end
      end
    end)
    after(0, step)
  end
  step()
end

-- Relevé regroupé : DELAY s après le dernier événement, MAX_WAIT s au plus après le premier.
local function wait()
  pending = true
  after(DELAY, function()
    local t = now()
    if t - lastEvent < DELAY and t - firstEvent < MAX_WAIT then return wait() end
    pending, firstEvent = false, nil
    pcall(scan)
  end)
end

local function changed()
  if not ids then return end  -- la recherche finit par un relevé
  local t = now()
  firstEvent, lastEvent = firstEvent or t, t
  if not pending then wait() end
end

-- ------------------------------------------------------------------ vitesse de monture

local function readMount()
  local me = ns.me
  if not (me and IsMounted and GetUnitSpeed and IsMounted()) then return end
  if UnitOnTaxi and UnitOnTaxi("player") then return end
  if IsSwimming and IsSwimming() then return end
  local speed = tonumber((select(2, GetUnitSpeed("player"))))
  if not speed or speed < MIN_MOUNT then return end
  me.mount = { s = floor(speed * 10 + 0.5) / 10, t = time() }
end
ns.readMount = readMount

-- ------------------------------------------------------------------ événements

local frame = CreateFrame("Frame")
frame:RegisterEvent("PLAYER_LOGIN")
frame:RegisterEvent("PLAYER_LOGOUT")
for _, e in ipairs({ "CRITERIA_UPDATE", "ACHIEVEMENT_EARNED", "PLAYER_MOUNT_DISPLAY_CHANGED" }) do
  pcall(frame.RegisterEvent, frame, e)  -- événement inconnu de certains clients : ignoré
end
frame:SetScript("OnEvent", function(_, event)
  if event == "PLAYER_LOGIN" then
    after(5, function() pcall(search) end)
  elseif event == "PLAYER_LOGOUT" then
    pcall(scan)
  elseif event == "CRITERIA_UPDATE" or event == "ACHIEVEMENT_EARNED" then
    changed()
  elseif event == "PLAYER_MOUNT_DISPLAY_CHANGED" then
    after(1, function() pcall(readMount) end)  -- la vitesse change un peu après l'événement
  end
end)

local elapsed = 0
frame:SetScript("OnUpdate", function(_, dt)
  elapsed = elapsed + (dt or 0)
  if elapsed < MOUNT_EVERY then return end
  elapsed = 0
  pcall(readMount)
end)
