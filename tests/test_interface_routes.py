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
                                          knowledge_store=self.knowledge))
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

    def test_only_two_demo_cases_and_no_record_import_or_trial_routes(self):
        # 项目只有流感和糖尿病两个病例；记录试用和自有记录导入已按用户要求删除。
        self.assertEqual(set(load_cases()), {"influenza", "type1-diabetes"})
        for method, path in (("get", "/api/record-trials"), ("get", "/api/record-imports"),
                             ("post", "/api/record-import"), ("post", "/api/record-imports/import-x/reset")):
            with self.subTest(path=path):
                self.assertIn(getattr(self.client, method)(path).status_code, {404, 405})

    def test_clinician_story_list_shows_only_the_flu_case(self):
        # 糖尿病病例已放弃：数据和接口保留，但医护端选择列表里不再出现。
        self.assertEqual([case["id"] for case in self.client.get("/api/cases").json()["cases"]], ["influenza"])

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
        for section in ("care", "history", "contact", "reports", "appointments", "profile", "updates", "update-detail", "detail", "my-profile", "assessment", "step", "language"):
            with self.subTest(section=section):
                response = self.client.get(f"/patient/{patient_id}/{section}")
                self.assertEqual(response.status_code, 200)
                self.assertIn('data-role="patient"', response.text)
        self.assertEqual(self.client.get(f"/patient/{patient_id}/unknown").status_code, 404)
        for section in ("care", "history", "contact", "reports", "appointments", "profile", "updates", "update-detail", "detail", "my-profile", "assessment", "step", "language"):
            with self.subTest(playback_section=section):
                response = self.client.get(f"/patient/{patient_id}/playback/{section}")
                self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.get(f"/patient/{patient_id}/playback/unknown").status_code, 404)

    def test_ui_assets_have_explicit_types_and_block_path_escape(self):
        for route, media_type, signature in (
            ("/ui/fonts/notosans-latin.woff2", "font/woff2", b"wOF2"),
            ("/ui/fonts/notosans-latin-ext.woff2", "font/woff2", b"wOF2"),
            ("/ui/fonts/notosansdisplay-latin.woff2", "font/woff2", b"wOF2"),
            ("/ui/fonts/notosansdisplay-latin-ext.woff2", "font/woff2", b"wOF2"),
            ("/ui/brand.svg", "image/svg+xml", b"<svg"),
            ("/ui/tokens.css", "text/css", b"--"),
            ("/ui/patient-assessment.css", "text/css", b"patient-assessment-section"),
            ("/ui/patient-step.css", "text/css", b"patient-step-page"),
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

    def test_shared_design_tokens_match_the_current_figma_library(self):
        response = self.client.get("/ui/tokens.css")
        self.assertEqual(response.status_code, 200)
        stylesheet = response.text
        for value in (
            'font-family: "Noto Sans"',
            'font-family: "Noto Sans Display"',
            "--font-size-body: 1rem",
            "--font-size-patient-body: 1.125rem",
            "--color-ink: #1b2430",
            "--color-canvas: #f5f9fc",
            "--color-action: #1d4e89",
            "--color-brand: #0b7a75",
            "--color-info-surface: #e3eef8",
        ):
            with self.subTest(value=value):
                self.assertIn(value, stylesheet)
        self.assertNotIn('"Manrope"', stylesheet)
        self.assertNotIn('"DM Sans"', stylesheet)

    def test_patient_home_card_matches_figma(self):
        tokens = self.client.get("/ui/tokens.css").text
        home_styles = self.client.get("/ui/patient-home.css").text
        patient_script = self.client.get("/patient-ui.js").text
        self.assertIn("--color-grayscale-400: #a0a0a0", tokens)
        self.assertIn("--color-grayscale-800: #292929", tokens)
        self.assertIn("--color-teal-200: #9dcac8", tokens)
        # 用途令牌：条目标题18/28、600、Noto Sans，与 Figma 首页时间线一致。
        self.assertIn("--type-patient-item: var(--font-weight-semibold) var(--font-size-heading-4)/var(--line-height-heading-4) var(--font-body);", tokens)
        # 首页按 Figma ITERATION3 只放一张“What's next／Current situation”卡（旧版时间线已移到 Pathway 页）：
        # 青色小标题 14/16 大写、卡内详情按钮占满一行、箭头图标 18。
        for value in (
            ".patient-now-label, .patient-home-next .patient-card-eyebrow { margin: 0 0 .5rem; color: var(--color-teal-200); font: var(--font-weight-semibold) 14px/16px var(--font-body); text-transform: uppercase",
            ".patient-now-step .patient-next-details { width: 100%;",
        ):
            with self.subTest(value=value):
                self.assertIn(value, home_styles)
        # 本地 Noto 子集没有小型大写字形且禁止合成，不能再依赖 small-caps。
        self.assertNotIn("small-caps", home_styles)
        self.assertIn('navigationButton("View appointment details"', patient_script)
        self.assertIn('icon("arrow", 18)', patient_script)

    def test_patient_styles_use_shared_type_and_card_tokens(self):
        import re
        tokens = self.client.get("/ui/tokens.css").text
        self.assertIn("--radius-card: .5rem;", tokens)
        for role in ("section", "item", "feature", "body", "support", "caption"):
            with self.subTest(role=role):
                self.assertIn(f"--type-patient-{role}:", tokens)
        root = Path(__file__).resolve().parents[1] / "pathway_generator" / "web" / "ui"
        for path in sorted(root.glob("patient-*.css")):
            with self.subTest(path=path.name):
                styles = path.read_text(encoding="utf-8")
                # 字号必须来自令牌；患者端标题不再使用 Noto Sans Display；卡片不加阴影。
                self.assertIsNone(re.search(r"font-size:\s*[0-9.]+(rem|px|em)\b", styles))
                self.assertNotIn("var(--font-heading)", styles)
                self.assertNotIn("var(--shadow-card)", styles)
                self.assertIsNone(re.search(r"border-radius:\s*(\.75rem|1rem|8px)\b", styles))

    def test_term_help_lists_sourced_explanations_including_flu_terms(self):
        terms = self.client.get("/api/term-help").json()["terms"]
        ids = {term["term_id"] for term in terms}
        self.assertTrue({"pcr-test", "rna", "sars-cov-2", "antiviral", "influenza-a", "hba1c"} <= ids)
        for term in terms:
            with self.subTest(term=term["term_id"]):
                self.assertTrue(term["explanation"])
                self.assertTrue(term["source"]["url"].startswith("https://"))

    def test_patient_status_pill_has_one_shared_shape(self):
        content = self.client.get("/ui/patient-content.css").text
        self.assertIn(".patient-status, .patient-story-status { display: inline-flex;", content)
        self.assertIn("justify-self: start; align-self: flex-start; width: fit-content;", content)
        self.assertIn("border-radius: 2rem;", content)
        # 其它患者样式只能调整间距或状态颜色，不能另定义胶囊外形。
        for path in ("/ui/patient-journey.css", "/ui/patient-reader.css", "/ui/patient-report.css",
                     "/ui/patient-appointments.css", "/ui/patient-records.css"):
            with self.subTest(path=path):
                styles = self.client.get(path).text
                for rule in styles.split("}"):
                    if "patient-status" in rule or "story-status" in rule or "event-status" in rule:
                        self.assertNotIn("border-radius", rule)
                        self.assertNotIn("padding", rule)
                        self.assertNotIn("font-size", rule)

    def test_patient_mobile_frame_is_shared_by_every_patient_page(self):
        shell_styles = self.client.get("/ui/shell.css").text
        for value in (
            ".patient-shell .page-header h1 { font: var(--font-weight-semibold) var(--font-size-heading-2)/var(--line-height-heading-2) var(--font-body)",
            ".patient-shell .main-content { padding: 2rem clamp(1rem, 5.61vw, 1.5rem) 2rem; }",
            ".patient-brand-inner > .product-brand { display: none; }",
            "width: min(100%, 5rem)",
        ):
            with self.subTest(value=value):
                self.assertIn(value, shell_styles)
        for path in ("/ui/patient-home.css", "/ui/patient-step.css", "/ui/patient-assessment.css"):
            with self.subTest(path=path):
                styles = self.client.get(path).text
                self.assertNotIn(".patient-brand-bar", styles)
                self.assertNotIn("patient-page-nav a[aria-current]", styles)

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
