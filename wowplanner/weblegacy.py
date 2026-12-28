"""Onglet « Héritage » de la fiche perso : hauts faits d'héritage de WoW Forever (un point chacun, partagés sur le
compte de jeu). On regroupe tous les persos du même membre (même id Discord) : chaque haut fait est compté une fois,
avec le perso qui l'a obtenu le premier.

Deux séries presque identiques existent dans le jeu (voir armory.SECOND_SERIES_FIRST_ID). La seconde est très
probablement celle du mode Hardcore (le critère de « Seigneur Valthalak tué » finit par « - Hardcore » en anglais,
celui d'Onyxia ne parle plus de « version classique ») ; vérifié le 28/12/2026 sur 63 persos Alliance et Horde : tous ont
la série 1, et deux hauts faits de la série 2 (64015, 64020) se valident en même temps que leur jumeau de la série 1.
On ne montre et ne compte donc qu'une série : la seconde seulement si le membre n'a rien dans la première."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from .db import Character
from .webui import CLASS_COLORS, esc

AT_LEAST = "COMPLETE_AT_LEAST"


def achievement_progress(achievement: dict[str, Any], progress: dict[str, Any] | None) -> tuple[float, float] | None:
    """(fait, visé) d'un haut fait en cours, d'après ses critères (catalogue) et ceux du perso ; None si rien de
    mesurable (rang JcJ, boss unique…).
    - un seul critère à remplir avec un montant (points de métier, réputation) : montant atteint / montant visé,
      le meilleur des critères possibles (réputation Horde ou Alliance) ;
    - sinon : critères remplis / critères à remplir (sous-zones explorées, donjons terminés…)."""
    criteria = (achievement or {}).get("criteria") or {}
    children = criteria.get("children") or []
    mine = {c[0]: (c[1], bool(c[2])) for c in (progress or {}).get("children") or []
            if isinstance(c, (list, tuple)) and len(c) >= 3}
    if not children:
        target = criteria.get("amount") or 0
        if target > 1:
            return min(float((progress or {}).get("amount") or 0), target), float(target)
        return None
    need = (criteria.get("amount") or 1) if criteria.get("operator") == AT_LEAST else len(children)
    need = max(1, min(need, len(children)))
    if need == 1:
        best: tuple[float, float] | None = None
        for c in children:
            target = c.get("amount") or 0
            amount, done = mine.get(c["id"], (0, False))
            if target > 1:
                value = (target if done else min(float(amount), target), float(target))
            else:
                value = (1.0 if done else 0.0, 1.0)
            if best is None or value[0] / value[1] > best[0] / best[1]:
                best = value
        return best
    done = sum(1 for c in children if mine.get(c["id"], (0, False))[1])
    return float(min(done, need)), float(need)


def merge_member_achievements(rows: list[dict[str, Any]], catalog: dict[int, dict[str, Any]]) -> dict[int, dict]:
    """Hauts faits d'un membre, un par identifiant, depuis db.member_achievements :
    {id: {"completed_at", "character_id", "character_name", "wow_class"}} pour un haut fait obtenu (le plus ancien
    gagne ; à date égale, puisque le jeu date le haut fait pour tout le compte, le perso qui en a rempli les critères,
    puis le premier déclaré), sinon {"progress": (fait, visé) ou None, "character_*": perso le plus avancé}."""
    merged: dict[int, dict] = {}
    for r in rows:
        aid = r["achievement_id"]
        who = {"character_id": r["character_id"], "character_name": r["character_name"], "wow_class": r["wow_class"]}
        old = merged.get(aid)
        if r.get("completed_at"):
            key = (r["completed_at"], not r.get("done"), r["character_id"])
            if old is None or "completed_at" not in old or key < old["_key"]:
                merged[aid] = {"completed_at": r["completed_at"], "_key": key, **who}
            continue
        if old is not None and "completed_at" in old:
            continue
        progress = achievement_progress(catalog.get(aid) or {}, r.get("progress"))
        ratio = progress[0] / progress[1] if progress else -1
        if old is None or ratio > old["_ratio"]:
            merged[aid] = {"progress": progress, "_ratio": ratio, **who}
    for value in merged.values():
        value.pop("_key", None)
        value.pop("_ratio", None)
    return merged


def legacy_points(merged: dict[int, dict], catalog: dict[int, dict[str, Any]]) -> int:
    """Points d'héritage : hauts faits obtenus qui en rapportent un."""
    return sum(1 for aid, m in merged.items() if "completed_at" in m and (catalog.get(aid) or {}).get("legacy"))


def _who(m: dict[str, Any]) -> str:
    color = CLASS_COLORS.get(m.get("wow_class") or "", "inherit")
    return (f'<a href="/perso/{int(m["character_id"])}" style="color:{color}">{esc(m["character_name"])}</a>')


def _row(a: dict[str, Any], m: dict[str, Any] | None, mark_series: bool) -> str:
    icon = (f'<img class="lg-icon" src="{esc(a["icon"])}" alt="" loading="lazy" referrerpolicy="no-referrer">'
            if (a.get("icon") or "").startswith("https://") else '<span class="lg-icon none">🏆</span>')
    tags = ""
    if mark_series and a.get("series") == 2:
        tags += ' <span class="chip">série 2</span>'
    if not a.get("legacy"):
        tags += ' <span class="chip" title="Ne rapporte pas de point : étape d\'un autre haut fait">étape</span>'
    if m and "completed_at" in m:
        when = datetime.fromtimestamp(m["completed_at"]).strftime("%d/%m/%Y")
        state, status = "done", f'✅ {_who(m)} · {when}'
    elif m and m.get("progress"):
        done, target = m["progress"]
        pct = round(100 * done / target) if target else 0
        numbers = f"{int(done)} / {int(target)}"
        state = "doing"
        status = (f'<div class="bar"><span style="width:{pct}%"></span></div>'
                  f'<small>{esc(numbers)} · {_who(m)}</small>')
    elif m:
        state, status = "doing", f'<small>commencé · {_who(m)}</small>'
    else:
        state, status = "todo", '<small class="muted">pas commencé</small>'
    desc = f'<div class="lg-desc">{esc(a["description"])}</div>' if a.get("description") else ""
    return (f'<li class="lg-{state}">{icon}<div class="lg-main"><b>{esc(a["name"])}</b>{tags}{desc}</div>'
            f'<div class="lg-status">{status}</div></li>')


def legacy_html(member_characters: list[Character], rows: list[dict[str, Any]],
                categories: list[dict[str, Any]], achievements: list[dict[str, Any]]) -> tuple[int, str]:
    """(points d'héritage, contenu de l'onglet) ; contenu vide s'il n'y a rien à montrer (pas de catalogue, ou
    aucun haut fait lu pour les persos du membre)."""
    if not achievements or not rows:
        return 0, ""
    catalog = {a["id"]: a for a in achievements}
    merged = merge_member_achievements(rows, catalog)
    present = {catalog[aid]["series"] for aid in merged if aid in catalog and catalog[aid].get("series")}
    shown_series = {2} if present == {2} else {1}
    both = False  # une seule série à la fois (voir plus haut)

    def visible(a: dict[str, Any]) -> bool:
        return not a.get("series") or a["series"] in shown_series

    points = legacy_points({aid: m for aid, m in merged.items() if visible(catalog.get(aid) or {})}, catalog)

    by_category: dict[int | None, list[dict]] = {}
    for a in achievements:
        if visible(a):
            by_category.setdefault(a.get("category_id"), []).append(a)
    for items in by_category.values():
        items.sort(key=lambda a: (a.get("position") or 0, a["id"]))
    known = {c["id"] for c in categories}
    roots = [c for c in categories if c.get("parent_id") not in known]
    children: dict[int, list[dict]] = {}
    for c in categories:
        if c.get("parent_id") in known:
            children.setdefault(c["parent_id"], []).append(c)
    order = lambda c: (c.get("position") or 0, c["id"])  # noqa: E731

    def count(items: list[dict]) -> tuple[int, int]:
        legacy = [a for a in items if a.get("legacy")]
        if not legacy:  # étapes seules (explorations de zone) : on compte les étapes
            legacy = items
        return sum(1 for a in legacy if "completed_at" in (merged.get(a["id"]) or {})), len(legacy)

    def block(title: str, items: list[dict]) -> str:
        if not items:
            return ""
        got, total = count(items)
        rows_html = "".join(_row(a, merged.get(a["id"]), both) for a in items)
        head = f'{esc(title)} <span class="n">{got}/{total}</span>'
        if not any(a.get("legacy") for a in items):  # sans point d'héritage : replié
            return f'<details class="lg-cat"><summary>{head}</summary><ul class="lg-list">{rows_html}</ul></details>'
        return f'<div class="lg-cat"><h4>{head}</h4><ul class="lg-list">{rows_html}</ul></div>'

    sections = []
    placed: set[int | None] = set()
    for root in sorted(roots, key=order):
        parts = [block(root.get("name") or "Divers", by_category.get(root["id"], []))]
        placed.add(root["id"])
        for sub in sorted(children.get(root["id"], []), key=order):
            parts.append(block(sub.get("name") or "Divers", by_category.get(sub["id"], [])))
            placed.add(sub["id"])
        parts = [p for p in parts if p]
        if not parts:
            continue
        everything = [a for cid in [root["id"], *(s["id"] for s in children.get(root["id"], []))]
                      for a in by_category.get(cid, [])]
        got, total = count(everything)
        sections.append(f'<section class="lg-root"><h3>{esc(root.get("name") or "Divers")} '
                        f'<span class="n">{got}/{total}</span></h3>{"".join(parts)}</section>')
    rest = [a for cid, items in by_category.items() if cid not in placed for a in items]
    if rest:
        sections.append(f'<section class="lg-root">{block("Autres", rest)}</section>')

    possible = sum(1 for a in achievements if a.get("legacy") and visible(a))
    counted = sorted({(r["character_id"], r["character_name"], r["wow_class"]) for r in rows}, key=lambda t: t[0])
    names = ", ".join(_who({"character_id": i, "character_name": n, "wow_class": k}) for i, n, k in counted)
    missing = [c.name for c in member_characters if c.id not in {i for i, _, _ in counted}]
    missing_text = (f" Pas encore lus dans l'armurerie : {esc(', '.join(missing))}." if missing else "")
    series_text = ("Hauts faits de la seconde série du jeu (sans doute celle du mode Hardcore)."
                   if shown_series == {2} else "")
    head = (
        f'<div class="lg-head"><div class="lg-total"><b>{points}</b> point{"s" if points > 1 else ""} '
        f'd\'héritage <span class="muted">sur {possible}</span></div>'
        f'<p class="sub">Les hauts faits d\'héritage valent pour tout le compte de jeu : ceux de tous les persos du '
        f'même membre sont réunis, chacun compté une fois, avec le perso qui l\'a obtenu en premier. '
        f'Persos comptés : {names}.{missing_text} {series_text}</p></div>'
    )
    return points, head + "".join(sections) + (
        '<p class="sub">Lus dans l\'armurerie Blizzard à la dernière synchro de chaque perso (après une déconnexion '
        'en jeu, parfois avec quelques heures de retard).</p>')
