-- WoW Planner : textes des sorts, lus dans le jeu pour les bulles des Journaux de combat du site.
--
-- Blizzard ne publie pas les sorts de Forever : le site met dans Data.lua (WowPlannerData.spells) la liste des sorts
-- vus dans les journaux dont il n'a pas encore le texte. Rien ne se lance au chargement : le joueur clique sur le
-- bouton de la page de réglages (ou tape /wp sorts), l'addon lit les sorts par petits paquets pour ne pas figer le jeu
-- et les garde dans WowPlannerDB.spells. Le jeu enregistre ce fichier à la déconnexion ou au /reload, et le client
-- WoW Planner l'envoie alors au site.

local ADDON, ns = ...
ns = ns or {}

local BATCH, PAUSE = 25, 0.2  -- sorts par paquet, secondes entre deux paquets
local WAIT = 3                -- secondes laissées au jeu pour charger les derniers sorts
local running = false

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

-- Lit tous les sorts demandés, par paquets. onChange (facultatif) est appelé à chaque paquet et à la fin.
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
  local have, locale = store(), GetLocale and GetLocale() or ""
  local found, unknown, index = 0, 0, 1
  running = true
  say(("lecture de %d sort(s) pour le site…"):format(#todo))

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
    say(("%d texte(s) de sort lu(s)%s. Déconnecte-toi ou tape /reload : le client WoW Planner les enverra au site.")
      :format(found, unknown > 0 and (", %d sort(s) inconnu(s) du jeu"):format(unknown) or ""))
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
