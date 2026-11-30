"""演示用“医院系统发来变化”：可改项目、生成新版本、剧本停止和自动发布。

使用离线提取，不调用模型；只证明接收与审核边界，不替代患者页面验收。
"""
from __future__ import annotations

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from pathway_generator import hospital_changes
from pathway_generator.cases import load_cases
from pathway_generator.config import Settings
from pathway_generator.knowledge_admin import DraftStore
from pathway_generator.service import GeneratorService
from pathway_generator.store import Store
from test_generator_runtime import FakeExtractor

FOLLOW_UP = ("system-north-health-centre", "influenza-local-001", "ARR-flu-follow-up")


class HospitalChangeHelperTests(unittest.TestCase):
    def test_local_time_uses_helsinki_offset_for_the_event_date(self):
        self.assertEqual(hospital_changes.local_iso("2026-02-11T10:00"), "2026-02-11T10:00:00+02:00")
        self.assertEqual(hospital_changes.local_iso("2026-06-11T10:00"), "2026-06-11T10:00:00+03:00")

    def test_old_times_are_removed_from_carried_preparation(self):
        text = ("Follow-up instructions: The nurse follow-up call was booked for 10 February between 10:00 and 11:00. "
                "No travel or fasting is needed. If no call arrives by 11:00, request a callback.")
        self.assertEqual(hospital_changes._timeless_preparation(text), "No travel or fasting is needed.")


class HospitalChangeApiTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory(prefix="pathway-hospital-change-")
        self.environment = patch.dict(os.environ, {
            "PATHWAY_DATABASE": str(Path(self.temporary.name) / "module-default.sqlite3"),
            "PATHWAY_KNOWLEDGE_ADMIN_DATABASE": str(Path(self.temporary.name) / "knowledge.sqlite3"),
            "PATHWAY_API_KEY": "", "PATHWAY_API_BASE_URL": "https://example.invalid/v1",
        })
        self.environment.start()
        from pathway_generator.app import create_app
        self.settings = Settings("https://example.invalid/v1", "", "test-model", Path(self.temporary.name) / "state.sqlite3")
        self.case = load_cases()["influenza"]
        self.service = GeneratorService(self.settings, Store(self.settings.database), FakeExtractor())
        self.knowledge = DraftStore(":memory:")
        self.client = TestClient(create_app(self.settings, self.service, knowledge_store=self.knowledge))
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)
        for owner in (self.knowledge, self.knowledge.snapshots):
            keeper = getattr(owner, "_keeper", None)
            if keeper is not None:
                keeper.close()
        self.environment.stop()
        self.temporary.cleanup()

    def await_job(self, response, expected="completed"):
        self.assertEqual(response.status_code, 202, response.text)
        job_id = response.json()["job_id"]
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            job = self.client.get(f"/api/jobs/{job_id}").json()
            if job["status"] in {"completed", "failed"}:
                self.assertEqual(job["status"], expected, job)
                return job
            time.sleep(0.005)
        self.fail("生成任务没有在限定时间内结束")

    def confirm(self):
        patient = self.case.patient_id
        review = self.client.get(f"/api/patients/{patient}/review").json()
        self.assertEqual(review["status"], "pending", review)
        response = self.client.post(f"/api/patients/{patient}/review/confirm",
                                    json={"proposal_id": review["proposal"]["proposal_id"]})
        self.assertEqual(response.status_code, 200, response.text)

    def advance_to_follow_up_booking(self):
        # 流感剧本第10份是复诊电话的预约；逐份接收并发布到这一步。
        for _ in range(10):
            self.await_job(self.client.post("/api/cases/influenza/advance", json={}))
            if self.client.get(f"/api/patients/{self.case.patient_id}/review").json()["status"] == "pending":
                self.confirm()

    def options(self):
        response = self.client.get("/api/cases/influenza/hospital-changes")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def follow_up(self, options):
        item = next((item for item in options["appointments"]
                     if item["record_key"] == "arr-flu-follow-up-original"), None)
        self.assertIsNotNone(item, options)
        return item

    def test_reschedule_needs_review_by_default_and_stops_the_remaining_story(self):
        self.advance_to_follow_up_booking()
        before = self.client.get(f"/api/patients/{self.case.patient_id}/pathway?audience=patient").json()["version"]
        options = self.options()
        self.assertTrue(options["available"])
        self.assertFalse(options["story_diverged"])
        item = self.follow_up(options)
        # 新时间不能早于故事中的最新记录。
        too_early = self.client.post("/api/cases/influenza/hospital-changes", json={
            "type": "reschedule", "record_key": item["record_key"], "scheduled_start": "2026-01-01T10:00"})
        self.assertEqual(too_early.status_code, 422, too_early.text)
        job = self.await_job(self.client.post("/api/cases/influenza/hospital-changes", json={
            "type": "reschedule", "record_key": item["record_key"],
            "scheduled_start": "2026-02-11T10:00", "location": "Telephone"}))
        self.assertIn("ready for review", job["result"]["message"])
        history = self.service.store.source_history(self.case.patient_id)
        change = next(row for row in history if row["key"].startswith(hospital_changes.CHANGE_KEY_PREFIX))
        self.assertEqual((change["identity"]["systemId"], change["identity"]["sourcePatientId"],
                          change["identity"]["recordId"]), FOLLOW_UP)
        self.assertEqual(change["operation"], "reschedule")
        self.assertEqual(change["predecessorRevisionId"], "original")
        self.assertEqual(change["sourcePayload"]["scheduledStart"], "2026-02-11T10:00:00+02:00")
        self.assertNotIn("10 February", change["sourcePayload"]["content"].split("now booked")[1])
        # 默认待医护确认，患者页不变；待审提案带医院变化标记。
        review = self.client.get(f"/api/patients/{self.case.patient_id}/review").json()
        self.assertEqual(review["status"], "pending")
        self.assertEqual(review["proposed"]["hospital_change"]["type"], "reschedule")
        self.assertEqual(self.client.get(f"/api/patients/{self.case.patient_id}/pathway?audience=patient").json()["version"], before)
        # 医院变化后，原剧本剩下的记录不再发送。
        self.confirm()
        state = self.client.get("/api/cases/influenza/demo-state").json()
        self.assertTrue(state["story_diverged"])
        self.assertFalse(state["actions"]["advance"])
        blocked = self.client.post("/api/cases/influenza/advance", json={})
        self.assertEqual(blocked.status_code, 409, blocked.text)
        self.assertIn("Reset this case", blocked.json()["detail"])

    def test_auto_publish_updates_the_patient_page_and_records_who_published(self):
        self.advance_to_follow_up_booking()
        before = self.client.get(f"/api/patients/{self.case.patient_id}/pathway?audience=patient").json()["version"]
        item = self.follow_up(self.options())
        job = self.await_job(self.client.post("/api/cases/influenza/hospital-changes", json={
            "type": "cancel", "record_key": item["record_key"], "auto_publish": True}))
        self.assertTrue(job["result"].get("auto_published"), job["result"])
        self.assertEqual(self.client.get(f"/api/patients/{self.case.patient_id}/review").json()["status"], "none")
        after = self.client.get(f"/api/patients/{self.case.patient_id}/pathway?audience=patient").json()
        self.assertGreater(after["version"], before)
        history = self.client.get(f"/api/patients/{self.case.patient_id}/review/history").json()
        latest = history["proposals"][-1]
        self.assertEqual(latest["status"], "approved")
        self.assertEqual(latest["reviewer"], "Automatic publication")
        # 已取消的预约不能再改。
        self.assertNotIn("arr-flu-follow-up-original", [entry["record_key"] for entry in self.options()["appointments"]])

    def test_new_appointment_needs_a_title_time_and_place(self):
        self.advance_to_follow_up_booking()
        missing = self.client.post("/api/cases/influenza/hospital-changes", json={"type": "create", "title": "Blood test"})
        self.assertEqual(missing.status_code, 422, missing.text)
        job = self.await_job(self.client.post("/api/cases/influenza/hospital-changes", json={
            "type": "create", "title": "Blood test", "scheduled_start": "2026-02-12T08:30",
            "location": "North Health Centre laboratory, ground floor", "preparation": "Bring identification."}))
        self.assertIn("ready for review", job["result"]["message"])
        created = next(row for row in self.service.store.source_history(self.case.patient_id)
                       if row["key"].startswith(hospital_changes.CHANGE_KEY_PREFIX))
        self.assertEqual(created["operation"], "create")
        self.assertIn("Blood test", created["sourcePayload"]["content"])

    def test_change_is_refused_while_a_review_is_waiting(self):
        self.advance_to_follow_up_booking()
        item = self.follow_up(self.options())
        self.await_job(self.client.post("/api/cases/influenza/hospital-changes", json={
            "type": "reschedule", "record_key": item["record_key"], "scheduled_start": "2026-02-11T10:00"}))
        again = self.client.post("/api/cases/influenza/hospital-changes", json={
            "type": "cancel", "record_key": item["record_key"]})
        self.assertEqual(again.status_code, 409, again.text)


if __name__ == "__main__":
    unittest.main()
