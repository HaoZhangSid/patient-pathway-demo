from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from pathway_generator.knowledge_admin import DraftStore, create_knowledge_admin_router
from pathway_generator.patient_explanations import load_patient_explanations
from pathway_generator.app import create_app
from pathway_generator.config import Settings
from pathway_generator.models import BoundFact, SourceEnvelope
from pathway_generator.presentation import add_care_steps
from pathway_generator.projection import build_pathway
from pathway_generator.service import GeneratorService
from pathway_generator.store import Store


ROOT = Path(__file__).resolve().parents[1]
LINKS_PATH = ROOT / "data" / "knowledge" / "catalog-v0.2.json"


class PublishedPatientStore:
    def __init__(self, views):
        self.views = views
        self.calls = []

    def list_patients(self):
        return [{"patient_id": key, "has_published_view": True} for key in self.views] + [
            {"patient_id": "pending-only", "has_published_view": False}]

    def published_view(self, patient_id):
        self.calls.append(patient_id)
        return deepcopy(self.views[patient_id])


class OfflineExtractor:
    async def close(self):
        pass


class KnowledgeAdminTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "drafts.sqlite3"
        self.store = DraftStore(self.database)
        self.patient_catalog = load_patient_explanations()
        self.patient_before = deepcopy(self.patient_catalog)
        self.links = json.loads(LINKS_PATH.read_text(encoding="utf-8"))
        flu_entry = next(row for row in self.patient_catalog["entries"] if row["explanationId"] == "explanation-influenza")
        flu_fact = {"activity_type": "diagnosis", "fact_type": "diagnosis", "status": "confirmed",
                    "activity_name": "Influenza A", "concept_keys": ["influenza"],
                    "is_negated": False, "is_historical": False}
        self.patient_views = {"published-flu": {"patient_id": "published-flu", "patient_name": "Demo patient",
            "tracks": [{"title": "Respiratory care", "activities": [{"id": "flu-step-1", "title": "Doctor diagnosis",
                "activity_type": "diagnosis", "track_id": "respiratory", "facts": [flu_fact],
                "patient_display": {"patient_title": "Doctor's diagnosis"}}]}]}}
        self.patient_store = PublishedPatientStore(self.patient_views)
        self.app = FastAPI()
        self.app.include_router(create_knowledge_admin_router(self.store, self.patient_store), prefix="/api/knowledge/admin")
        self.client = TestClient(self.app)

    def tearDown(self):
        self.temp.cleanup()

    def test_editing_existing_item_stays_draft_and_patient_catalog_is_unchanged(self):
        detail = self.client.get("/api/knowledge/admin/entries/explanation-influenza").json()
        detail["entry"]["body"] = "A fixed draft sentence for this editor test."
        response = self.client.put("/api/knowledge/admin/entries/explanation-influenza", json={
            "base_revision": detail["revision"], "entry": detail["entry"], "sources": detail["sources"]})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["revision"], 1)
        self.assertTrue(self.store.list(query="fixed draft sentence")[0]["dirty"])
        self.assertEqual(load_patient_explanations(), self.patient_before)
        self.assertEqual(json.loads(LINKS_PATH.read_text(encoding="utf-8")), self.links)

    def test_entry_and_source_unknown_metadata_round_trip_and_create_an_id(self):
        response = self.client.post("/api/knowledge/admin/entries", json={
            "kind": "explanation",
            "entry": {"title": "Draft sample", "privateMaintainerField": {"key": "preserve"}},
            "sources": [{"sourceId": "draft-source", "localMaintainerMetadata": {"review": "later"}}]})
        self.assertEqual(response.status_code, 200, response.text)
        detail = response.json()
        self.assertTrue(detail["entry"]["explanationId"].startswith("explanation-"))
        self.assertEqual(detail["entry"]["privateMaintainerField"], {"key": "preserve"})
        self.assertEqual(detail["sources"][0]["localMaintainerMetadata"], {"review": "later"})
        restored = self.client.get("/api/knowledge/admin/entries/" + detail["entry"]["explanationId"]).json()
        self.assertEqual(restored["entry"], detail["entry"])
        self.assertEqual(restored["sources"], detail["sources"])

    def test_stale_editor_revision_is_rejected(self):
        detail = self.client.get("/api/knowledge/admin/entries/explanation-influenza").json()
        first = deepcopy(detail["entry"])
        first["body"] += " First edit."
        saved = self.client.put("/api/knowledge/admin/entries/explanation-influenza", json={
            "base_revision": 0, "entry": first, "sources": detail["sources"]})
        self.assertEqual(saved.status_code, 200)
        second = deepcopy(saved.json()["entry"])
        second["body"] += " Stale edit."
        conflict = self.client.put("/api/knowledge/admin/entries/explanation-influenza", json={
            "base_revision": 0, "entry": second, "sources": detail["sources"]})
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.json()["detail"]["current_revision"], 1)

    def test_preview_reads_only_published_views_and_does_not_write_pathway_store(self):
        before = deepcopy(self.patient_views)
        entry = next(row for row in self.patient_catalog["entries"] if row["explanationId"] == "explanation-influenza")
        source_ids = set(entry["sourceIds"])
        sources = [row for row in self.patient_catalog["sources"] if row["sourceId"] in source_ids]
        response = self.client.post("/api/knowledge/admin/preview", json={
            "kind": "explanation", "entry": entry, "sources": sources})
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result["issues"], [])
        self.assertEqual([row["step"] for row in result["matches"]], ["Doctor's diagnosis"])
        self.assertEqual(result["non_matches"], [])
        self.assertEqual(result["added_matches"], [])
        self.assertEqual(result["removed_matches"], [])
        self.assertEqual(result["before_match_count"], 1)
        self.assertEqual(result["after_match_count"], 1)
        self.assertEqual(result["changes"], [])
        self.assertEqual(self.patient_store.calls, ["published-flu"])
        self.assertEqual(self.patient_views, before)

    def test_preview_compares_draft_to_published_rules_and_lists_non_matches(self):
        entry = next(row for row in self.patient_catalog["entries"] if row["explanationId"] == "explanation-influenza")
        source_ids = set(entry["sourceIds"])
        sources = [row for row in self.patient_catalog["sources"] if row["sourceId"] in source_ids]
        changed = deepcopy(entry)
        changed["body"] = "Updated fixed explanation."
        changed["matching"]["conceptsAny"] = ["mri"]
        response = self.client.post("/api/knowledge/admin/preview", json={
            "kind": "explanation", "entry": changed, "sources": sources})
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()
        self.assertEqual(result["matches"], [])
        self.assertEqual([row["step"] for row in result["non_matches"]], ["Doctor's diagnosis"])
        self.assertEqual([row["step"] for row in result["removed_matches"]], ["Doctor's diagnosis"])
        self.assertEqual(result["added_matches"], [])
        changed_fields = {row["field"] for row in result["changes"]}
        self.assertIn("body", changed_fields)
        self.assertIn("matching", changed_fields)

    def test_concept_endpoint_returns_maintained_keys_and_aliases(self):
        response = self.client.get("/api/knowledge/admin/concepts")
        self.assertEqual(response.status_code, 200, response.text)
        concepts = response.json()["concepts"]
        influenza = next(row for row in concepts if row["key"] == "influenza")
        self.assertEqual(influenza["label"], "Influenza")
        self.assertTrue(influenza["aliases"])
        self.assertTrue(any(row["key"] == "debridement" for row in concepts))

    def test_list_rows_expose_published_time_and_draft_saved_time(self):
        detail = self.client.get("/api/knowledge/admin/entries/explanation-influenza").json()
        rows = self.client.get("/api/knowledge/admin/entries").json()["entries"]
        published_row = next(row for row in rows if row["id"] == "explanation-influenza")
        self.assertTrue(published_row["updated_at"])
        edited = deepcopy(detail["entry"])
        edited["body"] += " Draft change."
        saved = self.client.put("/api/knowledge/admin/entries/explanation-influenza", json={
            "base_revision": detail["revision"], "entry": edited, "sources": detail["sources"]})
        self.assertEqual(saved.status_code, 200, saved.text)
        rows = self.client.get("/api/knowledge/admin/entries").json()["entries"]
        draft_row = next(row for row in rows if row["id"] == "explanation-influenza")
        self.assertTrue(draft_row["updated_at"])

    def test_existing_external_link_round_trips_without_losing_legacy_fields(self):
        entry = self.links["entries"][0]
        detail = self.client.get("/api/knowledge/admin/entries/" + entry["knowledgeId"]).json()
        expected = deepcopy(detail["entry"])
        expected["maintainer_extension"] = {"keep": ["a", "b"]}
        response = self.client.put("/api/knowledge/admin/entries/" + entry["knowledgeId"], json={
            "base_revision": 0, "entry": expected, "sources": detail["sources"]})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["entry"], expected)
        self.assertEqual(response.json()["kind"], "link")

    def test_published_snapshot_updates_patient_catalog_and_saved_pathway_then_retires_and_restores(self):
        patient_id = "snapshot-flu-patient"
        source = SourceEnvelope(
            key="flu-record", identity={"systemId": "demo", "sourcePatientId": "local", "recordId": "flu-1"},
            revisionId="r1", operation="create", organizationId="demo", unitId="clinic",
            authorRole="physician", authoredAt="2026-05-20T10:00:00+03:00", clinicalTime="2026-05-20T10:00:00+03:00",
            sourcePayload={"content": "Influenza A confirmed and sample testing recorded."})
        facts = [
            BoundFact(fact_id="diagnosis", source_key=source.key, source_revision="r1", source_identity=source.identity.token(),
                organization_id="demo", author_role="physician", authored_at=source.authoredAt, clinical_time=source.clinicalTime,
                received_at=source.authoredAt, fact_type="diagnosis", activity_type="diagnosis", activity_name="Influenza A",
                care_track="respiratory", phase="assessment", status="confirmed", text="Influenza A was confirmed.",
                evidence_quotes=["Influenza A confirmed"], concept_keys=["influenza"]),
            BoundFact(fact_id="sample", source_key=source.key, source_revision="r1", source_identity=source.identity.token(),
                organization_id="demo", author_role="physician", authored_at=source.authoredAt, clinical_time=source.clinicalTime,
                received_at=source.authoredAt, fact_type="order", activity_type="test", activity_name="Blood sample",
                care_track="respiratory", phase="investigation", status="ordered", text="A sample test was ordered.",
                evidence_quotes=["sample testing recorded"]),
        ]
        snapshot = self.store.snapshots.current()
        pathway = build_pathway(patient_id, facts, [source], as_of=source.clinicalTime, version=0,
                                knowledge_snapshot=snapshot)
        add_care_steps(pathway, snapshot)
        service_store = Store(":memory:")
        service_store.bind_patients(patient_id, [{"systemId": "demo", "sourcePatientId": "local", "patientId": patient_id}])
        self.assertTrue(service_store.save_view(patient_id, 0, pathway))
        settings = __import__("pathway_generator.config", fromlist=["Settings"]).Settings(
            "https://example.invalid/v1", "", "gpt-6.1-sol", Path(":memory:"))
        service = GeneratorService(settings, service_store, OfflineExtractor())
        app = create_app(settings, service, case_catalog={}, record_trial_catalog={}, knowledge_store=self.store)
        with TestClient(app) as client:
            baseline = client.get("/api/patient-explanations").json()
            self.assertEqual(baseline["snapshotId"], snapshot["snapshot_id"])
            old_explanation = next(row for row in baseline["entries"] if row["explanationId"] == "explanation-influenza")
            old_body = old_explanation["body"]

            detail = client.get("/api/knowledge/admin/entries/explanation-influenza").json()
            edited = deepcopy(detail["entry"])
            edited["body"] = "Published fixed wording for this patient demo."
            saved = client.put("/api/knowledge/admin/entries/explanation-influenza", json={
                "base_revision": detail["revision"], "entry": edited, "sources": detail["sources"]}).json()
            self.assertEqual(client.get("/api/patient-explanations").json()["snapshotId"], baseline["snapshotId"])
            published = client.post("/api/knowledge/admin/entries/explanation-influenza/publish", json={
                "base_revision": saved["revision"], "base_published_revision": saved["base_published_revision"]})
            self.assertEqual(published.status_code, 200, published.text)
            current_catalog = client.get("/api/patient-explanations").json()
            self.assertNotEqual(current_catalog["snapshotId"], baseline["snapshotId"])
            current_explanation = next(row for row in current_catalog["entries"] if row["explanationId"] == "explanation-influenza")
            self.assertEqual(current_explanation["body"], edited["body"])
            historical_catalog = client.get("/api/patient-explanations", params={"snapshot_id": baseline["snapshotId"]}).json()
            historical_explanation = next(row for row in historical_catalog["entries"] if row["explanationId"] == "explanation-influenza")
            self.assertEqual(historical_explanation["body"], old_body)
            self.assertEqual(historical_catalog["snapshotId"], baseline["snapshotId"])
            history = client.get("/api/knowledge/admin/entries/explanation-influenza/history").json()["history"]
            self.assertEqual([row["snapshot_id"] for row in history if row["is_current"]], [current_catalog["snapshotId"]])
            current_pathway = client.get(f"/api/patients/{patient_id}/pathway?audience=patient").json()
            self.assertEqual(current_pathway["summary"]["knowledge_snapshot_id"], current_catalog["snapshotId"])
            flu_activity = next(activity for track in current_pathway["tracks"] for activity in track["activities"]
                                if activity["activity_type"] == "diagnosis")
            self.assertIn("explanation-influenza", flu_activity["explanation_ids"])
            sample_activity = next(activity for track in current_pathway["tracks"] for activity in track["activities"]
                                   if activity["activity_type"] == "test")
            self.assertEqual(sample_activity["knowledge"][0]["catalogVersion"], current_catalog["snapshotId"])

            published_detail = client.get("/api/knowledge/admin/entries/explanation-influenza").json()
            retired = client.post("/api/knowledge/admin/entries/explanation-influenza/retire", json={
                "base_published_revision": published_detail["published_revision"]})
            self.assertEqual(retired.status_code, 200, retired.text)
            retired_catalog = client.get("/api/patient-explanations").json()
            self.assertFalse(any(row["explanationId"] == "explanation-influenza" for row in retired_catalog["entries"]))
            retired_pathway = client.get(f"/api/patients/{patient_id}/pathway?audience=patient").json()
            retired_activity = next(activity for track in retired_pathway["tracks"] for activity in track["activities"]
                                    if activity["activity_type"] == "diagnosis")
            self.assertNotIn("explanation-influenza", retired_activity["explanation_ids"])

            history = client.get("/api/knowledge/admin/entries/explanation-influenza/history").json()["history"]
            active_previous = next(row for row in history if row["status"] == "active" and row["entry"]["body"] == edited["body"])
            retired_detail = client.get("/api/knowledge/admin/entries/explanation-influenza").json()
            restored = client.post("/api/knowledge/admin/entries/explanation-influenza/restore", json={
                "snapshot_id": active_previous["snapshot_id"],
                "base_published_revision": retired_detail["published_revision"]})
            self.assertEqual(restored.status_code, 200, restored.text)
            restored_catalog = client.get("/api/patient-explanations").json()
            restored_explanation = next(row for row in restored_catalog["entries"] if row["explanationId"] == "explanation-influenza")
            self.assertEqual(restored_explanation["body"], edited["body"])
            self.assertNotEqual(restored_catalog["snapshotId"], active_previous["snapshot_id"])
            restored_pathway = client.get(f"/api/patients/{patient_id}/pathway?audience=patient").json()
            self.assertEqual(restored_pathway["summary"]["knowledge_snapshot_id"], restored_catalog["snapshotId"])


if __name__ == "__main__":
    unittest.main()
