from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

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
            "base_revision": detail["revision"], "base_published_revision": detail["base_published_revision"], "entry": detail["entry"], "sources": detail["sources"]})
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

    def test_unlinked_article_draft_keeps_evidence_blocks_and_sources_but_cannot_publish(self):
        identifier = "explanation-influenza"
        detail = self.store.detail(identifier)
        published_before = deepcopy(self.store.snapshots.current())
        unrelated = next(row["explanationId"] for row in self.patient_catalog["entries"] if row["explanationId"] != identifier)
        unrelated_before = deepcopy(self.store.detail(unrelated))
        edited = deepcopy(detail["entry"])
        edited["sourceIds"] = []
        # 保留旧单数字段也不能使显式空数组恢复关联。
        edited["sourceId"] = detail["entry"]["sourceIds"][0]
        sources = deepcopy(detail["sources"])
        sources[0]["maintainer_note"] = {"keep": "Source description is not deleted"}
        saved_response = self.client.put(f"/api/knowledge/admin/entries/{identifier}", json={
            "base_revision": detail["revision"], "base_published_revision": detail["base_published_revision"],
            "entry": edited, "sources": sources})
        self.assertEqual(saved_response.status_code, 200, saved_response.text)
        saved = self.client.get(f"/api/knowledge/admin/entries/{identifier}").json()
        self.assertEqual(saved["entry"], edited)
        self.assertEqual(saved["entry"]["evidence"], detail["entry"]["evidence"])
        self.assertEqual(saved["entry"].get("contentBlocks"), detail["entry"].get("contentBlocks"))
        self.assertEqual(saved["sources"], sources)
        preview = self.client.post("/api/knowledge/admin/preview", json={"kind": "explanation", "entry": edited, "sources": sources})
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertTrue(preview.json()["issues"])
        self.assertEqual(preview.json()["matches"], [])
        publish = self.client.post(f"/api/knowledge/admin/entries/{identifier}/publish", json={
            "base_revision": saved["revision"], "base_published_revision": saved["base_published_revision"]})
        self.assertEqual(publish.status_code, 422, publish.text)
        self.assertEqual(self.store.snapshots.current(), published_before)
        self.assertEqual(self.store.detail(unrelated), unrelated_before)
        self.assertEqual(self.client.get(f"/api/knowledge/admin/entries/{identifier}").json()["entry"], edited)
        self.assertEqual(load_patient_explanations(), self.patient_before)

    def test_unlinked_source_link_can_save_empty_identity_without_using_legacy_url_to_publish(self):
        identifier = self.links["entries"][0]["knowledgeId"]
        detail = self.store.detail(identifier)
        published_before = deepcopy(self.store.snapshots.current())
        edited = deepcopy(detail["entry"])
        edited.update(sourceId="", url="https://example.org/legacy-address", source={"url": "https://example.org/legacy-embedded"})
        response = self.client.put(f"/api/knowledge/admin/entries/{identifier}", json={
            "base_revision": detail["revision"], "base_published_revision": detail["base_published_revision"],
            "entry": edited, "sources": detail["sources"]})
        self.assertEqual(response.status_code, 200, response.text)
        saved = self.client.get(f"/api/knowledge/admin/entries/{identifier}").json()
        self.assertEqual(saved["kind"], "link")
        self.assertEqual(saved["entry"], edited)
        self.assertEqual(saved["sources"], detail["sources"])
        preview = self.client.post("/api/knowledge/admin/preview", json={"kind": "link", "entry": edited, "sources": saved["sources"]})
        self.assertTrue(preview.json()["issues"])
        self.assertEqual(preview.json()["matches"], [])
        publish = self.client.post(f"/api/knowledge/admin/entries/{identifier}/publish", json={
            "base_revision": saved["revision"], "base_published_revision": saved["base_published_revision"]})
        self.assertEqual(publish.status_code, 422, publish.text)
        self.assertEqual(self.store.snapshots.current(), published_before)
        self.assertEqual(json.loads(LINKS_PATH.read_text(encoding="utf-8")), self.links)

    def test_stale_editor_revision_is_rejected(self):
        detail = self.client.get("/api/knowledge/admin/entries/explanation-influenza").json()
        first = deepcopy(detail["entry"])
        first["body"] += " First edit."
        saved = self.client.put("/api/knowledge/admin/entries/explanation-influenza", json={
            "base_revision": 0, "base_published_revision": detail["base_published_revision"], "entry": first, "sources": detail["sources"]})
        self.assertEqual(saved.status_code, 200)
        second = deepcopy(saved.json()["entry"])
        second["body"] += " Stale edit."
        conflict = self.client.put("/api/knowledge/admin/entries/explanation-influenza", json={
            "base_revision": 0, "base_published_revision": detail["base_published_revision"], "entry": second, "sources": detail["sources"]})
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
            "base_revision": detail["revision"], "base_published_revision": detail["base_published_revision"], "entry": edited, "sources": detail["sources"]})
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
            "base_revision": 0, "base_published_revision": detail["base_published_revision"], "entry": expected, "sources": detail["sources"]})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["entry"], expected)
        self.assertEqual(response.json()["kind"], "link")

    def test_new_draft_can_preview_and_publish_without_publishing_draft_status(self):
        base = self.store.detail("explanation-influenza")
        entry = deepcopy(base["entry"])
        entry.update(explanationId="explanation-new-demo", title="New general information", status="draft")
        created = self.client.post("/api/knowledge/admin/entries", json={"kind": "explanation", "entry": entry, "sources": base["sources"]}).json()
        self.assertIsNone(created["published_entry"])
        preview = self.client.post("/api/knowledge/admin/preview", json={"kind": "explanation", "entry": created["entry"], "sources": created["sources"]}).json()
        self.assertEqual(preview["issues"], [])
        self.assertEqual(self.store.detail(entry["explanationId"])["entry"]["status"], "draft")
        published = self.client.post(f'/api/knowledge/admin/entries/{entry["explanationId"]}/publish', json={
            "base_revision": created["revision"], "base_published_revision": created["base_published_revision"]})
        self.assertEqual(published.status_code, 200, published.text)
        detail = self.store.detail(entry["explanationId"])
        self.assertEqual(detail["published_entry"]["status"], "active")
        self.assertEqual(detail["published_sources"], base["sources"])

    def test_publish_consumes_only_confirmed_revision_and_preserves_a_newer_draft(self):
        base = self.store.detail("explanation-influenza")
        chosen = deepcopy(base["entry"])
        chosen["body"] = "The content selected for publication."
        first = self.store.save("explanation-influenza", "explanation", chosen, base["sources"], 0, base["base_published_revision"])
        later = deepcopy(chosen)
        later["body"] = "A newer edit made while publication was running."
        publish = self.store.snapshots.publish

        def publish_and_save(*args, **kwargs):
            self.store.save("explanation-influenza", "explanation", later, base["sources"], first["revision"], first["base_published_revision"])
            return publish(*args, **kwargs)

        with patch.object(self.store.snapshots, "publish", side_effect=publish_and_save):
            self.store.publish("explanation-influenza", first["revision"], first["base_published_revision"])
        current = self.store.detail("explanation-influenza")
        self.assertEqual(current["published_entry"]["body"], chosen["body"])
        self.assertEqual(current["entry"]["body"], later["body"])
        self.assertEqual(current["revision"], first["revision"] + 1)
        self.assertEqual(current["base_published_revision"], current["published_revision"])
        self.store.publish("explanation-influenza", current["revision"], current["base_published_revision"])
        self.assertEqual(self.store.detail("explanation-influenza")["published_entry"]["body"], later["body"])

    def test_new_article_and_new_source_are_published_together_to_patient_catalog(self):
        base = self.store.detail("explanation-influenza")
        entry = deepcopy(base["entry"])
        entry.update(explanationId="explanation-new-source-demo", title="New sourced information", status="draft")
        new_source = deepcopy(base["sources"][0])
        new_source.update(sourceId="source-new-publication-demo", title="New maintained demo source", url="https://example.org/new-demo-source")
        entry["sourceIds"] = [new_source["sourceId"]]
        entry["evidence"] = [{**row, "sourceId": new_source["sourceId"]} for row in entry["evidence"]]
        for block in entry.get("contentBlocks", []):
            block["sourceIds"] = [new_source["sourceId"]]
        settings = Settings("https://example.invalid/v1", "", "gpt-6.1-sol", Path(":memory:"))
        service = GeneratorService(settings, Store(":memory:"), OfflineExtractor())
        app = create_app(settings, service, case_catalog={}, record_trial_catalog={}, knowledge_store=self.store)
        with TestClient(app) as client:
            created = client.post("/api/knowledge/admin/entries", json={"kind": "explanation", "entry": entry, "sources": [new_source]}).json()
            preview = client.post("/api/knowledge/admin/preview", json={"kind": "explanation", "entry": created["entry"], "sources": [new_source]}).json()
            self.assertEqual(preview["issues"], [])
            published = client.post(f'/api/knowledge/admin/entries/{entry["explanationId"]}/publish', json={
                "base_revision": created["revision"], "base_published_revision": created["base_published_revision"]})
            self.assertEqual(published.status_code, 200, published.text)
            catalog_response = client.get("/api/patient-explanations")
            self.assertEqual(catalog_response.status_code, 200, catalog_response.text)
            catalog = catalog_response.json()
            published_entry = next(row for row in catalog["entries"] if row["explanationId"] == entry["explanationId"])
            self.assertEqual(published_entry["sourceIds"], [new_source["sourceId"]])
            published_source = next(row for row in catalog["sources"] if row["sourceId"] == new_source["sourceId"])
            self.assertEqual(published_source["url"], new_source["url"])
            detail = client.get(f'/api/knowledge/admin/entries/{entry["explanationId"]}').json()
            self.assertEqual(detail["published_sources"], [new_source])

    def test_placement_preview_uses_first_only_and_ignores_other_unpublished_drafts(self):
        detail = self.store.detail("explanation-influenza")
        for index in range(4):
            competitor = deepcopy(detail["entry"])
            competitor["explanationId"] = f"explanation-other-draft-{index}"
            competitor["matching"]["priority"] = 0
            self.store.save(competitor["explanationId"], "explanation", competitor, detail["sources"], None)
        tracks = self.patient_views["published-flu"]["tracks"]
        tracks[0]["activities"][0]["clinical_time"] = "2026-05-20T09:00:00+03:00"
        second = deepcopy(tracks[0]["activities"][0])
        second.update(id="flu-step-2", clinical_time="2026-05-20T10:00:00+03:00")
        tracks[0]["activities"].append(second)
        entry = deepcopy(detail["entry"])
        entry["matching"]["placement"] = "first"
        result = self.client.post("/api/knowledge/admin/preview", json={"entry": entry, "sources": detail["sources"]}).json()
        self.assertEqual(result["issues"], [])
        self.assertEqual([row["activity_id"] for row in result["matches"]], ["flu-step-1"])
        self.assertEqual([row["activity_id"] for row in result["non_matches"]], ["flu-step-2"])

    def test_history_collapses_unrelated_publications_but_keeps_restored_occurrences(self):
        initial = self.store.snapshots.current()["snapshot_id"]
        first = self.store.detail("explanation-influenza")
        changed = deepcopy(first["entry"])
        changed["body"] = "A changed published explanation."
        saved = self.store.save("explanation-influenza", "explanation", changed, first["sources"], 0, first["base_published_revision"])
        self.store.publish("explanation-influenza", saved["revision"], saved["base_published_revision"])
        current = self.store.detail("explanation-influenza")
        self.store.restore("explanation-influenza", initial, current["published_revision"])
        other_id = next(row["explanationId"] for row in self.patient_catalog["entries"] if row["explanationId"] != "explanation-influenza")
        other = self.store.detail(other_id)
        self.store.snapshots.publish(other_id, "explanation", other["entry"], other["sources"], other["published_revision"], "Unrelated article publication")
        history = self.client.get("/api/knowledge/admin/entries/explanation-influenza/history").json()["history"]
        self.assertEqual(len(history), 3)
        self.assertEqual([row["is_current"] for row in history], [True, False, False])
        self.assertNotEqual(history[0]["note"], "Unrelated article publication")
        self.assertEqual(history[0]["sources"], first["sources"])

    def test_discard_rejects_stale_revision_and_keeps_published_content(self):
        detail = self.store.detail("explanation-influenza")
        edited = deepcopy(detail["entry"])
        edited["body"] = "An unpublished draft."
        saved = self.store.save("explanation-influenza", "explanation", edited, detail["sources"], 0, detail["base_published_revision"])
        stale = self.client.request("DELETE", "/api/knowledge/admin/entries/explanation-influenza/draft", json={"base_revision": 0})
        self.assertEqual(stale.status_code, 409)
        self.assertEqual(self.store.detail("explanation-influenza")["entry"]["body"], edited["body"])
        discarded = self.client.request("DELETE", "/api/knowledge/admin/entries/explanation-influenza/draft", json={"base_revision": saved["revision"]})
        self.assertEqual(discarded.status_code, 200)
        self.assertEqual(self.store.detail("explanation-influenza")["entry"], detail["entry"])
        self.assertEqual(self.store.detail("explanation-influenza")["published_entry"], detail["entry"])

    def test_new_source_link_lifecycle_has_one_publication_identity(self):
        original = self.store.detail(self.links["entries"][0]["knowledgeId"])
        entry = deepcopy(original["entry"])
        entry.update(knowledgeId="knowledge-new-link-demo", displayTitle="New original-source link", status="draft")
        created = self.client.post("/api/knowledge/admin/entries", json={"kind": "link", "entry": entry, "sources": original["sources"]}).json()
        self.assertEqual(created["status"], "draft")
        result = self.client.post("/api/knowledge/admin/entries/knowledge-new-link-demo/publish", json={
            "base_revision": created["revision"], "base_published_revision": created["base_published_revision"]})
        self.assertEqual(result.status_code, 200, result.text)
        active_snapshot = result.json()["snapshot_id"]
        published = self.store.detail("knowledge-new-link-demo")
        self.assertEqual(published["status"], "active")
        self.assertNotEqual(published["entry"].get("status"), "draft")
        retired = self.client.post("/api/knowledge/admin/entries/knowledge-new-link-demo/retire", json={"base_published_revision": published["published_revision"]})
        self.assertEqual(retired.status_code, 200, retired.text)
        current = self.store.detail("knowledge-new-link-demo")
        self.assertEqual(current["status"], "retired")
        history = self.client.get("/api/knowledge/admin/entries/knowledge-new-link-demo/history").json()["history"]
        self.assertEqual(history[0]["status"], "retired")
        self.assertTrue(history[0]["is_current"])
        restored = self.client.post("/api/knowledge/admin/entries/knowledge-new-link-demo/restore", json={"snapshot_id": active_snapshot, "base_published_revision": current["published_revision"]})
        self.assertEqual(restored.status_code, 200, restored.text)
        self.assertEqual(self.store.detail("knowledge-new-link-demo")["status"], "active")

    def test_old_editor_cannot_recreate_a_draft_after_it_was_discarded(self):
        initial = self.store.detail("explanation-influenza")
        edited = deepcopy(initial["entry"])
        edited["body"] = "Discarded draft content."
        saved = self.store.save("explanation-influenza", "explanation", edited, initial["sources"], initial["revision"], initial["base_published_revision"])
        self.store.discard("explanation-influenza", saved["revision"])
        current = self.store.detail("explanation-influenza")
        self.assertGreater(current["revision"], saved["revision"])
        self.assertFalse(current["dirty"])
        for stale in (initial, saved):
            response = self.client.put("/api/knowledge/admin/entries/explanation-influenza", json={
                "entry": edited, "sources": initial["sources"], "base_revision": stale["revision"], "base_published_revision": initial["base_published_revision"]})
            self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.store.detail("explanation-influenza")["entry"], initial["entry"])

    def test_old_zero_revision_editor_cannot_save_against_new_published_content(self):
        initial = self.store.detail("explanation-influenza")
        replacement = deepcopy(initial["entry"])
        replacement["body"] = "Published by another editor."
        self.store.snapshots.publish("explanation-influenza", "explanation", replacement, initial["sources"], initial["published_revision"])
        stale = self.client.put("/api/knowledge/admin/entries/explanation-influenza", json={
            "entry": initial["entry"], "sources": initial["sources"], "base_revision": 0, "base_published_revision": initial["published_revision"]})
        self.assertEqual(stale.status_code, 409, stale.text)
        self.assertEqual(self.store.detail("explanation-influenza")["entry"]["body"], replacement["body"])
        missing_token = self.client.put("/api/knowledge/admin/entries/explanation-influenza", json={"entry": replacement, "base_revision": 0})
        self.assertEqual(missing_token.status_code, 422)

    def test_placement_preview_lists_caregiver_and_professional_content(self):
        detail = self.store.detail("explanation-influenza")
        entry = deepcopy(detail["entry"])
        entry["audiences"] = ["caregiver", "professional"]
        entry["contentBlocks"] = [{"blockId": "carer-text", "type": "text", "text": "General information for supporters.",
                                   "audiences": ["caregiver", "professional"], "sourceIds": entry["sourceIds"]}]
        result = self.client.post("/api/knowledge/admin/preview", json={"entry": entry, "sources": detail["sources"]}).json()
        self.assertEqual(result["issues"], [])
        self.assertEqual(len(result["matches"]), 1)
        self.assertEqual(set(result["matches"][0]["audiences"]), {"caregiver", "professional"})
        self.assertEqual(result["after_audience_placement_count"], 2)
        self.assertEqual(result["added_matches"][0]["audiences"], ["professional"])
        self.assertEqual(result["removed_matches"][0]["audiences"], ["patient"])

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
                "base_revision": detail["revision"], "base_published_revision": detail["base_published_revision"], "entry": edited, "sources": detail["sources"]}).json()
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
