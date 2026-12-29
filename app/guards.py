"""Rules for every request and answer, around all the routes."""

from starlette.datastructures import MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.settings import settings

# A browser that has seen this uses only https for this address, for a year.
HTTPS_ONLY = "max-age=31536000"
# Far above the largest real JSON body.
MAX_BODY_BYTES = 64 * 1024
# The one route with larger bodies. It checks the sign-in first and has its own limit, see app/files.py.
UPLOAD_PATH = "/v1/admin/files"
# An old update answer could force or hide an update, an old Mushaf list could hide a withdrawal, old Hijri
# months could hide a correction, invitation answers belong to one install, and admin answers hold tokens and
# settings.
NEVER_STORED = ("/v1/app-settings", "/v1/mushafs", "/v1/hijri", "/v1/referrals", "/v1/admin")


class Guards:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def answer(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["X-Content-Type-Options"] = "nosniff"  # an answer is only what its type says
                if settings.environment == "production":
                    headers["Strict-Transport-Security"] = HTTPS_ONLY
                if scope["path"].startswith(NEVER_STORED):
                    headers["Cache-Control"] = "no-store"
            await send(message)

        if scope["method"] == "POST" and scope["path"] == UPLOAD_PATH:
            await self.app(scope, receive, answer)  # not read here: a Quran file does not belong in memory
            return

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
