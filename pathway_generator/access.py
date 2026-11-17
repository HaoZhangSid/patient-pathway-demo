"""Optional shared password protection for the public concept demo."""
from __future__ import annotations

import base64
import binascii
import hmac

from starlette.responses import Response


class DemoBasicAuthMiddleware:
    """Protect every HTTP route when both demo credentials are configured.

    Local development stays unchanged when either credential is empty. The
    health endpoint remains public so a hosting provider can check the service
    without receiving the shared password.
    """

    def __init__(self, app, *, username: str = "", password: str = ""):
        self.app = app
        self.username = username
        self.password = password
        self.enabled = bool(username and password)

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or not self.enabled or scope.get("path") == "/api/health":
            await self.app(scope, receive, send)
            return

        headers = {key.lower(): value for key, value in scope.get("headers", [])}
        authorization = headers.get(b"authorization", b"")
        valid = False
        if authorization.lower().startswith(b"basic "):
            try:
                decoded = base64.b64decode(authorization[6:], validate=True).decode("utf-8")
                supplied_username, separator, supplied_password = decoded.partition(":")
                valid = bool(separator) and hmac.compare_digest(supplied_username, self.username) and hmac.compare_digest(supplied_password, self.password)
            except (ValueError, UnicodeDecodeError, binascii.Error):
                valid = False
        if valid:
            await self.app(scope, receive, send)
            return

        response = Response(
            "This demonstration is protected. Enter the shared team access details.",
            status_code=401,
            headers={"WWW-Authenticate": 'Basic realm="Patient pathway demo"'},
        )
        await response(scope, receive, send)
