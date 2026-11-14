import base64
import tempfile
import unittest
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from pathway_generator.knowledge_media import create_knowledge_media_router


class KnowledgeMediaTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.media_root = Path(self.temp.name) / "media"
        app = FastAPI()
        app.include_router(create_knowledge_media_router(self.media_root), prefix="/api/knowledge/admin")
        self.client = TestClient(app)

    def tearDown(self):
        self.temp.cleanup()

    def test_image_upload_returns_local_media_url_and_saves_image(self):
        png = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jWZ0AAAAASUVORK5CYII="
        )
        response = self.client.post("/api/knowledge/admin/media", files={
            "file": ("wound-care.png", png, "image/png")
        })
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result["media_type"], "image/png")
        self.assertEqual(result["title"], "wound-care")
        self.assertRegex(result["url"], r"^/knowledge-media/[0-9a-f]{32}\.png$")
        saved = self.media_root / result["url"].rsplit("/", 1)[1]
        self.assertEqual(saved.read_bytes(), png)

    def test_upload_rejects_mismatched_and_oversized_images(self):
        mismatched = self.client.post("/api/knowledge/admin/media", files={
            "file": ("fake.png", b"not a png", "image/png")
        })
        self.assertEqual(mismatched.status_code, 415)

        oversized = self.client.post("/api/knowledge/admin/media", files={
            "file": ("large.png", b"\x89PNG\r\n\x1a\n" + b"x" * (5 * 1024 * 1024), "image/png")
        })
        self.assertEqual(oversized.status_code, 413)


if __name__ == "__main__":
    unittest.main()
