-- WoW Planner : chasse au butin. Quand un membre loote un boss de donjon ou de raid, l'addon note les objets (verts et
-- mieux) avec le nom du boss et de l'instance ; le client les envoie au site, qui les met en commun pour la guilde
-- (onglet Boss de la fenêtre des donjons). Rien n'est noté hors des instances.

local ADDON, ns = ...
ns = ns or {}

local KEEP = 300          -- relevés gardés au plus (les plus anciens partent : déjà envoyés au site)
local BOSS_SECONDS = 300  -- un boss vaincu (ENCOUNTER_END) reste le candidat pendant 5 minutes
local QUALITY = { ["1eff00"] = true, ["0070dd"] = true, ["a335ee"] = true, ["ff8000"] = true }

local lastBoss
local looted = {}  -- corps déjà relevés (GUID) pendant la session

local function norm(text)
  local t = (text or ""):gsub("[A-Z]", function(c) return c:lower() end)
  return t
end

-- Boss connus de cette instance (Dungeons.lua) : nom normalisé -> nom affiché.
local function knownBosses(inst)
  local out = {}
  local key = norm(inst)
  for _, d in ipairs(WowPlannerDungeonInfo or {}) do
    if norm(d.n) == key or norm(d.en) == key or norm(d.parent) == key or norm(d.group) == key
      or norm(d.n):find(key .. " :", 1, true) == 1 then
      for _, b in ipairs(d.boss or {}) do out[norm(b[1])] = b[1] end
    end
  end
  return out
end

local function itemIdOf(link)
  return link and tonumber(link:match("item:(%d+)"))
end

-- Nom du corps looté : la cible si c'est lui, sinon le dernier boss vaincu (combat de rencontre).
local function corpseName(guid)
  if guid and UnitGUID and UnitGUID("target") == guid then return UnitName("target") end
  if guid and UnitGUID and UnitGUID("mouseover") == guid then return UnitName("mouseover") end
  if lastBoss and GetTime() - lastBoss.t <= BOSS_SECONDS then return lastBoss.name end
end

local function onLoot()
  local hunt = ns.hunt and ns.hunt()
  local inst = ns.instanceName and ns.instanceName()
  if not (hunt and inst and GetNumLootItems) then return end
  local bosses = knownBosses(inst)
  local byCorpse = {}
  for slot = 1, GetNumLootItems() do
    local link = GetLootSlotLink and GetLootSlotLink(slot)
    local color = link and link:match("|cff(%x%x%x%x%x%x)")
    local item = itemIdOf(link)
    if item and color and QUALITY[color:lower()] then
      local guid = GetLootSourceInfo and (GetLootSourceInfo(slot))
      if guid and not looted[guid] and not guid:find("^Player") then
        byCorpse[guid] = byCorpse[guid] or {}
        table.insert(byCorpse[guid], item)
      end
    end
  end
  for guid, items in pairs(byCorpse) do
    local name = corpseName(guid)
    local isBoss = name and (bosses[norm(name)] or (lastBoss and norm(lastBoss.name) == norm(name)))
    if isBoss then
      looted[guid] = true
      hunt.loot = hunt.loot or {}
      table.insert(hunt.loot, { inst = inst, boss = bosses[norm(name)] or name, items = items,
        by = UnitName("player"), at = time() })
      while #hunt.loot > KEEP do table.remove(hunt.loot, 1) end
      if ns.refreshJournal then ns.refreshJournal() end
    end
  end
end

local frame = CreateFrame("Frame")
frame:RegisterEvent("LOOT_OPENED")
pcall(frame.RegisterEvent, frame, "ENCOUNTER_END")  -- absent de très vieux clients
frame:SetScript("OnEvent", function(_, event, ...)
  if event == "ENCOUNTER_END" then
    local _, name, _, _, success = ...
    if success == 1 and name then lastBoss = { name = name, t = GetTime() } end
  elseif event == "LOOT_OPENED" then
    pcall(onLoot)  -- un relevé raté ne doit jamais gêner le loot
  end
end)

ns.lootFromHunt = function()  -- butin relevé par ce perso, pas encore passé par le site : donjon (nom) -> boss -> objets
  local out = {}
  local hunt = ns.hunt and ns.hunt()
  for _, e in ipairs(hunt and hunt.loot or {}) do
    out[e.inst] = out[e.inst] or {}
    out[e.inst][e.boss] = out[e.inst][e.boss] or {}
    for _, id in ipairs(e.items or {}) do table.insert(out[e.inst][e.boss], id) end
  end
  return out
end
