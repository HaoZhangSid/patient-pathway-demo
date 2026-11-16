"""精简历史读取仍经相同来源门槛，不代表病例或患者页面验收。"""
from copy import deepcopy
from contextlib import contextmanager
import json
import sqlite3
import unittest
from unittest.mock import patch

from pathway_generator import source_coverage
from pathway_generator.publication_reads import VerifiedPublicationReads
from pathway_generator.scheduling_responsibility import published_scheduling_references
from pathway_generator.store import Store
from test_source_coverage import fact, row, view


class PublicationEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")
        self.old, self.current = row("old", record="old"), row("current", record="current", day=2)
        self.sources = [self.old, self.current]
        self.view = view([self.current], [fact(self.current)], version=2)
        self.old_view = view([self.old], [fact(self.old)], version=1)
        self.reference = source_coverage.publication_ref(self.view, "current", 2)

    def tearDown(self):
        self.store.close()

    def save(self, published, *, revision=1):
        with self.store._transaction() as db:
            self.store._ensure_patient(db, "patient")
            db.execute("DELETE FROM published_view_snapshots WHERE patient_id='patient'")
            db.execute("INSERT INTO published_view_snapshots(patient_id,source_revision,proposal_id,view_json,published_at) VALUES(?,?,?,?,?)",
                ("patient", revision, "old-proposal", json.dumps(published, ensure_ascii=False, allow_nan=False),
                 "2026-02-01T10:01:00+02:00"))

    def compare(self):
        full = source_coverage.recover_published_coverage(self.view, self.sources,
            publication_ref=self.reference, published_history=self.store.iter_published_history("patient"))
        smaller = source_coverage.recover_published_coverage(self.view, self.sources,
            publication_ref=self.reference, published_history=self.store.iter_published_evidence("patient"))
        self.assertEqual(full, smaller)
        return smaller

    def test_evidence_omits_only_display_history_and_keeps_all_raw_facts_and_documents(self):
        prior = deepcopy(self.old_view)
        prior["patient_summary"] = {"display_only": "x" * 10000}
        prior["tracks"][0]["activities"][0]["history"] = [{"display_only": "x" * 10000}]
        prior["tracks"][0]["activities"].append({"facts": [fact(self.old).model_dump(mode="json")]})
        self.save(prior)
        smaller = list(self.store.iter_published_evidence("patient"))[0]["view"]
        self.assertNotIn("patient_summary", smaller)
        self.assertEqual(smaller["source_documents"], prior["source_documents"])
        self.assertEqual(smaller["tracks"][0]["activities"][0]["facts"],
            [fact(self.old).model_dump(mode="json")] * 2)
        self.assertEqual(self.store.published_history("patient")[0]["view"], prior)
        self.assertTrue(self.compare().complete)

    def test_lazy_original_bytes_are_the_saved_page_and_loaded_evidence_matches_normal(self):
        self.save(self.old_view)
        expected = list(self.store.iter_published_evidence("patient"))[0]["view"]
        for snapshot in self.store.iter_published_evidence("patient", lazy=True):
            self.assertEqual(json.loads(snapshot["original_body"]), self.old_view)
            self.assertEqual(snapshot["load_view"](), expected)
        full = VerifiedPublicationReads().read(self.view, self.sources, publication_ref=self.reference,
            history_loader=lambda: self.store.iter_published_evidence("patient"))
        lazy = VerifiedPublicationReads().read(self.view, self.sources, publication_ref=self.reference,
            history_loader=lambda: self.store.iter_published_evidence("patient", lazy=True))
        self.assertEqual(full, lazy)

    def test_malformed_shapes_return_complete_original_instead_of_filtering_bad_facts(self):
        changes = [("tracks", None), ("tracks", ["bad track"]),
            ("activities", None), ("activities", ["bad activity"]),
            ("facts", None), ("facts", {"looks-like-a-fact": fact(self.old).model_dump(mode="json")}),
            ("facts", ["not a fact"]), ("source_documents", ["bad metadata"]),
            ("source_state", ["bad manifest container"])]
        for field, value in changes:
            with self.subTest(field=field, value=value):
                prior = deepcopy(self.old_view)
                owner = (prior["tracks"][0]["activities"][0] if field == "facts" else
                         prior["tracks"][0] if field == "activities" else prior)
                owner[field] = value
                self.save(prior)
                self.assertEqual(list(self.store.iter_published_evidence("patient"))[0]["view"], prior)

    def test_all_fact_identity_metadata_and_digest_rejections_match_full_read(self):
        for mutation in ("revision", "identity", "received", "metadata", "fact-digest", "duplicate-fact"):
            with self.subTest(mutation=mutation):
                prior = deepcopy(self.old_view)
                prior["source_state"]["manifest"] = source_coverage.recover_published_coverage(prior, self.sources).manifest
                raw = prior["tracks"][0]["activities"][0]["facts"][0]
                if mutation == "revision": raw["source_revision"] = "unpublished"
                elif mutation == "identity": raw["source_identity"] = ["wrong", "patient", "record"]
                elif mutation == "received": raw["received_at"] = "2026-02-01T10:02:00+02:00"
                elif mutation == "metadata": prior["source_documents"]["old"]["content"] = "Different original."
                elif mutation == "fact-digest": raw["status"] = "cancelled"
                else:
                    conflicting = {**raw, "status": "cancelled"}
                    prior["tracks"][0]["activities"].append({"facts": [conflicting]})
                self.save(prior)
                recovered = self.compare()
                self.assertEqual({s["key"] for s in recovered.historical_sources}, {"current"})

    def test_missing_empty_and_null_optional_containers_preserve_recovery(self):
        for field, value in (("source_state", {}), ("source_state", None),
                             ("source_documents", None), ("tracks", [])):
            with self.subTest(field=field, value=value):
                prior = deepcopy(self.old_view)
                prior[field] = value
                self.save(prior)
                self.compare()
        self.save({"patient_id": "patient", "version": 1, "as_of": self.old["received_at"]})
        self.assertEqual({s["key"] for s in self.compare().historical_sources}, {"current"})

    def test_old_sqlite_falls_back_to_exact_full_history(self):
        prior = deepcopy(self.old_view)
        prior["patient_summary"] = {"unchanged": "Keep the complete audit page."}
        self.save(prior)
        original_read = self.store._read

        @contextmanager
        def old_sqlite():
            with original_read() as db:
                class WithoutBinaryJSON:
                    def execute(self, query, arguments=()):
                        if query == "SELECT jsonb('{}')":
                            raise sqlite3.OperationalError("no such function: jsonb")
                        return db.execute(query, arguments)
                yield WithoutBinaryJSON()

        with patch.object(self.store, "_read", old_sqlite):
            self.assertEqual(list(self.store.iter_published_evidence("patient"))[0]["view"], prior)
            self.assertTrue(self.compare().complete)

    def test_manifest_successful_empty_and_retraction_have_identical_controls(self):
        for operation, outcome, selection in (("create", "no_relevant_facts", "current"),
                                                ("retract", "control", "withdrawn")):
            with self.subTest(operation=operation):
                original = row("control", record="control", operation=operation)
                self.sources = [original, self.current]
                prior = view([original], [], version=1)
                entry = {"source_ref": source_coverage.source_ref(original), "selection": selection,
                         "primary_outcome": outcome, "fact_ids": [], "fact_digests": {}}
                if outcome == "no_relevant_facts":
                    entry["no_relevant_facts"] = {"reason_code": "administrative_only",
                        "explanation": "Administrative note only.",
                        "evidence_quotes": [original["sourcePayload"]["content"]]}
                prior["source_state"]["manifest"] = {"version": source_coverage.VERSION, "entries": [entry]}
                self.save(prior)
                recovered = self.compare()
                self.assertEqual({s["key"] for s in recovered.historical_sources}, {"control", "current"})

    def test_scheduling_reference_is_identical_from_full_and_verified_evidence(self):
        self.current["links"] = [{"relation": "scheduling-responsibility-for", "recordKey": "old"}]
        self.view = view([self.current], [fact(self.current)], version=2)
        self.reference = source_coverage.publication_ref(self.view, "current", 2)
        self.old_view["source_documents"]["old"]["authored_at"] = self.old["authoredAt"]
        self.save(self.old_view)
        expected = published_scheduling_references(self.view, self.store.published_history("patient"))
        self.assertIn("old", expected)
        _, evidence = VerifiedPublicationReads().read(self.view, self.sources, publication_ref=self.reference,
            history_loader=lambda: self.store.iter_published_evidence("patient"))
        self.assertEqual(published_scheduling_references(self.view, evidence), expected)

    def test_only_current_reference_is_generated_and_expected_reference_still_checked(self):
        self.save(self.old_view)
        original = source_coverage.publication_ref
        with patch.object(source_coverage, "publication_ref", wraps=original) as digests:
            recovered = self.compare()
        self.assertTrue(recovered.complete)
        self.assertEqual(digests.call_count, 2)
        self.assertTrue(all(call.args[0]["version"] == 2 for call in digests.call_args_list))
        wrong = {**self.reference, "view_digest": "wrong"}
        recovered = source_coverage.recover_published_coverage(self.view, self.sources,
            publication_ref=wrong, published_history=self.store.iter_published_evidence("patient"))
        self.assertFalse(recovered.complete)
        self.assertEqual(recovered.current_sources, [])

    def test_old_version_gate_remains_even_with_recorded_integer_revision(self):
        self.old_view["version"] = "1"
        self.save(self.old_view)
        for loader in (self.store.iter_published_history, self.store.iter_published_evidence):
            with self.subTest(loader=loader):
                with self.assertRaisesRegex(ValueError, "published source revision is missing"):
                    source_coverage.recover_published_coverage(self.view, self.sources,
                        publication_ref=self.reference, published_history=loader("patient"))


if __name__ == "__main__":
    unittest.main()
