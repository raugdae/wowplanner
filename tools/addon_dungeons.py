"""Données fixes des donjons pour l'addon : addon/WowPlanner/Dungeons.lua et les images (zone-*.tga).

Tout vient de ce que le site connaît déjà (wowplanner/dungeons.py, dungeon_guides.py, quests.py) : nom, ailes,
niveaux, taille du groupe, faction, entrée, boss, groupe de quêtes. Les images sont les vignettes Blizzard des fiches
du site (render.worldofwarcraft.com), recadrées en 256 × 128 et converties en TGA pour le jeu ; une image commune
sert aux donjons qui n'en ont pas.

Usage (depuis la racine du dépôt) :
  python tools/addon_dungeons.py            réécrit Dungeons.lua (sans réseau)
  python tools/addon_dungeons.py --images   télécharge aussi les images manquantes (Pillow nécessaire)
Les tests vérifient que Dungeons.lua correspond aux données du site.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from wowplanner import dungeon_guides, dungeons  # noqa: E402
from wowplanner.quests import GROUPS, lua_string  # noqa: E402

ADDON = ROOT / "addon" / "WowPlanner"
DEFAULT_IMAGE = "zone-default"
SIZE = (256, 128)


def image_name(slug: str) -> str:
    """Image du donjon livrée avec l'addon, sinon l'image commune."""
    guide = dungeon_guides.GUIDES.get(slug)
    if guide and guide.tile and (ADDON / f"zone-{guide.tile}.tga").exists():
        return f"zone-{guide.tile}"
    return DEFAULT_IMAGE


def short_name(name: str, group: str) -> str:
    """Nom d'une aile dans le menu : « Monastère écarlate : Cimetière » → « Cimetière »."""
    if " : " in name:
        return name.split(" : ", 1)[1]
    return name


def entries() -> list[dict]:
    by_slug = {g_slug: g for g in GROUPS for g_slug in g.slugs}
    out = []
    for d in [*dungeons.DUNGEONS, *dungeons.RAIDS]:
        raid = isinstance(d, dungeons.Raid)
        guide = dungeon_guides.GUIDES.get(d.slug) or dungeon_guides.Guide("")
        group = by_slug.get(d.slug)
        wings = group is not None and len(group.slugs) > 1
        out.append({
            "key": d.slug, "n": d.name, "en": d.english, "zone": d.zone,
            "lo": dungeons.RAID_LEVEL if raid else d.low, "hi": dungeons.RAID_LEVEL if raid else d.high,
            "players": d.players, "raid": raid, "new": d.new, "side": getattr(d, "side", None),
            "group": group.name if group else None, "parent": group.name if wings else None,
            "wing": short_name(d.name, group.name) if wings else None,
            "img": image_name(d.slug), "how": guide.how or None, "map": guide.map_name,
            "x": guide.coords[0] if guide.coords else None, "y": guide.coords[1] if guide.coords else None,
            "boss": [(dungeon_guides.boss_name(b), b.where, b.optional) for b in guide.bosses],
            "opens": None if not raid else dungeons.raid_status(d),
        })
    return out


def lua() -> str:
    lines = [
        "-- Donjons et raids de WoW Forever pour la fenêtre des quêtes de l'addon.",
        "-- Généré par tools/addon_dungeons.py à partir des données du site : ne pas modifier à la main.",
        "WowPlannerDungeonInfo = {",
    ]
    for e in entries():
        fields = [f"key={lua_string(e['key'])}", f"n={lua_string(e['n'])}", f"en={lua_string(e['en'])}",
                  f"zone={lua_string(e['zone'])}", f"lo={e['lo']}", f"hi={e['hi']}", f"players={e['players']}",
                  f"img={lua_string(e['img'])}"]
        if e["raid"]:
            fields.append("raid=true")
        if e["new"]:
            fields.append("new=true")
        if e["side"]:
            fields.append(f"side={lua_string(e['side'][0].upper())}")
        for key in ("group", "parent", "wing", "how", "map", "opens"):
            if e[key]:
                fields.append(f"{key}={lua_string(e[key])}")
        if e["x"] is not None:
            fields.append(f"x={e['x']:g},y={e['y']:g}")
        if e["boss"]:
            bosses = ",".join(
                "{" + lua_string(name) + "," + lua_string(where or "") + ("," + "true" if optional else "") + "}"
                for name, where, optional in e["boss"]
            )
            fields.append(f"boss={{{bosses}}}")
        lines.append("  {" + ",".join(fields) + "},")
    lines.append("}")
    return "\n".join(lines) + "\n"


def write_images() -> None:
    """Images manquantes : vignettes Blizzard recadrées en 256 × 128 (TGA sans compression, lu par le jeu)."""
    import io
    import urllib.request

    from PIL import Image, ImageDraw, ImageFilter

    def save(img: "Image.Image", name: str) -> None:
        img.convert("RGBA").save(ADDON / f"{name}.tga")  # 32 bits, comme logo.tga (format sûr pour le jeu)
        print("écrit", name)

    for tile in sorted({g.tile for g in dungeon_guides.GUIDES.values() if g.tile}):
        name = f"zone-{tile}"
        if (ADDON / f"{name}.tga").exists():
            continue
        url = dungeon_guides.TILE_BASE + tile + "-small.jpg"
        req = urllib.request.Request(url, headers={"User-Agent": "WowPlanner-tools"})
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                img = Image.open(io.BytesIO(resp.read()))
        except OSError as exc:  # vignette absente chez Blizzard : image commune
            print("pas d'image pour", tile, ":", exc)
            continue
        img = img.convert("RGB")
        w, h = img.size
        target_h = w // 2  # 2:1 comme la vignette, recadrée au centre si besoin
        if h > target_h:
            top = (h - target_h) // 2
            img = img.crop((0, top, w, top + target_h))
        save(img.resize(SIZE, Image.LANCZOS), name)

    if not (ADDON / f"{DEFAULT_IMAGE}.tga").exists():  # donjons de Forever sans vignette : dégradé et logo
        base = Image.new("RGB", SIZE)
        draw = ImageDraw.Draw(base)
        for y in range(SIZE[1]):
            t = y / SIZE[1]
            draw.line([(0, y), (SIZE[0], y)], fill=(int(40 + 30 * t), int(28 + 10 * t), int(70 + 20 * t)))
        logo = Image.open(ROOT / "client" / "logo.png").convert("RGBA").resize((96, 96), Image.LANCZOS)
        glow = logo.filter(ImageFilter.GaussianBlur(8))
        base.paste(glow, (80, 16), glow)
        base.paste(logo, (80, 16), logo)
        save(base, DEFAULT_IMAGE)


def main() -> None:
    if "--images" in sys.argv:
        write_images()
    (ADDON / "Dungeons.lua").write_text(lua(), encoding="utf-8", newline="\n")
    print("écrit Dungeons.lua")


if __name__ == "__main__":
    main()
