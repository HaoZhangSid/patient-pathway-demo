"""角色入口、界面资源和患者姓名的进程内边界检查。"""
from __future__ import annotations

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from pathway_generator.cases import load_cases
from pathway_generator.config import Settings
from pathway_generator.knowledge_admin import DraftStore
from pathway_generator.models import PatientBinding
from pathway_generator.service import GeneratorService
from pathway_generator.store import Store
from test_generator_runtime import FakeExtractor, request, source


class InterfaceRouteTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory(prefix="pathway-interface-routes-")
        root = Path(self.temporary.name)
        self.environment = patch.dict(os.environ, {
            "PATHWAY_DATABASE": str(root / "module-default.sqlite3"),
            "PATHWAY_KNOWLEDGE_ADMIN_DATABASE": str(root / "knowledge.sqlite3"),
            "PATHWAY_API_KEY": "",
            "PATHWAY_API_BASE_URL": "https://example.invalid/v1",
        })
        self.environment.start()
        # 应用模块导入时创建默认 app，必须在临时数据库配置生效后导入。
        from pathway_generator.app import create_app

        self.cases = load_cases()
        self.extractor = FakeExtractor()
        settings = Settings("https://example.invalid/v1", "", "gpt-6.1-sol", root / "state.sqlite3")
        self.service = GeneratorService(settings, Store(settings.database), self.extractor)
        self.knowledge = DraftStore(":memory:")
        self.client = TestClient(create_app(settings, self.service, case_catalog=self.cases,
                                          record_trial_catalog={}, knowledge_store=self.knowledge))
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)
        for owner in (self.knowledge, self.knowledge.snapshots):
            keeper = getattr(owner, "_keeper", None)
            if keeper is not None:
                keeper.close()
                owner._keeper = None
        self.environment.stop()
        self.temporary.cleanup()

    def test_role_routes_return_separate_templates(self):
        clinician = self.client.get("/clinician")
        self.assertEqual(clinician.status_code, 200)
        self.assertIn('data-role="clinician"', clinician.text)
        self.assertIn('id="demo-controls"', clinician.text)
        self.assertEqual(self.client.get("/").text, clinician.text)
        for route in ("/patient", "/patient/syn-patient-flu-001", "/patient/syn-patient-t1d-foot-001"):
            with self.subTest(route=route):
                patient = self.client.get(route)
                self.assertEqual(patient.status_code, 200)
                self.assertIn('data-role="patient"', patient.text)
                self.assertNotEqual(patient.text, clinician.text)
                for identifier in ("demo-controls", "case-select", "patient-select", "confirmation-dialog"):
                    self.assertNotIn(f'id="{identifier}"', patient.text)

    def test_patient_sections_are_direct_routes(self):
        patient_id = "syn-patient-flu-001"
        for section in ("care", "history", "contact", "reports", "appointments", "profile"):
            with self.subTest(section=section):
                response = self.client.get(f"/patient/{patient_id}/{section}")
                self.assertEqual(response.status_code, 200)
                self.assertIn('data-role="patient"', response.text)
        self.assertEqual(self.client.get(f"/patient/{patient_id}/unknown").status_code, 404)
        for section in ("care", "history", "contact", "reports", "appointments", "profile"):
            with self.subTest(playback_section=section):
                response = self.client.get(f"/patient/{patient_id}/playback/{section}")
                self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.get(f"/patient/{patient_id}/playback/unknown").status_code, 404)

    def test_ui_assets_have_explicit_types_and_block_path_escape(self):
        for route, media_type, signature in (
            ("/ui/fonts/manrope.woff2", "font/woff2", b"wOF2"),
            ("/ui/fonts/dmsans.woff2", "font/woff2", b"wOF2"),
            ("/ui/brand.svg", "image/svg+xml", b"<svg"),
            ("/ui/tokens.css", "text/css", b"--"),
            ("/ui/format.js", ("application/javascript", "text/javascript"), b"PathwayFormat"),
        ):
            with self.subTest(route=route):
                response = self.client.get(route)
                self.assertEqual(response.status_code, 200)
                allowed = media_type if isinstance(media_type, tuple) else (media_type,)
                self.assertIn(response.headers["content-type"].split(";")[0], allowed)
                self.assertIn(signature, response.content)
                self.assertIn("no-store", response.headers["cache-control"])
        # 编码的点与反斜杠避免客户端先把 ../ 自动归一化。
        for route in ("/ui/%2e%2e/index.html", "/ui/%2e%2e%5cindex.html",
                      "/ui/fonts/%2e%2e/%2e%2e/index.html", "/ui/not-present.svg"):
            with self.subTest(route=route):
                response = self.client.get(route)
                self.assertEqual(response.status_code, 404, response.text)
                self.assertNotIn('data-role="clinician"', response.text)

    def publish_one_source(self, patient_id):
        record = source(key=f"interface-{patient_id}")
        record.identity.sourcePatientId = patient_id
        delivery = request([record], delivery=f"delivery-{patient_id}")
        delivery.patient_id = patient_id
        delivery.patient_bindings = [PatientBinding(systemId="hospital", sourcePatientId=patient_id,
                                                   patientId=patient_id)]
        response = self.client.post("/api/ingest", json=delivery.model_dump())
        self.assertEqual(response.status_code, 202, response.text)
        job_id = response.json()["job_id"]
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            job = self.client.get(f"/api/jobs/{job_id}").json()
            if job["status"] in {"completed", "failed"}:
                break
            time.sleep(0.002)
        else:
            self.fail("进程内假模型任务未结束")
        self.assertEqual(job["status"], "completed", job)
        review = self.client.get(f"/api/patients/{patient_id}/review").json()
        self.assertEqual(review["status"], "pending", review)
        confirmed = self.client.post(f"/api/patients/{patient_id}/review/confirm", json={
            "proposal_id": review["proposal"]["proposal_id"],
        })
        self.assertEqual(confirmed.status_code, 200, confirmed.text)

    def test_known_patients_keep_their_own_names_on_repeated_reads(self):
        patients = [self.cases[key] for key in ("influenza", "type1-diabetes")]
        self.assertEqual(len({case.name for case in patients}), 2)
        for case in patients:
            self.publish_one_source(case.patient_id)
        calls = list(self.extractor.calls)
        self.assertEqual(len(calls), 2)
        # 交替读取同一个展示缓存，确保姓名与路径都按患者隔离。
        for case in patients + patients[::-1]:
            with self.subTest(patient=case.patient_id):
                response = self.client.get(f"/api/patients/{case.patient_id}/pathway?audience=patient")
                self.assertEqual(response.status_code, 200, response.text)
                value = response.json()
                self.assertEqual(value["patient_id"], case.patient_id)
                self.assertEqual(value["patient_name"], case.name)
        self.assertEqual(self.extractor.calls, calls)


if __name__ == "__main__":
    unittest.main()
