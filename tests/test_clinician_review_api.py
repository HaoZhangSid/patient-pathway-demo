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
        from pathway_generator.patient_content_integration import activity_event_copy_match
        pending = self.service.store.pending_proposal("p")
        event_match = activity_event_copy_match(pending["view"], self.activity) if pending else None
        version = ({"event_id":event_match[0]["event_id"], "expected_copy_revision":event_match[1]["copy_revision"]}
                   if event_match else {})
        return {"proposal_id": self.proposal_id, "activity_id": self.activity["id"],
                "title": "Your foot scan result", "patient_explanation": "The scan did not show a bone infection.",
                "expected_title": self.activity["title"],
                "expected_patient_explanation": self.activity.get("patient_explanation", ""),
                "note": "Use everyday patient language", **version, **changes}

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
        from pathway_generator.patient_content_integration import activity_event_copy_match
        matched = activity_event_copy_match(before["proposal"]["view"], self.activity)
        self.assertIsNotNone(matched, "事实完全匹配的活动应映射到唯一History事件")
        event_data, copy_data = matched
        response = self.client.post("/api/patients/p/review/edit", json=self.edit_body(
            event_id=event_data["event_id"], expected_copy_revision=copy_data["copy_revision"]))
        self.assertEqual(response.status_code, 200, response.text)
        after = self.database_state()
        saved = next(activity for track in after["proposal"]["view"]["tracks"]
                     for activity in track["activities"] if activity["id"] == self.activity["id"])
        self.assertEqual(saved["title"], "Your foot scan result")
        self.assertEqual(saved["patient_explanation"], "The scan did not show a bone infection.")
        self.assertEqual(saved["patient_display"]["patient_title"], "Your foot scan result")
        candidate = after["proposal"]["view"]["patient_content_candidate"]["patient_content"]
        event_id, event = next((event_id, event) for event_id, event in candidate["events_by_id"].items()
                               if set(event["fact_ids"]) == {fact["fact_id"] for fact in self.activity["facts"]})
        copy = candidate["copy_by_event_id"][event_id]
        self.assertEqual(copy["title"], "Your foot scan result")
        self.assertTrue(copy["wording_edited"])
        self.assertEqual(copy["summary"]["text"], "The scan did not show a bone infection.")
        self.assertEqual(copy["summary"]["fact_ids"], event["fact_ids"])
        self.assertEqual(copy["summary"]["source_revision_refs"], event["source_refs"])
        self.assertEqual(copy["copy_revision"], 2)
        self.assertEqual(response.json()["edit"]["patient_content_event_id"], event_id)
        audit = after["edits"]
        self.assertTrue(audit)
        self.assertTrue(all(row["target_type"] == "patient_copy" for row in audit))
        self.assertTrue(all(row["target_id"] == event_id for row in audit))
        self.assertTrue(all(row["field_path"] in {"title", "summary"} for row in audit))
        self.assertTrue(all(row["evidence_refs_json"] for row in audit))
        self.assertEqual(self.service.store._clinical_facts(after["proposal"]["view"]),
                         self.service.store._clinical_facts(before["proposal"]["view"]))
        for key in ("published", "publications", "sources"):
            self.assertEqual(after[key], before[key])
        self.assertEqual({edit["field"] for edit in after["edits"]}, {"title", "patient_explanation"})
        preview = self.preview(expected_edits=2)
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertIn("Your foot scan result", preview.text)
        preview_event = next(row for row in preview.json()["pathway"]["patient_content"]["events"]
                             if row["event_id"] == event_id)
        self.assertEqual(preview_event["title"], "Your foot scan result")
        self.assertEqual(preview_event["summary"]["text"], "The scan did not show a bone infection.")
        self.assertEqual(preview_event["claims"], [])
        published = self.client.post("/api/patients/p/review/confirm", json={
            "proposal_id": self.proposal_id, "expected_edit_count": 2})
        self.assertEqual(published.status_code, 200, published.text)
        patient_path = self.client.get("/api/patients/p/pathway", params={"audience":"patient"})
        self.assertEqual(patient_path.status_code, 200, patient_path.text)
        published_event = next(row for row in patient_path.json()["patient_content"]["events"]
                               if row["event_id"] == event_id)
        self.assertEqual(published_event["title"], preview_event["title"])
        self.assertEqual(published_event["summary"], preview_event["summary"])

    def test_stale_event_copy_revision_is_rejected_without_overwriting_newer_text(self):
        self.pending()
        from pathway_generator.patient_content_integration import activity_event_copy_match
        pending = self.service.store.pending_proposal("p")
        event_data, copy_data = activity_event_copy_match(pending["view"], self.activity)
        first = self.client.post("/api/patients/p/review/edit", json=self.edit_body(
            event_id=event_data["event_id"], expected_copy_revision=copy_data["copy_revision"]))
        self.assertEqual(first.status_code, 200, first.text)
        saved = self.database_state()
        refreshed = self.service.store.pending_proposal("p")["view"]
        activity = next(activity for track in refreshed["tracks"] for activity in track["activities"]
                        if activity["id"] == self.activity["id"])
        stale = self.client.post("/api/patients/p/review/edit", json=self.edit_body(
            title="Stale wording", expected_title=activity["title"],
            expected_patient_explanation=activity["patient_explanation"],
            event_id=event_data["event_id"], expected_copy_revision=copy_data["copy_revision"]))
        self.assertEqual(stale.status_code, 409, stale.text)
        self.assertIn("changed since you opened", stale.text)
        self.assertEqual(self.database_state(), saved)

    def test_unmatched_event_wording_edit_is_rejected_without_partial_activity_edit(self):
        self.pending()
        before = self.database_state()
        from unittest.mock import patch
        with patch("pathway_generator.patient_content_integration.activity_event_copy_match", return_value=None):
            response = self.client.post("/api/patients/p/review/edit", json=self.edit_body())
        self.assertEqual(response.status_code, 409, response.text)
        self.assertIn("does not map to exactly one", response.text)
        self.assertEqual(self.database_state(), before)

    def test_event_wording_edit_requires_copy_version(self):
        self.pending()
        before = self.database_state()
        body = self.edit_body()
        body.pop("event_id")
        body.pop("expected_copy_revision")
        response = self.client.post("/api/patients/p/review/edit", json=body)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertIn("wording version is missing", response.text)
        self.assertEqual(self.database_state(), before)

    def test_clearing_explanation_suppresses_generated_claims_in_preview_and_publication(self):
        self.pending()
        response = self.client.post("/api/patients/p/review/edit", json=self.edit_body(patient_explanation=""))
        self.assertEqual(response.status_code, 200, response.text)
        edit_count = len(self.service.store.proposal_edits("p", self.proposal_id))
        preview = self.preview(expected_edits=edit_count)
        self.assertEqual(preview.status_code, 200, preview.text)
        event_id = response.json()["edit"]["patient_content_event_id"]
        # 2026-11-25 起清空说明后没有其它内容的步骤不显示成空白卡片；生成的逐条复述也不会冒出来。
        self.assertNotIn(event_id, [row["event_id"] for row in preview.json()["pathway"]["patient_content"]["events"]])
        saved = self.service.store.pending_proposal("p")["view"]["patient_content_candidate"]["patient_content"]["copy_by_event_id"][event_id]
        self.assertIsNone(saved["summary"])
        self.assertTrue(saved["wording_edited"])
        published = self.client.post("/api/patients/p/review/confirm", json={
            "proposal_id":self.proposal_id, "expected_edit_count":edit_count})
        self.assertEqual(published.status_code, 200, published.text)
        patient_view = self.client.get("/api/patients/p/pathway", params={"audience":"patient"}).json()
        self.assertNotIn(event_id, [row["event_id"] for row in patient_view["patient_content"]["events"]])
        final_copy = self.service.store.published_view("p")["patient_content"]["copy_by_event_id"][event_id]
        self.assertIsNone(final_copy["summary"])
        self.assertTrue(final_copy["wording_edited"])

    def test_rejecting_edited_update_keeps_the_existing_patient_publication(self):
        self.pending()
        first = self.client.post("/api/patients/p/review/confirm", json={
            "proposal_id": self.proposal_id, "expected_edit_count": 0})
        self.assertEqual(first.status_code, 200, first.text)
        published_before = deepcopy(self.service.store.published_view("p"))

        followup = source("followup-mri", "r1", content="A follow-up scan was recorded.")
        followup = followup.model_copy(update={
            "identity":followup.identity.model_copy(update={"recordId":"MRI-2"})})
        result = asyncio.run(self.service.ingest(request([followup], "d2"), review=True))
        self.proposal_id = result["proposal"]["proposal_id"]
        review = self.client.get("/api/patients/p/review").json()
        self.activity = next(activity for track in review["proposed"]["tracks"]
                             for activity in track["activities"])
        edit = self.client.post("/api/patients/p/review/edit", json=self.edit_body())
        self.assertEqual(edit.status_code, 200, edit.text)
        rejected = self.client.post("/api/patients/p/review/reject", json={
            "proposal_id": self.proposal_id, "expected_edit_count": 2})
        self.assertEqual(rejected.status_code, 200, rejected.text)
        self.assertEqual(self.service.store.published_view("p"), published_before)
        patient_path = self.client.get("/api/patients/p/pathway", params={"audience":"patient"})
        self.assertEqual(patient_path.status_code, 200, patient_path.text)
        self.assertEqual(patient_path.json()["version"], published_before["version"])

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
                self.assertEqual(value["pathway"]["patient_content"]["schema_version"], "patient-history-0.3")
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

    def test_preview_uses_patient_visibility_filter_for_source_only_background(self):
        from unittest.mock import AsyncMock, patch
        from pathway_generator.models import Extraction, Fact

        social_background = "She lives with her spouse and works in school catering, where she stands for much of her shift."
        symptom = "A new foot wound was reported."
        record = source(content=" ".join((social_background, symptom)))
        extraction = Extraction(document_kind="Clinical note", title="Foot assessment", facts=[
            Fact(fact_type="context", activity_type="background", activity_name="Social background",
                 care_track="general", phase="ongoing", status="reported", text=social_background,
                 evidence_quotes=[social_background]),
            Fact(fact_type="symptom", activity_type="contact", activity_name="New foot problem",
                 care_track="foot", phase="assessment", status="reported", text=symptom,
                 evidence_quotes=[symptom]),
        ])
        with patch("test_clinician_review_api.source", return_value=record), patch.object(
                self.extractor, "extract", new=AsyncMock(return_value=(extraction, {"mode":"test"}))):
            self.pending()

        preview = self.preview()
        self.assertEqual(preview.status_code, 200, preview.text)
        pathway = preview.json()["pathway"]
        # Raw source documents remain available behind the explicit source
        # disclosure; only patient-facing default projections are constrained.
        default_display = __import__("json").dumps({
            "patient_summary": pathway["patient_summary"],
            "tracks": pathway["tracks"],
            "patient_content": pathway["patient_content"],
        }, ensure_ascii=False)
        self.assertNotIn(social_background, default_display)
        self.assertNotIn("lives with her spouse", default_display.casefold())
        self.assertNotIn("school catering", default_display.casefold())
        patient_facts = [fact for track in pathway["tracks"] for activity in track["activities"]
                         for fact in activity.get("facts", [])]
        self.assertTrue(any(fact["text"] == symptom for fact in patient_facts))
        events = pathway["patient_content"]["events"]
        visible_event_facts = {fact_id for event in events for fact_id in event["fact_ids"]}
        source_only_ids = {fact["fact_id"] for fact in self.service.store._clinical_facts(
            self.service.store.proposal(self.proposal_id)["view"]
        ) if fact["text"] == social_background}
        self.assertTrue(source_only_ids)
        self.assertTrue(source_only_ids.isdisjoint(visible_event_facts))
        source_uses = self.service.store.proposal(self.proposal_id)["view"]["patient_content_candidate"]["patient_content"]["fact_uses"]
        self.assertTrue(any(use["fact_id"] in source_only_ids and "source_only" in use["uses"]
                            for use in source_uses))
        profile_text = __import__("json").dumps(pathway["patient_summary"]["profile_items"], ensure_ascii=False)
        self.assertNotIn("spouse", profile_text.casefold())
        self.assertNotIn("school catering", profile_text.casefold())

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
