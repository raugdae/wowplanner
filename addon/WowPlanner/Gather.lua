-- WoW Planner : points de récolte. Chaque herbe cueillie, filon miné ou coffre ouvert est noté avec sa position (carte
-- de la zone) ; les points sont affichés sur la carte du monde et sur la minimap. Ils sont gardés pour tous les persos
-- du compte (WowPlannerDB.nodes[carte] = liste de points). Le client les envoie au site, qui les met en commun : ceux
-- de la guilde reviennent dans Data.lua (bloc `nodes`) et s'affichent aussi, avec un liseré gris.
--
-- Relevé : UNIT_SPELLCAST_SENT donne le sort (cueillette, minage, ouverture) et le nom de la cible (le point de
-- récolte) ; le point est noté quand le même sort réussit (UNIT_SPELLCAST_SUCCEEDED). Un point déjà connu à moins de
-- MERGE_YARDS mètres et du même nom est compté une fois de plus au lieu d'être doublé.

local ADDON, ns = ...
ns = ns or {}

local MERGE_YARDS = 15
local PIN_SIZE = 10       -- taille des points sur la carte du monde (à l'écran)
local WORLD_ALPHA, WORLD_GUILD_ALPHA = 0.85, 0.6
local MINI_SIZE = 16      -- taille des anneaux sur la minimap (plus grands que le point du pistage du jeu)
-- Le jeu dessine ses points de pistage (cercle jaune d'une herbe ou d'un filon présent) avec le fond de la minimap :
-- un cadre posé sur la minimap passe forcément au-dessus. Sur la minimap, nos points sont donc des anneaux vides
-- (ring.tga, couleur du type), et le cercle jaune reste visible au milieu ; ceux de la guilde sont plus pâles.
local RING = "Interface\\AddOns\\WowPlanner\\ring"
local RING_COLORS = { herb = { 0.25, 1, 0.3 }, mine = { 1, 0.6, 0.2 }, chest = { 1, 0.85, 0.2 } }
local MINI_ALPHA, GUILD_ALPHA = 0.5, 0.3  -- discrets : le pistage du jeu doit rester lisible
local MINIMAP_EVERY = 0.05
local ORDER = { "herb", "mine", "chest" }
local KINDS = {
  herb = { label = "Herbes", icon = "Interface\\Icons\\INV_Misc_Flower_02",
    spells = { 2366, 2368, 3570, 11993 }, words = { "herb", "cueillette" } },
  mine = { label = "Minerais", icon = "Interface\\Icons\\INV_Ore_Copper_01",
    spells = { 2575, 2576, 3564, 10248 }, words = { "mining", "minage" } },
  -- « Ouverture » sert aussi aux objets de quête : seuls les coffres sont gardés.
  chest = { label = "Coffres", icon = "Interface\\Icons\\INV_Box_02",
    spells = { 3365, 6247, 6477, 6478, 8917, 21248, 22810 }, words = { "opening", "ouverture" },
    targets = { "coffre", "chest", "trésor", "treasure" } },
}
-- Diamètre de la minimap en mètres (yards) pour chaque niveau de zoom, dehors et en intérieur.
local MINIMAP_YARDS = {
  outdoor = { [0] = 466 + 2 / 3, 400, 333 + 1 / 3, 266 + 2 / 3, 200, 133 + 1 / 3 },
  indoor = { [0] = 300, 240, 180, 120, 80, 50 },
}

local pending           -- sort de récolte en cours : { kind, name, cast, map, x, y }
local byId, byName      -- sort -> type de point
local sizes = {}        -- carte -> { largeur, hauteur } en mètres (false : inconnue)
local worldPins, miniPins = {}, {}
local worldDirty = true

local function say(text)
  if ns.say then ns.say(text) else DEFAULT_CHAT_FRAME:AddMessage("WoW Planner : " .. text) end
end

local function settings()
  WowPlannerDB = WowPlannerDB or {}
  WowPlannerDB.settings = WowPlannerDB.settings or { tooltip = true }
  local s = WowPlannerDB.settings
  if s.gatherMap == nil then s.gatherMap = true end
  if s.gatherMinimap == nil then s.gatherMinimap = true end
  if s.gatherGuild == nil then s.gatherGuild = true end
  s.gatherHidden = s.gatherHidden or {}
  return s
end

local function allNodes()
  WowPlannerDB = WowPlannerDB or {}
  WowPlannerDB.nodes = WowPlannerDB.nodes or {}
  return WowPlannerDB.nodes
end

local function mapNodes(map, create)
  local all = allNodes()
  if create and not all[map] then all[map] = {} end
  return all[map]
end

-- ------------------------------------------------------------------ sorts de récolte

local function spellName(id)
  if C_Spell and C_Spell.GetSpellName then
    local ok, name = pcall(C_Spell.GetSpellName, id)
    if ok and name then return name end
  end
  if GetSpellInfo then
    local ok, name = pcall(GetSpellInfo, id)
    if ok and type(name) == "string" then return name end
  end
end

local function buildSpells()
  byId, byName = {}, {}
  for kind, k in pairs(KINDS) do
    for _, id in ipairs(k.spells) do
      byId[id] = kind
      local name = spellName(id)
      if name then byName[name:lower()] = kind end
    end
  end
end

local function kindOf(spellID, name)
  if not byId then buildSpells() end
  if spellID and byId[spellID] then return byId[spellID] end
  local lower = name and name:lower()
  if not lower then return nil end
  if byName[lower] then return byName[lower] end
  for kind, k in pairs(KINDS) do
    for _, word in ipairs(k.words) do
      if lower:find(word, 1, true) then return kind end
    end
  end
end

local function acceptedTarget(kind, target)
  if not target or target == "" then return false end
  local words = KINDS[kind].targets
  if not words then return true end
  local lower = target:lower()
  for _, word in ipairs(words) do
    if lower:find(word, 1, true) then return true end
  end
  return false
end

-- ------------------------------------------------------------------ positions

local function xy(pos)
  if not pos then return nil end
  if pos.GetXY then return pos:GetXY() end
  return pos.x, pos.y
end

local function playerPosition()
  if not (C_Map and C_Map.GetBestMapForUnit and C_Map.GetPlayerMapPosition) then return nil end
  local map = C_Map.GetBestMapForUnit("player")
  if not map then return nil end
  local x, y = xy(C_Map.GetPlayerMapPosition(map, "player"))
  if not x or not y or (x == 0 and y == 0) then return nil end
  return map, x, y
end

-- Taille de la carte en mètres : pour fusionner les points proches et placer ceux de la minimap.
local function mapSize(map)
  if sizes[map] == nil then
    local w, h
    if C_Map and C_Map.GetMapWorldSize then w, h = C_Map.GetMapWorldSize(map) end
    if (not w or w == 0) and C_Map and C_Map.GetWorldPosFromMapPos and CreateVector2D then
      local _, a = C_Map.GetWorldPosFromMapPos(map, CreateVector2D(0, 0))
      local _, b = C_Map.GetWorldPosFromMapPos(map, CreateVector2D(1, 1))
      local ax, ay = xy(a)
      local bx, by = xy(b)
      if ax and bx then w, h = math.abs(ay - by), math.abs(ax - bx) end  -- x du monde : nord, y : ouest
    end
    sizes[map] = (w and w > 0 and h and h > 0) and { w, h } or false
  end
  return sizes[map] or nil
end

local function close(map, a, x, y)
  local size = mapSize(map)
  if size then
    local dx, dy = (a.x - x) * size[1], (a.y - y) * size[2]
    return dx * dx + dy * dy <= MERGE_YARDS * MERGE_YARDS
  end
  local dx, dy = a.x - x, a.y - y
  return dx * dx + dy * dy <= 0.004 * 0.004
end

local function round(v) return math.floor(v * 10000 + 0.5) / 10000 end

function ns.recordNode(kind, name, map, x, y)
  local list = mapNodes(map, true)
  local now = time()
  for _, n in ipairs(list) do
    if n.name == name and close(map, n, x, y) then
      n.n, n.t = (n.n or 1) + 1, now
      worldDirty = true
      return n, false
    end
  end
  local n = { x = round(x), y = round(y), name = name, kind = kind, n = 1, t = now }
  list[#list + 1] = n
  worldDirty = true
  return n, true
end

-- Points de la guilde (bloc `nodes` de Data.lua, mis en commun par le site) : { [carte] = { {x, y, "nom", "h|m|c"} } }.
local GUILD_KINDS = { h = "herb", m = "mine", c = "chest" }
local guildCache = {}  -- carte -> liste de points (lue une fois par session)

local function nodeKey(map, n)
  return map .. ":" .. string.format("%.4f:%.4f", n.x, n.y)
end

local function guildNodes(map)
  if guildCache[map] then return guildCache[map] end
  local out = {}
  local raw = WowPlannerData and WowPlannerData.nodes and WowPlannerData.nodes[map]
  for _, r in ipairs(raw or {}) do
    local kind = GUILD_KINDS[r[4]]
    if kind and r[1] and r[2] and r[3] then
      out[#out + 1] = { x = r[1], y = r[2], name = r[3], kind = kind, guild = true }
    end
  end
  guildCache[map] = out
  return out
end

-- Points à afficher sur une carte : ceux du compte, puis ceux de la guilde qui ne sont ni déjà connus (même nom, tout
-- près) ni oubliés à la main.
local function shownNodes(map)
  local own = mapNodes(map) or {}
  local s = settings()
  if not s.gatherGuild then return own end
  local out, hidden = {}, WowPlannerDB.hiddenNodes or {}
  for i, n in ipairs(own) do out[i] = n end
  for _, g in ipairs(guildNodes(map)) do
    local known = hidden[nodeKey(map, g)]
    for _, n in ipairs(own) do
      if known then break end
      known = n.name == g.name and close(map, n, g.x, g.y)
    end
    if not known then out[#out + 1] = g end
  end
  return out
end

local function forget(map, node)
  if node.guild then
    WowPlannerDB.hiddenNodes = WowPlannerDB.hiddenNodes or {}
    WowPlannerDB.hiddenNodes[nodeKey(map, node)] = true
    worldDirty = true
    return true
  end
  local list = mapNodes(map)
  for i, n in ipairs(list or {}) do
    if n == node then
      table.remove(list, i)
      worldDirty = true
      return true
    end
  end
end

local function visible(n)
  local hidden = settings().gatherHidden
  return KINDS[n.kind] and not hidden[n.kind]
end

-- ------------------------------------------------------------------ butin : taux et session de cueillette
--
-- Après chaque récolte réussie, le butin (LOOT_OPENED, dans les 5 secondes) est noté par nom de point, pour tout le
-- compte : WowPlannerDB.gatherLoot[nom] = { n = récoltes, items = { [objet] = { q = quantité totale, h = récoltes où
-- il est tombé, name } } }. L'objet tombé le plus souvent est la récolte principale ; les autres (Chardonnerette,
-- Lichen, gemmes des filons…) sont les composants rares, avec leur taux = h / n, recalculé à chaque récolte.
-- Session de cueillette (WowPlannerDB.gatherSession) : points récoltés, objets obtenus, durée ; valeur à l'HdV.

local LOOT_WINDOW = 5
local AH_CUT = 0.05
local lootWatch  -- récolte réussie qui attend son butin : { name, kind, t }

local function lootStats()
  WowPlannerDB = WowPlannerDB or {}
  WowPlannerDB.gatherLoot = WowPlannerDB.gatherLoot or {}
  return WowPlannerDB.gatherLoot
end

local function session()
  WowPlannerDB = WowPlannerDB or {}
  local s = WowPlannerDB.gatherSession
  if not s then
    s = { nodes = 0, items = {}, names = {} }
    WowPlannerDB.gatherSession = s
  end
  return s
end

-- Prix de vente d'un objet récolté : le plus bas à l'HdV (relevé fait en jeu s'il est plus récent que les prix du
-- site), sinon le prix du marchand. Renvoie le prix et sa source.
function ns.gatherPrice(id)
  local d = WowPlannerData
  local siteTs = d and d.ts or 0
  local scan = WowPlannerDB and WowPlannerDB.scans and WowPlannerDB.scans.alliance
  if scan and (scan.ts or 0) > siteTs and scan.data then
    local price = ("," .. scan.data):match("," .. id .. ":(%d+):")
    if price then return tonumber(price), "hdv" end
  end
  local p = d and d.items and d.items[id]
  if p and p[1] and p[1] > 0 then return p[1], "hdv" end
  local vendor = GetItemInfo and select(11, GetItemInfo(id))
  if vendor and vendor > 0 then return vendor, "marchand" end
  return nil
end

local function netValue(id, qty)
  local price, source = ns.gatherPrice(id)
  if not price then return 0 end
  return math.floor(price * qty * (source == "hdv" and (1 - AH_CUT) or 1))
end

local function readLoot()
  if not (GetNumLootItems and GetLootSlotLink) then return false end
  local got = {}
  for slot = 1, GetNumLootItems() do
    local link = GetLootSlotLink(slot)
    local id = link and tonumber(link:match("item:(%d+)"))
    if id then
      local _, name, qty = GetLootSlotInfo(slot)
      local e = got[id] or { q = 0, name = name or link:match("%[(.-)%]") }
      e.q = e.q + (tonumber(qty) or 1)
      got[id] = e
    end
  end
  if not next(got) then return false end
  local w = lootWatch
  local stats = lootStats()
  local entry = stats[w.name] or { n = 0, items = {}, kind = w.kind }
  stats[w.name] = entry
  entry.n = entry.n + 1
  local s = session()
  if not s.start then s.start = time() end
  s.stop = nil
  s.nodes = s.nodes + 1
  s.last = time()
  for id, e in pairs(got) do
    local item = entry.items[id] or { q = 0, h = 0 }
    item.q, item.h, item.name = item.q + e.q, item.h + 1, e.name or item.name
    entry.items[id] = item
    s.items[id] = (s.items[id] or 0) + e.q
    s.names[id] = e.name or s.names[id]
  end
  return true
end

-- Taux d'un type de point : { n = récoltes, list = { {objet, nom, par récolte, taux, principal}, … } }, la récolte
-- principale d'abord, puis les composants rares du plus fréquent au plus rare. nil si jamais récolté.
function ns.gatherRates(name)
  local entry = lootStats()[name]
  if not entry or (entry.n or 0) == 0 then return nil end
  local list, main = {}, nil
  for id, item in pairs(entry.items) do
    list[#list + 1] = { id, item.name or ("objet " .. id), item.q / entry.n, item.h / entry.n }
    if not main or item.h > entry.items[main].h then main = id end
  end
  table.sort(list, function(a, b)
    if (a[1] == main) ~= (b[1] == main) then return a[1] == main end
    return a[4] > b[4]
  end)
  for _, l in ipairs(list) do l[5] = l[1] == main end
  return { n = entry.n, list = list, kind = entry.kind }
end

-- Bilan de la session : points, durée (secondes), valeur nette, objets { {objet, nom, quantité, valeur} } du plus
-- rentable au moins.
function ns.gatherSessionReport()
  local s = session()
  local items, value = {}, 0
  for id, qty in pairs(s.items) do
    local v = netValue(id, qty)
    value = value + v
    items[#items + 1] = { id, s.names[id] or ("objet " .. id), qty, v }
  end
  table.sort(items, function(a, b) if a[4] ~= b[4] then return a[4] > b[4] end return a[3] > b[3] end)
  local elapsed = s.start and ((s.stop or time()) - s.start) or 0
  local qty = 0
  for _, i in ipairs(items) do qty = qty + i[3] end
  return { nodes = s.nodes, elapsed = elapsed, value = value, items = items, quantity = qty, running = s.start and not s.stop,
    perHour = elapsed >= 60 and math.floor(value * 3600 / elapsed) or nil,
    perNode = s.nodes > 0 and math.floor(value / s.nodes) or nil }
end

function ns.stopGatherSession()
  local s = session()
  if s.start and not s.stop then s.stop = time() end
end

function ns.resetGatherSession()
  WowPlannerDB.gatherSession = nil
  session()
end

-- ------------------------------------------------------------------ points affichés

local function showTooltip(pin)
  local n = pin.node
  if not (n and GameTooltip and GameTooltip.SetOwner) then return end
  GameTooltip:SetOwner(pin, "ANCHOR_RIGHT")
  GameTooltip:AddLine(n.name)
  if n.guild then
    GameTooltip:AddLine(KINDS[n.kind].label .. " · trouvé par la guilde", 0.8, 0.8, 0.8)
  else
    GameTooltip:AddLine(KINDS[n.kind].label .. " · récolté " .. (n.n or 1) .. " fois, dernière fois le "
      .. date("%d/%m/%Y", n.t or time()), 0.8, 0.8, 0.8)
  end
  local rates = ns.gatherRates(n.name)
  if rates then
    GameTooltip:AddLine("Sur " .. rates.n .. " récolte(s) de ton compte :", 1, 0.82, 0)
    for i, l in ipairs(rates.list) do
      if i > 6 then break end
      local text = l[5] and string.format("%.1f par récolte", l[3])
        or string.format("%d %%", math.floor(l[4] * 100 + 0.5)) .. (l[3] > l[4] + 0.01 and string.format(" (%.1f)", l[3]) or "")
      GameTooltip:AddDoubleLine((l[5] and "" or "Rare : ") .. l[2], text, 1, 1, 1, l[5] and 1 or 0.4, 1, l[5] and 1 or 0.4)
    end
  end
  if pin.world then GameTooltip:AddLine("Maj + clic droit : oublier ce point", 0.6, 0.6, 0.6) end
  GameTooltip:Show()
end

local function newPin(parent, world)
  local pin = CreateFrame("Button", nil, parent)
  pin.world, pin.wowPlannerPin = world, true
  pin.icon = pin:CreateTexture(nil, "OVERLAY")
  pin.icon:SetAllPoints(pin)
  if world then
    if pin.icon.SetTexCoord then pin.icon:SetTexCoord(0.08, 0.92, 0.08, 0.92) end
    -- Liseré : doré pour les points du compte, gris pour ceux de la guilde.
    pin.border = pin:CreateTexture(nil, "BACKGROUND")
    pin.border:SetPoint("TOPLEFT", pin, "TOPLEFT", -1, 1)
    pin.border:SetPoint("BOTTOMRIGHT", pin, "BOTTOMRIGHT", 1, -1)
  end
  pin:SetScript("OnEnter", showTooltip)
  pin:SetScript("OnLeave", function() if GameTooltip and GameTooltip.Hide then GameTooltip:Hide() end end)
  if world then
    pin:SetScript("OnMouseUp", function(self, button)
      if button == "RightButton" and IsShiftKeyDown and IsShiftKeyDown() and self.map then
        forget(self.map, self.node)
        say("point oublié : " .. self.node.name .. (self.node.guild and " (masqué pour toi)." or "."))
        if GameTooltip and GameTooltip.Hide then GameTooltip:Hide() end
      end
    end)
  end
  return pin
end

local function place(pool, i, parent, world, node, map, size, level)
  local pin = pool[i]
  if not pin then
    pin = newPin(parent, world)
    pool[i] = pin
  end
  pin.node, pin.map = node, map
  if world then
    pin.icon:SetTexture(KINDS[node.kind].icon)
    if pin.border.SetColorTexture then
      if node.guild then pin.border:SetColorTexture(0.6, 0.6, 0.6, 0.9) else pin.border:SetColorTexture(1, 0.82, 0, 1) end
    end
  else
    local c = RING_COLORS[node.kind]
    pin.icon:SetTexture(RING)
    if pin.icon.SetVertexColor then pin.icon:SetVertexColor(c[1], c[2], c[3]) end
  end
  pin:SetSize(size, size)
  if pin.SetAlpha then
    if world then pin:SetAlpha(node.guild and WORLD_GUILD_ALPHA or WORLD_ALPHA)
    else pin:SetAlpha(node.guild and GUILD_ALPHA or MINI_ALPHA) end
  end
  if pin.SetFrameLevel then
    pin:SetFrameLevel(level or ((parent.GetFrameLevel and parent:GetFrameLevel() or 0) + 20))
  end
  pin:Show()
  return pin
end

local function hideFrom(pool, first)
  for i = first, #pool do pool[i]:Hide() end
end

-- Carte du monde : les points de la carte affichée (zone où ils ont été relevés).
local worldState = {}

local function worldCanvas()
  local f = WorldMapFrame
  return f and f.ScrollContainer and f.ScrollContainer.Child
end

-- Niveau de nos points sur la carte du monde : juste au-dessus du fond de la carte (le jeu actuel le dessine dans des
-- sous-cadres de niveau élevé, qui cachaient les points posés sur le plan), mais sous les repères du jeu (flèche du
-- joueur, quêtes, groupe : cadres « pin » de la carte, qui ont un pinTemplate).
local function worldPinLevel(canvas)
  local layers = canvas.GetFrameLevel and canvas:GetFrameLevel() or 0
  local lowestPin
  if canvas.GetChildren then
    for _, child in ipairs({ canvas:GetChildren() }) do
      local level = not child.wowPlannerPin and child.GetFrameLevel and child:GetFrameLevel()
      if level then
        if child.pinTemplate then
          lowestPin = math.min(lowestPin or level, level)
        else
          layers = math.max(layers, level)
        end
      end
    end
  end
  local level = layers + 1
  if lowestPin and lowestPin - 1 > layers then level = lowestPin - 1 end
  return math.min(level, 9000)
end

function ns.refreshWorldPins()
  local canvas = worldCanvas()
  if not canvas then return 0 end
  local map = WorldMapFrame.GetMapID and WorldMapFrame:GetMapID()
  local list = settings().gatherMap and map and shownNodes(map) or {}
  local w, h = canvas:GetWidth() or 0, canvas:GetHeight() or 0
  local scale = canvas.GetScale and canvas:GetScale() or 1
  if not scale or scale <= 0 then scale = 1 end
  local used = 0
  local level = #list > 0 and worldPinLevel(canvas)
  for _, n in ipairs(list) do
    if visible(n) then
      used = used + 1
      local pin = place(worldPins, used, canvas, true, n, map, PIN_SIZE / scale, level)
      pin:ClearAllPoints()
      pin:SetPoint("CENTER", canvas, "TOPLEFT", n.x * w, -n.y * h)
    end
  end
  hideFrom(worldPins, used + 1)
  worldState.map, worldState.scale, worldState.w = map, scale, w
  worldState.used, worldState.level, worldState.listed = used, level, #list
  worldDirty = false
  return used
end

local function watchWorldMap()
  if worldState.driver or not worldCanvas() then return end
  local driver = CreateFrame("Frame", nil, WorldMapFrame)
  worldState.driver = driver
  -- Case à cocher sur la carte (en bas à gauche du plan) : afficher ou masquer les points sans passer par les réglages.
  local box = CreateFrame("CheckButton", "WowPlannerGatherMapToggle", WorldMapFrame, "UICheckButtonTemplate")
  worldState.toggle = box
  box:SetSize(24, 24)
  box:SetPoint("BOTTOMLEFT", WorldMapFrame.ScrollContainer, "BOTTOMLEFT", 6, 6)
  if box.SetFrameStrata then box:SetFrameStrata("HIGH") end
  local caption = box:CreateFontString(nil, "OVERLAY", "GameFontNormalSmall")
  caption:SetPoint("LEFT", box, "RIGHT", 2, 1)
  caption:SetText("Récolte")
  box:SetChecked(settings().gatherMap)
  box:SetScript("OnClick", function(self)
    ns.setGatherOption("map", self:GetChecked() and true or false)
  end)
  box:SetScript("OnEnter", function(self)
    if not (GameTooltip and GameTooltip.SetOwner) then return end
    GameTooltip:SetOwner(self, "ANCHOR_LEFT")
    GameTooltip:AddLine("WoW Planner : points de récolte")
    GameTooltip:AddLine("Afficher ou masquer les herbes, filons et coffres notés sur cette carte.", 0.8, 0.8, 0.8, true)
    GameTooltip:Show()
  end)
  box:SetScript("OnLeave", function() if GameTooltip and GameTooltip.Hide then GameTooltip:Hide() end end)
  driver:SetScript("OnUpdate", function()
    local canvas = worldCanvas()
    local map = WorldMapFrame.GetMapID and WorldMapFrame:GetMapID()
    local scale = canvas.GetScale and canvas:GetScale() or 1
    if worldDirty or map ~= worldState.map or scale ~= worldState.scale or canvas:GetWidth() ~= worldState.w then
      ns.refreshWorldPins()
    end
  end)
end

-- Minimap : les points de la zone du joueur, à leur distance réelle, tournés avec la minimap si elle tourne.
function ns.refreshMinimapPins()
  if not Minimap then return 0 end
  local used = 0
  local map, px, py
  if settings().gatherMinimap then map, px, py = playerPosition() end
  local list = map and shownNodes(map)
  local size = list and mapSize(map)
  if size then
    local zoom = Minimap.GetZoom and Minimap:GetZoom() or 0
    local table_ = (IsIndoors and IsIndoors()) and MINIMAP_YARDS.indoor or MINIMAP_YARDS.outdoor
    local yards = table_[zoom or 0] or table_[0]
    local width = Minimap:GetWidth() or 140
    local perYard, radius = width / yards, width / 2 - MINI_SIZE / 3
    local rotate = GetCVar and GetCVar("rotateMinimap") == "1"
    local facing = rotate and GetPlayerFacing and GetPlayerFacing() or 0
    local c, s = math.cos(facing), math.sin(facing)
    for _, n in ipairs(list) do
      if visible(n) then
        local x, y = (n.x - px) * size[1] * perYard, -(n.y - py) * size[2] * perYard  -- x : est, y : nord
        if rotate then x, y = x * c + y * s, -x * s + y * c end
        if x * x + y * y <= radius * radius then
          used = used + 1
          local pin = place(miniPins, used, Minimap, false, n, map, MINI_SIZE)
          pin:ClearAllPoints()
          pin:SetPoint("CENTER", Minimap, "CENTER", x, y)
        end
      end
    end
  end
  hideFrom(miniPins, used + 1)
  return used
end

-- ------------------------------------------------------------------ réglages et commande

local function count()
  local total, by = 0, {}
  for _, list in pairs(allNodes()) do
    for _, n in ipairs(list) do
      total = total + 1
      by[n.kind] = (by[n.kind] or 0) + 1
    end
  end
  return total, by
end

local function refreshAll()
  worldDirty = true
  ns.refreshMinimapPins()
  if WorldMapFrame and WorldMapFrame.IsShown and WorldMapFrame:IsShown() then ns.refreshWorldPins() end
end

function ns.setGatherOption(key, on)
  local s = settings()
  if KINDS[key] then
    s.gatherHidden[key] = not on or nil
  elseif key == "map" then
    s.gatherMap = on
    if worldState.toggle then worldState.toggle:SetChecked(on) end
  elseif key == "minimap" then
    s.gatherMinimap = on
  elseif key == "guild" then
    s.gatherGuild = on
  end
  refreshAll()
end

function ns.gatherOption(key)
  local s = settings()
  if KINDS[key] then return not s.gatherHidden[key] end
  if key == "map" then return s.gatherMap end
  if key == "minimap" then return s.gatherMinimap end
  if key == "guild" then return s.gatherGuild end
end

ns.gatherKinds = { order = ORDER, kinds = KINDS }

-- Chiffres pour la fenêtre Récolte (Hub.lua) : points du compte par type, points de la guilde, et ressources de la
-- zone où est le joueur (compte et guilde, sans doublon) : { {nom, type, nombre}, … } du plus fréquent au moins.
function ns.gatherStats()
  local total, by = count()
  local guild = 0
  for _, list in pairs(WowPlannerData and WowPlannerData.nodes or {}) do guild = guild + #list end
  local map = playerPosition()
  local here, names = {}, {}
  for _, n in ipairs(map and shownNodes(map) or {}) do
    local key = n.kind .. ":" .. n.name
    if not names[key] then
      names[key] = { n.name, n.kind, 0 }
      here[#here + 1] = names[key]
    end
    names[key][3] = names[key][3] + 1
  end
  table.sort(here, function(a, b) if a[3] ~= b[3] then return a[3] > b[3] end return a[1] < b[1] end)
  local zone = map and C_Map.GetMapInfo and C_Map.GetMapInfo(map)
  return { total = total, by = by, guild = guild, here = here, zone = zone and zone.name }
end

local ALIASES = { herbes = "herb", herbe = "herb", minerais = "mine", minerai = "mine", mines = "mine", mine = "mine",
  filons = "mine", coffres = "chest", coffre = "chest", carte = "map", minimap = "minimap", guilde = "guild" }

-- /wp recolte test : ce que voit l'addon sur la carte du monde (à copier si les points ne s'affichent pas).
local function diagnose()
  local canvas = worldCanvas()
  local map = WorldMapFrame and WorldMapFrame.GetMapID and WorldMapFrame:GetMapID()
  local here = playerPosition()
  say("carte du monde : " .. (canvas and "trouvée" or "|cffff8080introuvable|r") .. ", carte affichée "
    .. tostring(map) .. ", zone du joueur " .. tostring(here) .. ", affichage " .. tostring(settings().gatherMap) .. ".")
  if canvas then
    ns.refreshWorldPins()
    local first = worldPins[1]
    say("points de cette carte : " .. tostring(worldState.listed) .. ", affichés " .. tostring(worldState.used)
      .. ", taille du plan " .. math.floor(canvas:GetWidth() or 0) .. "×" .. math.floor(canvas:GetHeight() or 0)
      .. ", échelle " .. string.format("%.2f", worldState.scale or 0) .. ", niveau " .. tostring(worldState.level)
      .. (first and (", 1er point visible " .. tostring((first:IsVisible()))) or "") .. ".")
  end
end

function ns.gatherCommand(arg)
  if not ns.on("recolte") then return ns.moduleOff("recolte") end
  if arg == "test" then
    diagnose()
    return
  end
  local key = ALIASES[arg or ""]
  if key then
    local on = not ns.gatherOption(key)
    ns.setGatherOption(key, on)
    local what = KINDS[key] and KINDS[key].label:lower() or (({ map = "carte du monde", minimap = "minimap", guild = "de la guilde" })[key])
    say("points de récolte (" .. what .. ") " .. (on and "affichés." or "masqués."))
    return
  end
  local total, by = count()
  local parts = {}
  for _, kind in ipairs(ORDER) do
    parts[#parts + 1] = (by[kind] or 0) .. " " .. KINDS[kind].label:lower()
      .. (settings().gatherHidden[kind] and " (masqués)" or "")
  end
  say(total .. " points de récolte notés : " .. table.concat(parts, ", ") .. ". Carte du monde "
    .. (settings().gatherMap and "oui" or "non") .. ", minimap " .. (settings().gatherMinimap and "oui" or "non") .. ".")
  say("/wp recolte herbes | minerais | coffres | carte | minimap | guilde : afficher ou masquer. Maj + clic droit sur un point "
    .. "de la carte du monde : l'oublier.")
end

-- ------------------------------------------------------------------ événements

local events = CreateFrame("Frame")
for _, e in ipairs({ "PLAYER_LOGIN", "ADDON_LOADED", "UNIT_SPELLCAST_SENT", "UNIT_SPELLCAST_SUCCEEDED",
  "UNIT_SPELLCAST_FAILED", "UNIT_SPELLCAST_INTERRUPTED", "ZONE_CHANGED_NEW_AREA", "LOOT_OPENED", "LOOT_READY" }) do
  events:RegisterEvent(e)
end
events:SetScript("OnEvent", function(_, event, unit, a, b, c)
  if not ns.on("recolte") then return end
  if event == "UNIT_SPELLCAST_SENT" then
    if unit ~= "player" then return end
    -- Interface actuelle : (unité, cible, cast, sort) ; ancienne : (unité, nom du sort, rang, cible).
    local target, cast, spellID, name
    if type(c) == "number" then
      target, cast, spellID = a, b, c
    else
      name, target = a, c
    end
    local kind = kindOf(spellID, name or spellName(spellID or 0))
    pending = nil
    if kind and acceptedTarget(kind, target) then
      local map, x, y = playerPosition()
      if map then pending = { kind = kind, name = target, cast = cast, spell = spellID or name, map = map, x = x, y = y } end
    end
  elseif event == "UNIT_SPELLCAST_SUCCEEDED" then
    if unit ~= "player" or not pending then return end
    -- Interface actuelle : (unité, cast, sort) ; ancienne : (unité, nom du sort, rang).
    local same = (pending.cast and a == pending.cast) or b == pending.spell or a == pending.spell
    if same then
      local p = pending
      pending = nil
      ns.recordNode(p.kind, p.name, p.map, p.x, p.y)
      lootWatch = { name = p.name, kind = p.kind, t = GetTime() }
      ns.refreshMinimapPins()
    end
  elseif event == "LOOT_OPENED" or event == "LOOT_READY" then
    -- Le butin de la récolte qui vient de réussir (LOOT_READY puis LOOT_OPENED : lu une seule fois).
    if lootWatch and GetTime() - lootWatch.t <= LOOT_WINDOW then
      local ok, read = pcall(readLoot)
      if ok and read then
        lootWatch = nil
        if ns.refreshGatherWindow then ns.refreshGatherWindow() end
      end
    end
  elseif event == "UNIT_SPELLCAST_FAILED" or event == "UNIT_SPELLCAST_INTERRUPTED" then
    if unit == "player" then pending = nil end
  elseif event == "ADDON_LOADED" then
    if unit == "Blizzard_WorldMap" then watchWorldMap() end
  elseif event == "PLAYER_LOGIN" then
    settings()
    watchWorldMap()
    if Minimap then
      local ticker, elapsed = CreateFrame("Frame", nil, Minimap), 0
      ticker:SetScript("OnUpdate", function(_, dt)
        elapsed = elapsed + (dt or 0)
        if elapsed < MINIMAP_EVERY then return end
        elapsed = 0
        ns.refreshMinimapPins()
      end)
    end
  elseif event == "ZONE_CHANGED_NEW_AREA" then
    ns.refreshMinimapPins()
  end
end)
