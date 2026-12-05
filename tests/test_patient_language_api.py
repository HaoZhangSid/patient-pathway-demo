"""患者账号上的界面语言：保存后能读回；不是英文时会启动后台翻译（不能因为不在事件循环里而报错）。"""
from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from fastapi.testclient import TestClient

from pathway_generator.config import Settings
from pathway_generator.knowledge_admin import DraftStore
from pathway_generator.service import GeneratorService


class PatientLanguageApiTests(unittest.TestCase):
    def setUp(self):
        from pathway_generator.app import create_app
        self.temporary = TemporaryDirectory()
        settings = Settings("https://example.invalid/v1", "", "test-model", Path(self.temporary.name) / "state.sqlite3")
        self.service = GeneratorService(settings)
        knowledge = DraftStore(Path(self.temporary.name) / "knowledge")
        self.client = TestClient(create_app(settings, self.service, case_catalog={}, knowledge_store=knowledge))
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.temporary.cleanup()

    def test_saving_a_non_english_language_is_stored_and_does_not_fail(self):
        response = self.client.put("/api/patients/patient-1/language", json={"language": "zh"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.get("/api/patients/patient-1/language").json()["language"], "zh")

    def test_unsupported_language_is_rejected(self):
        response = self.client.put("/api/patients/patient-1/language", json={"language": "xx"})
        self.assertEqual(response.status_code, 422)


if __name__ == "__main__":
    unittest.main()
