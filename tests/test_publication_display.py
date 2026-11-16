"""患者展示复用的内容失效、审核边界、独立副本和并发反例。"""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from threading import Barrier, Event
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from pathway_generator import source_coverage
from pathway_generator.app import create_app
from pathway_generator.config import Settings
from pathway_generator.knowledge_admin import DraftStore
from pathway_generator.publication_display import PublishedDisplayCache, display_input_key
from pathway_generator.service import GeneratorService
from pathway_generator.store import Store
from test_generator_runtime import FakeExtractor, request, source
from test_source_coverage import fact, row, view


class PublishedDisplayTests(unittest.TestCase):
    def setUp(self):
        record = row("original")
        self.inputs = dict(patient_id="p", view=view([record], [fact(record)]),
            publication_ref={"publication_id": "published"}, sources=[record],
            knowledge={"snapshot_id": "same", "content": "Current explanation"}, edits=[],
            projection_version="projection", presentation_version="display")

    def key(self, **changes):
        return display_input_key(**(self.inputs | changes))

    def test_all_content_and_rule_inputs_invalidate_even_at_same_version(self):
        original = self.key()
        for field, value in (
            ("patient_id", "other"), ("publication_ref", {"publication_id": "other"}),
            ("knowledge", {"snapshot_id": "same", "content": "Changed explanation"}),
            ("edits", [{"new_title": "Approved edit"}]),
            ("projection_version", "new"), ("presentation_version", "new"),
            ("rule_versions", ("new-result-rules",)),
        ):
            with self.subTest(field=field):
                self.assertNotEqual(original, self.key(**{field: value}))
        changed = deepcopy(self.inputs["view"])
        changed["tracks"][0]["activities"][0]["facts"][0]["text"] = "Changed source fact"
        self.assertNotEqual(original, self.key(view=changed))
        for field in ("sourcePayload", "links", "authorRole", "received_at"):
            changed = deepcopy(self.inputs["sources"])
            changed[0][field] = {"content": "Changed original"} if field == "sourcePayload" else "changed"
            self.assertNotEqual(original, self.key(sources=changed))
        with patch.object(source_coverage, "VERSION", "changed-rule"):
            self.assertNotEqual(original, self.key())

    def test_hit_returns_independent_content_and_does_not_rebuild(self):
        cache, calls = PublishedDisplayCache(), []
        def build():
            calls.append(1)
            return {"tracks": [{"name": "Approved current care"}]}, True
        first = cache.read(self.key(), build)
        first["tracks"][0]["name"] = "Caller changed it"
        second = cache.read(self.key(), build)
        self.assertEqual(second["tracks"][0]["name"], "Approved current care")
        self.assertEqual(calls, [1])

    def test_incomplete_results_errors_and_oversize_are_not_cached(self):
        for complete, limit in ((False, 1000), (True, 1)):
            cache, calls = PublishedDisplayCache(max_bytes=limit), []
            def build():
                calls.append(1)
                return {"care": "Published information"}, complete
            for _ in range(2):
                cache.read(self.key(), build)
            self.assertEqual(len(calls), 2)
        cache = PublishedDisplayCache()
        with self.assertRaisesRegex(RuntimeError, "interrupted"):
            cache.read(self.key(), lambda: (_ for _ in ()).throw(RuntimeError("interrupted")))
        self.assertEqual(cache.read(self.key(), lambda: ({"care": "Retry succeeded"}, True)),
                         {"care": "Retry succeeded"})

    def test_lru_is_bounded(self):
        cache, calls = PublishedDisplayCache(max_entries=1), []
        def build():
            calls.append(1)
            return {"care": "Current"}, True
        for key in ("one", "two", "one"):
            cache.read(key, build)
        self.assertEqual(len(calls), 3)
        self.assertEqual(len(cache._entries), 1)

    def test_concurrent_same_input_builds_once_without_sharing_mutable_output(self):
        cache = PublishedDisplayCache()
        barrier, entered, release, calls = Barrier(3), Event(), Event(), []
        def build():
            calls.append(1)
            entered.set()
            self.assertTrue(release.wait(5))
            return {"care": ["Approved"]}, True
        def read():
            barrier.wait(5)
            return cache.read(self.key(), build)
        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.submit(read), pool.submit(read)
            barrier.wait(5)
            self.assertTrue(entered.wait(5))
            release.set()
            a, b = first.result(5), second.result(5)
        self.assertEqual(calls, [1])
        a["care"].clear()
        self.assertEqual(b["care"], ["Approved"])


class PublishedDisplayApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="pathway-display-test-")
        self.addCleanup(self.temp.cleanup)
        settings = Settings("", "", "gpt-6.1-sol", Path(":memory:"))
        self.service = GeneratorService(settings, Store(":memory:"), FakeExtractor())
        first = asyncio.run(self.service.ingest(request([source()]), review=True))
        self.service.store.decide_proposal("p", first["proposal"]["proposal_id"], "approved")
        self.client = TestClient(create_app(settings, self.service,
            knowledge_store=DraftStore(Path(self.temp.name) / "knowledge.sqlite3")))
        self.addCleanup(self.client.close)
        self.addCleanup(lambda: asyncio.run(self.service.close()))

    def test_patient_trimming_cannot_pollute_clinician_cache_and_status_stays_live(self):
        first = self.client.get("/api/patients/p/pathway?audience=patient").json()
        with patch.object(self.service.publication_reads, "read", side_effect=AssertionError("Cache hit must not recover history")):
            clinician = self.client.get("/api/patients/p/pathway?audience=clinician").json()
            again = self.client.get("/api/patients/p/pathway?audience=patient").json()
        self.assertEqual(again, first)
        self.assertIn("generation", clinician)
        self.assertNotIn("generation", first)
        candidate = self.service.store.published_view("p")
        candidate["source_state"].pop("publication_base", None)
        with self.service.store._transaction() as db:
            proposal_id = self.service.store._save_proposal_db(db, "p", first["version"], candidate)
        with patch.object(self.service.publication_reads, "read", side_effect=AssertionError("Pending status does not change published content")):
            pending = self.client.get("/api/patients/p/pathway?audience=patient").json()
        self.assertTrue(pending["review_pending"])
        self.assertEqual(pending["publication_id"], first["publication_id"])
        self.service.store.decide_proposal("p", proposal_id, "rejected")
        self.assertFalse(self.client.get("/api/patients/p/pathway?audience=patient").json()["review_pending"])

    def test_failed_read_retry_and_pending_correction_keep_old_content_until_approval(self):
        first = self.client.get("/api/patients/p/pathway?audience=patient").json()
        changed = source("corrected", "r2", "r1", "correct", content="MRI performed. A changed report is available.")
        self.service.extractor.fail.add("corrected")
        asyncio.run(self.service.ingest(request([changed], "failed"), review=True))
        failed = self.client.get("/api/patients/p/pathway?audience=patient").json()
        self.assertEqual(failed["publication_id"], first["publication_id"])
        self.assertNotIn("A changed report is available", str(failed))
        self.service.extractor.fail.clear()
        retry = asyncio.run(self.service.ingest(request([changed], "retry"), review=True))
        pending = self.client.get("/api/patients/p/pathway?audience=patient").json()
        self.assertTrue(pending["review_pending"])
        self.assertEqual(pending["publication_id"], first["publication_id"])
        self.assertNotIn("A changed report is available", str(pending))
        self.service.store.decide_proposal("p", retry["proposal"]["proposal_id"], "approved")
        published = self.client.get("/api/patients/p/pathway?audience=patient").json()
        self.assertNotEqual(published["publication_id"], first["publication_id"])
        self.assertIn("A changed report is available", str(published))
        self.assertFalse(published["review_pending"])

    def test_response_keeps_its_own_publication_id_when_another_publish_finishes_during_read(self):
        snapshot = self.service.store.published_snapshot("p")
        newer_state = self.service.store.publication_state("p") | {"publication_id": "published-during-read"}
        with patch.object(self.service.store, "publication_state", return_value=newer_state):
            response = self.client.get("/api/patients/p/pathway?audience=patient").json()
        self.assertEqual(response["publication_id"], snapshot["publication_ref"]["publication_id"])


if __name__ == "__main__":
    unittest.main()
