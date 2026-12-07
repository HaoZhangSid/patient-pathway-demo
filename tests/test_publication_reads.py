"""已核发布读取缓存的版本、失效、内存和并发反例。"""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from hashlib import sha256
import json
from threading import Barrier, Event, Lock
import unittest
from unittest.mock import patch

from pathway_generator import source_coverage
from pathway_generator.publication_reads import VerifiedPublicationReads
from pathway_generator.projection import source_document_metadata
from pathway_generator.scheduling_responsibility import published_scheduling_references
from test_source_coverage import choose, fact, reading, row, view


def legacy_manifest_view(source, *, version):
    saved = view([source], [fact(source)], version=version)
    raw = saved["tracks"][0]["activities"][0]["facts"][0]
    raw.pop("patient_use")
    raw.pop("judgment_review", None)
    clinical = {key: value for key, value in raw.items() if key not in {
        "patient_title", "patient_text", "responsible_party", "responsibility_text"}}
    digest = sha256(json.dumps(clinical, ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()
    selected = choose([source], [reading(source)], revision=version)
    saved["source_state"]["manifest"] = selected.manifest
    saved["source_state"]["manifest"]["entries"][0]["fact_digests"] = {raw["fact_id"]: digest}
    return saved


class PublicationReadTests(unittest.TestCase):
    def setUp(self):
        self.old = row("old", record="old")
        self.current = row("current", record="current", day=2)
        self.sources = [self.old, self.current]
        self.view = view([self.current], [fact(self.current)], version=2)
        self.history = [{"revision": 1, "view": view([self.old], [fact(self.old)])}]
        self.reference = source_coverage.publication_ref(self.view, "approved", 2)
        self.loads = 0

    def load(self):
        self.loads += 1
        return deepcopy(self.history)

    def read(self, cache, **kwargs):
        return cache.read(kwargs.pop("view", self.view), kwargs.pop("sources", self.sources),
            publication_ref=kwargs.pop("publication_ref", self.reference),
            history_loader=kwargs.pop("history_loader", self.load), **kwargs)

    def test_hit_skips_history_and_returns_detached_verified_content(self):
        cache = VerifiedPublicationReads()
        coverage, evidence = self.read(cache)
        self.assertTrue(coverage.complete)
        self.assertEqual({r["key"] for r in coverage.historical_sources}, {"old", "current"})
        coverage.current_sources.clear()
        evidence[0]["view"]["source_documents"].clear()
        again, historical = self.read(cache)
        self.assertEqual(self.loads, 1)
        self.assertEqual(len(again.current_sources), 1)
        self.assertIn("old", historical[0]["view"]["source_documents"])
        self.assertEqual(set(historical[0]["view"]), {"version", "as_of", "source_documents", "tracks"})

    def test_full_and_cached_recovery_have_equal_sources_facts_and_controls(self):
        expected = source_coverage.recover_published_coverage(self.view, self.sources,
            publication_ref=self.reference, published_history=self.history)
        actual, _ = self.read(VerifiedPublicationReads())
        self.assertEqual(actual, expected)

    def test_legacy_manifests_keep_current_and_old_sources_after_cache_round_trip(self):
        self.view = legacy_manifest_view(self.current, version=2)
        self.history = [{"revision": 1, "view": legacy_manifest_view(self.old, version=1)}]
        self.reference = source_coverage.publication_ref(self.view, "legacy-approved", 2)
        cache = VerifiedPublicationReads()
        for _ in range(2):
            coverage, evidence = self.read(cache)
            self.assertTrue(coverage.complete, coverage.issues)
            self.assertEqual({source["key"] for source in coverage.current_sources}, {"current"})
            self.assertEqual({source["key"] for source in coverage.historical_sources}, {"old", "current"})
            self.assertIsNone(coverage.facts[0].patient_use)
            documents = source_document_metadata([], {"current"}, coverage=coverage)
            self.assertEqual(set(documents), {"current"})
            self.assertEqual(documents["current"]["content"], self.current["sourcePayload"]["content"])
            self.assertEqual(evidence[0]["view"]["source_documents"]["old"]["content"],
                             self.old["sourcePayload"]["content"])
            coverage.facts[0].patient_use = "action"
            evidence[0]["view"]["source_documents"].clear()
        self.assertEqual(self.loads, 1)

    def test_legacy_manifest_cache_does_not_admit_an_unapproved_use(self):
        self.view = legacy_manifest_view(self.current, version=2)
        self.reference = source_coverage.publication_ref(self.view, "legacy-approved", 2)
        cache = VerifiedPublicationReads()
        self.assertTrue(self.read(cache)[0].complete)
        changed = deepcopy(self.view)
        changed["tracks"][0]["activities"][0]["facts"][0]["patient_use"] = "action"
        reference = source_coverage.publication_ref(changed, "legacy-approved", 2)
        for _ in range(2):
            coverage, _ = self.read(cache, view=changed, publication_ref=reference)
            self.assertFalse(coverage.complete)
            self.assertIn("coverage_manifest_unverified", {issue["code"] for issue in coverage.issues})
        self.assertEqual(self.loads, 3)

    def test_compact_evidence_preserves_the_historical_scheduling_reference(self):
        self.current["links"] = [{"relation": "scheduling-responsibility-for", "recordKey": "old"}]
        self.view = view([self.current], [fact(self.current)], version=2)
        self.reference = source_coverage.publication_ref(self.view, "approved", 2)
        self.history[0]["view"]["source_documents"]["old"]["authored_at"] = self.old["authoredAt"]
        expected = published_scheduling_references(self.view, self.history)
        self.assertIn("old", expected)
        cache = VerifiedPublicationReads()
        for _ in range(2):
            _, evidence = self.read(cache)
            self.assertEqual(published_scheduling_references(self.view, evidence), expected)
        self.assertEqual(self.loads, 1)

    def test_any_source_content_metadata_or_arrival_change_misses(self):
        for field in ("content", "authorRole", "received_at", "links"):
            with self.subTest(field=field):
                self.loads = 0
                cache = VerifiedPublicationReads()
                self.read(cache)
                changed = deepcopy(self.sources)
                if field == "content":
                    changed[0]["sourcePayload"]["content"] += " Extra original wording."
                elif field == "links":
                    changed[0][field] = [{"relation": "references", "recordKey": "current"}]
                else:
                    changed[0][field] = "doctor" if field == "authorRole" else "2026-02-01T10:01:00+02:00"
                self.read(cache, sources=changed)
                self.assertEqual(self.loads, 2)

    def test_same_revision_rewording_and_reset_publication_id_miss(self):
        cache = VerifiedPublicationReads()
        self.read(cache)
        changed = deepcopy(self.view)
        changed["tracks"][0]["activities"][0]["patient_explanation"] = "Confirmed wording edit."
        changed_ref = source_coverage.publication_ref(changed, "wording-edit", 2)
        self.read(cache, view=changed, publication_ref=changed_ref)
        self.read(cache, publication_ref=source_coverage.publication_ref(self.view, "new-run", 2))
        self.assertEqual(self.loads, 3)

    def test_rule_version_change_misses(self):
        cache = VerifiedPublicationReads()
        self.read(cache)
        with patch.object(source_coverage, "VERSION", "new-rule"):
            self.read(cache)
        self.assertEqual(self.loads, 2)

    def test_invalid_reference_and_missing_conflicting_sources_are_not_cached(self):
        invalid = deepcopy(self.reference)
        invalid["view_digest"] = "invalid"
        conflict = deepcopy(self.current)
        conflict["sourcePayload"]["content"] = "Conflicting immutable original."
        for sources, reference in ((self.sources, invalid), ([self.old], self.reference),
                                    (self.sources + [conflict], self.reference)):
            with self.subTest(sources=sources, reference=reference):
                self.loads = 0
                cache = VerifiedPublicationReads()
                for _ in range(2):
                    coverage, _ = self.read(cache, sources=sources, publication_ref=reference)
                    self.assertFalse(coverage.complete)
                self.assertEqual(self.loads, 2)

    def test_future_and_incomplete_old_snapshots_do_not_become_scheduling_evidence(self):
        invalid = deepcopy(self.history[0])
        invalid["view"]["tracks"][0]["activities"][0]["facts"][0]["source_revision"] = "missing"
        future = deepcopy(self.history[0])
        future["revision"] = 3
        self.history = [invalid, future]
        coverage, evidence = self.read(VerifiedPublicationReads())
        self.assertTrue(coverage.complete)
        self.assertEqual(evidence, [])
        self.assertEqual({r["key"] for r in coverage.historical_sources}, {"current"})

    def test_prior_revision_cannot_disclose_sources_after_the_current_information_time(self):
        future = row("future-source", record="future-source", day=3)
        self.sources.append(future)
        self.history = [{"revision": 1, "view": view([future], [fact(future)], version=1)}]
        coverage, evidence = self.read(VerifiedPublicationReads())
        self.assertTrue(coverage.complete)
        self.assertEqual(evidence, [])
        self.assertEqual({r["key"] for r in coverage.historical_sources}, {"current"})

    def test_lru_entry_and_byte_limits_do_not_keep_unbounded_results(self):
        cache = VerifiedPublicationReads(max_entries=1)
        self.read(cache)
        other_ref = source_coverage.publication_ref(self.view, "other", 2)
        self.read(cache, publication_ref=other_ref)
        self.read(cache)
        self.assertEqual(self.loads, 3)
        self.loads = 0
        tiny = VerifiedPublicationReads(max_bytes=1)
        self.read(tiny)
        self.read(tiny)
        self.assertEqual(self.loads, 2)

    def test_same_key_concurrent_miss_only_loads_once(self):
        cache = VerifiedPublicationReads()
        barrier, release, entered = Barrier(3), Event(), Event()
        count_lock = Lock()
        loads = []

        def load():
            with count_lock:
                loads.append(True)
            entered.set()
            self.assertTrue(release.wait(5))
            return deepcopy(self.history)

        def call():
            barrier.wait(5)
            return self.read(cache, history_loader=load)

        with ThreadPoolExecutor(max_workers=2) as pool:
            first, second = pool.submit(call), pool.submit(call)
            barrier.wait(5)
            self.assertTrue(entered.wait(5))
            release.set()
            left, right = first.result(5), second.result(5)
        self.assertEqual(len(loads), 1)
        self.assertEqual(left, right)
        left[0].current_sources.clear()
        self.assertTrue(right[0].current_sources)

    def test_loader_exception_does_not_poison_later_retry(self):
        cache = VerifiedPublicationReads()
        with self.assertRaisesRegex(RuntimeError, "read interrupted"):
            self.read(cache, history_loader=lambda: (_ for _ in ()).throw(RuntimeError("read interrupted")))
        self.assertTrue(self.read(cache)[0].complete)
        self.assertEqual(self.loads, 1)


if __name__ == "__main__":
    unittest.main()
