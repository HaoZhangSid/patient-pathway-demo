"""通知详情绑定实际分享的报告版本，不把历史结果当成当前护理。"""
from copy import deepcopy
from pathlib import Path
import json
import unittest

from fastapi.testclient import TestClient

from pathway_generator.app import create_app
from pathway_generator.config import Settings
from pathway_generator.models import SourceEnvelope
from pathway_generator.projection import source_document_metadata
from pathway_generator.service import GeneratorService
from pathway_generator.source_coverage import recover_published_coverage, select_source_coverage, source_ref
from pathway_generator.store import Store


class NoModel:
    async def extract(self, *args, **kwargs):
        raise AssertionError("Reading an approved notification must not call a model")

    async def close(self):
        pass


class NotificationReportApiTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")
        settings = Settings("https://example.invalid/v1", "", "demo", Path(":memory:"))
        self.client = TestClient(create_app(settings, GeneratorService(settings, self.store, NoModel())))
        self.client.__enter__()
        self.store.bind_patients("p", [{"systemId": "lab", "sourcePatientId": "local", "patientId": "p"}])

    def tearDown(self):
        self.client.__exit__(None, None, None)

    def source(self, key="lab-original", revision="original", predecessor=None, operation="create"):
        text = "Marker A is 10. Marker B is 20." if revision == "original" else "Marker A is 10. Marker B is 21."
        source = SourceEnvelope(key=key,
            identity={"systemId": "lab", "sourcePatientId": "local", "recordId": "panel"},
            revisionId=revision, predecessorRevisionId=predecessor, operation=operation,
            organizationId="lab", unitId="laboratory", authorRole="laboratory scientist",
            authoredAt="2026-02-04T12:00:00+02:00", clinicalTime="2026-02-04T11:55:00+02:00",
            sourcePayload={"documentType": "Laboratory report", "content": text})
        self.store.ingest("p", key, "2026-02-04T12:05:00+02:00", [source], preserve_view=True)
        return source

    def publish(self, source, publication):
        facts = [{"fact_id": source.key + "-" + str(index), "fact_type": "result", "activity_type": "test",
            "activity_name": "Marker " + label, "care_track": "general", "phase": "investigation", "status": "final",
            "text": text, "evidence_quotes": [text], "source_key": source.key,
            "source_identity": list(source.identity.token()), "source_revision": source.revisionId,
            "organization_id": source.organizationId, "author_role": source.authorRole,
            "authored_at": source.authoredAt, "clinical_time": source.clinicalTime,
            "received_at": "2026-02-04T12:05:00+02:00"}
            for index, (label, text) in enumerate(zip("AB", source.sourcePayload["content"].split(". ")))]
        view = {"patient_id": "p", "version": self.store.revision("p"), "as_of": "2026-02-04T12:05:00+02:00",
            "tracks": [{"id": "general", "activities": [{"id": "test", "title": "Laboratory report",
                "activity_type": "test", "status": "final", "source_keys": [source.key], "facts": facts}]}],
            "source_documents": source_document_metadata([source], {source.key}),
            "source_state": {"current_keys": [source.key]}}
        with self.store._transaction() as db:
            Store._publish_db(db, "p", publication, view["version"], view, "2026-02-04T12:10:00+02:00")
        return deepcopy(view)

    def test_original_notice_keeps_its_results_after_correction_and_never_marks_read(self):
        self.publish(self.source(), "publication-original")
        notice = self.store.list_notifications("p")[0]
        self.publish(self.source("lab-corrected", "replacement", "original", "correct"), "publication-corrected")
        # A later pending source cannot be borrowed by the original notice.
        pending = self.source("lab-pending", "pending", "replacement", "correct")
        before = self.store.unread_notification_count("p")
        response = self.client.get(f"/api/patients/p/notifications/{notice['notification_id']}/report")
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data["status"], "available")
        self.assertEqual(data["report"]["report_revision"], "original")
        self.assertEqual(data["current"]["relationship"], "newer")
        self.assertEqual(data["current"]["report_revision"], "replacement")
        self.assertEqual(data["current"]["publication_ref"]["publication_id"], "publication-corrected")
        self.assertEqual([row["key"] for row in data["original_records"]], ["lab-original"])
        encoded = json.dumps(data)
        self.assertNotIn(pending.key, encoded)
        self.assertIn("Marker B is 20", encoded)
        self.assertNotIn("patient_discussion", data["report"])
        self.assertNotIn("care_items", data["report"])
        self.assertEqual(self.store.unread_notification_count("p"), before)
        self.assertIsNone(self.store.list_notifications("p")[-1]["read_at"])

    def test_other_patient_and_unknown_notice_cannot_read_an_original(self):
        self.publish(self.source(), "publication-original")
        notice = self.store.list_notifications("p")[0]
        self.assertEqual(self.client.get(f"/api/patients/other/notifications/{notice['notification_id']}/report").status_code, 404)
        self.assertEqual(self.client.get("/api/patients/p/notifications/missing/report").status_code, 404)

    def test_missing_exact_publication_does_not_fall_back_to_current(self):
        self.publish(self.source(), "publication-original")
        notice = self.store.list_notifications("p")[0]
        with self.store._transaction() as db:
            db.execute("DELETE FROM published_view_snapshots WHERE patient_id=? AND proposal_id=?", ("p", "publication-original"))
        response = self.client.get(f"/api/patients/p/notifications/{notice['notification_id']}/report")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["status"], "unavailable")
        self.assertIsNone(response.json()["report"])
        self.assertEqual(response.json()["original_records"], [])

    def withdrawal_data(self, *, without_previous_notification=False):
        old = self.publish(self.source(), "publication-original")
        if without_previous_notification:
            # 模拟新通知规则上线前的已批准报告；报告快照仍准确存在。
            with self.store._transaction() as db:
                db.execute("DELETE FROM patient_notifications WHERE patient_id=?", ("p",))
        control = self.source("lab-withdrawn", "withdrawn", "original", "retract")
        rows = self.store.source_history("p")
        baseline = recover_published_coverage(old, rows)
        chosen = select_source_coverage(source_rows=rows,
            read_results=[{"source_ref": source_ref(control), "outcome": "control", "facts": []}],
            baseline=baseline, processing={"patient_id": "p", "attempt_id": "withdrawal",
                "baseline_publication": baseline.publication_ref, "target_refs": [source_ref(control)]},
            source_revision=self.store.revision("p"))
        self.assertTrue(chosen.complete)
        withdrawn = {"patient_id": "p", "version": self.store.revision("p"), "as_of": chosen.clinical_as_of,
            "tracks": [], "source_documents": {}, "source_state": {"manifest": chosen.manifest}}
        with self.store._transaction() as db:
            Store._publish_db(db, "p", "publication-withdrawn", withdrawn["version"], withdrawn,
                "2026-02-04T12:11:00+02:00")
        items = self.store.list_notifications("p")
        notice = next(item for item in items if json.loads(item["target_identity"]).get("type") == "report-change")
        response = self.client.get(f"/api/patients/p/notifications/{notice['notification_id']}/report")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json(), control

    def test_withdrawal_notice_keeps_previous_result_and_separate_control_evidence(self):
        data, control = self.withdrawal_data()
        self.assertEqual(data["status"], "available")
        self.assertEqual(data["change_kind"], "withdrawn")
        self.assertEqual(data["current"]["relationship"], "withdrawn")
        self.assertEqual(data["report"]["report_revision"], "original")
        self.assertEqual([row["key"] for row in data["original_records"]], ["lab-original"])
        self.assertEqual([row["key"] for row in data["control_records"]], [control.key])

    def test_withdrawal_can_read_a_previously_published_report_without_an_earlier_notice(self):
        data, control = self.withdrawal_data(without_previous_notification=True)
        self.assertEqual(data["status"], "available")
        self.assertEqual(data["report"]["report_revision"], "original")
        self.assertEqual(data["current"]["relationship"], "withdrawn")
        self.assertEqual([row["key"] for row in data["control_records"]], [control.key])


if __name__ == "__main__":
    unittest.main()
