from copy import deepcopy
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from pathway_generator.knowledge_admin import DraftStore, create_knowledge_admin_router


class KnowledgeSaveReceiptTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.database = Path(self.temp.name) / "knowledge.sqlite3"
        self.store = DraftStore(self.database)
        self.app = FastAPI()
        self.app.include_router(create_knowledge_admin_router(self.store, None), prefix="/knowledge")
        self.client = TestClient(self.app)
        self.identifier = "explanation-influenza"
        self.url = "/knowledge/entries/" + self.identifier
        self.base = self.store.detail(self.identifier)

    def tearDown(self):
        self.temp.cleanup()

    def save_body(self, detail=None, *, operation_id="save-original", text="My locally edited explanation."):
        detail = detail or self.base
        entry = deepcopy(detail["entry"])
        entry["body"] = text
        return {"entry": entry, "sources": deepcopy(detail["sources"]), "base_revision": detail["revision"],
                "base_published_revision": detail["base_published_revision"], "operation_id": operation_id}

    def assert_replay(self, first, replay):
        self.assertFalse(first["save_receipt"]["replayed"])
        self.assertTrue(replay["save_receipt"]["replayed"])
        expected = deepcopy(first)
        expected["save_receipt"]["replayed"] = True
        self.assertEqual(replay, expected)

    def test_create_retry_without_an_id_reuses_one_article_and_survives_store_restart(self):
        body = {"kind": "explanation", "operation_id": "create-once", "entry": {"title": "A new draft"}, "sources": []}
        first = self.client.post("/knowledge/entries", json=body)
        self.assertEqual(first.status_code, 200, first.text)
        reopened = DraftStore(self.database)
        replay = reopened.create_draft(body["kind"], body["entry"], body["sources"], body["operation_id"])
        self.assert_replay(first.json(), replay)
        identifier = first.json()["entry"]["explanationId"]
        self.assertEqual(reopened.detail(identifier)["revision"], 1)
        self.assertEqual(len([row for row in reopened.list() if row["title"] == "A new draft"]), 1)

    def test_update_retry_returns_original_snapshot_even_after_another_editor_saves(self):
        body = self.save_body()
        first = self.client.put(self.url, json=body).json()
        next_body = self.save_body(first, operation_id="other-editor", text="A newer draft by another editor.")
        newer = self.client.put(self.url, json=next_body).json()
        replay = self.client.put(self.url, json=body)
        self.assertEqual(replay.status_code, 200, replay.text)
        self.assert_replay(first, replay.json())
        self.assertEqual(self.client.get(self.url).json()["entry"], newer["entry"])
        self.assertEqual(self.client.get(self.url).json()["revision"], 2)

    def test_retry_after_publication_returns_receipt_without_recreating_a_draft(self):
        body = self.save_body()
        first = self.client.put(self.url, json=body).json()
        self.store.publish(self.identifier, first["revision"], first["base_published_revision"])
        replay = self.client.put(self.url, json=body).json()
        self.assert_replay(first, replay)
        self.assertFalse(self.store.detail(self.identifier)["dirty"])
        self.assertGreater(self.store.detail(self.identifier)["revision"], first["revision"])

    def test_operation_id_cannot_be_reused_for_changed_payload_or_another_endpoint(self):
        body = self.save_body()
        original = self.client.put(self.url, json=body).json()
        variants = [deepcopy(body), deepcopy(body)]
        variants[0]["entry"]["body"] = "Different text"
        variants[1]["sources"] = [{"invalid": True}]
        for changed in variants:
            response = self.client.put(self.url, json=changed)
            self.assertEqual(response.status_code, 409, response.text)
            self.assertEqual(response.json()["detail"]["code"], "save_operation_conflict")
        response = self.client.post("/knowledge/entries", json={
            "operation_id": body["operation_id"], "entry": {"title": "Another article"}, "sources": []})
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["detail"]["code"], "save_operation_conflict")
        self.assertEqual(self.store.detail(self.identifier)["revision"], original["revision"])

    def test_create_operation_id_conflict_does_not_create_another_article(self):
        body = {"operation_id": "create-once", "entry": {"title": "Original title"}, "sources": []}
        first = self.client.post("/knowledge/entries", json=body).json()
        body["entry"]["title"] = "Different title"
        conflict = self.client.post("/knowledge/entries", json=body)
        self.assertEqual(conflict.status_code, 409, conflict.text)
        self.assertEqual(conflict.json()["detail"]["code"], "save_operation_conflict")
        self.assertEqual(self.store.detail(first["entry"]["explanationId"])["entry"]["title"], "Original title")
        self.assertFalse(self.store.list(query="Different title"))

    def test_receipt_write_failure_rolls_back_article_and_revision_together(self):
        body = self.save_body()
        with patch.object(self.store, "_record_save_receipt", side_effect=sqlite3.OperationalError("receipt write interrupted")):
            with self.assertRaises(sqlite3.OperationalError):
                self.client.put(self.url, json=body)
        self.assertEqual(self.store.detail(self.identifier), self.base)
        saved = self.client.put(self.url, json=body)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()["revision"], 1)
        self.assertFalse(saved.json()["save_receipt"]["replayed"])

    def test_failed_validation_or_stale_revision_does_not_consume_operation_id(self):
        body = self.save_body()
        invalid = deepcopy(body)
        invalid["sources"] = [{"title": "No source ID"}]
        self.assertEqual(self.client.put(self.url, json=invalid).status_code, 422)
        stale = deepcopy(body)
        stale["base_revision"] = 14
        conflict = self.client.put(self.url, json=stale)
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.json()["detail"]["code"], "draft_revision_conflict")
        saved = self.client.put(self.url, json=body)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()["revision"], 1)

    def test_save_response_does_not_read_someone_elses_post_commit_latest(self):
        with patch.object(self.store, "get", side_effect=AssertionError("A save must not read latest")), \
             patch.object(self.store, "detail", side_effect=AssertionError("A save must return its own snapshot")):
            saved = self.client.put(self.url, json=self.save_body())
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertEqual(saved.json()["entry"]["body"], "My locally edited explanation.")

    def test_explicit_resolve_checks_both_versions_and_rebases_without_publishing(self):
        first = self.client.put(self.url, json=self.save_body()).json()
        published = deepcopy(self.base["entry"])
        published["body"] = "New published clinical education."
        self.store.snapshots.publish(self.identifier, "explanation", published, self.base["sources"], self.base["published_revision"])
        latest = self.client.get(self.url).json()
        ordinary = self.save_body(latest, operation_id="ordinary-after-publish")
        ordinary["base_published_revision"] = latest["published_revision"]
        rejected = self.client.put(self.url, json=ordinary)
        self.assertEqual(rejected.status_code, 409, rejected.text)
        self.assertEqual(rejected.json()["detail"]["code"], "published_revision_conflict")
        chosen = deepcopy(first["entry"])
        chosen.update(body="The explicitly compared draft.", unknownMetadata={"keep": True})
        source = deepcopy(first["sources"])
        source[0]["maintainer_extension"] = {"keep": [1, 2]}
        body = {"operation_id": "resolve-one", "expected_draft_revision": latest["revision"],
                "expected_published_revision": latest["published_revision"], "entry": chosen, "sources": source}
        resolved = self.client.post(self.url + "/resolve-conflict", json=body)
        self.assertEqual(resolved.status_code, 200, resolved.text)
        result = resolved.json()
        self.assertTrue(result["dirty"])
        self.assertEqual(result["entry"], chosen)
        self.assertEqual(result["sources"], source)
        self.assertEqual(result["base"], published)
        self.assertEqual(result["base_published_revision"], latest["published_revision"])
        self.assertEqual(result["published_entry"], published)
        self.assertEqual(result["published_snapshot_id"], latest["published_snapshot_id"])
        self.assertEqual(self.client.put(self.url, json=self.save_body(result, operation_id="after-resolution")).status_code, 200)
        replay = self.client.post(self.url + "/resolve-conflict", json=body).json()
        self.assert_replay(result, replay)

    def test_resolution_rejects_draft_changed_again_without_mutating_or_consuming_receipt(self):
        first = self.client.put(self.url, json=self.save_body()).json()
        resolve = {"operation_id": "resolve-after-compare", "expected_draft_revision": first["revision"],
                   "expected_published_revision": first["published_revision"], "entry": first["entry"], "sources": first["sources"]}
        newer = self.client.put(self.url, json=self.save_body(first, operation_id="second-editor")).json()
        conflict = self.client.post(self.url + "/resolve-conflict", json=resolve)
        self.assertEqual(conflict.status_code, 409, conflict.text)
        self.assertEqual(conflict.json()["detail"]["code"], "draft_revision_conflict")
        self.assertEqual(conflict.json()["detail"]["current_revision"], newer["revision"])
        self.assertEqual(self.store.detail(self.identifier)["revision"], newer["revision"])
        resolve["expected_draft_revision"] = newer["revision"]
        self.assertEqual(self.client.post(self.url + "/resolve-conflict", json=resolve).status_code, 200)

    def test_resolution_rejects_published_changed_again(self):
        first = self.client.put(self.url, json=self.save_body()).json()
        replacement = deepcopy(self.base["entry"])
        replacement["body"] = "Published while the comparison was open."
        self.store.snapshots.publish(self.identifier, "explanation", replacement, self.base["sources"], self.base["published_revision"])
        response = self.client.post(self.url + "/resolve-conflict", json={
            "operation_id": "resolve-stale-published", "expected_draft_revision": first["revision"],
            "expected_published_revision": first["published_revision"], "entry": first["entry"], "sources": first["sources"]})
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["detail"]["code"], "published_revision_conflict")
        latest = self.store.detail(self.identifier)
        self.assertEqual(latest["revision"], first["revision"])
        self.assertEqual(latest["published_entry"], replacement)
        self.assertEqual(latest["base_published_revision"], first["base_published_revision"])

    def test_removed_unpublished_draft_has_comparable_revision_and_requires_explicit_recreation(self):
        created = self.client.post("/knowledge/entries", json={
            "operation_id": "create-removed", "entry": {"title": "Draft later removed"}, "sources": []}).json()
        identifier = created["entry"]["explanationId"]
        url = "/knowledge/entries/" + identifier
        self.store.discard(identifier, created["revision"])
        missing = self.client.get(url)
        self.assertEqual(missing.status_code, 404)
        state = missing.json()["detail"]
        self.assertTrue(state["draft_missing"])
        self.assertGreater(state["current_revision"], created["revision"])
        self.assertIsNone(state["current_published_revision"])
        for revision in (created["revision"], state["current_revision"]):
            stale = self.client.put(url, json={"operation_id": "stale-" + str(revision), "entry": created["entry"], "sources": [],
                "base_revision": revision, "base_published_revision": created["base_published_revision"]})
            self.assertEqual(stale.status_code, 409, stale.text)
            self.assertEqual(stale.json()["detail"]["current_revision"], state["current_revision"])
        recreated = self.client.post(url + "/resolve-conflict", json={
            "operation_id": "explicit-recreate", "expected_draft_revision": state["current_revision"],
            "expected_published_revision": None, "entry": created["entry"], "sources": []})
        self.assertEqual(recreated.status_code, 200, recreated.text)
        self.assertEqual(recreated.json()["revision"], state["current_revision"] + 1)
        self.assertTrue(recreated.json()["dirty"])
        self.assertIsNone(recreated.json()["published_entry"])

    def test_null_published_revision_is_only_valid_when_no_formal_article_exists(self):
        response = self.client.post(self.url + "/resolve-conflict", json={
            "operation_id": "null-is-not-ignore", "expected_draft_revision": self.base["revision"],
            "expected_published_revision": None, "entry": self.base["entry"], "sources": self.base["sources"]})
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["detail"]["code"], "published_revision_conflict")
        self.assertEqual(self.store.detail(self.identifier), self.base)

    def test_unknown_old_draft_baseline_cannot_silently_adopt_a_current_formal_version(self):
        first = self.client.put(self.url, json=self.save_body()).json()
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("UPDATE knowledge_drafts SET base_published_revision=NULL WHERE knowledge_id=?", (self.identifier,))
        body = self.save_body(first, operation_id="unknown-old-baseline")
        body["base_published_revision"] = first["published_revision"]
        response = self.client.put(self.url, json=body)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["detail"]["code"], "published_revision_conflict")
        latest = self.store.detail(self.identifier)
        self.assertEqual(latest["revision"], first["revision"])
        self.assertIsNone(latest["base_published_revision"])

    def test_get_detail_uses_one_snapshot_even_if_formal_article_changes_during_read(self):
        with closing(sqlite3.connect(self.database)) as db:
            db.execute("PRAGMA journal_mode=WAL")
        replacement = deepcopy(self.base["entry"])
        replacement["body"] = "Another editor published during this read."
        original_item = self.store.snapshots.item
        fired = False

        def publish_during_read(identifier, snapshot=None):
            nonlocal fired
            if not fired:
                fired = True
                self.store.snapshots.publish(self.identifier, "explanation", replacement, self.base["sources"], self.base["published_revision"])
            return original_item(identifier, snapshot)

        with patch.object(self.store.snapshots, "item", side_effect=publish_during_read):
            observed = self.client.get(self.url).json()
        self.assertEqual(observed["entry"], self.base["entry"])
        self.assertEqual(observed["published_entry"], self.base["published_entry"])
        self.assertEqual(observed["published_revision"], self.base["published_revision"])
        self.assertEqual(observed["published_snapshot_id"], self.base["published_snapshot_id"])
        self.assertEqual(self.client.get(self.url).json()["entry"], replacement)

    def test_legacy_clients_remain_supported_and_invalid_operation_ids_are_rejected(self):
        body = self.save_body()
        body.pop("operation_id")
        saved = self.client.put(self.url, json=body)
        self.assertEqual(saved.status_code, 200, saved.text)
        self.assertNotIn("save_receipt", saved.json())
        self.assertEqual(self.client.put(self.url, json=body).status_code, 409)
        for operation_id in ("", "   ", "x" * 201):
            body["operation_id"] = operation_id
            self.assertEqual(self.client.put(self.url, json=body).status_code, 422)


if __name__ == "__main__":
    unittest.main()
