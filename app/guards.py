"""Rules for every request and answer, around all the routes."""

from starlette.datastructures import MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

# Far above the largest real JSON body. The file upload will need its own, larger limit.
MAX_BODY_BYTES = 64 * 1024
# An old update answer could force or hide an update, and admin answers hold tokens and settings.
NEVER_STORED = ("/v1/app-settings", "/v1/admin")


class Guards:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def answer(message: Message) -> None:
            if message["type"] == "http.response.start" and scope["path"].startswith(NEVER_STORED):
                MutableHeaders(scope=message)["Cache-Control"] = "no-store"
            await send(message)

        # The body is read here, so a huge one is dropped before anybody parses it, signed in or not.
        body = bytearray()
        more = True
        while more:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body += message.get("body", b"")
            more = message.get("more_body", False)
            if len(body) > MAX_BODY_BYTES:
                await JSONResponse({"detail": "The request is too large"}, status_code=413)(scope, receive, answer)
                return

        given = False

        async def read_again() -> Message:
            nonlocal given
            if given:
                return await receive()
            given = True
            return {"type": "http.request", "body": bytes(body), "more_body": False}

        await self.app(scope, read_again, answer)
