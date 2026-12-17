-- WoW Planner : la fenêtre « Donjons et quêtes » (bouton de la minimap ou /wp quetes).
--
-- À gauche, le menu des donjons rangés par rapport au niveau du perso (à ton niveau, plus tard, déjà dépassés,
-- raids), les ailes regroupées sous leur donjon. À droite, le donjon choisi : son image, ses niveaux, et trois
-- onglets : les quêtes (une carte par quête, sa suite dépliable, le donneur et son waypoint), les boss dans l'ordre
-- avec leur butin (clic pour déplier, survol pour comparer avec son équipement, filtres par type), et l'entrée (avec un
-- repère sur la carte). Bouton « Chercher un groupe » : message tout prêt pour le canal de recherche de groupe.
-- Données : Dungeons.lua (fixe, livré avec l'addon) et Data.lua (quêtes, écrit par le client WoW Planner).

local _, ns = ...
ns = ns or {}

local PATH = "Interface\\AddOns\\WowPlanner\\"
local WIDTH, HEIGHT = 840, 560
local NAV_WIDTH = 230
local BANNER_HEIGHT = 168
local LINE = 16
local GOLD, GREY, WHITE, ORANGE = "|cffffd100", "|cff9a9a9a", "|cffffffff", "|cffff9933"
local ICON_DONE = "|TInterface\\RaidFrame\\ReadyCheck-Ready:14|t"
local ICON_QUEST = "|TInterface\\GossipFrame\\AvailableQuestIcon:14|t"
local ICON_HUNT = "|TInterface\\RaidFrame\\ReadyCheck-Waiting:14|t"
local ICON_PIN = "|TInterface\\Icons\\INV_Misc_Map_01:14:14|t"
local ICON_STEP = "|TInterface\\ChatFrame\\ChatFrameExpandArrow:12|t"  -- étape suivante d'une suite
local ICON_DOWN = "|TInterface\\ChatFrame\\UI-ChatIcon-ScrollDown-Up:14|t"  -- liste déroulante
local CATEGORIES = {  -- en majuscules ici : string.upper ne connaît pas les lettres accentuées
  { key = "now", label = "À TON NIVEAU" },
  { key = "later", label = "PLUS TARD" },
  { key = "past", label = "DÉJÀ DÉPASSÉS" },
  { key = "raid", label = "RAIDS" },
}
-- Aide du bouton « i » (barre de titre) : tout ce que la fenêtre ne dit pas pour rester lisible.
local HELP = {
  "Donjons et quêtes",
  "|cffffd100Menu|r : les donjons selon ton niveau ; niveaux en couleur (rouge trop dur, orange presque, vert ton "
    .. "niveau, gris dépassé), quêtes faites (2/6). Les donjons à ailes ont une entrée par aile.",
  "|cffffd100Quêtes|r : clique sur une quête pour un waypoint vers son donneur (TomTom, sinon une épingle sur la "
    .. "carte). [+] / [-] déplie ou replie une suite. Coche verte : déjà faite.",
  "|cffffd100Pour commencer|r : petites quêtes qui t'envoient vers un donneur. |cffffd100Échanges répétables|r : à "
    .. "refaire à volonté. Ni l'un ni l'autre ne compte dans « Faites ». |cffffd100Dans toutes les ailes|r : objets "
    .. "ramassés partout, ou quête pas encore classée par aile.",
  "|cffffd100Boss|r : dans l'ordre habituel, * = optionnel. Clique sur un boss pour son butin ; survole un objet pour "
    .. "le comparer à ton équipement ; Maj-clic : lien dans le chat ; Ctrl-clic : cabine d'essayage. Le type d'objet "
    .. "se choisit en haut de l'onglet.",
  "|cffffd100Sources du butin|r : sans mention, vu en jeu par la guilde ; |cff7f9fbfwiki|r (warcraft.wiki.gg, "
    .. "CC BY-SA) et |cff7f9fbfjournal|r (journal du jeu actuel) sont à confirmer en jeu.",
  "|cffffd100Chasse au trésor|r : les donneurs, suites et butins que tu croises sont notés par l'addon et partagés "
    .. "avec la guilde (« à toi de le trouver ! » : personne ne l'a encore vu).",
  "|cffffd100Chercher un groupe|r : clic = message tout prêt pour le canal Recherche de groupe (ou la guilde), "
    .. "Entrée pour l'envoyer ; clic droit = outil de recherche de groupe du jeu.",
}
local TABS = { { key = "quests", label = "Quêtes" }, { key = "boss", label = "Boss" }, { key = "entry", label = "Entrée" } }

local window, navScroll, navContent, detailScroll, detailContent
local banner, shade, title, subtitle, badges, tabButtons, footer, who, lfgButton
local navRows, linePool, cardPool = {}, {}, {}
local usedLines, usedCards = 0, 0
local selected

-- ------------------------------------------------------------------ données

local function info() return WowPlannerDungeonInfo or {} end
local function level() return UnitLevel("player") or 1 end

local function dungeonByKey(key)
  for _, d in ipairs(info()) do
    if d.key == key then return d end
  end
end

local function category(d)
  if d.raid then return "raid" end
  local lvl = level()
  if lvl > d.hi then return "past" end
  if lvl < d.lo - 3 then return "later" end
  return "now"
end

local function otherSide(d)
  local mine = ns.playerFaction and ns.playerFaction()
  return d.side and mine and ((d.side == "A") ~= (mine == "alliance"))
end

-- Couleur du niveau d'un donjon pour ce perso (trop haut, un peu haut, bon niveau, dépassé).
local function rangeColor(d)
  local lvl = level()
  if lvl > d.hi then return GREY end
  if lvl < d.lo - 3 then return "|cffff4040" end
  if lvl < d.lo then return ORANGE end
  return "|cff40ff40"
end

local function norm(text)
  -- Titre comparable : majuscules ASCII seulement (string.lower dépend de la langue du système et peut abîmer les
  -- accents), apostrophe typographique, espaces insécables (« Garona : … ») et espaces multiples.
  local t = (text or ""):gsub("[A-Z]", function(c) return c:lower() end)
  t = t:gsub("’", "'"):gsub("\194\160", " "):gsub("\226\128\175", " "):gsub("[ \t\n]+", " ")
  return t
end

-- Quêtes du donjon (Data.lua : par groupe de quêtes), sans celles de l'autre faction, et une seule par titre (une quête
-- Alliance et une Horde portent souvent le même nom) : celle vue par sa faction de préférence. Pour une aile : ses
-- quêtes (w dans Data.lua), puis celles communes à toutes les ailes (marquées shared) ; whole : tout le donjon.
local function dungeonQuests(d, whole)
  local ids
  for _, g in ipairs(WowPlannerData and WowPlannerData.dungeons or {}) do
    if g.n == (d.group or d.n) then ids = g.q end
  end
  if not ids then return nil end
  local mine = ns.playerFaction and ns.playerFaction()
  local letter = mine == "alliance" and "A" or (mine == "horde" and "H") or nil
  local byTitle, order = {}, {}
  for _, qid in ipairs(ids) do
    local q = ns.questInfo(qid)
    local here = true
    if d.parent and not whole then
      if q.wings then
        here = false
        for _, w in ipairs(q.wings) do if w == d.key then here = true end end
      else
        q.shared = true
      end
    end
    if here and not ns.wrongFaction(q) then
      local key = norm(q.title or tostring(qid))
      local best = byTitle[key]
      local function score(x)
        return ((letter and x.seen and x.seen:find(letter, 1, true)) and 4 or 0) + ((x.npc or x.x) and 2 or 0)
      end
      if not best then
        byTitle[key] = q
        order[#order + 1] = key
      elseif score(q) > score(best) then
        byTitle[key] = q
      end
    end
  end
  -- Une carte par suite : une quête déjà étape d'une suite affichée n'en a pas d'autre. Les quêtes d'introduction
  -- (« va parler à… ») et les échanges répétables (r = i / r dans Data.lua) sont rangés à part, hors du compte.
  local list, intro, repeatable, covered = {}, {}, {}, {}
  for _, key in ipairs(order) do
    local q = byTitle[key]
    if not covered[q.id] then
      if q.role == "r" then
        repeatable[#repeatable + 1] = q
      elseif q.role == "i" then
        intro[#intro + 1] = q
      else
        list[#list + 1] = q
        for _, s in ipairs(ns.chain(q.id)) do covered[s] = true end
      end
    end
  end
  local kept = {}
  for _, q in ipairs(intro) do  -- une introduction déjà dans une suite affichée y reste
    if not covered[q.id] then kept[#kept + 1] = q end
  end
  local sorted = {}  -- les quêtes de l'aile d'abord, puis les communes
  for _, q in ipairs(list) do if not q.shared then sorted[#sorted + 1] = q end end
  for _, q in ipairs(list) do if q.shared then sorted[#sorted + 1] = q end end
  return sorted, kept, repeatable
end

local function progress(d, whole)
  local quests = dungeonQuests(d, whole)
  if not quests or #quests == 0 then return nil end
  local done = 0
  for _, q in ipairs(quests) do
    if ns.isDone(q.id) then done = done + 1 end
  end
  return done, #quests
end

-- ------------------------------------------------------------------ outils d'interface

local function setColor(texture, r, g, b, a)
  if texture.SetColorTexture then texture:SetColorTexture(r, g, b, a) else texture:SetTexture(r, g, b, a) end
end

-- Dégradé vertical (du transparent au sombre), selon l'API du client.
local function setGradient(texture, alphaTop, alphaBottom)
  setColor(texture, 1, 1, 1, 1)
  if CreateColor then
    local ok = pcall(texture.SetGradient, texture, "VERTICAL", CreateColor(0, 0, 0, alphaBottom), CreateColor(0, 0, 0, alphaTop))
    if ok then return end
  end
  if texture.SetGradientAlpha then
    texture:SetGradientAlpha("VERTICAL", 0, 0, 0, alphaBottom, 0, 0, 0, alphaTop)
  else
    setColor(texture, 0, 0, 0, (alphaTop + alphaBottom) / 2)
  end
end

local function tooltip(owner, tip)
  if not tip then return end
  GameTooltip:SetOwner(owner, "ANCHOR_RIGHT")
  for n, text in ipairs(tip) do
    if n == 1 then GameTooltip:SetText(text, 1, 0.82, 0) else GameTooltip:AddLine(text, 1, 1, 1, true) end
  end
  GameTooltip:Show()
end

-- Ligne cliquable réutilisable (menu ou contenu) : un texte, un fond pour la sélection, une infobulle.
local function makeLine(parent, font)
  local b = CreateFrame("Button", nil, parent)
  b:SetHeight(LINE)
  b.bg = b:CreateTexture(nil, "BACKGROUND")
  b.bg:SetAllPoints(b)
  b.text = b:CreateFontString(nil, "OVERLAY", font or "GameFontHighlightSmall")
  b.text:SetJustifyH("LEFT")
  b.text:SetJustifyV("TOP")
  b.right = b:CreateFontString(nil, "OVERLAY", "GameFontDisableSmall")
  b.right:SetPoint("RIGHT", b, "RIGHT", -6, 0)
  b:SetHighlightTexture("Interface\\QuestFrame\\UI-QuestTitleHighlight", "ADD")
  b:SetScript("OnClick", function(self) if self.onClick then self.onClick() end end)
  b:SetScript("OnEnter", function(self)
    if self.item then
      GameTooltip:SetOwner(self, "ANCHOR_RIGHT")
      GameTooltip:SetHyperlink("item:" .. self.item)
      if GameTooltip_ShowCompareItem then pcall(GameTooltip_ShowCompareItem, GameTooltip) end  -- comme Maj au survol
      GameTooltip:Show()
    else
      tooltip(self, self.tip)
    end
  end)
  b:SetScript("OnLeave", function()
    GameTooltip:Hide()
    if GameTooltip_HideShoppingTooltips then pcall(GameTooltip_HideShoppingTooltips, GameTooltip) end
  end)
  return b
end

-- ------------------------------------------------------------------ menu des donjons

local selectDungeon, refresh

local function renderNav()
  local n, y = 0, 0
  local function add(text, right, opts)
    n = n + 1
    local r = navRows[n] or makeLine(navContent)
    navRows[n] = r
    local height = opts.height or 20
    r:ClearAllPoints()
    r:SetPoint("TOPLEFT", navContent, "TOPLEFT", 0, -y)
    r:SetPoint("RIGHT", navContent, "RIGHT", 0, 0)
    r.text:ClearAllPoints()
    r.text:SetPoint("LEFT", r, "LEFT", 6 + (opts.indent or 0), 0)
    r.text:SetPoint("RIGHT", r, "RIGHT", -38, 0)
    r.text:SetText(text)
    local textHeight = r.text.GetStringHeight and r.text:GetStringHeight()
    if type(textHeight) == "number" and textHeight > 16 then height = math.max(height, textHeight + 10) end  -- nom sur deux lignes
    r:SetHeight(height)
    r.right:SetText(right or "")
    setColor(r.bg, 1, 0.82, 0, opts.selected and 0.22 or (opts.header and 0.07 or 0))
    r.onClick, r.tip = opts.onClick, opts.tip
    if r.EnableMouse then r:EnableMouse(opts.onClick ~= nil) end
    r:Show()
    y = y + height
  end

  -- Les ailes d'un donjon restent ensemble, sous son nom, dans la catégorie de son aile la plus à jour pour ce
  -- perso (une aile à son niveau suffit pour « À ton niveau ») ; le donjon prend la place de sa première aile.
  local rank = { now = 1, later = 2, past = 3, raid = 4 }
  local wings, groupCat = {}, {}
  for _, d in ipairs(info()) do
    if d.parent then
      wings[d.parent] = wings[d.parent] or {}
      table.insert(wings[d.parent], d)
      local c = category(d)
      if not groupCat[d.parent] or rank[c] < rank[groupCat[d.parent]] then groupCat[d.parent] = c end
    end
  end
  local byCategory, placed = {}, {}
  for _, d in ipairs(info()) do
    local key = d.parent and groupCat[d.parent] or category(d)
    byCategory[key] = byCategory[key] or {}
    if not d.parent then
      table.insert(byCategory[key], d)
    elseif not placed[d.parent] then
      placed[d.parent] = true
      table.insert(byCategory[key], { wingsOf = d.parent })
    end
  end
  for _, cat in ipairs(CATEGORIES) do
    local list = byCategory[cat.key]
    if list and #list > 0 then
      add(GOLD .. cat.label .. "|r", nil, { header = true, height = 22 })
      local flat = {}
      for _, item in ipairs(list) do
        if item.wingsOf then
          local ws = wings[item.wingsOf]
          table.sort(ws, function(a, b) return a.lo < b.lo or (a.lo == b.lo and a.hi < b.hi) end)
          local lo, hi = ws[1].lo, ws[1].hi
          for _, w in ipairs(ws) do hi = math.max(hi, w.hi) end
          local done, total = progress(ws[1], true)  -- tout le donjon, chaque quête une fois
          flat[#flat + 1] = { header = item.wingsOf, lo = lo, hi = hi, done = done, total = total, first = ws[1] }
          for _, w in ipairs(ws) do flat[#flat + 1] = w end
        else
          flat[#flat + 1] = item
        end
      end
      for _, d in ipairs(flat) do
        if d.header then
          local first = d.first
          add(rangeColor(d) .. d.lo .. "-" .. d.hi .. "|r  " .. WHITE .. d.header .. "|r",
            d.total and (d.done .. "/" .. d.total) or "", {
              indent = 2, onClick = function() selectDungeon(first.key) end,
              tip = { d.header, first.zone, d.total and (d.done .. " quête(s) faite(s) sur " .. d.total .. ", communes aux ailes") or nil },
            })
        else
        local done, total = progress(d)
        local count = total and (done .. "/" .. total) or ""
        local name = d.wing or d.n
        local side = otherSide(d) and (GREY .. " (" .. (d.side == "A" and "Alliance" or "Horde") .. ")|r") or ""
        local new = d.new and " |cff8ee6d8*|r" or ""
        local lvl = d.raid and (GREY .. "raid|r") or (rangeColor(d) .. d.lo .. "-" .. d.hi .. "|r")
        add(lvl .. "  " .. (otherSide(d) and GREY or WHITE) .. name .. "|r" .. new .. side, count, {
          indent = d.parent and 16 or 2, selected = selected == d.key,
          onClick = function() selectDungeon(d.key) end,
          tip = { d.n, d.zone, total and (done .. " quête(s) faite(s) sur " .. total) or "Quêtes pas encore chargées",
            d.new and "Nouveau dans WoW Forever" or nil },
        })
        end
      end
    end
  end
  for i = n + 1, #navRows do navRows[i]:Hide() end
  navContent:SetHeight(math.max(y, 1))
end

-- ------------------------------------------------------------------ contenu (onglets)

local y

local function line(indent, text, opts)
  opts = opts or {}
  usedLines = usedLines + 1
  local r = linePool[usedLines] or makeLine(detailContent)
  linePool[usedLines] = r
  local font = _G[opts.font or "GameFontHighlightSmall"]
  if font and r.text.SetFontObject then r.text:SetFontObject(font) end
  local base = detailContent.GetFrameLevel and detailContent:GetFrameLevel()
  if base then r:SetFrameLevel(base + 2) end  -- au-dessus des cartes
  r:ClearAllPoints()
  r:SetPoint("TOPLEFT", detailContent, "TOPLEFT", 0, -y)
  r:SetPoint("RIGHT", detailContent, "RIGHT", 0, 0)
  r.text:ClearAllPoints()
  r.text:SetPoint("TOPLEFT", r, "TOPLEFT", 10 + indent, -2)
  r.text:SetPoint("RIGHT", r, "RIGHT", -10 - (opts.rightWidth or 0), 0)
  if r.text.SetWordWrap then r.text:SetWordWrap(opts.wrap or false) end
  r.text:SetText(text)
  r.right:SetText(opts.right or "")
  setColor(r.bg, 0, 0, 0, 0)
  local height = LINE
  if opts.wrap then
    height = math.max(LINE, (r.text:GetStringHeight() or 0) + 6)
  end
  r:SetHeight(height)
  r.onClick, r.tip, r.item = opts.onClick, opts.tip, opts.item
  if r.EnableMouse then r:EnableMouse(opts.onClick ~= nil or opts.tip ~= nil or opts.item ~= nil) end
  r:Show()
  y = y + height
  return r
end

-- Fond d'une carte (une quête et sa suite), posé derrière ses lignes.
local function card(top, bottom, done)
  usedCards = usedCards + 1
  local c = cardPool[usedCards]
  if not c then
    c = CreateFrame("Frame", nil, detailContent)
    c.bg = c:CreateTexture(nil, "BACKGROUND")
    c.bg:SetAllPoints(c)
    c.edge = c:CreateTexture(nil, "BORDER")
    c.edge:SetPoint("TOPLEFT", c, "TOPLEFT", 0, 0)
    c.edge:SetPoint("BOTTOMLEFT", c, "BOTTOMLEFT", 0, 0)
    c.edge:SetWidth(3)
    cardPool[usedCards] = c
  end
  c:ClearAllPoints()
  local base = detailContent.GetFrameLevel and detailContent:GetFrameLevel()
  if base then c:SetFrameLevel(base) end  -- sous les lignes
  c:SetPoint("TOPLEFT", detailContent, "TOPLEFT", 2, -top + 2)
  c:SetPoint("RIGHT", detailContent, "RIGHT", -2, 0)
  c:SetHeight(bottom - top + 4)
  setColor(c.bg, 1, 1, 1, done and 0.03 or 0.06)
  if done then setColor(c.edge, 0.3, 0.8, 0.3, 0.9) else setColor(c.edge, 1, 0.82, 0, 0.9) end
  c:Show()
end

local function giverText(q)
  if q.npc or q.x then
    local where = q.x and format("%s %.0f, %.0f", q.zone or "", q.x * 100, q.y * 100) or (q.zone or "")
    return ICON_PIN .. " " .. WHITE .. (q.npc or (q.src == "object" and "Objet" or "Donneur")) .. "|r " .. GREY .. "· " .. where .. "|r"
  elseif q.src == "item" then
    return GREY .. "Commence avec un objet|r"
  end
  return ORANGE .. "Donneur pas encore repéré : à toi de le trouver !|r"
end

local function questTip(q)
  local tip = { q.title or ("Quête " .. q.id) }
  if q.level then tip[#tip + 1] = "Niveau de la quête : " .. q.level end
  if q.min then tip[#tip + 1] = "Proposée dès le niveau " .. q.min .. " (plus bas niveau relevé par la guilde)" end
  if q.npc then tip[#tip + 1] = "Donneur : " .. q.npc .. (q.zone and (" (" .. q.zone .. ")") or "") end
  if q.x then tip[#tip + 1] = "|cff40ff40Clique : waypoint vers le donneur.|r" end
  if not (q.npc or q.x) and q.src ~= "item" then
    tip[#tip + 1] = "|cffff9933Personne n'a encore repéré son donneur. Si tu le croises, l'addon le note pour toute la guilde.|r"
  end
  if ns.isDone(q.id) then tip[#tip + 1] = "|cff40ff40Déjà faite par ce perso.|r" end
  return tip
end

local function titleText(q, done)
  local lvl = q.level and ("[" .. q.level .. "] ") or ""
  local color = GOLD
  if done then
    color = GREY
  elseif q.level and GetQuestDifficultyColor then
    local c = GetQuestDifficultyColor(q.level)
    if c then color = format("|cff%02x%02x%02x", c.r * 255, c.g * 255, c.b * 255) end
  end
  return color .. lvl .. (q.title or ("Quête " .. q.id)) .. "|r"
end

local function renderQuests(d)
  local quests, intro, repeatable = dungeonQuests(d)
  if not WowPlannerData or not WowPlannerData.dungeons then
    line(0, GOLD .. "Les quêtes arrivent avec le client WoW Planner 1.3 ou plus.|r")
    line(0, "1. Installe la dernière version du client (page Addon WoW du site).", { wrap = true })
    line(0, "2. Laisse-le tourner : son journal dit « Prix ... quêtes de donjon : ... ».", { wrap = true })
    line(0, "3. En jeu, tape /wp maj.")
    return
  end
  if not quests or #quests == 0 then
    line(0, GREY .. "Pas encore de quêtes pour ce donjon : le site les charge avec la synchro des données.|r", { wrap = true })
    return
  end
  local done, found = 0, 0
  for _, q in ipairs(quests) do
    if ns.isDone(q.id) then done = done + 1 end
    if q.npc or q.x then found = found + 1 end
  end
  line(0, format("%sFaites :|r %d/%d   %sDonneurs repérés :|r %d/%d", GOLD, done, #quests, GOLD, found, #quests))
  y = y + 6

  local settings = ns.settings()
  local sharedShown = false
  for n, q in ipairs(quests) do
    if q.shared and not sharedShown then  -- après les quêtes de l'aile : celles de tout le donjon
      sharedShown = true
      if n > 1 then y = y + 4 end
      line(0, GOLD .. "Dans toutes les ailes|r")
      y = y + 2
    end
    local steps = ns.chain(q.id)
    local isDone = ns.isDone(q.id)
    local top = y
    local click = function() ns.setWaypoint(q) end
    local minText = q.min and ("dès niv. " .. q.min) or ""
    line(4, (isDone and ICON_DONE or ((q.npc or q.x) and ICON_QUEST or ICON_HUNT)) .. " " .. titleText(q, isDone),
      { font = "GameFontNormal", right = minText, rightWidth = 70, onClick = click, tip = questTip(q) })
    line(26, giverText(q), { onClick = click, tip = questTip(q) })
    if #steps > 1 then
      local made = 0
      for _, s in ipairs(steps) do if ns.isDone(s) then made = made + 1 end end
      local open = not settings.collapsed[q.id]  -- suites dépliées par défaut, repliables une à une
      line(26, (open and "|cffffd100[-]|r " or "|cffffd100[+]|r ") .. format("Suite de %d quêtes%s", #steps,
        made > 0 and (" · " .. made .. " faite(s)") or ""), {
        onClick = function() settings.collapsed[q.id] = open or nil; refresh() end,
        tip = { "Suite de quêtes", "Clique pour " .. (open and "replier" or "voir les étapes, de la première à la finale") .. "." },
      })
      if open then
        -- En escalier : chaque étape décalée sous la précédente (plafonné pour les longues suites).
        for i, s in ipairs(steps) do
          local step = ns.questInfo(s)
          local stepDone = ns.isDone(s)
          local mark = stepDone and ICON_DONE or (s == q.id and ICON_QUEST or GOLD .. i .. ".|r")
          local finale = (i == #steps) and " |cffff8040(finale)|r" or ""
          local here = s == q.id and (GREY .. "  (dans le donjon)|r") or ""
          local stepClick = function() ns.setWaypoint(step) end
          local shift = 34 + math.min(i - 1, 5) * 14
          local branch = i > 1 and (ICON_STEP .. " ") or ""
          line(shift, branch .. mark .. " " .. titleText(step, stepDone) .. finale .. here, { onClick = stepClick, tip = questTip(step) })
          line(shift + (i > 1 and 34 or 18), giverText(step), { onClick = stepClick, tip = questTip(step) })
        end
      end
    end
    card(top, y, isDone)
    y = y + 8
  end

  -- À part : les petites quêtes qui envoient vers un donneur, et les échanges qu'on peut refaire.
  local function extras(list, heading)
    if #list == 0 then return end
    y = y + 4
    line(0, GOLD .. heading .. "|r")
    for _, q in ipairs(list) do
      local isDone = ns.isDone(q.id)
      local click = function() ns.setWaypoint(q) end
      line(8, (isDone and ICON_DONE .. " " or GREY .. "- |r") .. titleText(q, isDone), { onClick = click, tip = questTip(q) })
      if q.npc or q.x then line(26, giverText(q), { onClick = click, tip = questTip(q) }) end
    end
  end
  extras(intro, "Pour commencer")
  extras(repeatable, "Échanges répétables")
end

-- ------------------------------------------------------------------ butin des boss

-- Le nom d'instance du jeu correspond-il à ce donjon (ou à son donjon parent) ?
local function sameInstance(d, inst)
  local key = norm(inst)
  return key == norm(d.n) or key == norm(d.en) or key == norm(d.parent) or key == norm(d.group)
end

-- Butin connu : relevé par ce perso (pas encore envoyé), puis celui du site (Data.lua) : vu en jeu par la guilde
-- (partie liste), d'après le wiki (w) ou le journal du jeu actuel (j). Chaque objet garde sa source la plus sûre.
-- Renvoie boss (nom normalisé) -> { name, items = { { id, src } } }, et l'ordre de découverte.
local function lootOf(d)
  local out, order = {}, {}
  local exists = C_Item and C_Item.DoesItemExistByID
  local function add(boss, items, src)
    local key = norm(boss)
    local entry = out[key]
    if not entry then
      entry = { name = boss, items = {}, seen = {} }
      out[key] = entry
      order[#order + 1] = key
    end
    for _, id in ipairs(items or {}) do
      -- Un objet que ce client ne connaît pas (version d'une autre époque du jeu) n'est pas montré.
      local known = true
      if exists and src ~= "c" then
        local ok, found = pcall(exists, id)
        known = not ok or found ~= false
      end
      if known and not entry.seen[id] then
        entry.seen[id] = true
        entry.items[#entry.items + 1] = { id = id, src = src }
      end
    end
  end
  for inst, mine in pairs(ns.lootFromHunt and ns.lootFromHunt() or {}) do
    if sameInstance(d, inst) then
      for boss, items in pairs(mine) do add(boss, items, "c") end
    end
  end
  local site = WowPlannerData and WowPlannerData.loot
  local bosses = site and site[d.group or d.n]
  if bosses then
    for boss, entry in pairs(bosses) do
      add(boss, entry, "c")
      add(boss, entry.w, "w")
      add(boss, entry.j, "j")
    end
  end
  return out, order
end

-- Butin d'un boss du guide : même nom, sinon un nom qui contient l'autre (« Gerstahn » / « Grande Interrogatrice
-- Gerstahn ») ; les objets de toutes les entrées qui correspondent sont réunis.
local function lootFor(name, loot, order, used)
  local key = norm(name)
  local merged
  for _, k in ipairs(order) do
    if not used[k] and (k == key or k:find(key, 1, true) or key:find(k, 1, true)) then
      used[k] = true
      if not merged then
        merged = { name = name, items = {}, seen = {} }
      end
      for _, it in ipairs(loot[k].items) do
        if not merged.seen[it.id] then
          merged.seen[it.id] = true
          merged.items[#merged.items + 1] = it
        end
      end
    end
  end
  return merged
end

local SOURCE_TAG = { w = "  |cff7f9fbfwiki|r", j = "  |cff7f9fbfjournal|r", c = "" }

local QUALITY_COLOR = { [0] = "9d9d9d", [1] = "ffffff", [2] = "1eff00", [3] = "0070dd", [4] = "a335ee", [5] = "ff8000" }

-- Les clients récents n'ont plus GetItemInfo / GetItemInfoInstant en global : ils sont dans C_Item.
local function itemApi(name)
  return _G[name] or (C_Item and C_Item[name])
end

local function itemLink(id)
  local getInfo = itemApi("GetItemInfo")
  return getInfo and select(2, getInfo(id))
end

local function itemInfo(id)
  local getInfo, getInstant = itemApi("GetItemInfo"), itemApi("GetItemInfoInstant")
  local name, link, quality, equipLoc, icon
  if getInfo then
    local ok, n, l, q, _, _, _, _, _, e, i = pcall(getInfo, id)
    if ok then name, link, quality, equipLoc, icon = n, l, q, e, i end
  end
  local itemType, subType, classID, subClassID, icon2, loc2
  if getInstant then
    local ok, _, t, st, lc, ic, cid, scid = pcall(getInstant, id)
    if ok then itemType, subType, loc2, icon2, classID, subClassID = t, st, lc, ic, cid, scid end
  end
  if not name and C_Item and C_Item.RequestLoadItemDataByID then pcall(C_Item.RequestLoadItemDataByID, id) end
  return { id = id, name = name, link = link, quality = quality, icon = icon or icon2, type = itemType, sub = subType,
    loc = (equipLoc ~= "" and equipLoc) or loc2, classID = classID, subClassID = subClassID }
end

-- Type d'un objet pour les filtres : sous-type du jeu (Tissu, Cuir, Bâtons, Baguettes…) ; bijoux, anneaux, capes
-- (armure « Divers ») : leur emplacement (Cou, Doigt…).
local function lootType(it)
  if it.classID == 4 and it.subClassID == 0 and it.loc and _G[it.loc] then return _G[it.loc] end
  return it.sub or it.type or "Autre"
end

-- Liste déroulante (type d'objet de l'onglet Boss) : ouverte sous sa ligne, fermée au choix ou au redessin.
local dropList, dropRows = nil, {}

local function closeDrop()
  if not dropList then return end
  dropList:Hide()
  for _, r in ipairs(dropRows) do r:Hide() end
end

local function openDrop(anchor, options, current, onPick)
  if dropList and dropList:IsShown() then
    closeDrop()
    return
  end
  if not dropList then
    dropList = CreateFrame("Frame", nil, window, BackdropTemplateMixin and "BackdropTemplate" or nil)
    dropList:SetFrameStrata("DIALOG")
    if dropList.SetBackdrop then
      dropList:SetBackdrop({
        bgFile = "Interface\\Tooltips\\UI-Tooltip-Background", edgeFile = "Interface\\Tooltips\\UI-Tooltip-Border",
        tile = true, tileSize = 16, edgeSize = 12, insets = { left = 3, right = 3, top = 3, bottom = 3 },
      })
      dropList:SetBackdropColor(0.05, 0.06, 0.12, 0.98)
    end
  end
  dropList:ClearAllPoints()
  dropList:SetPoint("TOPLEFT", anchor, "BOTTOMLEFT", 8, 0)
  for i, opt in ipairs(options) do
    local r = dropRows[i] or makeLine(dropList)
    dropRows[i] = r
    r:ClearAllPoints()
    r:SetPoint("TOPLEFT", dropList, "TOPLEFT", 4, -4 - (i - 1) * 18)
    r:SetPoint("RIGHT", dropList, "RIGHT", -4, 0)
    r:SetHeight(18)
    r.text:ClearAllPoints()
    r.text:SetPoint("LEFT", r, "LEFT", 6, 0)
    r.text:SetText((opt.value == current and GOLD or WHITE) .. opt.label .. "|r")
    r.right:SetText("")
    setColor(r.bg, 1, 0.82, 0, opt.value == current and 0.2 or 0)
    r.onClick = function()
      closeDrop()
      onPick(opt.value)
    end
    r.tip, r.item = nil, nil
    if r.EnableMouse then r:EnableMouse(true) end
    r:Show()
  end
  for i = #options + 1, #dropRows do dropRows[i]:Hide() end
  dropList:SetSize(190, #options * 18 + 8)
  dropList:Show()
end

local function bossCard(d, key, mark, b, loot, filter, settings)
  local items, names = {}, {}
  for _, entry in ipairs(loot and loot.items or {}) do
    local it = itemInfo(entry.id)
    it.src = entry.src
    -- Même objet sous deux identifiants (version classique et version Forever) : montré une fois, source la plus sûre.
    local twin = it.name and names[it.name]
    if not twin and (not filter or lootType(it) == filter) then
      items[#items + 1] = it
    end
    if it.name then names[it.name] = true end
  end
  local openKey = d.key .. ":" .. key
  local open = settings.openBoss[openKey]
  local count = loot and #loot.items > 0
    and (GREY .. "  " .. (filter and (#items .. "/" .. #loot.items) or #loot.items) .. " objet(s)|r") or ""
  local top = y
  line(4, GOLD .. (open and "[-] " or "[+] ") .. "|r" .. mark .. " " .. WHITE .. b.name .. "|r"
    .. (b.optional and (GREY .. "  optionnel|r") or "") .. count, {
    font = "GameFontNormal",
    onClick = function() settings.openBoss[openKey] = not open or nil; refresh() end,
    tip = { b.name, (open and "Clique pour replier." or "Clique pour voir son butin.") },
  })
  if b.where and b.where ~= "" then line(26, GREY .. b.where .. "|r", { wrap = true }) end
  if open then
    if not loot or #loot.items == 0 then
      line(26, ORANGE .. "Butin pas encore relevé.|r")
    elseif #items == 0 then
      line(26, GREY .. "Rien de ce type sur ce boss.|r")
    end
    for _, it in ipairs(items) do
      local color = QUALITY_COLOR[it.quality or 1] or "ffffff"
      local icon = it.icon and ("|T" .. it.icon .. ":16|t ") or ""
      local label = it.name and ("|cff" .. color .. it.name .. "|r") or (GREY .. "Objet " .. it.id .. " (chargement…)|r")
      line(26, icon .. label .. "  " .. GREY .. lootType(it) .. "|r" .. (SOURCE_TAG[it.src] or ""), {
        item = it.id,
        onClick = function()
          local link = it.link or itemLink(it.id)
          if link and IsModifiedClick and IsModifiedClick("CHATLINK") and ChatEdit_InsertLink then
            ChatEdit_InsertLink(link)
          elseif link and IsModifiedClick and IsModifiedClick("DRESSUP") and DressUpItemLink then
            DressUpItemLink(link)
          end
        end,
      })
    end
  end
  card(top, y, false)
  y = y + 6
end

local function renderBoss(d)
  local settings = ns.settings()
  settings.openBoss = settings.openBoss or {}
  local loot, order = lootOf(d)
  -- Filtres : types d'objets présents dans le butin connu de ce donjon.
  local types, typeList = {}, {}
  for _, key in ipairs(order) do
    for _, entry in ipairs(loot[key].items) do
      local t = lootType(itemInfo(entry.id))
      if not types[t] then
        types[t] = true
        typeList[#typeList + 1] = t
      end
    end
  end
  table.sort(typeList)
  local filter = settings.lootFilter
  if filter and not types[filter] then filter = nil end
  if #typeList > 0 then
    local options = { { label = "Tous les types", value = nil } }
    for _, t in ipairs(typeList) do options[#options + 1] = { label = t, value = t } end
    local drop
    drop = line(0, GREY .. "Type d'objet :|r " .. WHITE .. (filter or "tous") .. "|r  " .. ICON_DOWN, {
      onClick = function()
        openDrop(drop, options, filter, function(value)
          settings.lootFilter = value
          refresh()
        end)
      end,
    })
    y = y + 6
  end

  if (not d.boss or #d.boss == 0) and #order == 0 then
    line(0, GREY .. "Boss pas encore documentés pour ce donjon.|r")
    return
  end
  local n, used = 0, {}
  for i, b in ipairs(d.boss or {}) do
    local mark
    if b[3] then
      mark = GOLD .. "*|r"
    else
      n = n + 1
      mark = GOLD .. n .. ".|r"
    end
    bossCard(d, tostring(i), mark, { name = b[1], where = b[2], optional = b[3] }, lootFor(b[1], loot, order, used),
      filter, settings)
  end
  -- Donjon à ailes : le butin est rangé par donjon ; les boss des autres ailes n'apparaissent pas ici.
  if d.parent then
    for _, other in ipairs(info()) do
      if other.parent == d.parent and other.key ~= d.key then
        for _, b in ipairs(other.boss or {}) do lootFor(b[1], loot, order, used) end
      end
    end
  end
  local others = {}
  for _, key in ipairs(order) do
    if not used[key] then others[#others + 1] = key end
  end
  if #others > 0 then
    line(0, GOLD .. "Autres boss relevés en jeu|r")
    y = y + 2
    for _, key in ipairs(others) do
      bossCard(d, "x" .. key, GOLD .. "*|r", { name = loot[key].name }, loot[key], filter, settings)
    end
  end
end

-- ------------------------------------------------------------------ recherche de groupe

local function lfgChannel()
  for _, name in ipairs({ "RechercheDeGroupe", "LookingForGroup", "Recherche de groupe" }) do
    local id = GetChannelName and GetChannelName(name)
    if type(id) == "number" and id > 0 then return id end
  end
end

-- Message tout prêt dans la barre de discussion (le joueur l'envoie avec Entrée) : le canal de recherche de groupe
-- s'il l'a rejoint, sinon la guilde.
local function lookForGroup(d)
  local names = {}
  for _, q in ipairs(dungeonQuests(d) or {}) do
    if q.title and not ns.isDone(q.id) and #names < 3 then names[#names + 1] = q.title end
  end
  local msg = "Cherche groupe pour " .. d.n .. (d.raid and "" or (" (" .. d.lo .. "-" .. d.hi .. ")"))
  if #names > 0 then msg = msg .. " - quêtes : " .. table.concat(names, ", ") end
  if #msg > 240 then msg = msg:sub(1, 237) .. "..." end
  local channel = lfgChannel()
  local text = (channel and ("/" .. channel .. " ") or "/g ") .. msg
  if ChatFrame_OpenChat then
    ChatFrame_OpenChat(text)
  else
    ns.say(msg)
  end
end

-- L'outil de recherche de groupe du jeu, s'il existe dans ce client.
local function openGroupFinder()
  for _, open in ipairs({
    function() if PVEFrame_ToggleFrame then PVEFrame_ToggleFrame() return true end end,
    function() if ToggleLFGParentFrame then ToggleLFGParentFrame() return true end end,
    function() if LFGParentFrame and ToggleFrame then ToggleFrame(LFGParentFrame) return true end end,
  }) do
    local ok, done = pcall(open)
    if ok and done then return end
  end
  ns.say("pas d'outil de recherche de groupe dans ce client : clic gauche pour un message dans le canal.")
end

-- Carte du jeu (UiMapID) d'une zone, d'après son nom : pour poser un repère sur l'entrée.
local mapIndex
local function mapByName(name)
  if not (name and C_Map and C_Map.GetMapChildrenInfo) then return nil end
  if not mapIndex then
    mapIndex = {}
    for _, root in ipairs({ 947, 1414, 1415 }) do
      local ok, children = pcall(C_Map.GetMapChildrenInfo, root, nil, true)
      if ok and type(children) == "table" then
        for _, m in ipairs(children) do
          if m.name and m.mapID then mapIndex[norm(m.name)] = mapIndex[norm(m.name)] or m.mapID end
        end
      end
    end
  end
  return mapIndex[norm(name)]
end
ns.mapByName = mapByName

local function renderEntry(d)
  if d.raid and d.opens then line(0, GOLD .. "Ouverture :|r " .. d.opens) end
  if d.how then
    line(0, d.how, { wrap = true })
    y = y + 6
  end
  if d.x and d.map then
    local where = format("%s %g, %g", d.map, d.x, d.y)
    local top = y
    line(4, ICON_PIN .. " " .. WHITE .. where .. "|r", { font = "GameFontNormal" })
    line(26, GREY .. "/way " .. where .. "|r")
    local point = { id = 0, title = d.n, npc = "Entrée : " .. d.n, zone = d.map, x = d.x / 100, y = d.y / 100 }
    line(26, GOLD .. "> Poser un repère sur l'entrée|r", {
      onClick = function()
        point.map = mapByName(d.map)
        if point.map then ns.setWaypoint(point) else ns.say(d.n .. " : entrée en " .. where .. ".") end
      end,
      tip = { "Repère sur l'entrée", "Flèche TomTom si tu l'as, sinon une épingle sur la carte du jeu." },
    })
    card(top, y, false)
  elseif not d.how then
    line(0, GREY .. "Entrée pas encore relevée pour ce donjon.|r")
  end
end

-- ------------------------------------------------------------------ fiche du donjon

local function renderDetail()
  usedLines, usedCards = 0, 0
  closeDrop()
  local d = dungeonByKey(selected)
  if not d then return end

  banner:SetTexture(PATH .. (d.img or "zone-default"))
  title:SetText(d.n)
  local players = d.players .. " joueurs"
  local levels = d.raid and ("Raid · niveau " .. d.lo) or ("Niveaux " .. d.lo .. "-" .. d.hi)
  subtitle:SetText(d.zone .. "  ·  " .. levels .. "  ·  " .. players)
  local tags = {}
  if d.new then tags[#tags + 1] = "|cff8ee6d8Nouveau dans Forever|r" end
  if d.side then tags[#tags + 1] = (d.side == "A" and "|cff4f9bffCôté Alliance|r" or "|cffff4f4fCôté Horde|r") end
  if d.parent then tags[#tags + 1] = GREY .. d.parent .. "|r" end
  badges:SetText(table.concat(tags, "   "))

  local settings = ns.settings()
  local tab = settings.tab or "quests"
  for _, t in ipairs(TABS) do
    local b = tabButtons[t.key]
    local label = t.label
    if t.key == "quests" then
      local quests = dungeonQuests(d)
      if quests and #quests > 0 then label = label .. "  " .. GREY .. #quests .. "|r" end
    elseif t.key == "boss" and d.boss and #d.boss > 0 then
      label = label .. "  " .. GREY .. #d.boss .. "|r"
    end
    b.text:SetText((t.key == tab and GOLD or WHITE) .. label .. "|r")
    setColor(b.bg, 1, 0.82, 0, t.key == tab and 0.18 or 0.05)
    setColor(b.underline, 1, 0.82, 0, t.key == tab and 1 or 0)
  end

  y = 8
  if tab == "boss" then renderBoss(d) elseif tab == "entry" then renderEntry(d) else renderQuests(d) end
  lfgButton.dungeon = d
  for i = usedLines + 1, #linePool do linePool[i]:Hide() end
  for i = usedCards + 1, #cardPool do cardPool[i]:Hide() end
  detailContent:SetHeight(math.max(y + 10, 1))
  if detailScroll.SetVerticalScroll then detailScroll:SetVerticalScroll(0) end
end

local function redraw()
  renderNav()
  renderDetail()
  local data = WowPlannerData
  local hunted = data and data.total and data.total > 0
    and format("Chasse au trésor : %d/%d quêtes de donjon ont leur donneur repéré", data.found or 0, data.total) or ""
  footer:SetText(hunted)
  local faction = ns.playerFaction and ns.playerFaction()
  who:SetText(format("%s · niveau %d%s", UnitName("player") or "", level(),
    faction and (" · " .. (faction == "alliance" and "Alliance" or "Horde")) or ""))
end

local lastError
refresh = function()
  if not window or not window:IsShown() then return end
  -- Une API du jeu différente de celle prévue ne doit pas laisser une fenêtre vide sans explication.
  local ok, err = pcall(redraw)
  if not ok and tostring(err) ~= lastError then
    lastError = tostring(err)
    ns.say("erreur dans la fenêtre des donjons (à signaler) : " .. lastError)
  end
end
ns.refreshJournal = refresh

selectDungeon = function(key)
  selected = key
  ns.settings().selected = key
  refresh()
end
ns.selectDungeon = selectDungeon

function ns.showTab(key)
  ns.settings().tab = key
  refresh()
end

-- Premier choix : le dernier donjon ouvert, sinon le premier à ton niveau (de ta faction), sinon le premier.
local function defaultSelection()
  local saved = ns.settings().selected
  if saved and dungeonByKey(saved) then return saved end
  for _, d in ipairs(info()) do
    if category(d) == "now" and not otherSide(d) then return d.key end
  end
  return info()[1] and info()[1].key
end

-- ------------------------------------------------------------------ construction de la fenêtre

local function createWindow()
  window = CreateFrame("Frame", "WowPlannerJournal", UIParent, BackdropTemplateMixin and "BackdropTemplate" or nil)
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
  if UISpecialFrames then tinsert(UISpecialFrames, "WowPlannerJournal") end  -- Échap ferme la fenêtre

  -- En-tête : logo, titre, perso, fermeture.
  local logo = window:CreateTexture(nil, "ARTWORK")
  logo:SetSize(26, 26)
  logo:SetPoint("TOPLEFT", window, "TOPLEFT", 18, -14)
  logo:SetTexture(PATH .. "logo")
  local head = window:CreateFontString(nil, "OVERLAY", "GameFontNormalLarge")
  head:SetPoint("LEFT", logo, "RIGHT", 8, 0)
  head:SetText("|cffac7fd9WoW|r |cff7fc0e3Planner|r  " .. WHITE .. "· Donjons et quêtes|r")
  local close = CreateFrame("Button", nil, window, "UIPanelCloseButton")
  close:SetPoint("TOPRIGHT", window, "TOPRIGHT", -6, -6)
  local help = CreateFrame("Button", "WowPlannerJournalHelp", window)
  help:SetSize(20, 20)
  help:SetPoint("RIGHT", close, "LEFT", -4, 0)
  local helpIcon = help:CreateTexture(nil, "ARTWORK")
  helpIcon:SetAllPoints(help)
  helpIcon:SetTexture("Interface\\FriendsFrame\\InformationIcon")
  help:SetHighlightTexture("Interface\\Minimap\\UI-Minimap-ZoomButton-Highlight", "ADD")
  help:SetScript("OnEnter", function(self) tooltip(self, HELP) end)
  help:SetScript("OnLeave", function() GameTooltip:Hide() end)
  who = window:CreateFontString(nil, "OVERLAY", "GameFontDisableSmall")
  who:SetPoint("RIGHT", help, "LEFT", -8, 0)

  -- Menu des donjons, à gauche.
  local navBox = CreateFrame("Frame", nil, window)
  navBox:SetPoint("TOPLEFT", window, "TOPLEFT", 14, -48)
  navBox:SetPoint("BOTTOMLEFT", window, "BOTTOMLEFT", 14, 34)
  navBox:SetWidth(NAV_WIDTH)
  local navBg = navBox:CreateTexture(nil, "BACKGROUND")
  navBg:SetAllPoints(navBox)
  setColor(navBg, 0, 0, 0, 0.35)
  navScroll = CreateFrame("ScrollFrame", "WowPlannerJournalNav", navBox, "UIPanelScrollFrameTemplate")
  navScroll:SetPoint("TOPLEFT", navBox, "TOPLEFT", 4, -4)
  navScroll:SetPoint("BOTTOMRIGHT", navBox, "BOTTOMRIGHT", -24, 4)
  navContent = CreateFrame("Frame", nil, navScroll)
  navContent:SetSize(NAV_WIDTH - 30, 1)
  navScroll:SetScrollChild(navContent)

  -- Fiche du donjon, à droite : image, titre, onglets, contenu.
  local left = 14 + NAV_WIDTH + 12
  local detailWidth = WIDTH - left - 14
  banner = window:CreateTexture(nil, "ARTWORK")
  banner:SetPoint("TOPLEFT", window, "TOPLEFT", left, -48)
  banner:SetSize(detailWidth, BANNER_HEIGHT)
  -- Image 2:1 affichée en bandeau : on n'en garde que la bande du milieu.
  local keep = (detailWidth / BANNER_HEIGHT) > 2 and (2 * BANNER_HEIGHT / detailWidth) or 1
  banner:SetTexCoord(0, 1, (1 - keep) / 2, 1 - (1 - keep) / 2)
  shade = window:CreateTexture(nil, "OVERLAY")
  shade:SetPoint("BOTTOMLEFT", banner, "BOTTOMLEFT", 0, 0)
  shade:SetPoint("BOTTOMRIGHT", banner, "BOTTOMRIGHT", 0, 0)
  shade:SetHeight(BANNER_HEIGHT * 0.7)
  setGradient(shade, 0, 0.9)
  title = window:CreateFontString(nil, "OVERLAY", "GameFontNormalHuge")
  title:SetPoint("BOTTOMLEFT", banner, "BOTTOMLEFT", 14, 34)
  title:SetJustifyH("LEFT")
  subtitle = window:CreateFontString(nil, "OVERLAY", "GameFontHighlight")
  subtitle:SetPoint("TOPLEFT", title, "BOTTOMLEFT", 0, -4)
  badges = window:CreateFontString(nil, "OVERLAY", "GameFontNormalSmall")
  badges:SetPoint("TOPRIGHT", banner, "TOPRIGHT", -10, -8)

  tabButtons = {}
  local tabWidth = 110
  for i, t in ipairs(TABS) do
    local b = CreateFrame("Button", nil, window)
    b:SetSize(tabWidth, 24)
    b:SetPoint("TOPLEFT", banner, "BOTTOMLEFT", (i - 1) * (tabWidth + 4), -6)
    b.bg = b:CreateTexture(nil, "BACKGROUND")
    b.bg:SetAllPoints(b)
    b.underline = b:CreateTexture(nil, "ARTWORK")
    b.underline:SetPoint("BOTTOMLEFT", b, "BOTTOMLEFT", 0, 0)
    b.underline:SetPoint("BOTTOMRIGHT", b, "BOTTOMRIGHT", 0, 0)
    b.underline:SetHeight(2)
    b.text = b:CreateFontString(nil, "OVERLAY", "GameFontNormal")
    b.text:SetPoint("CENTER", b, "CENTER", 0, 0)
    b:SetHighlightTexture("Interface\\QuestFrame\\UI-QuestTitleHighlight", "ADD")
    b:SetScript("OnClick", function() ns.showTab(t.key) end)
    tabButtons[t.key] = b
  end
  lfgButton = CreateFrame("Button", nil, window, "UIPanelButtonTemplate")
  lfgButton:SetSize(150, 22)
  lfgButton:SetPoint("TOPRIGHT", banner, "BOTTOMRIGHT", 0, -6)
  lfgButton:SetText("Chercher un groupe")
  lfgButton:RegisterForClicks("LeftButtonUp", "RightButtonUp")
  lfgButton:SetScript("OnClick", function(self, button)
    if button == "RightButton" then openGroupFinder() elseif self.dungeon then lookForGroup(self.dungeon) end
  end)
  lfgButton:SetScript("OnEnter", function(self)
    tooltip(self, { "Chercher un groupe", "Clic : message tout prêt pour le canal Recherche de groupe (ou la guilde), "
      .. "avec tes quêtes de ce donjon ; Entrée pour l'envoyer.", "Clic droit : outil de recherche de groupe du jeu." })
  end)
  lfgButton:SetScript("OnLeave", function() GameTooltip:Hide() end)

  local rule = window:CreateTexture(nil, "ARTWORK")
  rule:SetPoint("TOPLEFT", banner, "BOTTOMLEFT", 0, -30)
  rule:SetSize(detailWidth, 1)
  setColor(rule, 1, 0.82, 0, 0.35)

  detailScroll = CreateFrame("ScrollFrame", "WowPlannerJournalDetail", window, "UIPanelScrollFrameTemplate")
  detailScroll:SetPoint("TOPLEFT", banner, "BOTTOMLEFT", 0, -34)
  detailScroll:SetPoint("BOTTOMRIGHT", window, "BOTTOMRIGHT", -36, 34)
  detailContent = CreateFrame("Frame", nil, detailScroll)
  detailContent:SetSize(detailWidth - 24, 1)
  detailScroll:SetScrollChild(detailContent)

  footer = window:CreateFontString(nil, "OVERLAY", "GameFontDisableSmall")
  footer:SetPoint("BOTTOMLEFT", window, "BOTTOMLEFT", 18, 14)

  window:SetScript("OnShow", function() refresh() end)
  local pending
  window:RegisterEvent("GET_ITEM_INFO_RECEIVED")
  window:SetScript("OnEvent", function()
    if pending or not window:IsShown() or ns.settings().tab ~= "boss" then return end
    pending = true
    local later = C_Timer and C_Timer.After
    if later then
      later(0.5, function() pending = false; refresh() end)
    else
      pending = false
      refresh()
    end
  end)
  window:Hide()
end

function ns.toggleQuests()
  if not ns.on("quetes") then return ns.moduleOff("quetes") end
  if not window then createWindow() end
  if window:IsShown() then
    window:Hide()
  else
    selected = selected or defaultSelection()
    ns.settings().selected = selected
    window:Show()
    refresh()
  end
end
