"""Evaluation controls: the checker must reject plausible but unsupported output."""
import copy
from hashlib import sha256
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace

from pathway_generator.config import Settings
from pathway_generator.models import BoundFact, Extraction, Fact, IngestRequest, SourceEnvelope
from pathway_generator.projection import build_pathway
from pathway_generator.presentation import add_care_steps
from scripts.evaluate_generator import (
    OfflineExtractor, Run, check_preservation, check_unknowns, check_view,
    evaluate_expectation, generate_run, match_ledger_fact, semantic_signature,
    usage_report, canonical, fact_fingerprint, reviewed_correspondence, clinical_fact_identity,
)


def source(key="source", revision="r1", predecessor=None, operation="create", content="Attend the clinic on 4 February 2026 at 09:20."):
    return SourceEnvelope(key=key, identity={"systemId": "clinic", "sourcePatientId": "external", "recordId": "booking"},
        revisionId=revision, predecessorRevisionId=predecessor, operation=operation,
        organizationId="organization", unitId="unit", authorRole="Nurse",
        authoredAt="2026-02-03T12:00:00+02:00", clinicalTime="2026-02-03",
        sourcePayload={"content": content})


def fact_from_source(record, identifier=None, **changes):
    value = dict(fact_type="appointment", activity_type="contact", activity_name="Clinic review", care_track="general", phase="assessment", status="booked",
        text=record.sourcePayload["content"], evidence_quotes=[record.sourcePayload["content"]], scheduled_start="2026-02-04T09:20:00+02:00", patient_action=True,
        fact_id=identifier, source_key=record.key, source_revision=record.revisionId, source_identity=record.identity.token(), organization_id=record.organizationId,
        author_role=record.authorRole, authored_at=record.authoredAt, clinical_time=record.clinicalTime, received_at="2026-02-03T12:05:00+02:00")
    value.update(changes)
    if identifier is None:
        clinical = Fact.model_validate({key: item for key, item in value.items() if key in Fact.model_fields}).model_dump(mode="json")
        value["fact_id"] = "fact-" + sha256(canonical([record.identity.token(), record.revisionId, 0, clinical_fact_identity(clinical)]).encode()).hexdigest()[:20]
    return BoundFact(**value)


def example_view(record=None, fact=None):
    record = record or source()
    fact = fact or fact_from_source(record)
    return add_care_steps(build_pathway("patient", [fact], [record], as_of="2026-02-03T12:10:00+02:00", version=1))


class GeneratedViewCheckerTests(unittest.TestCase):
    def setUp(self):
        self.source = source()
        self.view = example_view(self.source)
        self.history = [dict(self.source.model_dump(), received_at="2026-02-03T12:05:00+02:00")]
        self.extractions = {self.source.key: {"facts": [{key: value for key, value in fact.items() if key in Fact.model_fields} for fact in self.view["tracks"][0]["activities"][0]["facts"]]}}

    def errors(self, view=None, current=None):
        return check_view(view or self.view, self.history, current if current is not None else [self.source], "2026-02-03T12:10:00+02:00", {}, extractions=self.extractions)

    def test_valid_actual_projection_accepts_future_booking_without_future_performance(self):
        self.assertEqual(self.errors(), [])

    def test_fabricated_quote_is_rejected_even_when_the_record_exists(self):
        view = copy.deepcopy(self.view)
        view["tracks"][0]["activities"][0]["facts"][0]["evidence_quotes"] = ["Take an antibiotic before the appointment."]
        self.assertIn("unsupported_evidence", {entry["code"] for entry in self.errors(view)})

    def test_valid_quote_cannot_hide_invented_fact_or_next_action_text(self):
        view = copy.deepcopy(self.view)
        view["tracks"][0]["activities"][0]["facts"][0]["text"] = "Inject 100 units of insulin now."
        self.assertIn("projected_fact_changed", {entry["code"] for entry in self.errors(view)})
        view = copy.deepcopy(self.view)
        view["next_actions"][0]["text"] = "Inject 100 units of insulin now."
        self.assertIn("next_action_changed", {entry["code"] for entry in self.errors(view)})

    def test_correct_facts_cannot_hide_invented_card_text_or_time(self):
        view = copy.deepcopy(self.view)
        card = view["tracks"][0]["activities"][0]
        card.update(text="Inject 100 units of insulin now.", planned_start="2030-01-01T10:00:00Z")
        codes = {entry["code"] for entry in self.errors(view)}
        self.assertIn("unsupported_card_text", codes)
        self.assertIn("unsupported_card_time", codes)

    def test_each_extracted_fact_must_reach_the_actual_pathway(self):
        self.extractions["source"]["facts"].append(dict(self.extractions["source"]["facts"][0], text="Bring a medication list."))
        self.assertIn("extracted_fact_omitted", {entry["code"] for entry in self.errors()})

    def test_care_steps_cannot_drop_duplicate_or_misattribute_independent_activities(self):
        missing = copy.deepcopy(self.view)
        missing["tracks"][0]["steps"] = []
        self.assertIn("care_step_activity_membership", {entry["code"] for entry in self.errors(missing)})
        extra = copy.deepcopy(self.view)
        extra["tracks"][0]["steps"][0]["source_keys"] = ["invented-source"]
        self.assertIn("care_step_sources_differ", {entry["code"] for entry in self.errors(extra)})
        visit = copy.deepcopy(self.view)
        visit["tracks"][0]["steps"][0].update(grouping="same_recorded_visit_and_date", encounter_id="invented-visit")
        self.assertIn("different_visits_combined", {entry["code"] for entry in self.errors(visit)})

    def test_step_date_checker_uses_finnish_civil_day_for_utc_night(self):
        view = copy.deepcopy(self.view)
        view["tracks"][0]["activities"][0]["clinical_time"] = "2026-02-03T23:15:00Z"
        view["tracks"][0]["steps"][0]["clinical_date"] = "2026-02-04"
        self.assertNotIn("care_step_date_invented", {entry["code"] for entry in self.errors(view)})
        view["tracks"][0]["steps"][0]["clinical_date"] = "2026-02-03"
        self.assertIn("care_step_date_invented", {entry["code"] for entry in self.errors(view)})

    def test_superseded_or_retracted_source_cannot_leave_current_facts_or_actions(self):
        self.assertIn("inactive_or_undelivered_fact", {entry["code"] for entry in self.errors(current=[])})
        self.assertIn("inactive_next_action", {entry["code"] for entry in self.errors(current=[])})

    def test_future_received_fact_and_future_completion_are_separate_failures(self):
        view = copy.deepcopy(self.view)
        fact = view["tracks"][0]["activities"][0]["facts"][0]
        fact.update(received_at="2026-02-05T12:00:00+02:00", status="performed", performed_start="2026-02-04T09:20:00+02:00")
        codes = {entry["code"] for entry in self.errors(view)}
        self.assertIn("future_source_leakage", codes)
        self.assertIn("future_completion_leakage", codes)
        self.assertIn("terminal_next_action", codes)

    def test_missing_active_source_and_modified_catalog_link_fail(self):
        omitted = copy.deepcopy(self.view)
        omitted.update(tracks=[], next_actions=[])
        self.assertIn("active_source_omitted", {entry["code"] for entry in self.errors(omitted)})
        modified = copy.deepcopy(self.view)
        modified["tracks"][0]["activities"][0]["knowledge"] = [{"knowledgeId": "invented", "source": {"url": "https://example.invalid"}}]
        self.assertIn("unmaintained_knowledge", {entry["code"] for entry in self.errors(modified)})

    def test_equivalence_ignores_delivery_audit_but_detects_changed_dose_status_or_evidence(self):
        audit = copy.deepcopy(self.view)
        audit.update(as_of="2026-02-05T12:00:00Z", version=8)
        audit["tracks"][0]["activities"][0]["facts"][0]["received_at"] = "2026-02-05T12:00:00Z"
        self.assertEqual(semantic_signature(self.view), semantic_signature(audit))
        changed = copy.deepcopy(audit)
        changed["tracks"][0]["activities"][0]["facts"][0]["text"] = "Attend at a different time."
        self.assertNotEqual(semantic_signature(self.view), semantic_signature(changed))
        omitted = copy.deepcopy(self.view)
        omitted["next_actions"] = []
        self.assertNotEqual(semantic_signature(self.view), semantic_signature(omitted))
        track = copy.deepcopy(self.view)
        track["tracks"][0].update(status="completed", current_stage="recovery")
        self.assertNotEqual(semantic_signature(self.view), semantic_signature(track))

    def test_preserved_completed_fact_cannot_be_discarded_during_report_correction(self):
        actual = fact_from_source(self.source, fact_type="administration", activity_type="medication", activity_name="Insulin administration", status="completed", patient_action=False,
            text="Insulin 4 units was given.", occurred_at="2026-02-03T11:00:00+02:00")
        prior = example_view(self.source, actual)
        after = copy.deepcopy(prior)
        after["tracks"][0]["activities"][0]["facts"] = []
        errors = check_preservation(prior, after, [self.source.key])
        self.assertEqual(errors[0]["code"], "independent_fact_not_preserved")
        self.assertTrue(errors[0]["performed"])

    def test_scenario_expectations_check_actual_lineage_and_do_not_accept_passing_json(self):
        run = Run("case", "scenario", {}, view=self.view, history=self.history, current=[])
        expected = {"expectedCurrentKeys": ["source"], "expectedRetainedKeys": ["source"], "expectedIssueCodes": ["source_disagreement"], "patientViewChecks": []}
        errors, comparison = evaluate_expectation(run, expected)
        self.assertEqual({entry["code"] for entry in errors}, {"source_heads_differ", "expected_issue_missing"})
        self.assertEqual(comparison["expected_issue_codes"], ["source_disagreement"])

    def test_corrected_booking_cannot_leave_obsolete_linked_time_in_next_actions(self):
        old = self.source.model_dump()
        old["sourcePayload"] = {"recordType": "HospitalArrangement", "scheduledStart": "2026-02-04T09:20:00+02:00", "status": "booked"}
        new = copy.deepcopy(old)
        new.update(key="corrected", revisionId="r2", predecessorRevisionId="r1", operation="correct", links=[{"relation": "corroborates-same-arrangement", "recordKey": "source"}])
        new["sourcePayload"]["scheduledStart"] = "2026-02-04T10:20:00+02:00"
        run = Run("case", "correction", {}, view=self.view, history=[old, new], current=[new])
        expected = {"expectedCurrentKeys": ["corrected"], "expectedRetainedKeys": ["source", "corrected"], "expectedIssueCodes": [], "patientViewChecks": []}
        errors, _ = evaluate_expectation(run, expected)
        self.assertIn("superseded_arrangement_action", {entry["code"] for entry in errors})


class LedgerCoverageCheckerTests(unittest.TestCase):
    def test_broad_source_quote_cannot_hide_missing_medication_dose(self):
        expected = {"factId": "dose", "fact": "Take flucloxacillin 500 mg four times daily.", "exactQuote": "Take flucloxacillin 500 mg four times daily."}
        generic = {"fact_id": "generic", "text": "Medication advice was provided.", "activity_name": "Medication advice", "evidence_quotes": [expected["exactQuote"]]}
        self.assertFalse(match_ledger_fact(expected, [generic])["covered"])
        detailed = dict(generic, text=expected["fact"])
        self.assertTrue(match_ledger_fact(expected, [detailed])["covered"])

    def test_identical_medical_words_cannot_reverse_explicit_negation(self):
        expected = {"factId": "allergy", "fact": "The patient reported no medication allergy.", "exactQuote": "The patient reported no medication allergy."}
        reversed_fact = {"text": "The patient reported a medication allergy.", "evidence_quotes": [expected["exactQuote"]]}
        match = match_ledger_fact(expected, [reversed_fact])
        self.assertFalse(match["covered"])
        self.assertFalse(match["negation_consistent"])

    def test_structured_value_needs_both_representation_and_own_evidence(self):
        expected = {"factId": "arrival", "evidence": {"pointer": "/arrivalTime", "value": "2026-02-04T09:10:00+02:00"}}
        fact = {"arrival_time": "2026-02-04T09:10:00+02:00", "evidence_quotes": ["Attend the clinic."]}
        self.assertFalse(match_ledger_fact(expected, [fact])["covered"])
        fact["details"] = [{"value": expected["evidence"]["value"], "evidence_quote": expected["evidence"]["value"]}]
        self.assertTrue(match_ledger_fact(expected, [fact])["covered"])

    def test_iso_hour_after_letter_t_is_recognized_as_same_time_as_prose(self):
        expected = {"factId": "dose", "fact": "Cefuroxime 1.5 g was given at 18:00 on 5 October 2025.", "exactQuote": "Cefuroxime 1.5 g was given at 18:00 on 5 October 2025."}
        fact = {"text": "Cefuroxime 1.5 g was given.", "occurred_at": "2025-10-05T18:00:00+03:00", "evidence_quotes": [expected["exactQuote"]]}
        self.assertTrue(match_ledger_fact(expected, [fact])["covered"])

    def test_unknown_appointment_end_is_not_silently_filled(self):
        ledger = [{"factId": "end", "disposition": "documented_unknown", "evidence": {"pointer": "/scheduledEnd", "value": None}}]
        errors = check_unknowns("source", ledger, [{"scheduled_end": "2026-02-04T10:00:00+02:00"}])
        self.assertEqual(errors[0]["code"], "unknown_time_invented")

    def test_usage_retains_real_counts_and_does_not_invent_price_or_expose_url_credentials(self):
        settings = Settings("https://user:secret@provider.example/v1?token=hidden", "secret", "test-model", Path("unused"))
        usage = usage_report([{"mode": "model", "status": "completed", "prompt_tokens": 10, "completion_tokens": 4, "seconds": 1.2}], settings)
        self.assertEqual(usage["total_tokens"], 14)
        self.assertEqual(usage["provider_host"], "provider.example")
        self.assertIsNone(usage["cost"])
        self.assertNotIn("secret", str(usage))

    def test_correspondence_review_is_bound_to_actual_source_ledger_and_generated_facts(self):
        record = source()
        expected = {"factId": "booking", "exactQuote": record.sourcePayload["content"]}
        fact = fact_from_source(record).model_dump()
        review = {"disposition": "equivalent", "reason": "The date and appointment are retained in the generated fact.",
            "source_payload_sha256": sha256(canonical(record.sourcePayload).encode()).hexdigest(),
            "source_envelope_sha256": sha256(canonical(record.model_dump(mode="json")).encode()).hexdigest(),
            "ledger_fact_sha256": sha256(canonical(expected).encode()).hexdigest(),
            "facts": [{"fact_id": fact["fact_id"], "sha256": fact_fingerprint(fact)}]}
        self.assertTrue(reviewed_correspondence(record, expected, [fact], {}, review)["accepted"])
        changed = dict(fact, text="A different booking.")
        self.assertFalse(reviewed_correspondence(record, expected, [changed], {}, review)["accepted"])
        self.assertFalse(reviewed_correspondence(record, expected, [], {}, review)["accepted"])
        changed_ledger = dict(expected, exactQuote="A different source statement.")
        self.assertFalse(reviewed_correspondence(record, changed_ledger, [fact], {}, review)["accepted"])


class OfflineBoundaryTests(unittest.IsolatedAsyncioTestCase):
    async def test_offline_miss_never_delegates_to_configured_provider(self):
        class Delegate:
            cache = SimpleNamespace(get_cached=lambda key: None)
            calls = 0

            def cache_key(self, record):
                return "missing"

            async def extract(self, record, patient_id):
                self.calls += 1
                raise AssertionError("No API call may occur")

        delegate = Delegate()
        offline = OfflineExtractor(delegate)
        with self.assertRaisesRegex(RuntimeError, "populated extraction cache"):
            await offline.extract(source(), "patient")
        self.assertEqual(delegate.calls, 0)
        self.assertEqual(offline.missing, {"source"})

    async def test_run_executes_real_service_correction_and_stale_publication_probe(self):
        records = {"source": source(), "corrected": source("corrected", "r2", "r1", "correct", "Attend the clinic on 4 February 2026 at 10:20.")}

        class Case:
            id, patient_id = "test-case", "patient"

            def request(self, delivery):
                return IngestRequest(patient_id=self.patient_id, delivery_id=delivery["deliveryId"], received_at=delivery["receivedAt"], records=[records[key] for key in delivery["recordKeys"]],
                    patient_bindings=[{"systemId": "clinic", "sourcePatientId": "external", "patientId": self.patient_id}])

        class Extractor:
            async def extract(self, record, patient_id):
                fact = fact_from_source(record).model_dump()
                value = {key: value for key, value in fact.items() if key in Fact.model_fields}
                value["scheduled_start"] = "2026-02-04T10:20:00+02:00" if record.key == "corrected" else value["scheduled_start"]
                return Extraction(document_kind="Booking", title="Review", facts=[Fact.model_validate(value)]), {"cache_hit": True}

        deliveries = [{"deliveryId": "original", "receivedAt": "2026-02-03T12:05:00+02:00", "recordKeys": ["source"]},
                      {"deliveryId": "correction", "receivedAt": "2026-02-03T12:10:00+02:00", "recordKeys": ["corrected"]}]
        settings = Settings("", "", "no-provider", Path("unused"))
        with tempfile.TemporaryDirectory() as directory:
            run = await generate_run(Case(), "scenario", deliveries, {"baselinePrefix": 1, "processingSchedule": [{"jobId": "old"}]}, settings, Extractor(), Path(directory), {})
            baseline = await generate_run(Case(), "baseline", deliveries[:1], {}, settings, Extractor(), Path(directory), {}, capture_prefixes={1})
            snapshot = baseline.fork_states[1]
            try:
                forked = await generate_run(Case(), "forked", deliveries, {"baselinePrefix": 1}, settings, Extractor(), Path(directory), {}, initial_store=snapshot.fork(), initial_steps=baseline.steps)
            finally:
                snapshot.close()
        self.assertEqual(run.errors, [])
        self.assertEqual(forked.errors, [])
        self.assertEqual(semantic_signature(run.view), semantic_signature(forked.view))
        self.assertEqual([step["receipt"]["revision"] for step in forked.steps], [1, 2])
        self.assertFalse(run.stale_probe["stale_publication_accepted"])
        self.assertTrue(run.stale_probe["new_view_preserved"])
        self.assertEqual(run.view["next_actions"][0]["scheduled_start"], "2026-02-04T10:20:00+02:00")


if __name__ == "__main__":
    unittest.main()
