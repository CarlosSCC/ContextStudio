from contextvars import ContextVar
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from contextstudio.core.retrieval import RetrievalService
from contextstudio.domain.exceptions import AuthenticationError, ResourceNotFoundError
from contextstudio.domain.models import AuthenticatedUser
from contextstudio.ports.interfaces import AuthPort

_current_mcp_user: ContextVar[AuthenticatedUser | None] = ContextVar(
    "_current_mcp_user", default=None
)


def create_mcp_server(
    retrieval_service: RetrievalService,
    auth_port: AuthPort,
) -> tuple[MCPServer, ASGIApp]:
    """Build a scoped, read-only MCPServer server wrapped with Bearer AuthPort middleware."""

    mcp = MCPServer(
        "ContextStudio",
        # transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )

    def _require_mcp_user() -> AuthenticatedUser:
        user = _current_mcp_user.get()
        if user is None:
            raise AuthenticationError("Unauthenticated MCP session.")
        return user

    @mcp.tool()
    async def list_knowledge_collections() -> list[dict[str, Any]]:
        """List all available knowledge base collections and their document chunk counts."""
        user = _require_mcp_user()
        collections = await retrieval_service.list_collections(user=user)
        return [
            {
                "name": col.name,
                "chunk_count": col.chunk_count,
                "metadata": col.metadata,
            }
            for col in collections
        ]

    @mcp.tool()
    async def search_knowledge_base(
        query: str,
        collection_name: str = "general",
        top_k: int = 5,
    ) -> list[dict[str, Any]]:
        """Search indexed documents using semantic similarity.

        Returns the most relevant text excerpts along with source filename and file_id provenance.
        """
        user = _require_mcp_user()
        capped_k = max(1, min(top_k, 20))
        try:
            matches = await retrieval_service.search(
                user=user,
                query=query,
                collection_name=collection_name,
                n_results=capped_k,
            )
        except ResourceNotFoundError:
            return []

        return [
            {
                "chunk_id": m.chunk_id,
                "text": m.text,
                "score": m.score,
                "source_filename": m.source_filename,
                "file_id": m.file_id,
                "download_url": f"/api/files/{m.file_id}/download",
            }
            for m in matches
        ]

    @mcp.tool()
    async def recall_chat_memory(
        topic_query: str,
        top_k: int = 3,
    ) -> list[dict[str, Any]]:
        """Retrieve relevant past conversation summaries from the 'chat_memory' collection.

        Use this tool to maintain long-term context across sessions without loading full chat logs.
        """
        user = _require_mcp_user()
        capped_k = max(1, min(top_k, 10))
        try:
            matches = await retrieval_service.search(
                user=user,
                query=topic_query,
                collection_name="chat_memory",
                n_results=capped_k,
            )
        except ResourceNotFoundError:
            return []

        return [
            {
                "chunk_id": m.chunk_id,
                "summary": m.text,
                "score": m.score,
                "source_label": m.source_filename,
                "file_id": m.file_id,
            }
            for m in matches
        ]

    # raw_mcp_app = mcp.streamable_http_app()
    # raw_mcp_app = mcp.streamable_http_app(streamable_http_path="/")
    raw_mcp_app = mcp.streamable_http_app(
        streamable_http_path="/",
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )

    async def authenticated_mcp_asgi(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await raw_mcp_app(scope, receive, send)
            return

        headers = dict(scope.get("headers", []))
        raw_auth = headers.get(b"authorization", b"").decode("utf-8", errors="ignore")
        bearer: str | None = None
        if raw_auth.lower().startswith("bearer "):
            bearer = raw_auth[7:].strip()

        try:
            user = await auth_port.resolve_user(bearer_token=bearer, session_cookie=None)
        except AuthenticationError as exc:
            resp = JSONResponse(
                status_code=401,
                content={"detail": exc.message, "code": exc.code},
            )
            await resp(scope, receive, send)
            return

        token_reset = _current_mcp_user.set(user)
        try:
            await raw_mcp_app(scope, receive, send)
        finally:
            _current_mcp_user.reset(token_reset)

    return mcp, authenticated_mcp_asgi
