"""医护单次保存、指定版本预览与发布边界；仅使用进程内临时数据库。"""
from __future__ import annotations

import asyncio
from copy import deepcopy
import time
import unittest

from test_generator_runtime import request, source
import test_interface_routes as interface_routes


class ClinicianReviewApiTests(unittest.TestCase):
    setUp = interface_routes.InterfaceRouteTests.setUp
    tearDown = interface_routes.InterfaceRouteTests.tearDown

    def pending(self):
        response = self.client.post("/api/ingest", json=request([source()]).model_dump())
        self.assertEqual(response.status_code, 202, response.text)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            job = self.client.get(f"/api/jobs/{response.json()['job_id']}").json()
            if job["status"] in {"completed", "failed"}:
                break
            time.sleep(.002)
        else:
            self.fail("进程内假模型任务未结束")
        self.assertEqual(job["status"], "completed", job)
        review = self.client.get("/api/patients/p/review").json()
        self.assertEqual(review["status"], "pending", review)
        self.proposal_id = review["proposal"]["proposal_id"]
        self.activity = next(activity for track in review["proposed"]["tracks"]
                             for activity in track["activities"])
        return review

    def edit_body(self, **changes):
        return {"proposal_id": self.proposal_id, "activity_id": self.activity["id"],
                "title": "Your foot scan result", "patient_explanation": "The scan did not show a bone infection.",
                "expected_title": self.activity["title"],
                "expected_patient_explanation": self.activity.get("patient_explanation", ""),
                "note": "Use everyday patient language", **changes}

    def database_state(self):
        return deepcopy({"proposal": self.service.store.proposal(self.proposal_id),
                         "published": self.service.store.published_view("p"),
                         "publications": self.service.store.published_history("p"),
                         "sources": self.service.store.source_history("p"),
                         "edits": self.service.store.proposal_edits("p", self.proposal_id)})

    def preview(self, **changes):
        return self.client.get("/api/patients/p/review/preview", params={
            "proposal_id": self.proposal_id, "expected_edits": 0, **changes})

    def test_two_fields_save_together_without_publishing_or_changing_facts(self):
        self.pending()
        before = self.database_state()
        response = self.client.post("/api/patients/p/review/edit", json=self.edit_body())
        self.assertEqual(response.status_code, 200, response.text)
        after = self.database_state()
        saved = next(activity for track in after["proposal"]["view"]["tracks"]
                     for activity in track["activities"] if activity["id"] == self.activity["id"])
        self.assertEqual(saved["title"], "Your foot scan result")
        self.assertEqual(saved["patient_explanation"], "The scan did not show a bone infection.")
        self.assertEqual(saved["patient_display"]["patient_title"], "Your foot scan result")
        self.assertEqual(self.service.store._clinical_facts(after["proposal"]["view"]),
                         self.service.store._clinical_facts(before["proposal"]["view"]))
        for key in ("published", "publications", "sources"):
            self.assertEqual(after[key], before[key])
        self.assertEqual({edit["field"] for edit in after["edits"]}, {"title", "patient_explanation"})
        preview = self.preview(expected_edits=2)
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertIn("Your foot scan result", preview.text)

    def test_invalid_field_or_incomplete_combined_request_changes_nothing(self):
        self.pending()
        before = self.database_state()
        bad = self.client.post("/api/patients/p/review/edit", json=self.edit_body(patient_explanation="x" * 501))
        self.assertEqual(bad.status_code, 409, bad.text)
        self.assertEqual(self.database_state(), before)
        incomplete = self.edit_body()
        del incomplete["expected_patient_explanation"]
        bad = self.client.post("/api/patients/p/review/edit", json=incomplete)
        self.assertEqual(bad.status_code, 422, bad.text)
        self.assertEqual(self.database_state(), before)

    def test_old_saved_values_cannot_overwrite_another_saved_edit(self):
        self.pending()
        first = self.client.post("/api/patients/p/review/edit", json=self.edit_body())
        self.assertEqual(first.status_code, 200, first.text)
        saved = self.database_state()
        conflict = self.client.post("/api/patients/p/review/edit", json=self.edit_body(title="An older browser draft"))
        self.assertEqual(conflict.status_code, 409, conflict.text)
        self.assertEqual(self.database_state(), saved)
        confirm = self.client.post("/api/patients/p/review/confirm", json={
            "proposal_id": self.proposal_id, "expected_edit_count": 0})
        self.assertEqual(confirm.status_code, 409, confirm.text)
        self.assertEqual(self.database_state(), saved)
        stale_preview = self.preview()
        self.assertEqual(stale_preview.status_code, 409, stale_preview.text)
        self.assertEqual(self.database_state(), saved)
        confirmed = self.client.post("/api/patients/p/review/confirm", json={
            "proposal_id": self.proposal_id, "expected_edit_count": 2})
        self.assertEqual(confirmed.status_code, 200, confirmed.text)

    def test_legacy_single_field_edit_remains_compatible(self):
        self.pending()
        response = self.client.post("/api/patients/p/review/edit", json={
            "proposal_id": self.proposal_id, "activity_id": self.activity["id"],
            "field": "title", "value": "Your scan result", "note": "Clearer title"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(len(self.service.store.proposal_edits("p", self.proposal_id)), 1)
        self.assertIsNone(self.service.store.published_view("p"))

    def test_preview_is_exact_read_only_and_rejects_another_patient_or_decided_proposal(self):
        self.pending()
        before = self.database_state()
        calls = list(self.extractor.calls)
        for _ in range(2):
            preview = self.preview()
            self.assertEqual(preview.status_code, 200, preview.text)
            value = preview.json()
            self.assertTrue(value["preview"])
            self.assertEqual(value["patient_id"], "p")
            self.assertEqual(value["proposal_id"], self.proposal_id)
            self.assertEqual(value["edit_count"], 0)
            self.assertEqual({row["key"] for row in value["sources"]}, {"report"})
            self.assertEqual(value["contacts"]["requests"], [])
            candidate = self.service.store.proposal(self.proposal_id)["view"].get("patient_content_candidate")
            if candidate and candidate.get("patient_content", {}).get("events_by_id"):
                self.assertEqual(value["pathway"]["patient_content"]["schema_version"], "patient-history-0.1")
                self.assertNotIn("patient_content_candidate", value["pathway"])
            self.assertIn("no-store", preview.headers["cache-control"])
        self.assertEqual(self.database_state(), before)
        self.assertEqual(self.extractor.calls, calls)
        wrong = self.client.get("/api/patients/someone-else/review/preview", params={"proposal_id": self.proposal_id})
        self.assertEqual(wrong.status_code, 409, wrong.text)
        confirmed = self.client.post("/api/patients/p/review/confirm", json={
            "proposal_id": self.proposal_id, "expected_edit_count": 0})
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        decided = self.preview()
        self.assertEqual(decided.status_code, 409, decided.text)

    def test_wording_only_proposal_uses_original_source_coverage_and_remains_unpublished(self):
        self.pending()
        self.service.store.decide_proposal("p", self.proposal_id, "approved")
        from test_wording_review import Reworder
        self.service.wording = Reworder()
        result = asyncio.run(self.service.refresh_patient_wording("p"))
        self.proposal_id = result["proposal"]["proposal_id"]
        before = self.database_state()
        preview = self.preview()
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertTrue(preview.json()["pathway"]["wording_review"])
        self.assertEqual(self.database_state(), before)


if __name__ == "__main__":
    unittest.main()
