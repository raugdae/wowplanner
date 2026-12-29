-- WoW Planner : composants rares d'une herbe dans son infobulle (en survolant la plante dans le monde).
--
-- Sur Forever, Lichen à volants, Chaperose et Stranglevigne ne se cueillent pas : ils tombent parfois en cueillant
-- d'autres herbes. Le Lotus noir est une herbe à part entière ; il s'affiche s'il tombe d'une autre herbe (données).
-- Trois sources, de la plus sûre à la moins sûre :
--   1. taux de la guilde, calculés par le site (WowPlannerData.herbRates, écrit par le client dans Data.lua : depuis
--      le dernier patch quand il y a assez de récoltes, sinon sur tout l'historique) ;
--   2. taux de ton compte, notés par Gather.lua (ns.gatherRates) ;
--   3. à défaut, ce que dit le wiki (warcraft.wiki.gg, « Forever herbalism techniques », novembre 2026) : « possible ».
-- Une herbe ou un composant absent du wiki s'ajoute dès qu'il apparaît dans les données.

local ADDON, ns = ...
ns = ns or {}

local LICHEN, ROSECAP, STRANGLEVINE, LOTUS = 249399, 249424, 249274, 13468
-- Noms affichés quand le jeu n'a pas encore l'objet en cache.
local RARE_NAMES = { [LICHEN] = "Lichen à volants", [ROSECAP] = "Chaperose", [STRANGLEVINE] = "Stranglevigne",
  [LOTUS] = "Lotus noir" }
local TRACKED = { LICHEN, ROSECAP, STRANGLEVINE, LOTUS }

-- Herbe (objet récolté) -> composant rare possible, d'après le wiki. Hantefeuille et Sauge démoniaque : listées dans
-- le tableau du wiki mais hors de la fourchette de sa page Stranglevigne (incertain).
local WIKI = {
  -- Lichen à volants : Terrestrine, Mage royal, Églantine, Étouffante, Doulourante, Aciérite sauvage, Sang-royal
  [2449] = LICHEN, [785] = LICHEN, [2450] = LICHEN, [3820] = LICHEN, [2453] = LICHEN, [3355] = LICHEN, [3356] = LICHEN,
  -- Chaperose : Vietérule, Pâlerette, Dorépine, Moustache de Khadgar, Hivernale, Fleur de feu, Lotus pourpre
  [3357] = ROSECAP, [3818] = ROSECAP, [3821] = ROSECAP, [3358] = ROSECAP, [3819] = ROSECAP, [4625] = ROSECAP,
  [8831] = ROSECAP,
  -- Stranglevigne : Soleillette, Aveuglette, Champignon fantôme, Gromsang, Sansam doré, Feuillerêve,
  -- Sauge-argent des montagnes, Fleur de peste, Calot de glace, Hantefeuille, Sauge démoniaque
  [8838] = STRANGLEVINE, [8839] = STRANGLEVINE, [8845] = STRANGLEVINE, [8846] = STRANGLEVINE, [13464] = STRANGLEVINE,
  [13463] = STRANGLEVINE, [13465] = STRANGLEVINE, [13466] = STRANGLEVINE, [13467] = STRANGLEVINE,
  [248823] = STRANGLEVINE, [248821] = STRANGLEVINE,
}
local MAX_OTHERS = 3   -- autres composants rares vus dans les données (graines…), les plus fréquents

-- Nom comparable : minuscules, sans accents courants ni ponctuation (« Étouffante » = « Etouffante »).
local ACCENTS = { ["é"] = "e", ["è"] = "e", ["ê"] = "e", ["ë"] = "e", ["É"] = "e", ["È"] = "e", ["à"] = "a",
  ["â"] = "a", ["À"] = "a", ["î"] = "i", ["ï"] = "i", ["ô"] = "o", ["û"] = "u", ["ù"] = "u", ["ç"] = "c" }
local function key(name)
  if type(name) ~= "string" then return nil end
  local s = name:gsub("[\195][\128-\191]", ACCENTS):lower():gsub("[^%w]+", " ")
  return (s:gsub("^ +", ""):gsub(" +$", ""))
end
ns.herbKey = key

local function itemName(id)
  local name = GetItemInfo and GetItemInfo(id)
  return name or RARE_NAMES[id]
end

-- Herbe du wiki d'après le nom affiché (nom de l'objet récolté, dans la langue du jeu). Reconstruit tant que des noms
-- manquent (objet pas encore en cache) ; une fois complet, gardé.
local byName, complete
local function wikiHerb(name)
  if not complete then
    byName, complete = {}, true
    for herb in pairs(WIKI) do
      local n = GetItemInfo and GetItemInfo(herb)
      if n then byName[key(n)] = herb else complete = false end
    end
  end
  return byName[key(name)]
end

-- Données (guilde, puis compte) d'une herbe d'après son nom de point.
local function guildRates(name)
  local all = WowPlannerData and WowPlannerData.herbRates
  if type(all) ~= "table" then return nil end
  local direct = all[name]
  if direct then return direct end
  local k = key(name)
  for n, r in pairs(all) do if key(n) == k then return r end end
end

-- Lignes de l'infobulle : { {nom, texte, rouge, vert, bleu}, … } et le titre, ou nil si rien à dire sur ce nom.
function ns.herbRareLines(name)
  if type(name) ~= "string" or name == "" then return nil end
  local herb = wikiHerb(name)
  local guild = guildRates(name)
  local mine = ns.gatherRates and ns.gatherRates(name)
  if mine and mine.kind and mine.kind ~= "herb" then mine = nil end
  if not herb and mine then  -- nom du point différent de celui de l'objet : reconnu par sa récolte principale
    for _, l in ipairs(mine.list) do if l[5] and WIKI[l[1]] then herb = l[1] end end
  end
  if not (herb or guild or mine) then return nil end
  local rates, seen = {}, {}  -- objet -> { taux, source }
  if guild then
    for _, r in ipairs(guild) do rates[r[1]] = { r[2], "guilde" } end
  end
  if mine then
    for _, l in ipairs(mine.list) do
      if not l[5] and not rates[l[1]] then rates[l[1]] = { l[4], "toi" } end
      if l[5] then seen[l[1]] = true end  -- récolte principale : pas un composant rare
    end
  end
  local lines = {}
  local function add(id, r)
    local text, color
    if r then
      local pct = r[1] * 100
      text = (pct > 0 and pct < 1) and string.format("%.1f %%", pct) or string.format("%d %%", math.floor(pct + 0.5))
      text = text .. " (" .. r[2] .. ")"
      color = pct > 0 and { 0.4, 1, 0.4 } or { 0.6, 0.6, 0.6 }
    else
      text, color = "possible (wiki)", { 1, 0.82, 0 }
    end
    lines[#lines + 1] = { itemName(id) or ("objet " .. id), text, color[1], color[2], color[3] }
  end
  for _, id in ipairs(TRACKED) do
    if not seen[id] and (rates[id] or (herb and WIKI[herb] == id)) then
      add(id, rates[id])
      seen[id] = true
    end
  end
  local others = {}
  for id, r in pairs(rates) do
    if not seen[id] and r[1] > 0 then others[#others + 1] = { id, r } end
  end
  table.sort(others, function(a, b) return a[2][1] > b[2][1] end)
  for i = 1, math.min(MAX_OTHERS, #others) do add(others[i][1], others[i][2]) end
  if #lines == 0 then return nil end
  local n = (guild and guild.n) or (mine and mine.n)
  local title = "Composants rares" .. (n and (" · " .. n .. " récolte" .. (n > 1 and "s" or "")
    .. (guild and " de la guilde" or " de ton compte")) or "")
  return lines, title
end

-- ------------------------------------------------------------------ infobulle du monde

-- L'infobulle d'un objet du monde ne se ferme pas tout de suite : elle s'estompe, et le jeu la réutilise si l'on
-- survole autre chose entre-temps (sans nouvel OnShow). On regarde donc aussi, quelques fois par seconde tant qu'elle
-- est affichée, si son titre a changé ou si nos lignes ont été effacées (moins de lignes qu'après notre ajout).
local CHECK_EVERY = 0.1
local adding, done, doneLines, elapsed = false, nil, 0, 0

local function numLines(tip) return tip.NumLines and tip:NumLines() or 0 end

local function annotate(tip)
  -- Seulement une chose survolée dans le monde : pas un perso, pas un objet, pas un bouton de l'interface.
  if tip.GetUnit and tip:GetUnit() then return end
  if tip.GetItem and select(2, tip:GetItem()) then return end
  local owner = tip.GetOwner and tip:GetOwner()
  if owner and owner ~= UIParent then return end
  local first = _G[(tip.GetName and tip:GetName() or "GameTooltip") .. "TextLeft1"]
  local name = first and first.GetText and first:GetText()
  if not name or (name == done and numLines(tip) >= doneLines) then return end
  done, doneLines = name, numLines(tip)
  local lines, title = ns.herbRareLines(name)
  if not lines then return end
  tip:AddLine(title, 1, 0.82, 0)
  for _, l in ipairs(lines) do tip:AddDoubleLine(l[1], l[2], 1, 1, 1, l[3], l[4], l[5]) end
  if tip.Show then tip:Show() end  -- redimensionne l'infobulle
  doneLines = numLines(tip)
end

local function check(tip)
  if adding then return end
  adding = true
  pcall(annotate, tip)  -- une erreur ne doit jamais laisser « adding » bloqué
  adding = false
end
ns.herbTooltip = check

if GameTooltip and GameTooltip.HookScript then
  GameTooltip:HookScript("OnShow", check)
  pcall(GameTooltip.HookScript, GameTooltip, "OnTooltipCleared", function() done, doneLines = nil, 0 end)
  GameTooltip:HookScript("OnUpdate", function(tip, dt)
    elapsed = elapsed + (dt or 0)
    if elapsed < CHECK_EVERY then return end
    elapsed = 0
    check(tip)
  end)
end
