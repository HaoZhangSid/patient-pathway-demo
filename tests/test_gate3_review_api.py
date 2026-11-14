import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from pathway_generator.app import create_app
from pathway_generator.config import Settings
from pathway_generator.service import GeneratorService
from pathway_generator.store import Store
from test_generator_runtime import FakeExtractor, request, source


class Gate3ReviewApiTests(unittest.TestCase):
    def setUp(self):
        settings = Settings("https://example.invalid/v1", "test-private-key", "gpt-6.1-sol", Path(":memory:"))
        self.service = GeneratorService(settings, Store(":memory:"), FakeExtractor())
        self.client = TestClient(create_app(settings, self.service))
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)

    def wait_job(self, job_id):
        for _ in range(100):
            result = self.client.get("/api/jobs/" + job_id).json()
            if result["status"] in {"completed", "failed"}:
                self.assertEqual(result["status"], "completed", result)
                return result
        self.fail("Task did not complete")

    def ingest(self, records, delivery="gate3-delivery"):
        body = request(records, delivery=delivery).model_dump()
        response = self.client.post("/api/ingest", json=body)
        self.assertEqual(response.status_code, 202)
        return self.wait_job(response.json()["job_id"])

    def test_first_arrival_stays_hidden_until_confirmation(self):
        self.ingest([source()])
        patient = self.client.get("/api/patients/p/pathway").json()
        self.assertEqual(patient["status"], "awaiting_review")
        self.assertEqual(patient["tracks"], [])
        self.assertEqual(self.client.get("/api/patients/p/published-sources").json()["sources"], [])
        review = self.client.get("/api/patients/p/review").json()
        self.assertEqual(review["status"], "pending")
        proposal_id = review["proposal"]["proposal_id"]
        self.assertIsNone(review["current"])
        result = self.client.post("/api/patients/p/review/confirm", json={"proposal_id": proposal_id, "reviewer": "demo-clinician"})
        self.assertEqual(result.status_code, 200, result.text)
        published = self.client.get("/api/patients/p/pathway").json()
        self.assertEqual(published["status"], "ready")
        self.assertFalse(published["review_pending"])
        self.assertEqual(self.client.get("/api/patients/p/review").json()["status"], "none")
        published_sources = self.client.get("/api/patients/p/published-sources").json()["sources"]
        self.assertIn("report", {item["key"] for item in published_sources})

    def test_pending_sources_are_not_returned_to_patient_view(self):
        self.ingest([source()], "initial")
        first_proposal = self.client.get("/api/patients/p/review").json()["proposal"]["proposal_id"]
        self.client.post("/api/patients/p/review/confirm", json={"proposal_id": first_proposal})

        amended = source("amended", "opaque-next", "r1", "correct", "MRI performed. Amended: finding uncertain.")
        self.ingest([amended], "correction")

        all_sources = self.client.get("/api/patients/p/sources").json()["sources"]
        patient_sources = self.client.get("/api/patients/p/published-sources").json()["sources"]
        self.assertIn("amended", {item["key"] for item in all_sources})
        self.assertNotIn("amended", {item["key"] for item in patient_sources})
        self.assertIn("report", {item["key"] for item in patient_sources})

    def test_new_proposal_does_not_replace_published_view_and_rejection_keeps_it(self):
        self.ingest([source()], "initial")
        first_review = self.client.get("/api/patients/p/review").json()
        first_id = first_review["proposal"]["proposal_id"]
        self.client.post("/api/patients/p/review/confirm", json={"proposal_id": first_id})
        before = self.client.get("/api/patients/p/pathway").json()

        amended = source("amended", "opaque-next", "r1", "correct", "MRI performed. Amended: finding uncertain.")
        self.ingest([amended], "correction")
        still_before = self.client.get("/api/patients/p/pathway").json()
        self.assertEqual(still_before["version"], before["version"])
        self.assertTrue(still_before["review_pending"])
        pending = self.client.get("/api/patients/p/review").json()
        self.assertEqual(pending["status"], "pending")
        reject = self.client.post("/api/patients/p/review/reject", json={"proposal_id": pending["proposal"]["proposal_id"], "note": "Needs source clarification"})
        self.assertEqual(reject.status_code, 200, reject.text)
        after = self.client.get("/api/patients/p/pathway").json()
        self.assertEqual(after["version"], before["version"])
        self.assertFalse(after["review_pending"])

    def test_confirm_publishes_only_current_proposal(self):
        self.ingest([source()], "initial")
        first = self.client.get("/api/patients/p/review").json()["proposal"]["proposal_id"]
        self.client.post("/api/patients/p/review/confirm", json={"proposal_id": first})
        amended = source("amended", "opaque-next", "r1", "correct", "MRI performed. Amended: finding uncertain.")
        self.ingest([amended], "correction")
        proposal = self.client.get("/api/patients/p/review").json()["proposal"]["proposal_id"]
        result = self.client.post("/api/patients/p/review/confirm", json={"proposal_id": proposal})
        self.assertEqual(result.status_code, 200, result.text)
        current = self.client.get("/api/patients/p/pathway").json()
        self.assertEqual(current["version"], 2)
        self.assertFalse(current["review_pending"])
        history = self.client.get("/api/patients/p/review/history").json()
        self.assertEqual([item["status"] for item in history["proposals"]], ["approved", "approved"])
        self.assertEqual(len(history["published_versions"]), 2)

    def test_review_edit_is_limited_and_audited(self):
        self.ingest([source()])
        review = self.client.get("/api/patients/p/review").json()
        proposed = review["proposed"]
        activity = proposed["tracks"][0]["activities"][0]
        original_text = proposed["next_actions"][0]["text"] if proposed["next_actions"] else None
        response = self.client.post("/api/patients/p/review/edit", json={
            "proposal_id": review["proposal"]["proposal_id"],
            "activity_id": activity["id"], "field": "title", "value": "Patient-friendly title",
            "note": "Clarified for the patient", "reviewer": "reviewer-1",
        })
        self.assertEqual(response.status_code, 200, response.text)
        edited = response.json()["review"]["proposed"]["tracks"][0]["activities"][0]
        self.assertEqual(edited["title"], "Patient-friendly title")
        self.assertEqual(edited["facts"], activity["facts"])
        if original_text is not None:
            self.assertEqual(response.json()["review"]["proposed"]["next_actions"][0]["text"], original_text)
        self.assertEqual(self.client.get("/api/patients/p/pathway").json()["status"], "awaiting_review")
        audit = self.client.get("/api/patients/p/review/history").json()["edits"]
        self.assertEqual(len(audit), 1)
        self.assertEqual(audit[0]["note"], "Clarified for the patient")
        self.assertTrue(audit[0]["source_quote"])
        rejected = self.client.post("/api/patients/p/review/edit", json={
            "proposal_id": review["proposal"]["proposal_id"], "activity_id": activity["id"],
            "field": "status", "value": "completed",
        })
        self.assertEqual(rejected.status_code, 422)


if __name__ == "__main__":
    unittest.main()
