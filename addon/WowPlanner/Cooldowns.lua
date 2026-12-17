-- WoW Planner : recettes à temps de recharge (transmutations d'alchimie, étoffe lunaire…). Pour chaque perso, l'addon
-- note quand chaque recette sera de nouveau prête (WowPlannerDB.chars[…].cooldowns[recette] = { spell, ready } ; ready :
-- date, horloge du jeu) ; une fois prête, rappel dans le chat et à l'écran, puis toutes les 15 minutes tant qu'elle
-- n'est pas refaite. Les recettes des autres persos du compte sont rappelées aussi (option). Chaque recette peut être
-- tue (mute = true : Réglages, ou détail de la recette dans la fenêtre Métiers). /wp cd : la liste.
--
-- Relevé : à l'ouverture de la fenêtre de métier (C_TradeSkillUI.GetRecipeCooldown sur le jeu actuel,
-- GetTradeSkillCooldown sur les anciens clients), après chaque fabrication (temps de recharge du sort lancé), et à la
-- connexion pour les recettes déjà connues (temps de recharge du sort).

local ADDON, ns = ...
ns = ns or {}

local REMIND_EVERY = 15 * 60
local CHECK_EVERY = 5
local LOGIN_DELAY = 10      -- premier rappel quelques secondes après la connexion (l'interface finit de charger)
local MIN_COOLDOWN = 10 * 60  -- en dessous, ce n'est pas une recette à temps de recharge (temps de recharge global…)
-- Recettes à temps de recharge du jeu classique, suivies dès qu'elles sont apprises (même prêtes, jamais faites).
local KNOWN = {
  [11479] = true, [11480] = true, [17187] = true,               -- transmutations : fer en or, mithril en vrai-argent, arcanite
  [17559] = true, [17560] = true, [17561] = true, [17562] = true, -- transmutations élémentaires
  [17563] = true, [17564] = true, [17565] = true, [17566] = true,
  [25146] = true,                                                 -- transmutation : feu élémentaire
  [18560] = true,                                                 -- étoffe lunaire
}

local function say(text)
  if ns.say then ns.say(text) else DEFAULT_CHAT_FRAME:AddMessage("WoW Planner : " .. text) end
end

local function settings()
  WowPlannerDB = WowPlannerDB or {}
  WowPlannerDB.settings = WowPlannerDB.settings or { tooltip = true }
  local s = WowPlannerDB.settings
  if s.cooldownAlerts == nil then s.cooldownAlerts = true end
  if s.cooldownAlts == nil then s.cooldownAlts = true end
  return s
end

local function mine()
  local m = ns.me
  if not m then return nil end
  m.cooldowns = m.cooldowns or {}
  return m.cooldowns
end

-- « 5 h 12 », « 14 min », « 40 s »
local function left(seconds)
  seconds = math.max(0, floor(seconds))
  if seconds >= 86400 then return ("%d j %d h"):format(floor(seconds / 86400), floor(seconds % 86400 / 3600)) end
  if seconds >= 3600 then return ("%d h %02d"):format(floor(seconds / 3600), floor(seconds % 3600 / 60)) end
  if seconds >= 60 then return floor(seconds / 60) .. " min" end
  return seconds .. " s"
end

-- Temps de recharge restant d'un sort (secondes), ou nil si le jeu ne le dit pas.
local function spellCooldown(spell)
  local start, duration
  if C_Spell and C_Spell.GetSpellCooldown then
    local ok, info = pcall(C_Spell.GetSpellCooldown, spell)
    if ok and type(info) == "table" then start, duration = info.startTime, info.duration end
  end
  if not start and GetSpellCooldown then
    local ok, s, d = pcall(GetSpellCooldown, spell)
    if ok then start, duration = s, d end
  end
  if not start then return nil end
  if start == 0 or not duration or duration == 0 then return 0 end
  return math.max(0, start + duration - GetTime())
end

local function spellName(spell)
  if C_Spell and C_Spell.GetSpellName then return C_Spell.GetSpellName(spell) end
  if GetSpellInfo then return (GetSpellInfo(spell)) end
end

-- Note une recette : prête dans `seconds` secondes. Une recette refaite repart pour un tour de rappels.
local function note(name, spell, seconds)
  local list = mine()
  if not list or not name then return end
  local ready = time() + floor((seconds or 0) + 0.5)
  local old, now = list[name], time()
  -- Même échéance, ou déjà prête et toujours prête : on garde la date (et le prochain rappel).
  if old and (math.abs((old.ready or 0) - ready) < 60 or ((old.ready or 0) <= now and ready <= now)) then
    old.spell = old.spell or spell
    return
  end
  list[name] = { spell = spell or (old and old.spell), ready = ready, mute = old and old.mute or nil }
end
ns.noteCooldown = note

-- ------------------------------------------------------------------ relevé

local function readWindow()
  local C = C_TradeSkillUI
  if C and C.GetAllRecipeIDs and C.GetRecipeInfo then
    if (C.IsTradeSkillLinked and C.IsTradeSkillLinked()) or (C.IsTradeSkillGuild and C.IsTradeSkillGuild()) then
      return
    end
    for _, id in ipairs(C.GetAllRecipeIDs() or {}) do
      local info = C.GetRecipeInfo(id)
      if type(info) == "table" and info.learned and info.name then
        local cd = C.GetRecipeCooldown and C.GetRecipeCooldown(id)
        if (cd and cd > 0) or KNOWN[id] then note(info.name, id, cd or 0) end
      end
    end
  elseif GetNumTradeSkills and GetTradeSkillCooldown then
    for i = 1, GetNumTradeSkills() or 0 do
      local name, kind = GetTradeSkillInfo(i)
      local cd = kind ~= "header" and GetTradeSkillCooldown(i)
      if name and cd and cd > 0 then note(name, nil, cd) end
    end
  end
end

-- Après une fabrication : si le sort lancé a un long temps de recharge et porte le nom d'une recette connue.
local function afterCast(spell)
  local name = spellName(spell)
  if not name then return end
  local list, known = mine(), KNOWN[spell]
  if not list then return end
  if not known and list[name] then known = true end
  for _, prof in pairs((ns.me and ns.me.trade) or {}) do
    if known then break end
    if type(prof) == "table" and prof.r and prof.r[name] then known = true end
  end
  if not known then return end
  local cd = spellCooldown(spell)
  if cd and (cd >= MIN_COOLDOWN or KNOWN[spell]) then note(name, spell, cd) end
end

-- À la connexion : temps de recharge des recettes déjà suivies, d'après le jeu.
local function refreshFromSpells()
  for name, cd in pairs(mine() or {}) do
    local seconds = cd.spell and spellCooldown(cd.spell)
    if seconds then note(name, cd.spell, seconds) end
  end
end

-- ------------------------------------------------------------------ rappels

local function charName(key, c) return c.name or key:match("^(.-) %- ") or key end

-- Recettes de tous les persos : { who, name, ready, mine, entry }, prêtes d'abord.
local function all()
  local out, me = {}, ns.me
  for key, c in pairs((WowPlannerDB and WowPlannerDB.chars) or {}) do
    if type(c) == "table" and type(c.cooldowns) == "table" then
      for name, entry in pairs(c.cooldowns) do
        out[#out + 1] = { key = key, who = charName(key, c), name = name, ready = entry.ready or 0, mine = c == me,
          entry = entry }
      end
    end
  end
  table.sort(out, function(a, b)
    if a.ready ~= b.ready then return a.ready < b.ready end
    return a.who .. a.name < b.who .. b.name
  end)
  return out
end
ns.cooldownList = all

local function alert(text)
  say(text)
  if RaidNotice_AddMessage and RaidWarningFrame then
    RaidNotice_AddMessage(RaidWarningFrame, text, { r = 0.5, g = 0.85, b = 1 })
  end
  if PlaySound then pcall(PlaySound, SOUNDKIT and SOUNDKIT.READY_CHECK or 8960) end
end

-- Recettes prêtes dont le rappel est dû : un seul message pour toutes ; prochain rappel dans 15 minutes.
local function check()
  local s = settings()
  if not s.cooldownAlerts or not ns.on("recharges") then return end
  local now, due = time(), {}
  for _, cd in ipairs(all()) do
    if cd.ready <= now and not cd.entry.mute and (cd.mine or s.cooldownAlts) and (cd.entry.remind or 0) <= now then
      cd.entry.remind = now + REMIND_EVERY
      due[#due + 1] = cd.mine and cd.name or (cd.name .. " (" .. cd.who .. ")")
    end
  end
  if #due > 0 then
    alert((#due == 1 and "recette prête : " or "recettes prêtes : ") .. table.concat(due, ", ") .. ".")
  end
end
ns.checkCooldowns = check

local ticker = CreateFrame("Frame")
local since, started = 0, nil
ticker:SetScript("OnUpdate", function(_, dt)
  since = since + (dt or 0)
  if since < CHECK_EVERY or not started or GetTime() < started then return end
  since = 0
  check()
end)

local events = CreateFrame("Frame")
for _, e in ipairs({ "PLAYER_LOGIN", "TRADE_SKILL_SHOW", "TRADE_SKILL_UPDATE", "TRADE_SKILL_LIST_UPDATE",
  "UNIT_SPELLCAST_SUCCEEDED" }) do
  pcall(events.RegisterEvent, events, e)
end
local reading = false
local function later(seconds, fn)
  if C_Timer and C_Timer.After then C_Timer.After(seconds, fn) else fn() end
end
events:SetScript("OnEvent", function(_, event, unit, _, spell)
  if not ns.on("recharges") then return end
  if event == "PLAYER_LOGIN" then
    settings()
    started = GetTime() + LOGIN_DELAY
    -- Une recette prête à la connexion est rappelée tout de suite (puis toutes les 15 minutes).
    for _, cd in ipairs(all()) do cd.entry.remind = nil end
    later(2, function() pcall(refreshFromSpells) end)
  elseif event == "UNIT_SPELLCAST_SUCCEEDED" then
    if unit == "player" and spell then
      later(1, function() pcall(afterCast, spell) end)  -- le temps de recharge démarre un instant après
    end
  elseif not reading then  -- fenêtre de métier : une lecture après la rafale d'événements
    reading = true
    later(0.5, function() reading = false; pcall(readWindow) end)
  end
end)

-- ------------------------------------------------------------------ options et commande

function ns.cooldownOption(name)
  local s = settings()
  return name == "alts" and s.cooldownAlts or s.cooldownAlerts
end

function ns.setCooldownOption(name, on)
  local s = settings()
  if name == "alts" then s.cooldownAlts = on and true or false else s.cooldownAlerts = on and true or false end
end

-- Rappel d'une recette (perso `key`, le perso joué si nil) : activé ou tu.
function ns.setCooldownMuted(key, name, mute)
  local c = key and WowPlannerDB and WowPlannerDB.chars and WowPlannerDB.chars[key] or ns.me
  local entry = c and c.cooldowns and c.cooldowns[name]
  if entry then entry.mute = mute and true or nil end
end

-- Recette suivie du perso joué : { ready, mute, … } ou nil (fenêtre Métiers).
function ns.cooldownEntry(name)
  if not ns.on("recharges") then return nil end
  local list = mine()
  return list and list[name]
end

ns.cooldownLeft = left

-- /wp cd [on | off] : recettes suivies de tous les persos, ou rappels activés / coupés.
function ns.cooldownCommand(arg)
  if not ns.on("recharges") then return ns.moduleOff("recharges") end
  if arg == "on" or arg == "off" then
    ns.setCooldownOption("alerts", arg == "on")
    say("rappels des recettes à temps de recharge " .. (arg == "on" and "activés." or "coupés."))
    return
  end
  local list, now = all(), time()
  if #list == 0 then
    say("aucune recette à temps de recharge notée : ouvre la fenêtre du métier (alchimie, couture…) une fois.")
    return
  end
  for _, cd in ipairs(list) do
    say(cd.who .. " — " .. cd.name .. " : "
      .. (cd.ready <= now and "|cff7fff7fprête|r" or ("prête dans " .. left(cd.ready - now)
        .. date(" (le %d/%m à %H:%M)", cd.ready))) .. (cd.entry.mute and " (sans rappel)" or ""))
  end
  say("rappels " .. (settings().cooldownAlerts and "activés" or "coupés") .. " (/wp cd on | off, ou les Réglages).")
end
