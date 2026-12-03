-- WoW Planner : textes des sorts, lus dans le jeu pour les bulles des Journaux de combat du site.
--
-- Blizzard ne publie pas les sorts de Forever. Deux sources :
-- - tout seul : l'addon note les sorts vus en combat (lancés ou reçus par toi, ton groupe ou ton raid) et lit leur
--   texte une fois sorti du combat, sans rien dire ; il lit aussi, quelques secondes après le chargement, ceux que le
--   site demande dans Data.lua (WowPlannerData.spells : sorts vus dans les journaux dont il n'a pas le texte) ;
-- - à la main : le bouton de la page de réglages (ou /wp sorts) lit tout de suite ceux que le site demande.
-- Lecture par petits paquets pour ne pas figer le jeu ; textes gardés dans WowPlannerDB.spells, que le jeu enregistre à
-- la déconnexion ou au /reload, et que le client WoW Planner envoie alors au site.

local ADDON, ns = ...
ns = ns or {}

local BATCH, PAUSE = 25, 0.2  -- sorts par paquet, secondes entre deux paquets
local WAIT = 3                -- secondes laissées au jeu pour charger les derniers sorts
local MAX_QUEUE = 3000          -- sorts notés en attente de lecture
local GROUP = 0x7              -- drapeaux du journal : moi, mon groupe, mon raid
local running = false
local queue, queued = {}, {}

local function say(text)
  if ns.say then ns.say(text) else DEFAULT_CHAT_FRAME:AddMessage("WoW Planner : " .. text) end
end

local function store()
  WowPlannerDB = WowPlannerDB or {}
  WowPlannerDB.spells = WowPlannerDB.spells or {}
  return WowPlannerDB.spells
end

-- Sorts demandés par le site et pas encore lus (ou lus dans une autre langue du jeu).
function ns.spellsToRead()
  local wanted = WowPlannerData and WowPlannerData.spells or {}
  local have, locale = store(), GetLocale and GetLocale() or ""
  local out = {}
  for _, id in ipairs(wanted) do
    local entry = have[id]
    if not entry or entry.l ~= locale then out[#out + 1] = id end
  end
  return out
end

function ns.spellsReading() return running end

local function api(name)
  if C_Spell and C_Spell[name] then return C_Spell[name] end
  return _G[name]
end

local function spellName(id)
  local getName = api("GetSpellName")
  if getName then return getName(id) end
  local info = GetSpellInfo and GetSpellInfo(id)
  if type(info) == "table" then return info.name end
  return info
end

-- Lit un sort ; done(id, nom, description) est appelé tout de suite ou quand le jeu a chargé le sort.
local function readOne(id, done)
  if Spell and Spell.CreateFromSpellID then
    local spell = Spell:CreateFromSpellID(id)
    if spell:IsSpellEmpty() then return done(id, nil, nil) end
    spell:ContinueOnSpellLoad(function() done(id, spell:GetSpellName(), spell:GetSpellDescription()) end)
  else
    local describe = api("GetSpellDescription")
    done(id, spellName(id), describe and describe(id) or nil)
  end
end

-- Lit une liste de sorts, par paquets. quiet : sans message (lecture automatique) ; onChange (facultatif) est
-- appelé à chaque paquet et à la fin.
local function readList(todo, quiet, onChange)
  local have, locale = store(), GetLocale and GetLocale() or ""
  local found, unknown, index = 0, 0, 1
  running = true
  if not quiet then say(("lecture de %d sort(s) pour le site…"):format(#todo)) end

  local function done(id, name, description)
    if name and name ~= "" then
      have[id] = { n = name, d = description or "", l = locale }
      found = found + 1
    else
      have[id] = { l = locale }  -- sort inconnu du jeu : le site ne le redemandera pas
      unknown = unknown + 1
    end
  end

  local function finish()
    running = false
    if not quiet then
      say(("%d texte(s) de sort lu(s)%s. Déconnecte-toi ou tape /reload : le client WoW Planner les enverra au site.")
        :format(found, unknown > 0 and (", %d sort(s) inconnu(s) du jeu"):format(unknown) or ""))
    end
    if onChange then onChange() end
  end

  local function step()
    local last = math.min(index + BATCH - 1, #todo)
    for i = index, last do readOne(todo[i], done) end
    index = last + 1
    if onChange then onChange() end
    if index <= #todo then
      C_Timer.After(PAUSE, step)
    else
      C_Timer.After(WAIT, finish)
    end
  end

  if C_Timer and C_Timer.After then
    step()
  else  -- très vieux client : tout d'un coup
    for _, id in ipairs(todo) do readOne(id, done) end
    finish()
  end
end

-- Bouton des réglages et /wp sorts : les sorts demandés par le site, tout de suite.
function ns.readSpells(onChange)
  if running then
    say("lecture des sorts déjà en cours…")
    return
  end
  local todo = ns.spellsToRead()
  if #todo == 0 then
    say(WowPlannerData and WowPlannerData.spells and "tous les sorts demandés par le site sont déjà lus."
      or "aucun sort demandé : laisse le client WoW Planner mettre à jour les données, puis /wp maj.")
    return
  end
  readList(todo, false, onChange)
end

-- ------------------------------------------------------------------ lecture automatique

local function note(id)
  if type(id) ~= "number" or id <= 0 or queued[id] or #queue >= MAX_QUEUE then return end
  local entry = store()[id]
  if entry and entry.l == (GetLocale and GetLocale() or "") then return end
  queued[id] = true
  queue[#queue + 1] = id
end

-- Hors combat, lit ce qui a été noté (sans message).
local function drain()
  if running or #queue == 0 or (InCombatLockdown and InCombatLockdown()) then return end
  local todo = queue
  queue, queued = {}, {}
  readList(todo, true)
end

local band = bit and bit.band
local frame = CreateFrame("Frame")
frame:RegisterEvent("PLAYER_ENTERING_WORLD")
frame:RegisterEvent("PLAYER_REGEN_ENABLED")
if CombatLogGetCurrentEventInfo and band then frame:RegisterEvent("COMBAT_LOG_EVENT_UNFILTERED") end
frame:SetScript("OnEvent", function(_, event)
  if event == "COMBAT_LOG_EVENT_UNFILTERED" then
    local _, sub, _, _, _, srcFlags, _, _, _, dstFlags, _, spellId = CombatLogGetCurrentEventInfo()
    if spellId and (band(srcFlags or 0, GROUP) > 0 or band(dstFlags or 0, GROUP) > 0)
      and sub and (sub:sub(1, 6) == "SPELL_" or sub:sub(1, 6) == "RANGE_") then
      note(spellId)
    end
  elseif event == "PLAYER_REGEN_ENABLED" then
    if C_Timer and C_Timer.After then C_Timer.After(2, drain) end
  elseif event == "PLAYER_ENTERING_WORLD" and C_Timer and C_Timer.After and not frame.loaded then
    frame.loaded = true
    C_Timer.After(15, function()  -- après la connexion : ceux que le site demande
      if pcall(function() for _, id in ipairs(ns.spellsToRead()) do note(id) end end) then drain() end
    end)
  end
end)
