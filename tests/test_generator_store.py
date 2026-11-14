"""Runtime storage checks with independent synthetic messages (no fixture answers)."""
import concurrent.futures
import tempfile
import unittest
from pathlib import Path

from pathway_generator.models import SourceEnvelope
from pathway_generator.store import Store


def source(key="original", revision="opaque-z", predecessor=None, **updates):
    value = {
        "key": key,
        "identity": {"systemId": "lab-a", "sourcePatientId": "external-1", "recordId": "report-1"},
        "revisionId": revision, "predecessorRevisionId": predecessor,
        "operation": "create" if predecessor is None else "correct",
        "organizationId": "hospital-a", "unitId": "lab", "authorRole": "Laboratory scientist",
        "authoredAt": "2025-01-01T11:00:00+02:00", "clinicalTime": "2025-01-01",
        "sourcePayload": {"content": "The reported result is positive."}, "links": [],
    }
    value.update(updates)
    return SourceEnvelope.model_validate(value)


class GeneratorStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "state.sqlite3"
        self.store = Store(self.path)
        self.store.bind_patients("patient-1", [
            {"systemId": "lab-a", "sourcePatientId": "external-1", "patientId": "patient-1"},
            {"systemId": "clinic-b", "sourcePatientId": "external-1", "patientId": "patient-1"},
        ])

    def ingest(self, sources, delivery="delivery-1", **kwargs):
        return self.store.ingest("patient-1", delivery, "2025-01-01T12:00:00+02:00", sources, **kwargs)

    def keys(self, include_inactive=False):
        return [record.key for record in self.store.current_sources("patient-1", include_inactive=include_inactive)]

    def codes(self):
        return {issue["code"] for issue in self.store.current_issues("patient-1")}

    def test_successor_before_original_uses_graph_and_clears_missing_parent(self):
        result = self.ingest([source("new", "opaque-a", "opaque-z")])
        self.assertEqual({issue["code"] for issue in result["issues"]}, {"missing_predecessor"})
        self.ingest([source()], "late-original")
        self.assertEqual(self.keys(), ["new"])
        self.assertEqual(self.codes(), set())
        history = self.store.source_history("patient-1")
        self.assertEqual(len(history), 2)
        self.assertEqual({row["key"] for row in history if row["active"]}, {"new"})

    def test_identical_delivery_and_revision_alias_do_not_advance_revision(self):
        result = self.ingest([source()])
        self.assertEqual(result["revision"], 1)
        retry = self.ingest([source()])
        self.assertTrue(retry["no_op"])
        self.assertEqual(retry["duplicate_keys"], ["original"])
        alias = self.ingest([source("renamed-transport-key")], "other-delivery")
        self.assertTrue(alias["no_op"])
        self.assertEqual(alias["revision"], 1)
        self.assertEqual(self.keys(), ["original"])
        self.assertEqual(len(self.store.source_history("patient-1")), 1)
        self.assertEqual(len(self.store.deliveries("patient-1")), 3)

    def test_duplicate_alias_can_resolve_an_explicit_reference(self):
        linked = source("linked", identity={"systemId": "clinic-b", "sourcePatientId": "external-1", "recordId": "letter"}, links=[{"relation": "requires", "recordKey": "alias"}])
        self.ingest([source(), linked])
        self.assertIn("missing_reference", self.codes())
        result = self.ingest([source("alias")], "alias-arrival")
        self.assertEqual(result["accepted_keys"], [])
        self.assertFalse(result["no_op"])
        self.assertEqual(self.codes(), set())

    def test_immutable_payload_metadata_and_delivery_body_are_rejected_and_audited(self):
        self.ingest([source()])
        result = self.ingest([source("tampered", sourcePayload={"content": "Changed."})], "payload-conflict")
        self.assertEqual(result["rejected_keys"], ["tampered"])
        metadata = self.ingest([source("tampered-author", authorRole="Different author")], "metadata-conflict")
        self.assertEqual(metadata["rejected_keys"], ["tampered-author"])
        body = self.ingest([source("entirely-new", "new")])
        self.assertEqual(body["rejected_keys"], ["entirely-new"])
        self.assertEqual(self.keys(), ["original"])
        self.assertEqual(self.codes(), {"revision_payload_conflict", "revision_metadata_conflict", "delivery_payload_conflict"})
        attempts = self.store.deliveries("patient-1")
        self.assertEqual(attempts[-1]["request"]["sources"][0]["key"], "entirely-new")
        self.assertEqual(attempts[-1]["result"]["rejected_keys"], ["entirely-new"])

    def test_patient_binding_is_explicit_immutable_and_atomic(self):
        alien = source("alien", identity={"systemId": "lab-a", "sourcePatientId": "not-bound", "recordId": "report-1"})
        self.assertEqual(self.ingest([alien])["rejected_keys"], ["alien"])
        self.assertEqual(self.keys(), [])
        with self.assertRaises(ValueError):
            self.store.bind_patients("patient-2", [
                {"systemId": "new-system", "sourcePatientId": "new-person", "patientId": "patient-2"},
                {"systemId": "lab-a", "sourcePatientId": "external-1", "patientId": "patient-2"},
            ])
        unbound = source("still-unbound", identity={"systemId": "new-system", "sourcePatientId": "new-person", "recordId": "report"})
        result = self.store.ingest("patient-2", "unbound", "2025-01-01T12:00:00Z", [unbound])
        self.assertEqual(result["rejected_keys"], ["still-unbound"])

    def test_namespace_keeps_equal_ids_and_equal_text_independent(self):
        other = source("other-provider", identity={"systemId": "clinic-b", "sourcePatientId": "external-1", "recordId": "report-1"})
        self.ingest([source(), other])
        self.assertEqual(set(self.keys()), {"original", "other-provider"})
        self.assertEqual(len(self.store.origin_groups("patient-1")), 2)

    def test_branches_are_kept_and_cycle_cannot_delete_all_heads(self):
        self.ingest([source(), source("branch-1", "one", "opaque-z"), source("branch-2", "two", "opaque-z")])
        self.assertEqual(set(self.keys()), {"branch-1", "branch-2"})
        self.assertIn("revision_branch_conflict", self.codes())
        cyclic = source("self-parent", "cyclic", "cyclic")
        result = self.ingest([cyclic], "cycle")
        self.assertEqual(result["rejected_keys"], ["self-parent"])
        self.assertIn("invalid_revision_lineage", self.codes())
        self.assertEqual(set(self.keys()), {"branch-1", "branch-2"})

    def test_retraction_removes_current_contribution_and_invalidates_view_immediately(self):
        self.ingest([source()])
        self.assertTrue(self.store.save_view("patient-1", 1, {"facts": ["old positive result"]}))
        self.assertIsNotNone(self.store.latest_view("patient-1"))
        result = self.ingest([source("withdrawal", "withdrawn", "opaque-z", operation="retract", sourcePayload={"content": "Entered for the wrong patient."})], "withdrawal")
        self.assertEqual(self.keys(), [])
        self.assertEqual(self.keys(True), ["withdrawal"])
        self.assertEqual(len(self.store.source_history("patient-1")), 2)
        self.assertIsNone(self.store.latest_view("patient-1"))
        self.assertFalse(self.store.save_view("patient-1", 1, {"facts": ["stale positive"]}))
        self.assertTrue(self.store.save_view("patient-1", result["revision"], {"facts": []}))
        self.assertEqual(self.store.latest_view("patient-1"), {"facts": []})

    def test_view_history_survives_invalidation_and_never_records_stale_publication(self):
        self.ingest([source()])
        first = {"facts": ["original"]}
        self.assertTrue(self.store.save_view("patient-1", 1, first))
        self.ingest([source("changed", "next", "opaque-z")], "correction")
        self.assertIsNone(self.store.latest_view("patient-1"))
        self.assertEqual(self.store.last_view("patient-1"), first)
        self.assertFalse(self.store.save_view("patient-1", 1, {"facts": ["stale"]}))
        self.assertTrue(self.store.save_view("patient-1", 2, {"facts": ["changed"]}))
        reopened = Store(self.path)
        history = reopened.view_history("patient-1")
        self.assertEqual([snapshot["revision"] for snapshot in history], [1, 2])
        self.assertEqual([snapshot["view"]["facts"][0] for snapshot in history], ["original", "changed"])
        self.assertEqual(reopened.last_view("patient-1"), {"facts": ["changed"]})

    def test_reset_is_scoped_and_retains_cache_and_call_accounting(self):
        self.ingest([source()])
        self.store.save_view("patient-1", 1, {"facts": ["patient-1"]})
        self.store.put_cached("shared", {"facts": []})
        self.store.add_call("patient-1", {"input_tokens": 10})
        self.store.bind_patients("patient-2", [{"systemId": "lab-c", "sourcePatientId": "external-2"}])
        second = source("second", identity={"systemId": "lab-c", "sourcePatientId": "external-2", "recordId": "second"})
        self.store.ingest("patient-2", "second", "2025-01-01T12:00:00Z", [second])
        self.store.save_view("patient-2", 1, {"facts": ["patient-2"]})
        self.store.reset_patient("patient-1")
        self.assertEqual(self.store.source_history("patient-1"), [])
        self.assertEqual(self.store.view_history("patient-1"), [])
        self.assertEqual(self.store.deliveries("patient-1"), [])
        self.assertEqual(self.store.current_issues("patient-1"), [])
        self.assertIsNone(self.store.last_view("patient-1"))
        self.assertIsNotNone(self.store.get_cached("shared"))
        self.assertEqual(len(self.store.get_calls("patient-1")), 1)
        self.assertEqual(self.store.latest_view("patient-2"), {"facts": ["patient-2"]})
        # Removing a patient also releases only that patient's explicit mappings.
        self.store.bind_patients("patient-3", [{"systemId": "lab-a", "sourcePatientId": "external-1"}])
        self.assertEqual([row["patient_id"] for row in self.store.list_patients()], ["patient-2", "patient-3"])

    def test_missing_links_disagreement_and_forwarded_origin_survive_reopening(self):
        other = source("forwarded", identity={"systemId": "clinic-b", "sourcePatientId": "external-1", "recordId": "copy"}, operation="forward", links=[{"relation": "forwarded-from", "recordKey": "original"}])
        disagrees = source("disagrees", identity={"systemId": "clinic-b", "sourcePatientId": "external-1", "recordId": "clinical-note"}, links=[{"relation": "disagrees-with", "recordKey": "original"}, {"relation": "requires", "recordKey": "original"}])
        self.ingest([other, disagrees])
        self.assertEqual(self.codes(), {"missing_reference"})
        self.ingest([source()], "original-arrival")
        self.assertEqual(self.codes(), {"source_disagreement"})
        self.store = Store(self.path)
        groups = self.store.origin_groups("patient-1")
        self.assertIn({"origin_key": "original", "source_keys": ["forwarded", "original"]}, groups)
        self.assertEqual(self.codes(), {"source_disagreement"})

    def test_latest_only_import_does_not_delete_unmentioned_sources_or_invent_history(self):
        self.ingest([source()])
        independent = source("independent", identity={"systemId": "lab-a", "sourcePatientId": "external-1", "recordId": "second-report"})
        self.ingest([independent], "partial-import", mode="historical_import", history_completeness="latest_only")
        self.assertEqual(set(self.keys()), {"original", "independent"})
        self.assertIn("history_incomplete", self.codes())
        self.ingest([source("new", "a", "opaque-z")], "later-update")
        self.assertIn("history_incomplete", self.codes())

    def test_batch_and_incremental_converge_without_using_revision_label_sort(self):
        revisions = [source("last", "alpha", "middle"), source(), source("middle", "middle", "opaque-z")]
        self.ingest(revisions)
        other = Store(Path(self.temp.name) / "incremental.sqlite3")
        other.bind_patients("patient-1", [{"systemId": "lab-a", "sourcePatientId": "external-1"}])
        for index, record in enumerate(reversed(revisions)):
            other.ingest("patient-1", str(index), "2025-01-01T12:00:00Z", [record])
        self.assertEqual([row.model_dump() for row in self.store.current_sources("patient-1")], [row.model_dump() for row in other.current_sources("patient-1")])
        self.assertEqual(self.codes(), set())
        self.assertEqual(other.current_issues("patient-1"), [])

    def test_concurrent_distinct_arrivals_are_not_lost_and_stale_publication_is_rejected(self):
        self.ingest([source()])
        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as workers:
            futures = [workers.submit(self.ingest, [source(f"extra-{index}", identity={"systemId": "lab-a", "sourcePatientId": "external-1", "recordId": f"extra-{index}"})], f"parallel-{index}") for index in range(12)]
            results = [future.result() for future in futures]
        self.assertEqual(len(self.keys()), 13)
        self.assertEqual(self.store.revision("patient-1"), 13)
        self.assertEqual(len({result["revision"] for result in results}), 12)
        self.assertFalse(self.store.save_view("patient-1", 1, {"stale": True}))

    def test_cache_is_immutable_persistent_and_usage_does_not_store_credentials(self):
        extraction = {"document_kind": "report", "title": "Report", "facts": []}
        self.store.put_cached("versioned-digest", extraction, {"input_tokens": 12, "api_key": "never-save"})
        self.store.put_cached("versioned-digest", {"replaced": True})
        self.store.add_call("patient-1", {"input_tokens": 12, "latency_ms": 200, "Authorization": "never-save", "nested": {"access_token": "never-save", "output_tokens": 3}})
        reopened = Store(self.path)
        self.assertEqual(reopened.get_cached("versioned-digest"), {"extraction": extraction, "metrics": {"input_tokens": 12}})
        call = reopened.get_calls("patient-1")[0]
        self.assertEqual(call["input_tokens"], 12)
        self.assertEqual(call["nested"], {"output_tokens": 3})
        self.assertNotIn("Authorization", call)

    def test_received_time_requires_offset_and_memory_connections_share_state(self):
        with self.assertRaises(ValueError):
            self.store.ingest("patient-1", "no-offset", "2025-01-01T12:00:00", [source()])
        memory = Store(":memory:")
        self.addCleanup(memory.close)
        memory.bind_patients("p", [{"systemId": "lab-a", "sourcePatientId": "external-1"}])
        memory.ingest("p", "one", "2025-01-01T12:00:00Z", [source()])
        self.assertEqual(memory.revision("p"), 1)
        self.assertEqual(len(memory.current_sources("p")), 1)

    def test_memory_lifetime_connection_can_close_on_service_lifespan_thread(self):
        memory = Store(":memory:")
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as worker:
            worker.submit(memory.close).result()

    def test_fork_is_independent_and_preserves_source_audit_views_and_bindings(self):
        self.ingest([source()])
        self.store.save_view("patient-1", 1, {"facts": ["original"]})
        fork = self.store.fork()
        self.addCleanup(fork.close)
        fork.ingest("patient-1", "fork-change", "2025-01-01T13:00:00+02:00", [source("changed", "changed", "opaque-z")])
        self.assertEqual([item.key for item in fork.current_sources("patient-1")], ["changed"])
        self.assertEqual(self.keys(), ["original"])
        self.assertEqual(fork.last_view("patient-1"), {"facts": ["original"]})
        self.assertEqual(fork.view_history("patient-1")[0]["revision"], 1)
        self.assertEqual(len(fork.deliveries("patient-1")), 2)
        self.assertEqual(len(self.store.deliveries("patient-1")), 1)


if __name__ == "__main__":
    unittest.main()
