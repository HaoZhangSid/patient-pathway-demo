from pathlib import Path
import unittest
from unittest.mock import patch

from pathway_generator.config import Settings
from pathway_generator.models import Extraction, Fact, IngestRequest, SourceEnvelope
from pathway_generator.service import GeneratorService
from pathway_generator.store import Store


def source(key, revision, predecessor, content, operation="create"):
    return SourceEnvelope(
        key=key,
        identity={"systemId": "hospital", "sourcePatientId": "local", "recordId": "appointment"},
        revisionId=revision,
        predecessorRevisionId=predecessor,
        operation=operation,
        organizationId="hospital",
        unitId="clinic",
        authorRole="registered nurse",
        authoredAt="2026-05-01T10:00:00+03:00",
        clinicalTime="2026-05-01T09:00:00+03:00",
        sourcePayload={"content": content},
    )


class FakeExtractor:
    async def extract(self, src, patient_id=None):
        moved = "11:00" in src.sourcePayload["content"]
        return Extraction(
            document_kind="Appointment",
            title="Nurse follow-up call",
            facts=[Fact(
                fact_type="appointment", activity_type="contact", activity_name="Nurse follow-up call",
                care_track="respiratory", phase="recovery", status="booked",
                text=src.sourcePayload["content"], evidence_quotes=[src.sourcePayload["content"]],
                scheduled_start="2026-05-01T11:00:00+03:00" if moved else "2026-05-01T10:00:00+03:00",
                patient_action=True, explicit_id="follow-up-call-1",
            )],
        ), {"mode": "test", "cache_hit": False}

    async def close(self):
        return None


def request(record, delivery):
    return IngestRequest(
        patient_id="p",
        delivery_id=delivery,
        received_at="2026-05-01T10:30:00+03:00" if delivery == "first" else "2026-05-01T11:30:00+03:00",
        records=[record],
        patient_bindings=[{"systemId": "hospital", "sourcePatientId": "local", "patientId": "p"}],
    )


class UpdateDetailsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        snapshot = {"snapshot_id": "offline-update-test", "links": {"entries": [], "sources": []},
                    "explanations": {"entries": [], "sources": []}}
        self.snapshot_patch = patch("pathway_generator.service.load_published_knowledge_snapshot", return_value=snapshot)
        self.snapshot_patch.start()
        self.addCleanup(self.snapshot_patch.stop)

    async def test_updated_appointment_contains_source_backed_before_and_after(self):
        store = Store(":memory:")
        service = GeneratorService(
            Settings("https://example.invalid/v1", "test-key", "gpt-6.1-sol", Path(":memory:")),
            store,
            FakeExtractor(),
        )
        try:
            first = source("booking-original", "r1", None, "Appointment booked for 10:00.")
            await service.ingest(request(first, "first"))
            moved = source("booking-moved", "r2", "r1", "Appointment moved to 11:00.", operation="reschedule")
            result = await service.ingest(request(moved, "second"))
            details = result["pathway"]["last_update"]["change_details"]
            updated = next(item for item in details if item["type"] == "updated")
            self.assertTrue(updated["previous"]["has_appointment_fact"])
            self.assertTrue(updated["current"]["has_appointment_fact"])
            self.assertEqual(updated["previous"]["planned_start"], "2026-05-01T10:00:00+03:00")
            self.assertEqual(updated["current"]["planned_start"], "2026-05-01T11:00:00+03:00")
            self.assertEqual(updated["previous"]["status"], "booked")
            self.assertEqual(updated["current"]["status"], "booked")
        finally:
            await service.close()

    async def test_two_pending_deliveries_publish_all_first_seen_sources_against_published_view(self):
        class ScriptedExtractor(FakeExtractor):
            async def extract(self, src, patient_id=None):
                return Extraction(document_kind="Test source", title=src.key,
                                  facts=[Fact(**f) for f in src.sourcePayload["facts"]]), {"mode": "test"}

        store = Store(":memory:")
        service = GeneratorService(Settings("https://example.invalid/v1", "offline", "offline", Path(":memory:")),
                                   store, ScriptedExtractor())
        def record(key, **fact):
            item = source(key, "original", None, "")
            item.identity.recordId = key
            item.sourcePayload = {"facts": [{"fact_type": "instruction", "activity_type": "care", "activity_name": key,
                "care_track": "general", "phase": "recovery", "status": "active", "text": key,
                "evidence_quotes": [key], **fact}]}
            return item
        try:
            base = record("published-care", text="Keep the recorded wound dressing dry.")
            initial = await service.ingest(request(base, "first"), review=True)
            store.decide_proposal("p", initial["proposal"]["proposal_id"], "approved")
            published_before = store.published_view("p")
            instruction = record("new-instruction", text="Bring your medicine list to the review.", patient_action=True)
            first_pending = await service.ingest(request(instruction, "second"), review=True)
            message = record("sent-message", fact_type="communication", activity_type="contact", status="completed",
                             text="A secure message was sent to the patient.")
            second_pending = await service.ingest(request(message, "third"), review=True)
            candidate = second_pending["pathway"]
            patient_delta = candidate["last_update"]["patient_delta"]
            self.assertEqual(patient_delta["baseline_version"], published_before["version"])
            self.assertEqual(patient_delta["source_keys"], ["new-instruction", "sent-message"])
            # 2026-11-16 起待审内容不是基线：这次待审同样列出全部尚未发布的来源和变化，与患者看到的差异一致。
            self.assertEqual(candidate["last_update"]["source_keys"], ["new-instruction", "sent-message"])
            first_activity = next(a["id"] for t in first_pending["pathway"]["tracks"] for a in t["activities"]
                                  if "new-instruction" in a["source_keys"])
            self.assertIn(first_activity, candidate["changes"]["added"])
            self.assertIn(first_activity, patient_delta["changes"]["added"])
            self.assertEqual(store.published_view("p"), published_before)
            updates = candidate["patient_summary"]["updates"]
            self.assertEqual({key for u in updates for key in u["source_keys"]}, {"new-instruction", "sent-message"})
            self.assertTrue(any("Bring your medicine list" in u["patient_text"] for u in updates))
            store.decide_proposal("p", second_pending["proposal"]["proposal_id"], "approved")
            self.assertEqual(store.published_view("p")["patient_summary"]["updates"], updates)
            again = await service.ingest(request(message, "fourth"), review=True)
            self.assertTrue(again["receipt"]["no_op"])
            # 2026-11-16 起重复投递不返回新路径；已发布的版本和更新说明保持不变。
            self.assertIsNone(again["pathway"])
            self.assertEqual(store.published_view("p")["version"], candidate["version"])
            self.assertEqual(store.published_view("p")["patient_summary"]["updates"], updates)
        finally:
            await service.close()

    async def test_initial_historical_import_remains_history_after_a_second_pending_incremental_delivery(self):
        class ScriptedExtractor(FakeExtractor):
            async def extract(self, src, patient_id=None):
                is_message = src.key == "new-message"
                return Extraction(document_kind="Source record", title=src.key, facts=[Fact(
                    fact_type="communication" if is_message else "instruction",
                    activity_type="contact" if is_message else "care", activity_name="Message" if is_message else "Recorded care",
                    care_track="general", phase="recovery", status="completed" if is_message else "active",
                    text=src.sourcePayload["content"], evidence_quotes=[src.sourcePayload["content"]],
                )]), {"mode": "test"}
        store = Store(":memory:")
        service = GeneratorService(Settings("https://example.invalid/v1", "offline", "offline", Path(":memory:")),
                                   store, ScriptedExtractor())
        try:
            old = source("historical-original", "old", None, "The earlier recorded advice.")
            corrected = source("historical-correction", "corrected", "old", "The corrected historical advice.", "correct")
            corrected.sourcePayload["correctionReason"] = "The earlier transcription was incorrect."
            old.authoredAt = old.clinicalTime = "2024-05-01T09:00:00+03:00"
            corrected.authoredAt = corrected.clinicalTime = "2024-05-02T09:00:00+03:00"
            history_request = request(old, "history")
            history_request.records = [old, corrected]
            history_request.mode = "historical_import"
            initial = await service.ingest(history_request, review=True)
            self.assertEqual(initial["pathway"]["patient_summary"]["updates"], [])
            message = source("new-message", "original", None, "A secure message was sent to the patient.")
            message.identity.recordId = "new-message"
            final = await service.ingest(request(message, "incremental"), review=True)
            delta = final["pathway"]["last_update"]["patient_delta"]
            self.assertIsNone(delta["baseline_version"])
            modes = {doc["key"]: doc["mode"] for doc in delta["documents"]}
            self.assertEqual(modes["historical-correction"], "historical_import")
            self.assertEqual(modes["new-message"], "incremental")
            updates = final["pathway"]["patient_summary"]["updates"]
            self.assertEqual(len(updates), 1)
            self.assertEqual(updates[0]["kind"], "message")
            self.assertEqual(updates[0]["source_keys"], ["new-message"])
            self.assertIsNone(store.published_view("p"))
        finally:
            await service.close()


if __name__ == "__main__":
    unittest.main()
