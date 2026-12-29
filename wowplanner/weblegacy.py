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


def member_criteria(rows: list[dict[str, Any]]) -> dict[int, dict[int, tuple[float, bool]]]:
    """Critères d'un membre, réunis sur tous ses persos : {haut fait: {critère: (meilleur montant, rempli)}} ; un
    critère rempli par un perso l'est pour le compte (hauts faits partagés)."""
    out: dict[int, dict[int, tuple[float, bool]]] = {}
    for r in rows:
        mine = out.setdefault(r["achievement_id"], {})
        for c in (r.get("progress") or {}).get("children") or []:
            if not (isinstance(c, (list, tuple)) and len(c) >= 3):
                continue
            amount, done = mine.get(c[0], (0.0, False))
            mine[c[0]] = (max(amount, float(c[1] or 0)), done or bool(c[2]))
    return out


def nested_ids(achievements: list[dict[str, Any]]) -> set[int]:
    """Hauts faits qui sont l'étape d'un autre (Exploration d'Azeroth → royaumes de l'Est → chaque zone) : montrés
    dans la tuile de leur parent, pas dans leur catégorie."""
    return {k["achievement_id"] for a in achievements for k in (a.get("criteria") or {}).get("children") or []
            if k.get("achievement_id")}


def shown_series(merged: dict[int, dict], catalog: dict[int, dict[str, Any]]) -> set[int]:
    """Série de hauts faits d'héritage montrée au membre : la seconde seulement s'il n'a rien dans la première."""
    present = {catalog[aid]["series"] for aid in merged if aid in catalog and catalog[aid].get("series")}
    return {2} if present == {2} else {1}


def legacy_points(merged: dict[int, dict], catalog: dict[int, dict[str, Any]]) -> int:
    """Points d'héritage : hauts faits obtenus qui en rapportent un."""
    return sum(1 for aid, m in merged.items() if "completed_at" in m and (catalog.get(aid) or {}).get("legacy"))


def _who(m: dict[str, Any]) -> str:
    color = CLASS_COLORS.get(m.get("wow_class") or "", "inherit")
    return (f'<a href="/perso/{int(m["character_id"])}" style="color:{color}">{esc(m["character_name"])}</a>')


def _tile(a: dict[str, Any], m: dict[str, Any] | None, nested: bool = False) -> tuple[str, str]:
    """(classe d'état, contenu de la tuile : icône, nom, description, statut)."""
    icon = (f'<img class="lg-icon" src="{esc(a["icon"])}" alt="" loading="lazy" referrerpolicy="no-referrer">'
            if (a.get("icon") or "").startswith("https://") else '<span class="lg-icon none">🏆</span>')
    tags = ""
    if not a.get("legacy") and not nested:
        tags += ' <span class="chip" title="Ne rapporte pas de point : étape d\'un autre haut fait">étape</span>'
    if m and "completed_at" in m:
        when = datetime.fromtimestamp(m["completed_at"]).strftime("%d/%m/%Y")
        state, status = "done", f'✅ {_who(m)} · {when}'
    elif m and m.get("progress"):
        done, target = m["progress"]
        pct = round(100 * done / target) if target else 0
        numbers = f"{int(done)} / {int(target)}"
        state = "doing"
        who = f" · {_who(m)}" if "character_id" in m else ""
        status = (f'<div class="bar"><span style="width:{pct}%"></span></div>'
                  f'<small>{esc(numbers)}{who}</small>')
    elif m:
        state, status = "doing", f'<small>commencé · {_who(m)}</small>'
    else:
        state, status = "todo", '<small class="muted">pas commencé</small>'
    desc = f'<div class="lg-desc">{esc(a["description"])}</div>' if a.get("description") else ""
    return state, (f'{icon}<div class="lg-main"><b>{esc(a["name"])}</b>{tags}{desc}</div>'
                   f'<div class="lg-status">{status}</div>')


def _criteria_list(a: dict[str, Any], m: dict[str, Any] | None, mine: dict[int, tuple[float, bool]]) -> str:
    """Critères d'un haut fait (sous-zones, donjons, boss, réputations…), cochés ou non pour le membre."""
    finished = bool(m and "completed_at" in m)
    entries = []
    for k in (a.get("criteria") or {}).get("children") or []:
        amount, done = mine.get(k["id"], (0.0, False))
        done = done or finished
        target = k.get("amount") or 0
        ratio = 1.0 if done else (min(amount, target) / target if target > 1 else 0.0)
        count = (f' <small class="muted">{int(min(amount, target)) if not done else int(target)} / {int(target)}'
                 '</small>' if target > 1 else "")
        entries.append(((done, ratio), f'<li class="{"ok" if done else "no"}">{"✓" if done else "○"} '
                                       f'{esc(k.get("description") or "?")}{count}</li>'))
    entries.sort(key=lambda e: e[0])  # tri stable : à égalité, l'ordre du jeu
    items = [html for _, html in entries]
    return f'<ul class="lg-crit">{"".join(items)}</ul>' if items else ""


def _linked(a: dict[str, Any], catalog: dict[int, dict[str, Any]]) -> list[dict[str, Any]]:
    """Hauts faits dont celui-ci est fait (ses étapes), dans l'ordre de ses critères."""
    kids = (a.get("criteria") or {}).get("children") or []
    return [catalog[k["achievement_id"]] for k in kids if k.get("achievement_id") in catalog]


def _leaves(a: dict[str, Any], catalog: dict[int, dict[str, Any]], merged: dict[int, dict],
            depth: int = 0) -> tuple[int, int, bool]:
    """(étapes du bout de la chaîne finies, toutes, une au moins commencée) : pour Exploration d'Azeroth, les zones
    des deux continents."""
    linked = _linked(a, catalog)
    if not linked or depth > 5:
        m = merged.get(a["id"])
        return (1 if m and "completed_at" in m else 0), 1, bool(m)
    done = total = 0
    started = False
    for c in linked:
        d, n, s = _leaves(c, catalog, merged, depth + 1)
        done, total, started = done + d, total + n, started or s
    return done, total, started


def _state(a: dict[str, Any], catalog: dict[int, dict[str, Any]], merged: dict[int, dict]) -> dict[str, Any] | None:
    """Ce que le membre a d'un haut fait ; pour un haut fait fait d'autres hauts faits dont l'armurerie ne dit rien
    tant qu'aucune étape n'est finie (Exploration d'Azeroth), progression déduite : étapes du bout de la chaîne
    finies / toutes (zones explorées), dès qu'une est commencée."""
    m = merged.get(a["id"])
    if (m and ("completed_at" in m or m.get("progress"))) or not _linked(a, catalog):
        return m
    done, total, started = _leaves(a, catalog, merged)
    if not started:
        return m
    return {**(m or {}), "progress": (float(done), float(total))}


achievement_state = _state  # pour le Conseiller IA (assistant.achievements)


def sort_by_progress(items: list[dict[str, Any]], catalog: dict[int, dict[str, Any]],
                     merged: dict[int, dict]) -> list[dict[str, Any]]:
    """Le moins avancé d'abord (pas commencés, puis par avancement croissant), terminés à la fin ; à égalité, l'ordre
    du jeu (tri stable)."""
    def key(a: dict[str, Any]) -> tuple[bool, float]:
        m = _state(a, catalog, merged)
        if m and "completed_at" in m:
            return True, 1.0
        done, target = (m or {}).get("progress") or (0.0, 0.0)
        return False, (done / target if target else 0.0)
    return sorted(items, key=key)


def _row(a: dict[str, Any], catalog: dict[int, dict[str, Any]], merged: dict[int, dict],
         criteria: dict[int, dict[int, tuple[float, bool]]], depth: int = 0) -> str:
    """Tuile d'un haut fait. S'il a des étapes (autres hauts faits) ou plusieurs critères, un clic la déplie : les
    hauts faits enfants en tuiles (dépliables à leur tour), sinon la liste des critères cochés."""
    m = _state(a, catalog, merged)
    state, tile = _tile(a, m, nested=depth > 0)
    kids = (a.get("criteria") or {}).get("children") or []
    linked = _linked(a, catalog)
    inner = ""
    if linked and depth < 5:
        inner = '<ul class="lg-list">' + "".join(_row(c, catalog, merged, criteria, depth + 1)
                                              for c in sort_by_progress(linked, catalog, merged)) + "</ul>"
    elif len(kids) > 1:
        inner = _criteria_list(a, m, criteria.get(a["id"]) or {})
    if not inner:
        return f'<li class="lg-{state}"><div class="lg-tile">{tile}</div></li>'
    return (f'<li class="lg-{state}"><details class="lg-more"><summary class="lg-tile">{tile}</summary>'
            f'<div class="lg-kids">{inner}</div></details></li>')


def _section(title: str, counter: str, body: str) -> str:
    """Grande section (Classes, Artisanat, Aventure…) repliée par défaut, pour ne pas noyer la page."""
    return (f'<details class="fold big lg-root" data-keep><summary><span>{esc(title)}</span>'
            f'<span class="n">{esc(counter)}</span></summary><div class="fold-body">{body}</div></details>')


def legacy_html(member_characters: list[Character], rows: list[dict[str, Any]],
                categories: list[dict[str, Any]], achievements: list[dict[str, Any]]) -> tuple[int, str]:
    """(points d'héritage, contenu de l'onglet) ; contenu vide s'il n'y a rien à montrer (pas de catalogue, ou
    aucun haut fait lu pour les persos du membre)."""
    if not achievements or not rows:
        return 0, ""
    catalog = {a["id"]: a for a in achievements}
    merged = merge_member_achievements(rows, catalog)
    series = shown_series(merged, catalog)
    criteria = member_criteria(rows)

    def visible(a: dict[str, Any]) -> bool:
        return not a.get("series") or a["series"] in series

    inside = nested_ids([a for a in achievements if visible(a)])

    points = legacy_points({aid: m for aid, m in merged.items() if visible(catalog.get(aid) or {})}, catalog)

    by_category: dict[int | None, list[dict]] = {}
    for a in achievements:
        if visible(a) and a["id"] not in inside:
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
        rows_html = "".join(_row(a, catalog, merged, criteria) for a in sort_by_progress(items, catalog, merged))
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
        sections.append(_section(root.get("name") or "Divers", f"{got}/{total}", "".join(parts)))
    rest = [a for cid, items in by_category.items() if cid not in placed for a in items]
    if rest:
        got, total = count(rest)
        sections.append(_section("Autres", f"{got}/{total}", block("Autres", rest)))

    possible = sum(1 for a in achievements if a.get("legacy") and visible(a))
    counted = sorted({(r["character_id"], r["character_name"], r["wow_class"]) for r in rows}, key=lambda t: t[0])
    names = ", ".join(_who({"character_id": i, "character_name": n, "wow_class": k}) for i, n, k in counted)
    missing = [c.name for c in member_characters if c.id not in {i for i, _, _ in counted}]
    missing_text = (f" Pas encore lus dans l'armurerie : {esc(', '.join(missing))}." if missing else "")
    series_text = ("Hauts faits de la seconde série du jeu (sans doute celle du mode Hardcore)."
                   if series == {2} else "")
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
