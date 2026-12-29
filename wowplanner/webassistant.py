"""Assistant IA : page « Conseiller IA » (jeton personnel, comment brancher son IA) et serveur MCP du site.

Le serveur MCP (Model Context Protocol, transport « Streamable HTTP » sans état) répond sur POST /mcp aux messages
JSON-RPC de l'IA du membre : initialize, tools/list, tools/call, ping. L'IA s'y connecte avec l'en-tête
« Authorization: Bearer wpia_… » (jeton créé sur la page /assistant) ; les questions passent par l'abonnement du
membre, le site ne fait que répondre aux outils (assistant.py), en lecture seule. Pas de flux SSE : GET /mcp → 405.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import secrets
import time
from collections import deque
from datetime import datetime
from typing import TYPE_CHECKING, Any

from aiohttp import web

from . import __version__, assistant
from .webauth import MEMBER_RECHECK_SECONDS
from .webui import COPY_SCRIPT, PAGE_TABS_SCRIPT, esc, page_tabs

if TYPE_CHECKING:
    from .web import WebSite
    from .webmember import MemberPages

log = logging.getLogger(__name__)

TOKEN_PREFIX = "wpia_"
PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")  # le plus récent d'abord
CALLS_PER_HOUR = 120  # appels d'outils par membre et par heure (protège le serveur, pas une facture)
MAX_BODY = 64 * 1024


def new_token() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.strip().encode()).hexdigest()


def _rpc_error(msg_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def _rpc_result(msg_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


class AssistantPages:
    def __init__(self, site: WebSite, pages: MemberPages):
        self.site = site
        self.pages = pages
        self._calls: dict[int, deque[float]] = {}

    def register(self, router: web.UrlDispatcher) -> None:
        router.add_get("/assistant", self.page)
        router.add_post("/assistant/jeton", self.create_token)
        router.add_post("/assistant/jeton/supprimer", self.delete_token)
        router.add_post("/mcp", self.mcp)
        router.add_get("/mcp", self.mcp_no_stream)
        router.add_delete("/mcp", self.mcp_no_stream)

    # ============================================================ page

    def _when(self, ts: int | None) -> str:
        if not ts:
            return "jamais"
        return datetime.fromtimestamp(ts, self.pages.tz).strftime("%d/%m/%Y à %H:%M")

    def _form_ok(self, request: web.Request, form: Any, user_id: int) -> bool:
        return self.pages._same_origin(request) and hmac.compare_digest(
            str(form.get("csrf", "")), self.pages.csrf_token(user_id)
        )

    @staticmethod
    def mcp_url(request: web.Request) -> str:
        scheme = request.headers.get("X-Forwarded-Proto", request.scheme).split(",")[0].strip() or "https"
        host = request.headers.get("X-Forwarded-Host", request.host).split(",")[0].strip()
        return f"{scheme}://{host}/mcp"

    async def page(self, request: web.Request, token: str = "") -> web.Response:
        user = self.pages._web_user()
        title = "Conseiller IA"
        if user is None or not user.id:
            body = f'<h1 class="title">{title}</h1><p class="muted">Connexion Discord nécessaire.</p>'
            return self.pages._render(request, title, "", body)
        row = self.site.db.assistant_token(user.id)
        csrf = self.pages._csrf_field()
        url = self.mcp_url(request)
        if token:
            key_block = f"""<div class="flash" role="status"><p><b>Ton jeton</b> (affiché une seule fois : copie-le
maintenant dans les réglages du connecteur de ton IA) :</p>
<p class="token-line"><code>{esc(token)}</code> <button type="button" class="act" data-copy="{esc(token)}"><span>Copier</span>
</button></p><p class="muted">Garde-le pour toi : il donne accès, en lecture, aux prix et aux données de tes persos.</p>
</div>"""
        elif row:
            key_block = (f'<p>Jeton créé le {self._when(row["created_at"])}, dernière utilisation : '
                         f'{self._when(row["last_used_at"])}.</p>')
        else:
            key_block = "<p>Tu n'as pas encore de jeton.</p>"
        label = "Créer un nouveau jeton (l'ancien ne marchera plus)" if row else "Créer mon jeton"
        buttons = (f'<form method="post" action="/assistant/jeton" class="inline">{csrf}<button class="act" '
                   f'type="submit">{label}</button></form>')
        if row:
            buttons += (f' <form method="post" action="/assistant/jeton/supprimer" class="inline">{csrf}'
                        '<button class="act danger" type="submit">Supprimer le jeton</button></form>')
        key = f'<section class="card admin-sec">{key_block}<div class="actions">{buttons}</div></section>'
        connect = f"""<section class="card admin-sec">
<p>Dans <b>Claude</b> (claude.ai, l'appli de bureau ou mobile ; toutes les formules, même gratuite) :</p>
<ol>
<li>Réglages → <b>Connecteurs</b> → <b>Ajouter un connecteur personnalisé</b>.</li>
<li>Nom : <code>WoW Planner</code>. Adresse : <span class="token-line"><code>{esc(url)}</code>
<button type="button" class="act" data-copy="{esc(url)}"><span>Copier</span></button></span></li>
<li>Authentification : <b>pas de connexion</b>. En-têtes de requête : nom <code>Authorization</code>, valeur
<code>Bearer</code> suivi d'une espace et de ton jeton.</li>
<li>Active le connecteur dans une conversation et pose ta question.</li>
</ol>
<p class="muted">D'autres assistants compatibles MCP peuvent s'y brancher de la même façon (adresse et en-tête
<code>Authorization</code>). Les questions passent par ton abonnement à ton IA : le site ne paie rien et ne voit
pas tes conversations, seulement les données que ton IA lui demande.</p>
</section>"""
        examples = """<section class="card admin-sec"><ul>
<li>« J'ai une heure ce soir avec mon perso, qu'est-ce que je farme pour gagner de l'or ? »</li>
<li>« Dans les sacs de mon perso, qu'est-ce que je vends à l'HdV et qu'est-ce que je vends au marchand ? »</li>
<li>« Quelles recettes de couture me rapportent le plus en ce moment ? »</li>
<li>« L'étoffe runique, c'est le bon moment pour vendre ? »</li>
<li>« Qu'est-ce qui tombe sur les boss des Profondeurs de Rochenoire et que je peux revendre ? »</li>
</ul></section>"""
        tools = "".join(f"<li><b>{esc(t.title)}</b> : {esc(t.description)}</li>" for t in assistant.TOOLS)
        seen = f"""<section class="card admin-sec"><p>Ton IA peut lire, sans rien pouvoir modifier :</p><ul>{tools}</ul>
<p class="muted">Seulement tes persos à toi : ceux des autres membres ne sont jamais montrés. Au plus
{CALLS_PER_HOUR} appels par heure.</p></section>"""
        tabs = [
            ("jeton", "1. Ton jeton", key),
            ("brancher", "2. Brancher ton IA", connect),
            ("exemples", "💬 Exemples", examples),
            ("donnees", "Ce que voit l'IA", seen),
        ]
        body = f"""
<h1 class="title">🤖 Conseiller IA</h1>
<p class="sub">Branche ton assistant IA (Claude ou un autre compatible MCP) sur les données du site : prix et
tendances de l'hôtel des ventes, rentabilité de tes métiers, inventaire de tes persos, butin des boss. Il s'appuie sur
les vrais relevés du site, avec leur date.</p>
{page_tabs(tabs, "Conseiller IA", "jeton" if token or not row else "brancher")}"""
        return self.pages._render(request, title, "", body, COPY_SCRIPT + PAGE_TABS_SCRIPT)

    async def create_token(self, request: web.Request) -> web.StreamResponse:
        user = self.pages._web_user()
        if user is None or not user.id:
            raise web.HTTPForbidden(text="Connexion Discord nécessaire.")
        form = await request.post()
        if not self._form_ok(request, form, user.id):
            response = self.site._redirect("/assistant")
            self.pages._set_flash(response, "Formulaire expiré : recharge la page et recommence.", False)
            return response
        token = new_token()
        self.site.db.set_assistant_token(user.id, hash_token(token), int(time.time()))
        log.info("Assistant IA : nouveau jeton pour %s", user.id)
        response = await self.page(request, token)
        response.headers["Cache-Control"] = "no-store"
        return response

    async def delete_token(self, request: web.Request) -> web.StreamResponse:
        user = self.pages._web_user()
        if user is None or not user.id:
            raise web.HTTPForbidden(text="Connexion Discord nécessaire.")
        form = await request.post()
        response = self.site._redirect("/assistant")
        if not self._form_ok(request, form, user.id):
            self.pages._set_flash(response, "Formulaire expiré : recharge la page et recommence.", False)
        elif self.site.db.delete_assistant_token(user.id):
            self.pages._set_flash(response, "Jeton supprimé : ton IA n'a plus accès au site.", True)
        return response

    # ============================================================ serveur MCP

    async def mcp_no_stream(self, request: web.Request) -> web.Response:
        log.info("MCP : %s refusé (pas de flux, POST uniquement ; client : %s)", request.method,
                 request.headers.get("User-Agent", "?")[:80])
        return web.Response(status=405, headers={"Allow": "POST"}, text="Pas de flux : POST uniquement.")

    async def _owner(self, request: web.Request) -> int | web.Response:
        header = request.headers.get("Authorization", "")
        token = header[7:].strip() if header.lower().startswith("bearer ") else ""
        row = self.site.db.assistant_token_owner(hash_token(token)) if token else None
        if row is None:
            # Pour le dépannage d'un connecteur : jamais le jeton, seulement ce qui cloche.
            if not header:
                why = "pas d'en-tête Authorization"
            elif not token:
                why = "en-tête Authorization sans « Bearer »"
            elif not token.startswith(TOKEN_PREFIX):
                why = f"jeton qui ne commence pas par {TOKEN_PREFIX} ({len(token)} caractères)"
            else:
                why = "jeton inconnu (recréé ou supprimé ?)"
            log.info("MCP refusé : %s (client : %s)", why, request.headers.get("User-Agent", "?")[:80])
            return web.json_response(
                _rpc_error(None, -32001, "Jeton inconnu : crée-en un sur la page Conseiller IA du site."), status=401)
        user_id, now = int(row["user_id"]), int(time.time())
        checked = False
        if self.site._is_member is not None and now - (row["checked_at"] or 0) > MEMBER_RECHECK_SECONDS:
            member = await self.site._is_member(user_id)
            if member is False:
                return web.json_response(_rpc_error(None, -32001, "Tu n'es plus membre du serveur Discord."), status=403)
            checked = member is True
        self.site.db.touch_assistant_token(user_id, now, checked)
        return user_id

    def _allowed(self, user_id: int) -> bool:
        calls = self._calls.setdefault(user_id, deque())
        now = time.monotonic()
        while calls and now - calls[0] > 3600:
            calls.popleft()
        if len(calls) >= CALLS_PER_HOUR:
            return False
        calls.append(now)
        return True

    async def mcp(self, request: web.Request) -> web.Response:
        owner = await self._owner(request)
        if isinstance(owner, web.Response):
            return owner
        raw = await request.content.read(MAX_BODY + 1)
        if len(raw) > MAX_BODY:
            return web.json_response(_rpc_error(None, -32600, "Requête trop grosse."), status=413)
        try:
            message = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return web.json_response(_rpc_error(None, -32700, "JSON illisible."), status=400)
        batch = isinstance(message, list)
        methods = [m.get("method") for m in (message if batch else [message]) if isinstance(m, dict)]
        log.info("MCP : %s (membre %s, client : %s)", ", ".join(map(str, methods)) or "?", owner,
                 request.headers.get("User-Agent", "?")[:80])
        replies = [r for r in [await self._handle(owner, m) for m in (message if batch else [message])] if r is not None]
        if not replies:
            return web.Response(status=202)  # que des notifications
        return web.json_response(replies if batch else replies[0])

    async def _handle(self, user_id: int, message: Any) -> dict[str, Any] | None:
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" or not isinstance(message.get("method"), str):
            return _rpc_error(message.get("id") if isinstance(message, dict) else None, -32600, "Requête JSON-RPC invalide.")
        method, msg_id = message["method"], message.get("id")
        params = message.get("params") if isinstance(message.get("params"), dict) else {}
        if "id" not in message:
            return None  # notification (notifications/initialized…) : rien à répondre
        if method == "initialize":
            asked = params.get("protocolVersion")
            return _rpc_result(msg_id, {
                "protocolVersion": asked if asked in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "wowplanner", "title": "WoW Planner", "version": __version__},
                "instructions": assistant.INSTRUCTIONS,
            })
        if method == "ping":
            return _rpc_result(msg_id, {})
        if method == "tools/list":
            return _rpc_result(msg_id, {"tools": [t.definition() for t in assistant.TOOLS]})
        if method == "tools/call":
            return _rpc_result(msg_id, await self._call_tool(user_id, params))
        return _rpc_error(msg_id, -32601, f"Méthode inconnue : {method}")

    async def _refresh(self, user_id: int, character_id: int) -> tuple[bool, str]:
        """Relecture de l'armurerie par le bot (cogs/webbridge.refresh_armory) ; ses refus deviennent un message."""
        from .webmember import ActionError

        actions = self.site.actions
        if actions is None or not hasattr(actions, "refresh_armory"):
            raise assistant.ToolError("Relecture de l'armurerie indisponible pour l'instant.")
        try:
            return await actions.refresh_armory(user_id, character_id)
        except ActionError as exc:
            raise assistant.ToolError(str(exc)) from None

    async def _call_tool(self, user_id: int, params: dict[str, Any]) -> dict[str, Any]:
        name, args = params.get("name"), params.get("arguments") or {}
        if name not in assistant.TOOLS_BY_NAME:
            return {"content": [{"type": "text", "text": f"Outil inconnu : {name}"}], "isError": True}
        if not self._allowed(user_id):
            return {"content": [{"type": "text", "text": f"Trop de demandes : au plus {CALLS_PER_HOUR} par heure. "
                                 "Réessaie un peu plus tard."}], "isError": True}
        ctx = assistant.Context(self.site.db, user_id, self.site.guild_id(),
                                int(getattr(self.site, "auction_house", 0) or 0), self.pages.tz)
        try:
            data = assistant.plain(await assistant.call_async(ctx, name, args, self._refresh))
        except assistant.ToolError as exc:
            return {"content": [{"type": "text", "text": str(exc)}], "isError": True}
        except Exception:
            log.exception("Assistant IA : échec de l'outil %s", name)
            return {"content": [{"type": "text", "text": "Erreur du site en lisant ces données."}], "isError": True}
        log.info("Assistant IA : %s (membre %s)", name, user_id)
        return {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}],
                "structuredContent": data, "isError": False}
