"""Butin des boss d'après warcraft.wiki.gg : wowplanner/loot_wiki.json.

Les pages de donjon du wiki (« The Deadmines (Classic) »…) ont un tableau « Loot » boss par boss ; les pages d'objet
donnent leur identifiant (sections Classic / Forever). On ne garde que les boss connus de nos guides
(dungeon_guides.py : les monstres ordinaires du tableau sont ignorés) et les objets verts et mieux, hors objets de
quête.

Licence : le contenu du wiki est sous CC BY-SA 4.0 (https://creativecommons.org/licenses/by-sa/4.0/). Le fichier
produit garde la source et la licence, et reste hors de la licence MIT du projet (voir README et LICENSE de l'addon).

Usage (depuis la racine du dépôt) : python tools/wiki_loot.py   (réseau ; quelques minutes, poliment espacé)
"""
from __future__ import annotations

import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from wowplanner import dungeon_guides, dungeons  # noqa: E402
from wowplanner.quests import group_of_slug  # noqa: E402

API = "https://warcraft.wiki.gg/api.php"
OUT = ROOT / "wowplanner" / "loot_wiki.json"
AGENT = "WowPlanner-tools (guild planner; https://github.com/raugdae/wowplanner)"
QUALITIES = {"uncommon", "rare", "epic", "legendary"}


def api(params: dict[str, str]) -> dict:
    query = urllib.parse.urlencode({**params, "format": "json", "formatversion": "2"})
    req = urllib.request.Request(f"{API}?{query}", headers={"User-Agent": AGENT})
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    time.sleep(0.5)  # gentil avec le wiki
    return data


def page_texts(titles: list[str]) -> dict[str, str]:
    """Wikitexte de pages (50 par requête), redirections suivies : titre demandé -> texte."""
    out: dict[str, str] = {}
    for start in range(0, len(titles), 50):
        chunk = titles[start:start + 50]
        data = api({"action": "query", "prop": "revisions", "rvprop": "content", "rvslots": "main",
                    "redirects": "1", "titles": "|".join(chunk)})
        query = data.get("query", {})
        alias = {t: t for t in chunk}
        for key in ("normalized", "redirects"):
            for r in query.get(key, []):
                for src, dst in list(alias.items()):
                    if dst == r["from"]:
                        alias[src] = r["to"]
        texts = {p["title"]: p["revisions"][0]["slots"]["main"]["content"]
                 for p in query.get("pages", []) if p.get("revisions")}
        for src, dst in alias.items():
            if dst in texts:
                out[src] = texts[dst]
    return out


ALIASES = {  # pages du wiki qui ne suivent pas le nom anglais du donjon
    "the-deadmines": ["Deadmines (Classic)"],
    "the-stockade": ["Stormwind Stockade (Classic)"],
    "dire-maul-east": ["Warpwood Quarter"],
    "dire-maul-north": ["Gordok Commons"],
    "dire-maul-west": ["Capital Gardens"],
    "gnomeregan": ["Gnomeregan (instance)"],
    "sunken-temple": ["Temple of Atal'Hakkar (Classic)", "Sunken Temple (Classic)"],
    "stratholme-main-gate": ["Stratholme (Classic)", "Stratholme"],
    "stratholme-service-gate": ["Stratholme (Classic)", "Stratholme"],
    "molten-core": ["Molten Core loot (Classic)", "Molten Core loot", "Molten Core (Classic)"],
    "hyjal-summit": ["Hyjal Summit (instance)"],
    "onyxias-lair": ["Onyxia's Lair loot (Classic)"],
}


def titles_for(d) -> list[str]:
    """Pages possibles pour un donjon, de la plus précise à la plus générale."""
    english = d.english.replace(": ", " ")  # « Scarlet Monastery: Library » -> « Scarlet Monastery Library »
    plain = english[4:] if english.startswith("The ") else english
    out = [*ALIASES.get(d.slug, []), f"{english} (Classic)", f"{plain} (Classic)", f"{english} (instance)", english]
    return list(dict.fromkeys(out))


LINK = re.compile(
    r"\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|([^\]]*))?\]\]"  # [[Page#Section|texte]]
    r"|\{\{(?:NPC|C)\|[^|}]*\|([^|}]+)"  # {{NPC||Nom}}, {{C|lien|Nom}}
)


def link_names(m: re.Match) -> tuple[set[str], str | None]:
    """Noms possibles d'un lien (pour reconnaître un boss) et titre de page (pour un objet)."""
    target, label, template = (g.strip() if g else None for g in m.groups())
    names = {n.lower() for n in (target, label, template) if n}
    names |= {re.sub(r"\s*\([^)]*\)$", "", n) for n in names}  # « Kirtonos the Herald (tactics) »
    return names, target


MAIN = re.compile(r"\{\{main\|([^}|]+)", re.I)


def loot_section(text: str) -> str:
    m = re.search(r"^==\s*Loot\s*==\s*$", text, re.M)
    if not m:
        return ""
    section = text[m.end():]
    end = re.search(r"^==[^=].*==\s*$", section, re.M)
    return section[:end.start()] if end else section


def loot_rows(text: str, known: set[str]) -> list[tuple[str, list[str]]]:
    """(boss, objets) des tableaux de butin. Chaque ligne de tableau commence par la cellule de son monstre (tableau
    « une ligne par monstre », colonnes Armes / Tissu / Cuir…) ou une cellule sur plusieurs lignes (rowspan) ; le butin
    qui suit appartient à ce monstre, et n'est gardé que si c'est un boss connu. Objets de quête ignorés."""
    rows: list[tuple[str, list[str]]] = []
    current: list[str] | None = None
    columns = False  # tableau à colonnes par type d'objet : la 1re cellule de chaque ligne est le monstre
    row_start = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("{|"):
            columns, current = False, None
            continue
        if stripped.startswith("|}"):
            current = None
            continue
        if stripped.startswith("|-"):
            row_start = True
            continue
        if stripped.startswith("!"):
            if re.search(r"weapons|cloth|leather", stripped, re.I):
                columns = True
            if not LINK.search(stripped):
                continue  # en-tête de colonne
        entity = ("rowspan" in stripped or stripped.startswith("!")
                  or (columns and row_start and stripped.startswith("|") and stripped.strip("|").strip()))
        if entity:
            row_start = False
            first = LINK.search(stripped)
            names = link_names(first)[0] if first else set()
            boss = next((n for n in names if n in known), None)
            current = [] if boss else None
            if boss:
                rows.append((boss, current))
            continue  # la cellule du monstre ne porte pas de butin (« Sneed & Sneed's Shredder »)
        for piece in re.split(r"<br\s*/?>", stripped):
            if "(quest)" in piece.lower() or "quest item" in piece.lower():
                continue
            for m in LINK.finditer(piece):
                target = link_names(m)[1]
                if current is not None and target and not target.startswith(("File:", "Category:", ":")):
                    current.append(target)
    return rows


def item_id(text: str) -> tuple[int | None, str | None, str]:
    """Identifiant, qualité et version d'une page d'objet : section Forever, sinon Classic (« forever », « classic »),
    sinon la fiche générale (« plain » : objet du jeu actuel ou de la Saison de la découverte, sauf pour les donjons
    propres à Forever, dont les objets n'ont que celle-là)."""
    found: dict[str, tuple[int, str | None]] = {}
    for block in re.split(r"\{\{#data:", text)[1:]:
        tag = block.split("\n", 1)[0].strip().lower()
        item = re.search(r"\|itemid=(\d+)", block)
        quality = re.search(r"\|quality=(\w+)", block)
        if not item:
            continue
        kind = "forever" if tag.startswith("#forever") else "classic" if tag.startswith("#classic") else (
            "plain" if tag.startswith("itemtip") else None)
        if kind and kind not in found:
            found[kind] = (int(item.group(1)), quality.group(1).lower() if quality else None)
    for kind in ("forever", "classic", "plain"):
        if kind in found:
            return found[kind][0], found[kind][1], kind
    return None, None, ""


def main() -> None:
    entries = []
    for d in [*dungeons.DUNGEONS, *dungeons.RAIDS]:
        group = group_of_slug(d.slug)
        guide = dungeon_guides.GUIDES.get(d.slug)
        if group and guide and guide.bosses:
            entries.append((d, group, {b.name.lower(): dungeon_guides.boss_name(b) for b in guide.bosses}))
    pages = page_texts(sorted({t for d, _, _ in entries for t in titles_for(d)}))
    pointers = {}  # « {{main|Onyxia's Lair loot (Classic)}} » : butin sur une page à part
    for title, text in pages.items():
        m = MAIN.search(loot_section(text))
        if m:
            pointers[title] = m.group(1).strip()
    pages.update({src: text for src, text in zip(
        pointers, [page_texts([t]).get(t, "") for t in pointers.values()])})

    wanted: dict[str, dict[str, list[str]]] = {}  # donjon -> boss (français) -> objets (titres du wiki)
    for d, group, known in entries:
        best = []
        for title in titles_for(d):
            text = pages.get(title, "")
            section = text if title in pointers else loot_section(text)
            rows = [(b, items) for b, items in loot_rows(section, set(known)) if items]
            if len({b for b, _ in rows}) > len({b for b, _ in best}):
                best = rows
        for boss, items in best:
            wanted.setdefault(group.name, {}).setdefault(known[boss.lower()], []).extend(items)
        print(f"{d.english} : {len({b for b, _ in best})}/{len(known)} boss")

    titles = sorted({t for bosses in wanted.values() for items in bosses.values() for t in items})
    item_pages = page_texts(titles)
    ids = {t: item_id(item_pages[t]) for t in titles if t in item_pages}
    forever_only = {g.name for d, g, _ in entries if d.new}  # donjons propres à Forever : fiches générales acceptées
    out: dict[str, dict[str, list[int]]] = {}
    for group, bosses in sorted(wanted.items()):
        for boss, items in bosses.items():
            found = []
            for t in items:
                iid, quality, kind = ids.get(t, (None, None, ""))
                version_ok = kind in ("forever", "classic") or (kind == "plain" and group in forever_only)
                if iid and version_ok and (quality is None or quality in QUALITIES) and iid not in found:
                    found.append(iid)
            if found:
                out.setdefault(group, {})[boss] = found
    payload = {
        "source": "https://warcraft.wiki.gg (pages de donjon, section Loot)",
        "license": "CC BY-SA 4.0 — https://creativecommons.org/licenses/by-sa/4.0/",
        "generated": time.strftime("%Y-%m-%d"),
        "dungeons": out,
    }
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    total = sum(len(v) for b in out.values() for v in b.values())
    print(f"écrit {OUT.name} : {len(out)} donjons, {total} objets")


if __name__ == "__main__":
    main()
