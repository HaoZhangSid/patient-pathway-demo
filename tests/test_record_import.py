"""Meaningful import boundaries; model extraction is exercised elsewhere."""
from copy import deepcopy
from pathlib import Path
import json
import unittest

from fastapi.testclient import TestClient

from pathway_generator.app import create_app
from pathway_generator.config import Settings
from pathway_generator.extraction import source_material
from pathway_generator.importing import RecordImport, load_record_trials, prepare_import
from pathway_generator.models import Extraction, Fact
from pathway_generator.service import GeneratorService
from pathway_generator.store import Store


PATIENT = "import-" + "a" * 32
NOW = "2026-11-12T08:00:00+02:00"


class SourceExtractor:
    def __init__(self):
        self.calls = []

    async def extract(self, source, patient_id):
        self.calls.append(source.key)
        text = source.sourcePayload.get("content") or json.dumps(source.sourcePayload)
        return Extraction(document_kind="source", title="Recorded information", facts=[Fact(
            fact_type="communication", activity_type="communication", activity_name="Recorded information",
            care_track="general", phase="other", status="completed", text=text, evidence_quotes=[text],
        )]), {"mode": "test", "model_calls": 0}

    async def close(self):
        pass


class ImportBoundaryTests(unittest.TestCase):
    def test_missing_record_date_does_not_use_an_appointment_date(self):
        with self.assertRaisesRegex(ValueError, "Record date is not provided"):
            prepare_import(RecordImport(content="Appointment booked for 2026-11-16 at 10:00."), PATIENT, received_at=NOW)

    def test_explicit_record_date_preserves_precision_and_original_text(self):
        text = "Record date: 2026-11-02\nAppointment booked for 2026-11-16 at 10:00."
        request = prepare_import(RecordImport(content=text), PATIENT, received_at=NOW)
        source = request.records[0]
        self.assertEqual(source.clinicalTime, "2026-11-02")
        self.assertEqual(source.authoredAt, NOW)
        self.assertEqual(source.sourcePayload["content"], text)
        self.assertEqual(request.history_completeness, "latest_only")
        self.assertNotIn("2026-11-12", source.clinicalTime)

    def test_plain_retry_reuses_original_envelope_instead_of_creating_time_conflict(self):
        body = RecordImport(content="Keep the dressing dry.", record_date="2026-11-02")
        first = prepare_import(body, PATIENT, received_at=NOW)
        previous = [first.records[0].model_dump()]
        second = prepare_import(body, PATIENT, previous_sources=previous, received_at="2026-11-13T08:00:00+02:00")
        self.assertEqual(first.records[0], second.records[0])

    def test_correction_identity_and_predecessor_survive_namespaced_import(self):
        original = load_record_trials()["hearing"].records[-1].model_dump(mode="json")
        before = deepcopy(original)
        request = prepare_import(RecordImport(content=json.dumps(original)), PATIENT, received_at=NOW)
        result = request.records[0]
        self.assertEqual(result.operation, "reschedule")
        self.assertEqual(result.revisionId, "r2")
        self.assertEqual(result.predecessorRevisionId, "r1")
        self.assertEqual(result.identity.recordId, original["identity"]["recordId"])
        self.assertEqual(result.identity.systemId, f"record-import:{PATIENT}:engineering-probe")
        self.assertEqual(result.sourcePayload, original["sourcePayload"])
        self.assertEqual(original, before)

    def test_derived_answers_and_unsupported_files_are_rejected(self):
        for payload in ({"patientView": {}}, {"records": [{"facts": []}]}, {"expectedPathway": {}}):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                prepare_import(RecordImport(content=json.dumps(payload), record_date="2026-11-02"), PATIENT, received_at=NOW)
        with self.assertRaisesRegex(ValueError, "PDF"):
            prepare_import(RecordImport(content="Not a real PDF", filename="note.pdf", record_date="2026-11-02"), PATIENT, received_at=NOW)

    def test_more_than_one_patient_in_one_source_system_is_rejected(self):
        sources = [source.model_dump(mode="json") for source in load_record_trials()["hearing"].records[:2]]
        sources[1]["identity"]["sourcePatientId"] = "another-patient"
        with self.assertRaisesRegex(ValueError, "more than one patient"):
            prepare_import(RecordImport(content=json.dumps(sources)), PATIENT, received_at=NOW)

    def test_trial_source_material_matches_the_prior_live_model_probe(self):
        from scripts.probe_generic_model import records
        actual = load_record_trials()["hearing"].records
        self.assertEqual([source.model_dump() for source in actual], [source.model_dump() for source in records()])
        self.assertEqual([source_material(source) for source in actual], [source_material(source) for source in records()])


class ImportApiTests(unittest.TestCase):
    def setUp(self):
        self.settings = Settings("https://example.invalid/v1", "", "gpt-6.1-sol", Path(":memory:"))
        self.extractor = SourceExtractor()
        self.service = GeneratorService(self.settings, Store(":memory:"), self.extractor)
        self.client = TestClient(create_app(self.settings, self.service))
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)

    def wait(self, response):
        self.assertEqual(response.status_code, 202, response.text)
        for _ in range(100):
            job = self.client.get("/api/jobs/" + response.json()["job_id"]).json()
            if job["status"] in {"failed", "completed"}:
                self.assertEqual(job["status"], "completed", job)
                return job
        self.fail("Import task did not complete")

    def confirm(self, patient):
        review = self.client.get(f"/api/patients/{patient}/review").json()
        response = self.client.post(f"/api/patients/{patient}/review/confirm", json={"proposal_id": review["proposal"]["proposal_id"]})
        self.assertEqual(response.status_code, 200, response.text)

    def test_trial_is_separate_from_active_cases_and_receives_one_at_a_time(self):
        cases = self.client.get("/api/cases").json()["cases"]
        self.assertEqual({case["id"] for case in cases}, {"influenza", "type1-diabetes"})
        trial = self.client.get("/api/record-trials").json()["trials"][0]
        patient = trial["patient_id"]
        self.wait(self.client.post("/api/record-trials/hearing/advance"))
        self.assertEqual(len(self.service.store.source_history(patient)), 1)
        self.assertEqual(self.client.get(f"/api/patients/{patient}/pathway").json()["status"], "awaiting_review")
        # A second click must not quietly overwrite the clinician's candidate.
        self.assertEqual(self.client.post("/api/record-trials/hearing/advance").status_code, 409)
        self.assertEqual(self.client.post("/api/record-trials/hearing/import").status_code, 409)
        self.confirm(patient)
        for expected in range(2, 5):
            self.wait(self.client.post("/api/record-trials/hearing/advance"))
            still_published = self.client.get(f"/api/patients/{patient}/pathway").json()
            self.assertEqual(still_published["version"], expected - 1)
            self.confirm(patient)
        self.assertEqual(self.client.get("/api/record-trials").json()["trials"][0]["progress"], {"completed": 4, "total": 4})
        self.assertEqual(self.client.get(f"/api/patients/{patient}/pathway").json()["patient_name"], trial["name"])
        self.assertEqual(self.service.store.source_history("syn-patient-flu-001"), [])
        self.assertEqual(self.service.store.source_history("syn-patient-t1d-foot-001"), [])

    def test_import_creates_a_separate_named_patient_and_requires_confirmation(self):
        response = self.client.post("/api/record-import", json={"content": "Keep the dressing dry.", "record_date": "2026-11-02", "patient_name": "New record"})
        self.wait(response)
        patient = response.json()["patient_id"]
        self.assertTrue(patient.startswith("import-"))
        self.assertEqual(self.client.get(f"/api/patients/{patient}/pathway").json()["status"], "awaiting_review")
        self.assertEqual(self.client.get("/api/record-imports").json()["imports"][0]["name"], "New record")
        pending_second = self.client.post("/api/record-import", json={"patient_id": patient, "content": "Another note.", "record_date": "2026-11-03"})
        self.assertEqual(pending_second.status_code, 409)
        self.confirm(patient)
        self.assertEqual(self.client.get(f"/api/patients/{patient}/pathway").json()["patient_name"], "New record")
        self.wait(self.client.post("/api/record-import", json={"patient_id": patient, "content": "A second source note.", "record_date": "2026-11-03"}))
        self.assertEqual(len(self.service.store.source_history(patient)), 2)
        self.assertEqual(self.client.get(f"/api/patients/{patient}/pathway").json()["version"], 1)

    def test_import_cannot_target_or_reset_active_demo_patients(self):
        for patient in ("syn-patient-flu-001", "trial-hearing-001", "arbitrary-patient"):
            body = {"patient_id": patient, "content": "A note.", "record_date": "2026-11-02"}
            self.assertEqual(self.client.post("/api/record-import", json=body).status_code, 422)
            self.assertEqual(self.client.post(f"/api/record-imports/{patient}/reset").status_code, 422)
        self.assertEqual(self.extractor.calls, [])

    def test_invalid_date_and_derived_payload_never_create_patient(self):
        for body in ({"content": "Appointment 2026-11-16."}, {"content": '{"facts":[]}', "record_date": "2026-11-02"}):
            self.assertEqual(self.client.post("/api/record-import", json=body).status_code, 422)
        self.assertEqual(self.service.store.list_patients(), [])
        self.assertEqual(self.extractor.calls, [])


if __name__ == "__main__":
    unittest.main()
