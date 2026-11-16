"""逐旧发布缓存不能把另一来源、更正、截止点或观察者修改冒充已核内容。"""
from copy import deepcopy
import json
import unittest

from pathway_generator import source_coverage as rules
from pathway_generator.historical_reads import HistoricalPublicationReads
from pathway_generator.publication_reads import VerifiedPublicationReads, published_identity_evidence
from test_source_coverage import fact, row, view


class HistoricalReadTests(unittest.TestCase):
    def setUp(self):
        self.source = row("old")
        self.snapshot = {"revision": 1, "view": view([self.source], [fact(self.source)])}
        self.loads = 0
        self.cache = HistoricalPublicationReads()

    def read(self, sources=None, snapshot=None, cache=None):
        sources = sources or [self.source]
        rows, issues = rules._rows(sources)
        context = {"rows": rows, "issues": issues}
        def recover(original):
            self.loads += 1
            return deepcopy(original), rules.recover_published_coverage(original["view"], sources)
        return (cache or self.cache).read(snapshot or self.snapshot, context, recover)

    def test_unrelated_new_source_keeps_exact_old_evidence_but_refreshes_lineage(self):
        first = self.read()
        extra = row("extra", record="extra", day=2)
        second = self.read([self.source, extra])
        self.assertEqual(self.loads, 1)
        self.assertEqual(first[1].facts, second[1].facts)
        self.assertEqual(second[1].lineage, rules.recover_published_coverage(self.snapshot["view"], [self.source, extra]).lineage)

    def test_changed_original_body_fact_cutoff_and_source_content_all_miss(self):
        self.read()
        changed = deepcopy(self.snapshot)
        changed["view"]["tracks"][0]["activities"][0]["facts"][0]["is_negated"] = True
        self.assertTrue(self.read(snapshot=changed)[1].facts[0].is_negated)
        early = deepcopy(self.snapshot)
        early["view"]["as_of"] = "2026-01-31T10:00:00+02:00"
        self.assertFalse(self.read(snapshot=early)[1].complete)
        wrong = deepcopy(self.source)
        wrong["sourcePayload"]["content"] = "Different original content"
        self.assertFalse(self.read([wrong])[1].complete)
        self.assertEqual(self.loads, 4)

    def test_same_identifier_conflict_and_missing_dependency_cannot_hit(self):
        self.read()
        conflict = deepcopy(self.source)
        conflict["authorRole"] = "other"
        self.assertFalse(self.read([self.source, conflict])[1].complete)
        unrelated = row("unrelated", record="unrelated")
        self.assertFalse(self.read([unrelated])[1].complete)
        self.assertEqual(self.loads, 3)

    def test_cached_models_and_source_documents_are_independent(self):
        original, coverage = self.read()
        coverage.facts[0].text = "Changed model"
        coverage.current_sources[0]["links"].append({"recordKey": "wrong"})
        original["view"]["source_documents"].clear()
        again, recovered = self.read()
        self.assertEqual(recovered.facts, [fact(self.source)])
        self.assertEqual(recovered.current_sources[0]["links"], [])
        self.assertIn("old", again["view"]["source_documents"])

    def test_bounds_rules_and_incomplete_result(self):
        tiny = HistoricalPublicationReads(max_bytes=1)
        self.read(cache=tiny)
        self.read(cache=tiny)
        self.assertEqual(self.loads, 2)
        damaged = deepcopy(self.snapshot)
        damaged["view"]["source_documents"]["old"]["content"] = "Incorrect metadata"
        self.read(snapshot=damaged)
        self.read(snapshot=damaged)
        self.assertEqual(self.loads, 4)

    def test_lazy_old_page_load_is_skipped_across_two_different_publications(self):
        loads = []
        old = self.snapshot["view"]
        raw = json.dumps(old).encode()
        def load():
            loads.append(1)
            return deepcopy(old)
        snapshot = {"revision": 1, "original_body": raw, "load_view": load, "evidence_version": "test"}
        new = row("new", record="new", day=2)
        sources = [self.source, new]
        current = view([new], [fact(new)], version=2)
        cache = VerifiedPublicationReads()
        first, _ = cache.read(current, sources, history_loader=lambda: [snapshot])
        extra = row("extra", record="extra", day=3)
        later = view([new, extra], [fact(new), fact(extra)], version=3)
        second, _ = cache.read(later, sources + [extra], history_loader=lambda: [snapshot])
        self.assertTrue(first.complete and second.complete)
        self.assertEqual(loads, [1])
        self.assertIn("old", {source["key"] for source in second.historical_sources})

    def test_compiled_cache_matches_full_gate_when_later_cutoff_discloses_only_some_old_sources(self):
        future = row("future", record="future", day=4)
        old = view([self.source, future], [fact(self.source), fact(future)], version=1)
        snapshot = {"revision": 1, "view": old}
        current = row("current", record="current", day=5)
        earlier = row("earlier", record="earlier", day=2)
        sources = [self.source, future, current, earlier]
        cache = VerifiedPublicationReads()
        later_view = view([current], [fact(current)], version=2)
        cache.read(later_view, sources, history_loader=lambda: [snapshot])
        earlier_view = view([earlier], [fact(earlier)], version=3)
        expected_evidence = []
        def collect(snapshot, coverage, disclosed):
            evidence = published_identity_evidence(snapshot, coverage, disclosed)
            if evidence is not None:
                expected_evidence.append(evidence)
        expected = rules.recover_published_coverage(earlier_view, sources, published_history=[snapshot], history_observer=collect)
        actual, evidence = cache.read(earlier_view, sources, history_loader=lambda: [snapshot])
        self.assertEqual(actual, expected)
        self.assertEqual(evidence, expected_evidence)
        self.assertNotIn("future", str(evidence))


if __name__ == "__main__":
    unittest.main()
