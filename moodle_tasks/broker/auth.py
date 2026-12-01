"""Static bearer check in front of the MCP app. No OAuth: one local client."""
from __future__ import annotations

import hmac

from starlette.responses import PlainTextResponse


class BearerAuth:
    def __init__(self, app, token: str):
        self.app = app
        self.expected = f"Bearer {token}".encode()

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            return await self.app(scope, receive, send)
        sent = dict(scope.get("headers", [])).get(b"authorization", b"")
        if scope["type"] != "http" or not hmac.compare_digest(sent, self.expected):
            return await PlainTextResponse("unauthorized", 401)(scope, receive, send)
        await self.app(scope, receive, send)
