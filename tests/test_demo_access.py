import asyncio
import base64
import unittest

from pathway_generator.access import DemoBasicAuthMiddleware


class DemoAccessTests(unittest.TestCase):
    def _request(self, authorization=None, path="/patient/example"):
        messages = []

        async def app(scope, receive, send):
            await send({"type": "http.response.start", "status": 200, "headers": []})
            await send({"type": "http.response.body", "body": b"ok", "more_body": False})

        wrapped = DemoBasicAuthMiddleware(app, username="team", password="secret")
        headers = [] if authorization is None else [(b"authorization", authorization.encode())]
        scope = {"type": "http", "path": path, "headers": headers}

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            messages.append(message)

        asyncio.run(wrapped(scope, receive, send))
        return messages

    def test_requires_credentials_for_application_routes(self):
        messages = self._request()
        self.assertEqual(messages[0]["status"], 401)

    def test_accepts_shared_credentials(self):
        token = base64.b64encode(b"team:secret").decode()
        messages = self._request("Basic " + token)
        self.assertEqual(messages[0]["status"], 200)

    def test_health_check_remains_public(self):
        messages = self._request(path="/api/health")
        self.assertEqual(messages[0]["status"], 200)
