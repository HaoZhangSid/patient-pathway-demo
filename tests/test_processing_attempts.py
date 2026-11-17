"""验证一次读取、来源版本和发布基线不会互相串用；全部使用内存数据库。"""
from copy import deepcopy
import unittest

from pathway_generator.models import BoundFact, SourceEnvelope
from pathway_generator.source_coverage import (
    fact_digest, manifest_digest, recover_published_coverage, select_source_coverage,
)
from pathway_generator.store import Store
from pathway_generator.cases import load_cases
from pathway_generator.demo_state import build_demo_state, deliveries_for_run, new_run, resolve_run


def source(key="report", revision="r1", predecessor=None):
    return SourceEnvelope(key=key,
        identity={"systemId": "hospital", "sourcePatientId": "local", "recordId": "report-1"},
        revisionId=revision, predecessorRevisionId=predecessor,
        operation="correct" if predecessor else "create", organizationId="hospital",
        unitId="lab", authorRole="doctor", authoredAt="2026-05-01T10:00:00+03:00",
        clinicalTime="2026-05-01T09:00:00+03:00", sourcePayload={"content": "The report is ready."})


class ProcessingAttemptTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")
        self.store.bind_patients("p", [{"systemId": "hospital", "sourcePatientId": "local", "patientId": "p"}])

    def tearDown(self):
        self.store.close()

    def receive(self, sources=None, attempt_id="attempt-1", context=None, delivery_id="d1"):
        return self.store.ingest("p", delivery_id, "2026-05-01T10:30:00+03:00", sources or [source()],
            preserve_view=True, processing_context={"attempt_id": attempt_id, **(context or {})})

    def read(self, receipt, outcome="facts"):
        ref = receipt["processing"]["target_refs"][0]
        src = next(value for value in self.store.source_history("p") if value["key"] == ref["source_key"])
        facts = []
        if outcome == "facts":
            facts = [BoundFact(fact_id="f1", source_key=ref["source_key"],
                source_revision=ref["source_revision"], source_identity=tuple(ref["source_identity"]),
                organization_id=src["organizationId"], author_role=src["authorRole"],
                authored_at=src["authoredAt"], clinical_time=src["clinicalTime"],
                received_at=src["received_at"], fact_type="result", activity_type="test",
                activity_name="Lab report", care_track="general", phase="investigation",
                status="final", text="The report is ready.", evidence_quotes=["The report is ready."])]
        read = {"source_ref": ref, "outcome": outcome, "primary_outcome": outcome,
                "fact_ids": [fact.fact_id for fact in facts],
                "fact_digests": {fact.fact_id: fact_digest(fact) for fact in facts}}
        self.store.record_processing_source_result("p", receipt["delivery_attempt_id"],
            receipt["processing"]["attempt_id"], read)
        return {**read, "facts": facts}

    def candidate(self, receipt):
        read = self.read(receipt)
        history = self.store.source_history("p")
        published = self.store.published_view("p")
        baseline = recover_published_coverage(published, history,
            publication_ref=receipt["processing"]["baseline_publication"])
        selection = select_source_coverage(source_rows=history, read_results=[read], baseline=baseline,
            processing={**receipt["processing"], "patient_id": "p"}, source_revision=receipt["revision"])
        view = {"patient_id": "p", "version": receipt["revision"], "as_of": selection.clinical_as_of,
                "source_state": {"manifest": selection.manifest}, "tracks": [{"activities": [
                    {"id": "activity-1", "facts": [fact.model_dump(mode="json") for fact in selection.facts]}]}]}
        result = {"status": "reviewable", "manifest_digest": manifest_digest(selection.manifest),
                  "read_results": [{key: value for key, value in read.items() if key != "facts"}]}
        return view, result

    def commit(self, receipt, view=None, result=None, **kwargs):
        return self.store.commit_processing_attempt("p", receipt["delivery_attempt_id"],
            receipt["processing"]["attempt_id"], expected_source_revision=receipt["revision"],
            expected_publication_token=receipt["processing"]["baseline_publication"],
            proposed_view=view, processing_result=result or {"status": "failed"}, **kwargs)

    def demo(self):
        run = {"patient_id": "p", "run_id": "run-1", "case_id": "case", "mode": "baseline"}
        self.store.save_demo_run(run)
        self.assertTrue(self.store.start_demo_step("p", "run-1", 0, attempt_id="attempt-1"))
        return {"run_id": "run-1", "step_index": 0}

    def test_alias_target_is_the_accepted_canonical_version(self):
        self.receive()
        receipt = self.receive([source("forwarded-key")], attempt_id="attempt-2", delivery_id="d2")
        self.assertEqual(receipt["duplicate_keys"], ["forwarded-key"])
        self.assertEqual(receipt["processing"]["target_refs"][0]["source_key"], "report")

    def test_rejected_payload_is_not_a_successful_read_target(self):
        self.receive()
        changed = source().model_copy(deep=True)
        changed.sourcePayload["content"] = "A different immutable report."
        receipt = self.receive([changed], attempt_id="attempt-2", delivery_id="d2")
        self.assertEqual(receipt["processing"]["target_refs"], [])
        self.assertEqual(len(receipt["processing"]["rejected_target_refs"]), 1)

    def test_failed_read_creates_no_empty_proposal_or_completed_step(self):
        receipt = self.receive(context=self.demo())
        self.read(receipt, outcome="failed")
        result = self.commit(receipt, demo_receipt={"delivery_id": "d1", "error": "Read failed"})
        self.assertIsNone(result["proposal"])
        self.assertIsNone(self.store.published_view("p"))
        self.assertEqual(self.store.demo_run("p")["next_delivery_index"], 0)
        self.assertEqual(self.store.demo_run("p")["phase"], "failed")

    def test_failed_read_cannot_be_committed_as_success_without_change(self):
        receipt = self.receive()
        self.read(receipt, "failed")
        with self.assertRaisesRegex(ValueError, "failed or rejected update"):
            self.commit(receipt, result={"status": "no_patient_change"})
        self.assertEqual(self.store.processing_attempt("p", "attempt-1")["status"], "processing")

    def test_failed_read_cannot_claim_all_targets_were_read(self):
        receipt = self.receive()
        self.read(receipt, "failed")
        with self.assertRaisesRegex(ValueError, "target status differs"):
            self.commit(receipt, result={"status": "failed", "targets_complete": True})

    def test_empty_fact_result_is_not_accepted_as_success(self):
        receipt = self.receive()
        ref = receipt["processing"]["target_refs"][0]
        with self.assertRaisesRegex(ValueError, "requires its exact fact"):
            self.store.record_processing_source_result("p", receipt["delivery_attempt_id"], "attempt-1",
                {"source_ref": ref, "outcome": "facts", "fact_ids": []})

    def test_retry_rejects_late_result_from_the_previous_attempt(self):
        receipt = self.receive(context=self.demo())
        view, processing = self.candidate(receipt)
        self.assertTrue(self.store.start_demo_step("p", "run-1", 0,
            attempt_id="attempt-2", expected_inflight_attempt_id="attempt-1"))
        with self.assertRaisesRegex(ValueError, "earlier demo attempt"):
            self.commit(receipt, view, processing, demo_receipt={"delivery_id": "d1"})
        self.assertIsNone(self.store.pending_proposal("p"))

    def test_proposal_receipt_and_cursor_roll_back_together(self):
        receipt = self.receive(context=self.demo())
        view, processing = self.candidate(receipt)
        with self.assertRaisesRegex(ValueError, "requires its step receipt"):
            self.commit(receipt, view, processing)
        self.assertIsNone(self.store.pending_proposal("p"))
        self.assertEqual(self.store.processing_attempt("p", "attempt-1")["status"], "processing")
        self.assertEqual(self.store.demo_run("p")["phase"], "processing")

    def test_candidate_coverage_cannot_change_after_reading(self):
        receipt = self.receive()
        view, processing = self.candidate(receipt)
        view["source_state"]["manifest"]["clinical_as_of"] = "2027-01-01T00:00:00+02:00"
        with self.assertRaisesRegex(ValueError, "coverage does not match"):
            self.commit(receipt, view, processing)
        self.assertIsNone(self.store.pending_proposal("p"))

    def test_read_result_requires_exact_accepted_source_revision(self):
        receipt = self.receive()
        ref = deepcopy(receipt["processing"]["target_refs"][0])
        ref["source_revision"] = "not-accepted"
        with self.assertRaisesRegex(ValueError, "accepted source revision"):
            self.store.record_processing_source_result("p", receipt["delivery_attempt_id"], "attempt-1",
                {"source_ref": ref, "outcome": "failed"})

    def test_publication_change_with_same_source_revision_invalidates_candidate(self):
        receipt = self.receive()
        view, processing = self.candidate(receipt)
        self.store.save_view("p", receipt["revision"], {"patient_id": "p", "version": receipt["revision"], "notice": "A newer confirmed view"})
        with self.assertRaisesRegex(ValueError, "confirmed pathway changed"):
            self.commit(receipt, view, processing)
        self.assertIsNone(self.store.pending_proposal("p"))

    def test_approval_rechecks_exact_baseline_after_review(self):
        receipt = self.receive()
        view, processing = self.candidate(receipt)
        proposal = self.commit(receipt, view, processing)["proposal"]
        self.store.save_view("p", receipt["revision"], {"patient_id": "p", "version": receipt["revision"], "notice": "Changed during review"})
        with self.assertRaisesRegex(ValueError, "confirmed care pathway changed"):
            self.store.decide_proposal("p", proposal["proposal_id"], "approved")
        self.assertEqual(self.store.published_view("p")["notice"], "Changed during review")

    def test_direct_publication_keeps_the_same_reading_proof(self):
        receipt = self.receive()
        view, processing = self.candidate(receipt)
        result = self.commit(receipt, view, processing, review=False)
        self.assertEqual(result["proposal"]["status"], "approved")
        self.assertEqual(self.store.published_view("p"), result["pathway"])
        self.assertEqual(len(self.store.published_history("p")), 1)

    def test_event_candidate_is_review_only_and_is_removed_from_published_view(self):
        receipt = self.receive()
        view, processing = self.candidate(receipt)
        view["patient_content_candidate"] = {
            "candidate_version": "patient-content-candidate-0.1",
            "status": "draft",
            "patient_content": {"events_by_id": {}, "copy_by_event_id": {}},
        }
        result = self.commit(receipt, view, processing)
        pending = self.store.pending_proposal("p")
        self.assertIsNotNone(pending["view"].get("patient_content_candidate"))
        self.assertNotIn("patient_content_candidate", self.store.published_view("p") or {})
        self.store.decide_proposal("p", result["proposal"]["proposal_id"], "approved")
        published = self.store.published_view("p")
        self.assertNotIn("patient_content_candidate", published)

    def test_context_update_cannot_change_event_candidate(self):
        receipt = self.receive()
        view, processing = self.candidate(receipt)
        view["patient_content_candidate"] = {"candidate_version": "patient-content-candidate-0.1", "status": "draft"}
        result = self.commit(receipt, view, processing)
        proposal_id = result["proposal"]["proposal_id"]
        changed = deepcopy(view)
        changed["patient_content_candidate"]["status"] = "replaced"
        with self.assertRaisesRegex(ValueError, "event-level patient draft"):
            self.store.update_proposal_view("p", proposal_id, changed)
        self.assertEqual(self.store.pending_proposal("p")["view"]["patient_content_candidate"]["status"], "draft")

    def test_wording_can_change_display_without_changing_clinical_fact(self):
        receipt = self.receive()
        view, processing = self.candidate(receipt)
        published = self.commit(receipt, view, processing, review=False)["pathway"]
        wording = deepcopy(published)
        wording["source_state"]["publication_base"] = self.store.published_reference("p")
        wording["wording_review"] = {"id": "wording-1"}
        wording["tracks"][0]["activities"][0]["facts"][0]["patient_text"] = "Your result is ready."
        proposal_id = self.store.save_proposal("p", receipt["revision"], wording)
        self.store.decide_proposal("p", proposal_id, "approved")
        fact = self.store.published_view("p")["tracks"][0]["activities"][0]["facts"][0]
        self.assertEqual(fact["patient_text"], "Your result is ready.")
        self.assertEqual(fact["text"], "The report is ready.")

    def test_wording_cannot_change_clinical_fact_under_existing_manifest(self):
        receipt = self.receive()
        view, processing = self.candidate(receipt)
        published = self.commit(receipt, view, processing, review=False)["pathway"]
        wording = deepcopy(published)
        wording["source_state"]["publication_base"] = self.store.published_reference("p")
        wording["wording_review"] = {"id": "wording-1"}
        wording["tracks"][0]["activities"][0]["facts"][0]["status"] = "suspected"
        with self.assertRaisesRegex(ValueError, "cannot change clinical facts"):
            self.store.save_proposal("p", receipt["revision"], wording)
        self.assertEqual(self.store.published_view("p"), published)

    def test_retry_recovery_ignores_the_previous_failed_receipt(self):
        case = load_cases()["influenza"]
        run = new_run(case, "p", "baseline", run_id="run-1")
        self.store.save_demo_run(run)
        self.store.start_demo_step("p", "run-1", 0, attempt_id="attempt-1")
        delivery = deliveries_for_run(case, run)[0]["deliveryId"]
        receipt = self.receive(context={"run_id": "run-1", "step_index": 0}, delivery_id=delivery)
        self.read(receipt, "failed")
        self.commit(receipt, demo_receipt={"delivery_id": delivery, "error": "The previous attempt failed"})
        self.store.start_demo_step("p", "run-1", 0, attempt_id="attempt-2",
            expected_inflight_attempt_id="attempt-1")
        self.receive(context={"run_id": "run-1", "step_index": 0}, attempt_id="attempt-2", delivery_id=delivery)
        recovered = resolve_run(self.store, case, "p")
        self.assertEqual(recovered["phase"], "processing")
        self.assertIsNone(recovered["error"])
        state = build_demo_state(self.store, case, "p", {})
        self.assertEqual(state["status"], "interrupted")
        self.assertIsNone(state["last_receipt"])
        self.assertEqual(state["progress"]["received"], 0)


if __name__ == "__main__":
    unittest.main()
