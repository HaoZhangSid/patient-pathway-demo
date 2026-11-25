from __future__ import annotations

import copy
import unittest
from datetime import datetime
from pathlib import Path
from typing import Any

from scripts.export_fhir_fixtures import FHIR_STATUSES, build_event_bundle, provenance_id, read_fixture


ROOT = Path(__file__).resolve().parents[1]
FIXTURE_DIR = ROOT / "data" / "synthetic"
ARCHIVE_DIR = ROOT / "data" / "archive" / "synthetic"
FORBIDDEN_INPUT_KEYS = {
    "candidateAssertions",
    "demoReviewedClinicalProjections",
    "expectedDemoReviewOutcomes",
    "expectedPathway",
    "expectedPathwayDelta",
    "replayTests",
}


def parse_instant(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def nested_keys(value: Any) -> set[str]:
    if isinstance(value, dict):
        return set(value) | set().union(*(nested_keys(child) for child in value.values()))
    if isinstance(value, list):
        return set().union(*(nested_keys(child) for child in value)) if value else set()
    return set()


def references(value: Any) -> list[str]:
    found: list[str] = []
    if isinstance(value, dict):
        reference = value.get("reference")
        if isinstance(reference, str):
            found.append(reference)
        for child in value.values():
            found.extend(references(child))
    elif isinstance(value, list):
        for child in value:
            found.extend(references(child))
    return found


class FHIRFixtureExportTests(unittest.TestCase):
    @staticmethod
    def resources(bundle: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
        return {(entry["resource"]["resourceType"], entry["resource"]["id"]): entry["resource"] for entry in bundle["entry"]}

    @staticmethod
    def history_fixture() -> tuple[dict[str, Any], list[dict[str, Any]]]:
        sources = [
            {"id": "doc-initial", "sourceRecordId": "source-initial", "content": "Influenza is suspected. PCR is ordered.", "authoredAt": "2026-02-04T09:00:00+02:00", "receivedAt": "2026-02-04T09:02:00+02:00"},
            {"id": "doc-confirmed", "sourceRecordId": "source-confirmed", "content": "The doctor confirmed influenza and started a home-care plan.", "authoredAt": "2026-02-04T12:00:00+02:00", "receivedAt": "2026-02-04T12:02:00+02:00"},
            {"id": "doc-resolved", "sourceRecordId": "source-resolved", "content": "The illness has resolved and the plan is completed.", "authoredAt": "2026-02-10T10:00:00+02:00", "receivedAt": "2026-02-10T10:02:00+02:00"},
        ]
        events = [
            {"eventId": f"event-{i}", "receivedAt": source["receivedAt"], "sourceRecordIds": [source["id"]]}
            for i, source in enumerate(sources, 1)
        ]
        condition = {
            "resourceType": "Condition", "id": "condition-1", "subject": "Patient/patient-1", "code": {"text": "Confirmed influenza"}, "clinicalStatus": "resolved",
            "clinicalStatusHistory": [
                {"status": "active", "effectiveAt": sources[0]["authoredAt"], "sourceRecordId": "doc-initial"},
                {"status": "resolved", "effectiveAt": sources[2]["authoredAt"], "sourceRecordId": "doc-resolved"},
            ],
            "verificationHistory": [
                {"status": "provisional", "effectiveAt": sources[0]["authoredAt"], "sourceRecordId": "doc-initial"},
                {"status": "confirmed", "effectiveAt": sources[1]["authoredAt"], "sourceRecordId": "doc-confirmed"},
            ],
            "codeHistory": [
                {"code": {"text": "Suspected influenza"}, "effectiveAt": sources[0]["authoredAt"], "sourceRecordId": "doc-initial"},
                {"code": {"text": "Confirmed influenza"}, "effectiveAt": sources[1]["authoredAt"], "sourceRecordId": "doc-confirmed"},
            ],
        }
        fixture = {"dataset": {"scenarioId": "history-test"}, "patient": {"id": "patient-1"}, "sourceRecords": sources, "encounters": [], "inputEvents": events, "demoReviewedClinicalProjections": [condition]}
        return fixture, events

    def test_condition_exports_only_the_diagnosis_and_status_known_at_each_event(self) -> None:
        fixture, events = self.history_fixture()
        original = copy.deepcopy(fixture)
        expected = [("active", "provisional", "Suspected influenza"), ("active", "confirmed", "Confirmed influenza"), ("resolved", "confirmed", "Confirmed influenza")]
        for event, (clinical, verification, name) in zip(events, expected):
            condition = self.resources(build_event_bundle(fixture, event))[("Condition", "condition-1")]
            self.assertEqual(condition["clinicalStatus"]["coding"][0]["code"], clinical)
            self.assertEqual(condition["verificationStatus"]["coding"][0]["code"], verification)
            self.assertEqual(condition["code"]["text"], name)
            self.assertFalse(any(key.endswith("History") for key in condition))
        self.assertEqual(fixture, original, "Exporting an early event must not mutate the source histories")

    def test_backdated_condition_change_waits_for_its_source_to_arrive(self) -> None:
        fixture, events = self.history_fixture()
        history = fixture["demoReviewedClinicalProjections"][0]["clinicalStatusHistory"]
        history[-1]["effectiveAt"] = "2026-02-04T10:00:00+02:00"
        condition = self.resources(build_event_bundle(fixture, events[1]))[("Condition", "condition-1")]
        self.assertEqual(condition["clinicalStatus"]["coding"][0]["code"], "active")

    def test_plural_source_ids_export_specimen_and_message_with_fhir_references(self) -> None:
        fixture, events = self.history_fixture()
        fixture["demoReviewedClinicalProjections"] = [
            {"resourceType": "Specimen", "id": "sample-1", "status": "available", "subject": "Patient/patient-1", "type": {"text": "Nasopharyngeal secretion"}, "collection": {"collectedDateTime": "2026-02-04T09:00:00+02:00"}, "sourceRecordIds": ["doc-initial"]},
            {"resourceType": "Communication", "id": "message-1", "status": "completed", "subject": "Patient/patient-1", "sent": "2026-02-04T12:00:00+02:00", "payload": [{"contentString": "Your result and home-care plan are available."}], "sourceDocumentIds": ["doc-confirmed"]},
            {"resourceType": "DiagnosticReport", "id": "report-1", "status": "final", "code": {"text": "Respiratory PCR"}, "subject": "Patient/patient-1", "specimen": ["Specimen/sample-1"], "sourceRecordIds": ["doc-confirmed"]},
        ]
        first = self.resources(build_event_bundle(fixture, events[0]))
        self.assertIn(("Specimen", "sample-1"), first)
        self.assertNotIn(("Communication", "message-1"), first)
        second = self.resources(build_event_bundle(fixture, events[1]))
        self.assertIn(("Communication", "message-1"), second)
        self.assertEqual(second[("DiagnosticReport", "report-1")]["specimen"], [{"reference": "Specimen/sample-1"}])
        message = second[("Communication", "message-1")]
        self.assertIn(("Provenance", provenance_id(events[1]["eventId"], message)), second)

    def test_delayed_delivery_does_not_import_an_undelivered_recovery_chart(self) -> None:
        fixture = read_fixture(FIXTURE_DIR / "case-b-type1-diabetes-foot-debridement-v0.1.json")
        event = copy.deepcopy(next(event for event in fixture["inputEvents"] if "doc-t1d-025-perioperative-diabetes-order" in event["sourceRecordIds"]))
        event["receivedAt"] = "2025-10-06T13:00:00+03:00"
        resources = self.resources(build_event_bundle(fixture, event))
        self.assertNotIn("doc-t1d-026-anaesthesia-glucose-chart", event["sourceRecordIds"])
        for resource_type, resource_id in (("MedicationRequest", "proj-assert-t1d-025-02"), ("CarePlan", "proj-assert-t1d-025-03")):
            resource = resources[(resource_type, resource_id)]
            self.assertEqual(resource["status"], "active", "A recovery chart delivered in a later event cannot complete this instruction")
            provenance = resources[("Provenance", provenance_id(event["eventId"], resource))]
            self.assertNotIn("DocumentReference/doc-t1d-026-anaesthesia-glucose-chart", references(provenance))

    def test_withheld_source_stays_unavailable_despite_its_earlier_timestamp(self) -> None:
        fixture, events = self.history_fixture()
        events[1]["sourceRecordIds"] = []
        resources = self.resources(build_event_bundle(fixture, events[2]))
        condition = resources[("Condition", "condition-1")]
        self.assertEqual(condition["verificationStatus"]["coding"][0]["code"], "provisional")
        self.assertEqual(condition["code"]["text"], "Suspected influenza")
        self.assertEqual(condition["clinicalStatus"]["coding"][0]["code"], "resolved")
        provenance = resources[("Provenance", provenance_id(events[2]["eventId"], condition))]
        self.assertNotIn("DocumentReference/doc-confirmed", references(provenance))
        self.assertIn("DocumentReference/doc-initial", references(provenance))
        self.assertIn("DocumentReference/doc-resolved", references(provenance))

    def test_provenance_keeps_prior_support_and_a_distinct_identity_for_each_event(self) -> None:
        fixture, events = self.history_fixture()
        first = self.resources(build_event_bundle(fixture, events[0]))
        final = self.resources(build_event_bundle(fixture, events[2]))
        first_condition = first[("Condition", "condition-1")]
        final_condition = final[("Condition", "condition-1")]
        first_id = provenance_id(events[0]["eventId"], first_condition)
        final_id = provenance_id(events[2]["eventId"], final_condition)
        self.assertNotEqual(first_id, final_id)
        self.assertLessEqual(len(final_id), 64)
        provenance = final[("Provenance", final_id)]
        self.assertIn("DocumentReference/doc-confirmed", references(provenance), "The retained diagnosis wording still depends on the earlier confirmation")
        self.assertIn("DocumentReference/doc-resolved", references(provenance))

    def test_strict_field_sources_remove_future_narrative_and_evidence(self) -> None:
        fixture, events = self.history_fixture()
        fixture["fixtureFormatVersion"] = "0.3"
        condition = fixture["demoReviewedClinicalProjections"][0]
        condition["note"] = [{"text": "Recovery later confirmed"}]
        condition["evidence"] = [{"detail": [{"reference": "DiagnosticReport/later-report"}]}]
        condition["fieldSources"] = {"/note/0": ["doc-resolved"], "/evidence/0": ["doc-resolved"]}
        early = self.resources(build_event_bundle(fixture, events[0]))[("Condition", "condition-1")]
        self.assertNotIn("note", early)
        self.assertNotIn("evidence", early)
        self.assertNotIn("fieldSources", early)

    def test_strict_field_history_replaces_static_final_content(self) -> None:
        fixture, events = self.history_fixture()
        fixture["fixtureFormatVersion"] = "0.3"
        fixture["demoReviewedClinicalProjections"] = [{
            "resourceType": "CarePlan", "id": "plan-1", "subject": "Patient/patient-1", "status": "active", "intent": "plan", "description": "Final instruction, not known initially", "sourceRecordIds": ["doc-initial", "doc-confirmed"],
            "fieldSources": {"/status": ["doc-initial"], "/intent": ["doc-initial"]},
            "fieldHistory": {"/description": [
                {"value": "Wait for the test result", "effectiveAt": "2026-02-04T09:00:00+02:00", "sourceDocumentIds": ["doc-initial"]},
                {"value": "Follow the confirmed home-care instruction", "effectiveAt": "2026-02-04T12:00:00+02:00", "sourceDocumentIds": ["doc-confirmed"]},
            ]},
        }]
        early = self.resources(build_event_bundle(fixture, events[0]))[("CarePlan", "plan-1")]
        later = self.resources(build_event_bundle(fixture, events[1]))[("CarePlan", "plan-1")]
        self.assertEqual(early["description"], "Wait for the test result")
        self.assertEqual(later["description"], "Follow the confirmed home-care instruction")

    def test_strict_aggregate_cannot_leave_a_second_narrative_item_unmapped(self) -> None:
        fixture, events = self.history_fixture()
        fixture["fixtureFormatVersion"] = "0.3"
        condition = fixture["demoReviewedClinicalProjections"][0]
        condition["note"] = [{"text": "Supported initial note"}, {"text": "Unmapped final note"}]
        condition["fieldSources"] = {"/note/0": ["doc-initial"]}
        with self.assertRaisesRegex(ValueError, "/note/1/text needs fieldSources or fieldHistory"):
            build_event_bundle(fixture, events[0])

    def test_strict_unavailable_required_field_fails_closed(self) -> None:
        fixture, events = self.history_fixture()
        fixture["fixtureFormatVersion"] = "0.3"
        fixture["demoReviewedClinicalProjections"] = [{
            "resourceType": "Observation", "id": "observation-1", "subject": "Patient/patient-1", "status": "final", "code": {"text": "A finding described only in a later source"},
            "sourceRecordIds": ["doc-initial", "doc-confirmed"],
            "fieldSources": {"/status": ["doc-initial"], "/code": ["doc-confirmed"]},
        }]
        with self.assertRaisesRegex(ValueError, "missing FHIR R4 required field code"):
            build_event_bundle(fixture, events[0])

    def test_strict_available_optional_field_keeps_its_exact_source_in_provenance(self) -> None:
        fixture, events = self.history_fixture()
        fixture["fixtureFormatVersion"] = "0.3"
        condition = fixture["demoReviewedClinicalProjections"][0]
        condition["note"] = [{"text": "Review of the patient's recovery"}]
        condition["fieldSources"] = {"/note": ["doc-resolved"]}
        resources = self.resources(build_event_bundle(fixture, events[2]))
        result = resources[("Condition", "condition-1")]
        self.assertEqual(result["note"], [{"text": "Review of the patient's recovery"}])
        provenance = resources[("Provenance", provenance_id(events[2]["eventId"], result))]
        self.assertIn("DocumentReference/doc-resolved", references(provenance))
        self.assertIn("DocumentReference/doc-confirmed", references(provenance))

    def test_field_dependency_does_not_create_a_future_clinical_statement(self) -> None:
        fixture, events = self.history_fixture()
        fixture["fixtureFormatVersion"] = "0.3"
        fixture["demoReviewedClinicalProjections"] = [{
            "resourceType": "MedicationStatement", "id": "later-adherence", "subject": "Patient/patient-1", "status": "active", "medicationCodeableConcept": {"text": "Example medicine"}, "sourceDocumentIds": ["doc-confirmed"],
            "fieldSources": {"/status": ["doc-confirmed"], "/medicationCodeableConcept": ["doc-initial"]},
        }]
        early = self.resources(build_event_bundle(fixture, events[0]))
        self.assertNotIn(("MedicationStatement", "later-adherence"), early)
        later = self.resources(build_event_bundle(fixture, events[1]))
        self.assertIn(("MedicationStatement", "later-adherence"), later)

    def test_misbound_reference_cannot_leak_an_undelivered_future_report(self) -> None:
        fixture, events = self.history_fixture()
        fixture["fixtureFormatVersion"] = "0.3"
        condition = fixture["demoReviewedClinicalProjections"][0]
        condition["evidence"] = [{"detail": [{"reference": "DiagnosticReport/future-report"}]}]
        # Even incorrect metadata claiming early support must not make the
        # future target appear to have been delivered.
        condition["fieldSources"] = {"/evidence": ["doc-initial"]}
        fixture["demoReviewedClinicalProjections"].append({
            "resourceType": "DiagnosticReport", "id": "future-report", "status": "final", "subject": "Patient/patient-1", "code": {"text": "Later report"}, "sourceDocumentIds": ["doc-resolved"],
        })
        with self.assertRaisesRegex(ValueError, "unresolved or future local reference.*DiagnosticReport/future-report"):
            build_event_bundle(fixture, events[0])

    def test_references_to_previously_delivered_resources_remain_valid(self) -> None:
        fixture, events = self.history_fixture()
        fixture["demoReviewedClinicalProjections"] = [
            {"resourceType": "Observation", "id": "early-result", "status": "final", "subject": "Patient/patient-1", "code": {"text": "Earlier result"}, "sourceDocumentIds": ["doc-initial"]},
            {"resourceType": "DiagnosticReport", "id": "later-report", "status": "final", "subject": "Patient/patient-1", "code": {"text": "Reviewed report"}, "result": ["Observation/early-result"], "sourceDocumentIds": ["doc-confirmed"]},
        ]
        resources = self.resources(build_event_bundle(fixture, events[1]))
        self.assertNotIn(("Observation", "early-result"), resources)
        self.assertEqual(resources[("DiagnosticReport", "later-report")]["result"], [{"reference": "Observation/early-result"}])

    def test_strict_activity_status_history_waits_for_its_completion_source(self) -> None:
        fixture, events = self.history_fixture()
        fixture["fixtureFormatVersion"] = "0.3"
        fixture["demoReviewedClinicalProjections"] = [{
            "resourceType": "CarePlan", "id": "plan-1", "subject": "Patient/patient-1", "status": "active", "intent": "plan", "sourceRecordIds": ["doc-initial", "doc-resolved"],
            "activity": [{"detail": {"status": "completed", "description": "Recorded follow-up", "statusHistory": [
                {"status": "not-started", "effectiveAt": "2026-02-04T09:00:00+02:00", "sourceDocumentIds": ["doc-initial"]},
                {"status": "completed", "effectiveAt": "2026-02-10T10:00:00+02:00", "sourceDocumentIds": ["doc-resolved"]},
            ]}}],
            "fieldSources": {"/status": ["doc-initial"], "/intent": ["doc-initial"], "/activity": ["doc-initial"]},
        }]
        early = self.resources(build_event_bundle(fixture, events[0]))[("CarePlan", "plan-1")]
        self.assertEqual(early["activity"][0]["detail"]["status"], "not-started")
        later_resources = self.resources(build_event_bundle(fixture, events[2]))
        later = later_resources[("CarePlan", "plan-1")]
        self.assertEqual(later["activity"][0]["detail"]["status"], "completed")
        provenance = later_resources[("Provenance", provenance_id(events[2]["eventId"], later))]
        self.assertIn("DocumentReference/doc-resolved", references(provenance))

    def test_field_history_can_add_a_new_nested_list_item(self) -> None:
        fixture, events = self.history_fixture()
        fixture["fixtureFormatVersion"] = "0.3"
        fixture["demoReviewedClinicalProjections"] = [{
            "resourceType": "CarePlan", "id": "plan-1", "subject": "Patient/patient-1", "status": "active", "intent": "plan", "sourceRecordIds": ["doc-initial", "doc-confirmed"],
            "fieldSources": {"/status": ["doc-initial"], "/intent": ["doc-initial"]},
            "fieldHistory": {"/note/0/text": [{"value": "Newly documented follow-up instruction", "effectiveAt": "2026-02-04T12:00:00+02:00", "sourceDocumentIds": ["doc-confirmed"]}]},
        }]
        early = self.resources(build_event_bundle(fixture, events[0]))[("CarePlan", "plan-1")]
        self.assertNotIn("note", early)
        later = self.resources(build_event_bundle(fixture, events[1]))[("CarePlan", "plan-1")]
        self.assertEqual(later["note"], [{"text": "Newly documented follow-up instruction"}])

    def test_encounter_end_waits_for_its_discharge_source(self) -> None:
        fixture, events = self.history_fixture()
        fixture["fixtureFormatVersion"] = "0.3"
        fixture["sourceRecords"][0]["encounterId"] = "stay-1"
        fixture["sourceRecords"][2]["encounterId"] = "stay-1"
        fixture["encounters"] = [{
            "id": "stay-1", "class": "inpatient", "status": "finished", "start": "2026-02-04", "end": "2026-02-10",
            "statusHistory": [
                {"status": "in-progress", "effectiveAt": "2026-02-04T09:00:00+02:00", "sourceDocumentIds": ["doc-initial"]},
                {"status": "finished", "effectiveAt": "2026-02-10T10:00:00+02:00", "sourceDocumentIds": ["doc-resolved"]},
            ],
            "fieldSources": {"/start": ["doc-initial"], "/end": ["doc-resolved"]},
        }]
        delayed_initial = copy.deepcopy(events[0])
        delayed_initial["receivedAt"] = "2026-02-10T12:00:00+02:00"
        early = self.resources(build_event_bundle(fixture, delayed_initial))[("Encounter", "stay-1")]
        self.assertEqual(early["status"], "in-progress")
        self.assertNotIn("end", early["period"])
        final = self.resources(build_event_bundle(fixture, events[2]))[("Encounter", "stay-1")]
        self.assertEqual(final["status"], "finished")
        self.assertEqual(final["period"]["end"], "2026-02-10")

    def test_medication_statement_retains_notes_and_reported_timing(self) -> None:
        fixture, events = self.history_fixture()
        fixture["demoReviewedClinicalProjections"] = [{
            "resourceType": "MedicationStatement", "id": "statement-1", "status": "active", "subject": "Patient/patient-1", "medicationCodeableConcept": {"text": "Example medicine"}, "note": [{"text": "The patient reports no missed dose."}], "reportedTiming": "Patient reported use during the previous week.", "sourceDocumentIds": ["doc-initial"],
        }]
        result = self.resources(build_event_bundle(fixture, events[0]))[("MedicationStatement", "statement-1")]
        self.assertEqual(result["note"], [{"text": "The patient reports no missed dose."}, {"text": "Patient reported use during the previous week."}])

    def test_removed_parent_cannot_leave_its_child_source_in_provenance(self) -> None:
        fixture, events = self.history_fixture()
        fixture["fixtureFormatVersion"] = "0.3"
        condition = fixture["demoReviewedClinicalProjections"][0]
        condition["note"] = [{"text": "Only displayed after a later review"}]
        condition["fieldSources"] = {"/note": ["doc-resolved"], "/note/0/text": ["doc-confirmed"]}
        resources = self.resources(build_event_bundle(fixture, events[1]))
        result = resources[("Condition", "condition-1")]
        self.assertNotIn("note", result)
        # Confirmation still legitimately supports the diagnosis, so inspect a
        # source that has no other role in this snapshot.
        condition["fieldSources"]["/note/0/text"] = ["doc-confirmed"]
        condition.pop("verificationHistory")
        condition["clinicalStatusHistory"] = condition["clinicalStatusHistory"][:1]
        condition["codeHistory"] = condition["codeHistory"][:1]
        resources = self.resources(build_event_bundle(fixture, events[1]))
        result = resources[("Condition", "condition-1")]
        provenance = resources[("Provenance", provenance_id(events[1]["eventId"], result))]
        self.assertNotIn("DocumentReference/doc-confirmed", references(provenance))

    def test_observation_components_body_site_and_report_links_survive_export(self) -> None:
        fixture, events = self.history_fixture()
        fixture["demoReviewedClinicalProjections"] = [
            {"resourceType": "Observation", "id": "bp-1", "status": "final", "code": {"text": "Blood pressure"}, "subject": "Patient/patient-1", "bodySite": {"text": "Left arm"}, "component": [{"code": {"text": "Systolic"}, "valueQuantity": {"value": 138, "unit": "mmHg"}}, {"code": {"text": "Diastolic"}, "valueQuantity": {"value": 82, "unit": "mmHg"}}], "sourceRecordIds": ["doc-initial"]},
        ]
        observation = self.resources(build_event_bundle(fixture, events[0]))[("Observation", "bp-1")]
        self.assertEqual(observation["bodySite"], {"text": "Left arm"})
        self.assertEqual([part["valueQuantity"]["value"] for part in observation["component"]], [138, 82])

    def test_future_source_and_actual_result_times_fail_export(self) -> None:
        fixture, events = self.history_fixture()
        future_source_event = dict(events[0], sourceRecordIds=["doc-resolved"])
        with self.assertRaisesRegex(ValueError, "not yet available"):
            build_event_bundle(fixture, future_source_event)
        fixture["demoReviewedClinicalProjections"] = [{"resourceType": "Observation", "id": "future-result", "status": "final", "code": {"text": "Result"}, "subject": "Patient/patient-1", "issued": "2026-02-10T10:00:00+02:00", "sourceRecordIds": ["doc-initial"]}]
        with self.assertRaisesRegex(ValueError, "future actual clinical information"):
            build_event_bundle(fixture, events[0])

    def test_incomplete_medication_projection_fails_instead_of_being_silently_omitted(self) -> None:
        fixture, events = self.history_fixture()
        fixture["demoReviewedClinicalProjections"] = [{"resourceType": "MedicationRequest", "id": "missing-medicine", "status": "active", "intent": "order", "subject": "Patient/patient-1", "sourceRecordIds": ["doc-initial"]}]
        with self.assertRaisesRegex(ValueError, "no medication identity"):
            build_event_bundle(fixture, events[0])

    def test_administration_cannot_get_its_medicine_from_a_future_order(self) -> None:
        fixture, events = self.history_fixture()
        fixture["demoReviewedClinicalProjections"] = [
            {"resourceType": "MedicationAdministration", "id": "administration-1", "status": "completed", "subject": "Patient/patient-1", "effectiveDateTime": "2026-02-04T09:00:00+02:00", "medicationRequest": "MedicationRequest/later-order", "sourceRecordIds": ["doc-initial"]},
            {"resourceType": "MedicationRequest", "id": "later-order", "status": "active", "intent": "order", "subject": "Patient/patient-1", "medicationCodeableConcept": {"text": "A medicine not yet recorded"}, "sourceRecordIds": ["doc-resolved"]},
        ]
        with self.assertRaisesRegex(ValueError, "no medication identity"):
            build_event_bundle(fixture, events[0])

    def test_medication_dosage_fields_follow_each_r4_resource_type(self) -> None:
        fixture, events = self.history_fixture()
        instruction = {"text": "A recorded example dose", "route": {"text": "Oral"}, "doseAndRate": [{"doseQuantity": {"value": 1, "unit": "mg"}}]}
        common = {"subject": "Patient/patient-1", "medicationCodeableConcept": {"text": "Example medicine"}, "dosageInstruction": [instruction], "sourceRecordIds": ["doc-initial"]}
        fixture["demoReviewedClinicalProjections"] = [
            {**common, "resourceType": "MedicationRequest", "id": "order-1", "status": "active", "intent": "order"},
            {**common, "resourceType": "MedicationStatement", "id": "statement-1", "status": "active"},
            {**common, "resourceType": "MedicationAdministration", "id": "administration-1", "status": "completed", "effectiveDateTime": "2026-02-04T09:00:00+02:00"},
        ]
        resources = self.resources(build_event_bundle(fixture, events[0]))
        self.assertEqual(resources[("MedicationRequest", "order-1")]["dosageInstruction"], [instruction])
        statement = resources[("MedicationStatement", "statement-1")]
        self.assertEqual(statement["dosage"], [instruction])
        self.assertNotIn("dosageInstruction", statement)
        administration = resources[("MedicationAdministration", "administration-1")]
        self.assertEqual(administration["dosage"]["dose"], {"value": 1, "unit": "mg"})
        self.assertEqual(administration["dosage"]["route"], {"text": "Oral"})
        self.assertNotIn("dosageInstruction", administration)
        self.assertNotIn("doseAndRate", administration["dosage"])

    def test_r4_context_and_narrative_fields_follow_each_resource_type(self) -> None:
        fixture, events = self.history_fixture()
        fixture["sourceRecords"][0]["encounterId"] = "encounter-1"
        fixture["encounters"] = [{"id": "encounter-1", "class": "ambulatory", "start": "2026-02-04T09:00:00+02:00", "end": "2026-02-04T09:01:00+02:00"}]
        common = {"subject": "Patient/patient-1", "encounter": "Encounter/encounter-1", "sourceRecordIds": ["doc-initial"]}
        medicine = {"medicationCodeableConcept": {"text": "Example medicine"}}
        fixture["demoReviewedClinicalProjections"] = [
            {**common, "resourceType": "Appointment", "id": "appointment-1", "status": "proposed", "description": "Review planned; exact time not recorded."},
            {**common, **medicine, "resourceType": "MedicationStatement", "id": "statement-1", "status": "active"},
            {**common, **medicine, "resourceType": "MedicationAdministration", "id": "administration-1", "status": "completed", "effectiveDateTime": "2026-02-04T09:00:00+02:00"},
            {**common, "resourceType": "CarePlan", "id": "plan-1", "status": "active", "intent": "plan", "code": {"text": "Recorded plan text"}},
            {**common, "resourceType": "Communication", "id": "message-1", "status": "completed", "code": {"text": "Recorded discussion text"}},
            {**common, "resourceType": "ServiceRequest", "id": "sample-order-1", "status": "active", "intent": "order", "code": {"text": "Deep tissue culture"}},
            {**common, "resourceType": "Specimen", "id": "sample-1", "status": "available", "request": "ServiceRequest/sample-order-1"},
        ]
        resources = self.resources(build_event_bundle(fixture, events[0]))
        appointment = resources[("Appointment", "appointment-1")]
        self.assertNotIn("subject", appointment)
        self.assertNotIn("encounter", appointment)
        self.assertEqual(appointment["participant"][0]["actor"], {"reference": "Patient/patient-1"})
        self.assertEqual(appointment["supportingInformation"], [{"reference": "Encounter/encounter-1"}])
        for resource_type, resource_id in (("MedicationStatement", "statement-1"), ("MedicationAdministration", "administration-1")):
            resource = resources[(resource_type, resource_id)]
            self.assertNotIn("encounter", resource)
            self.assertEqual(resource["context"], {"reference": "Encounter/encounter-1"})
        self.assertNotIn("code", resources[("CarePlan", "plan-1")])
        self.assertEqual(resources[("CarePlan", "plan-1")]["description"], "Recorded plan text")
        self.assertNotIn("code", resources[("Communication", "message-1")])
        self.assertEqual(resources[("Communication", "message-1")]["note"], [{"text": "Recorded discussion text"}])
        self.assertNotIn("encounter", resources[("Specimen", "sample-1")])
        self.assertEqual(resources[("Specimen", "sample-1")]["request"], [{"reference": "ServiceRequest/sample-order-1"}])
        self.assertEqual(resources[("ServiceRequest", "sample-order-1")]["encounter"], {"reference": "Encounter/encounter-1"})

    def test_patient_background_assertion_does_not_imply_a_missing_death_time(self) -> None:
        fixture, events = self.history_fixture()
        events[0]["candidateAssertions"] = [{"candidateResourceType": "Patient", "candidateValue": {"text": "Lives independently"}, "sourceDocumentIds": ["doc-initial"]}]
        patient = self.resources(build_event_bundle(fixture, events[0]))[("Patient", "patient-1")]
        self.assertNotIn("deceasedDateTime", patient)

    def test_influenza_order_sample_report_and_plan_keep_their_distinct_states(self) -> None:
        fixture = read_fixture(FIXTURE_DIR / "case-a-influenza-v0.1.json")
        bundles = {event["eventId"]: self.resources(build_event_bundle(fixture, event)) for event in fixture["inputEvents"]}
        assessment = bundles["flu-run-002"]
        condition = assessment[("Condition", "condition-syn-flu-001")]
        self.assertEqual(condition["clinicalStatus"]["coding"][0]["code"], "active")
        self.assertEqual(condition["verificationStatus"]["coding"][0]["code"], "provisional")
        self.assertIn("not yet confirmed", condition["code"]["text"])
        self.assertEqual(assessment[("ServiceRequest", "request-flu-pcr-001")]["status"], "active")
        self.assertNotIn(("Specimen", "specimen-flu-nasopharyngeal-001"), assessment)
        waiting_plan = assessment[("CarePlan", "careplan-flu-await-results-001")]
        self.assertEqual(waiting_plan["title"], "Wait for your result message")
        self.assertEqual(waiting_plan["status"], "active")
        self.assertNotIn("end", waiting_plan.get("period", {}))
        specimen = bundles["flu-run-003"][("Specimen", "specimen-flu-nasopharyngeal-001")]
        self.assertEqual(specimen["collection"]["collectedDateTime"], "2026-02-04T09:47:00+02:00")
        self.assertEqual(specimen["request"], [{"reference": "ServiceRequest/request-flu-pcr-001"}])
        report = bundles["flu-run-004"]
        self.assertEqual(report[("ServiceRequest", "request-flu-pcr-001")]["status"], "completed")
        self.assertEqual(report[("Observation", "obs-flu-pcr-a-001")]["specimen"], {"reference": "Specimen/specimen-flu-nasopharyngeal-001"})
        self.assertEqual(report[("DiagnosticReport", "report-flu-pcr-001")]["specimen"], [{"reference": "Specimen/specimen-flu-nasopharyngeal-001"}])
        result_note = bundles["flu-run-005"][("DocumentReference", "doc-flu-005-physician-result-note")]
        self.assertNotIn("encounter", result_note.get("context", {}))
        self.assertNotIn(("Encounter", "enc-flu-result-review-001"), bundles["flu-run-005"])
        waiting_before_message = bundles["flu-run-005"][("CarePlan", "careplan-flu-await-results-001")]
        self.assertEqual(waiting_before_message["status"], "active")
        self.assertNotIn("end", waiting_before_message.get("period", {}))
        waiting_message = bundles["flu-run-006"][("CarePlan", "careplan-flu-await-results-001")]
        self.assertEqual(waiting_message["status"], "completed")
        self.assertEqual(waiting_message["period"]["end"], "2026-02-04T12:42:00+02:00")
        result_message = bundles["flu-run-006"][("Communication", "communication-flu-result-001")]
        self.assertNotIn("encounter", result_message)
        plan = bundles["flu-run-005"][("CarePlan", "careplan-flu-home-001")]
        self.assertEqual(plan["status"], "active")
        self.assertNotIn("end", plan["period"])
        self.assertEqual([activity["detail"]["status"] for activity in plan["activity"]], ["unknown", "unknown", "not-started"])
        self.assertTrue(all(activity["detail"]["statusReason"]["text"] for activity in plan["activity"][:2]))
        self.assertTrue(any("antiviral: not prescribed" in note["text"] for note in plan["note"]))
        self.assertIn(("Communication", "communication-flu-result-001"), bundles["flu-run-006"])
        final_plan = bundles["flu-run-007"][("CarePlan", "careplan-flu-home-001")]
        self.assertEqual(final_plan["status"], "completed")
        self.assertEqual(final_plan["period"]["end"], "2026-02-10T10:15:00+02:00")
        self.assertEqual([activity["detail"]["status"] for activity in final_plan["activity"]], ["unknown", "unknown", "completed"])
        self.assertTrue(all(activity["detail"]["statusReason"]["text"] for activity in final_plan["activity"][:2]))

    def test_diabetes_keeps_stable_conditions_and_ends_temporary_treatments(self) -> None:
        fixture = read_fixture(FIXTURE_DIR / "case-b-type1-diabetes-foot-debridement-v0.1.json")
        current = {}
        snapshots = {}
        for event in fixture["inputEvents"]:
            current.update(self.resources(build_event_bundle(fixture, event)))
            for source_id in event["sourceRecordIds"]:
                snapshots[source_id] = dict(current)
        final = current
        conditions = {key: resource for key, resource in final.items() if key[0] == "Condition"}
        self.assertEqual(len(conditions), 2, "A new clinician note must not create a duplicate condition")
        self.assertEqual(conditions[("Condition", "condition-syn-t1d-001")]["clinicalStatus"]["coding"][0]["code"], "active")
        self.assertEqual(conditions[("Condition", "condition-foot-infection")]["clinicalStatus"]["coding"][0]["code"], "resolved")
        debridements = [resource for (kind, _), resource in final.items()
                       if kind == "Procedure" and "debridement" in resource.get("code", {}).get("text", "").lower()]
        self.assertEqual(len(debridements), 1, "One operation must not become several completed procedures")
        iv_key = ("MedicationRequest", "proj-assert-t1d-027-02")
        oral_key = ("MedicationRequest", "proj-assert-t1d-018-01")
        self.assertEqual(snapshots["doc-t1d-027-iv-antibiotic-order"][iv_key]["status"], "active")
        self.assertEqual(snapshots["doc-t1d-028-iv-administration-chart"][iv_key]["status"], "stopped")
        self.assertEqual(snapshots["doc-t1d-020-wound-review-week"][oral_key]["status"], "active")
        self.assertEqual(snapshots["doc-t1d-031-interim-phone-review"][oral_key]["status"], "completed")
        self.assertEqual(final[("MedicationRequest", "proj-assert-t1d-025-02")]["status"], "completed")
        self.assertEqual(final[("MedicationRequest", "proj-assert-t1d-024-02")]["status"], "active")

    def test_diabetes_discharge_preparation_and_handover_survive_export(self) -> None:
        fixture = read_fixture(FIXTURE_DIR / "case-b-type1-diabetes-foot-debridement-v0.1.json")
        current = {}
        for event in fixture["inputEvents"]:
            current.update(self.resources(build_event_bundle(fixture, event)))
        appointment = current[("CarePlan", "appointment-wound-2025-10-10")]
        self.assertIn("Arrive ten minutes early", appointment["description"])
        self.assertIn("glucose meter", appointment["description"])
        self.assertIn("No fasting", appointment["description"])
        handover = current[("Communication", "proj-assert-t1d-026-04")]
        self.assertEqual(handover["sent"], "2025-10-06T11:30:00+03:00")
        self.assertEqual(current[("Communication", "proj-assert-t1d-032-03")]["recipient"],
                         [{"display": "Regional public hospital wound clinic"}])

    def test_diabetes_culture_arrival_does_not_complete_the_hospital_stay(self) -> None:
        fixture = read_fixture(FIXTURE_DIR / "case-b-type1-diabetes-foot-debridement-v0.1.json")
        encounter_key = ("Encounter", "enc-inpatient-2025-10-05-08")
        culture_event = next(event for event in fixture["inputEvents"] if "doc-t1d-015-tissue-culture" in event["sourceRecordIds"])
        culture_resources = self.resources(build_event_bundle(fixture, culture_event))
        stay = culture_resources[encounter_key]
        self.assertEqual(stay["status"], "in-progress")
        self.assertNotIn("end", stay["period"])
        provenance = culture_resources[("Provenance", provenance_id(culture_event["eventId"], stay))]
        self.assertNotIn("DocumentReference/doc-t1d-017-discharge-summary", references(provenance))
        discharge_event = next(event for event in fixture["inputEvents"] if "doc-t1d-017-discharge-summary" in event["sourceRecordIds"])
        final = self.resources(build_event_bundle(fixture, discharge_event))[encounter_key]
        self.assertEqual(final["status"], "finished")
        self.assertEqual(final["period"]["end"], "2025-10-08")

    def test_all_case_events_export_without_future_or_expected_data(self) -> None:
        for path in sorted(FIXTURE_DIR.glob("case-*.json")):
            fixture = read_fixture(path)
            events = sorted(fixture["inputEvents"], key=lambda item: item["receivedAt"])
            seen_resources: set[tuple[str, str]] = set()

            for event in events:
                with self.subTest(case=path.name, event=event["eventId"]):
                    bundle = build_event_bundle(fixture, event)
                    self.assertEqual(bundle["resourceType"], "Bundle")
                    self.assertEqual(bundle["type"], "collection")
                    self.assertTrue(nested_keys(bundle).isdisjoint(FORBIDDEN_INPUT_KEYS))

                    resources = [entry["resource"] for entry in bundle["entry"]]
                    current_ids = {
                        (resource["resourceType"], resource["id"])
                        for resource in resources
                    }
                    self.assertEqual(len(current_ids), len(resources))

                    document_ids = {
                        resource["id"]
                        for resource in resources
                        if resource["resourceType"] == "DocumentReference"
                    }
                    self.assertEqual(document_ids, set(event["sourceRecordIds"]))

                    as_of = parse_instant(event["receivedAt"])
                    for resource in resources:
                        if resource["resourceType"] == "Encounter":
                            self.assertIn(resource["status"], FHIR_STATUSES["Encounter"])
                            period = resource.get("period", {})
                            for boundary in ("start", "end"):
                                value = period.get(boundary)
                                if isinstance(value, str) and "T" in value:
                                    self.assertLessEqual(parse_instant(value), as_of)

                    for reference in references(bundle):
                        if reference.startswith("http:") or reference.startswith("https:"):
                            continue
                        if "/" not in reference:
                            continue
                        resource_type, resource_id = reference.split("/", 1)
                        target = (resource_type, resource_id)
                        self.assertTrue(
                            target in current_ids or target in seen_resources,
                            f"{path.name} {event['eventId']} has an unresolved or future reference: {reference}",
                        )

                    seen_resources.update(current_ids)

    def test_future_encounter_is_omitted_and_not_linked_from_document(self) -> None:
        fixture = {
            "dataset": {"scenarioId": "future-encounter-test"},
            "patient": {"id": "patient-1"},
            "sourceRecords": [
                {
                    "id": "doc-1",
                    "sourceRecordId": "source-1",
                    "encounterId": "enc-future",
                    "content": "An upcoming appointment is recorded.",
                    "documentType": "Appointment note",
                    "language": "en",
                    "authoredAt": "2025-01-01T08:00:00+02:00",
                }
            ],
            "encounters": [
                {
                    "id": "enc-future",
                    "class": "ambulatory",
                    "start": "2025-01-02T10:00:00+02:00",
                    "end": "2025-01-02T10:30:00+02:00",
                    "location": "Primary care clinic",
                }
            ],
            "demoReviewedClinicalProjections": [],
        }
        event = {
            "eventId": "event-1",
            "receivedAt": "2025-01-01T09:00:00+02:00",
            "sourceRecordIds": ["doc-1"],
        }

        bundle = build_event_bundle(fixture, event)
        resources = [entry["resource"] for entry in bundle["entry"]]
        self.assertNotIn("Encounter", {resource["resourceType"] for resource in resources})
        document = next(resource for resource in resources if resource["resourceType"] == "DocumentReference")
        self.assertNotIn("context", document)

    def test_cancer_encounters_are_independent_and_keep_date_precision(self) -> None:
        fixture = read_fixture(ARCHIVE_DIR / "case-b-colorectal-cancer-v0.1.json")
        expected = {
            "crc-run-003": ("enc-crc-oncology-001", "2025-02-20"),
            "crc-run-004": ("enc-crc-oncology-treatment-review-001", "2025-11-19"),
        }
        for event in fixture["inputEvents"]:
            if event["eventId"] not in expected:
                continue
            encounter_id, encounter_date = expected[event["eventId"]]
            bundle = build_event_bundle(fixture, event)
            resources = [entry["resource"] for entry in bundle["entry"]]
            encounter = next(resource for resource in resources if resource.get("id") == encounter_id)
            self.assertEqual(encounter["status"], "finished")
            self.assertEqual(encounter["period"], {"start": encounter_date})
            document = next(
                resource for resource in resources
                if resource["resourceType"] == "DocumentReference"
            )
            self.assertEqual(
                document["context"]["encounter"][0]["reference"],
                f"Encounter/{encounter_id}",
            )

    def test_diabetes_medication_review_exports_its_date_only_encounter(self) -> None:
        fixture = read_fixture(ARCHIVE_DIR / "case-d-type2-diabetes-v0.1.json")
        event = next(event for event in fixture["inputEvents"] if event["eventId"] == "dm2-run-003")

        bundle = build_event_bundle(fixture, event)
        resources = [entry["resource"] for entry in bundle["entry"]]
        encounter = next(
            resource for resource in resources
            if resource.get("id") == "enc-dm2-medication-review-2025-10"
        )
        self.assertEqual(encounter["status"], "finished")
        self.assertEqual(encounter["period"], {"start": "2025-10-02", "end": "2025-10-02"})

        document = next(
            resource for resource in resources
            if resource.get("id") == "doc-dm2-005-medication-check"
        )
        self.assertEqual(
            document["context"]["encounter"][0]["reference"],
            "Encounter/enc-dm2-medication-review-2025-10",
        )

    def test_date_only_observation_keeps_report_time_separate(self) -> None:
        fixture = read_fixture(ARCHIVE_DIR / "case-a-pneumonia-v0.1.json")
        event = next(event for event in fixture["inputEvents"] if event["eventId"] == "cap-run-002")

        bundle = build_event_bundle(fixture, event)
        observations = {
            entry["resource"]["id"]: entry["resource"]
            for entry in bundle["entry"]
            if entry["resource"]["resourceType"] == "Observation"
        }
        crp = observations["observation-cap-crp-001"]
        self.assertEqual(crp["effectiveDateTime"], "2025-02-10")
        self.assertEqual(crp["issued"], "2025-02-10T10:02:00+02:00")
        self.assertTrue(any("specimen collection time" in note["text"] for note in crp["note"]))

    def test_date_only_encounter_remains_in_progress_until_its_end_date(self) -> None:
        fixture = read_fixture(ARCHIVE_DIR / "case-c-acute-mi-cabg-v0.1.json")
        event = next(event for event in fixture["inputEvents"] if event["eventId"] == "mi-run-002")

        bundle = build_event_bundle(fixture, event)
        encounter = next(
            entry["resource"] for entry in bundle["entry"]
            if entry["resource"].get("id") == "enc-mi-cardiology-001"
        )
        self.assertEqual(encounter["status"], "in-progress")
        self.assertEqual(encounter["period"]["start"], "2025-03-03")
        self.assertNotIn("end", encounter["period"])

    def test_patient_reported_medication_time_precision_is_preserved(self) -> None:
        fixture = read_fixture(ARCHIVE_DIR / "case-d-type2-diabetes-v0.1.json")
        expected = {
            "dm2-run-003": (
                "medstmt-dm2-patient-report-2025-10",
                "approximately two weeks",
            ),
            "dm2-run-006": (
                "medstmt-dm2-patient-report-2026-01",
                "beginning of December 2025",
            ),
        }
        for event in fixture["inputEvents"]:
            if event["eventId"] not in expected:
                continue
            statement_id, expected_note = expected[event["eventId"]]
            bundle = build_event_bundle(fixture, event)
            statement = next(
                entry["resource"] for entry in bundle["entry"]
                if entry["resource"].get("id") == statement_id
            )
            self.assertNotIn("effectivePeriod", statement)
            self.assertTrue(any(expected_note in note.get("text", "") for note in statement.get("note", [])))

    def test_cardiac_procedure_export_uses_date_precision(self) -> None:
        fixture = read_fixture(ARCHIVE_DIR / "case-c-acute-mi-cabg-v0.1.json")
        expected = {
            "mi-run-003": ("proc-mi-angio-001", "2025-03-04"),
            "mi-run-004": ("proc-mi-cabg-001", "2025-03-07"),
        }
        for event in fixture["inputEvents"]:
            if event["eventId"] not in expected:
                continue
            procedure_id, procedure_date = expected[event["eventId"]]
            bundle = build_event_bundle(fixture, event)
            procedure = next(
                entry["resource"] for entry in bundle["entry"]
                if entry["resource"].get("id") == procedure_id
            )
            self.assertEqual(procedure["performedDateTime"], procedure_date)
            self.assertNotIn("performedPeriod", procedure)

    def test_death_date_appears_only_with_death_event(self) -> None:
        fixture = read_fixture(ARCHIVE_DIR / "case-b-colorectal-cancer-v0.1.json")
        events = fixture["inputEvents"]

        for event in events[:-1]:
            bundle = build_event_bundle(fixture, event)
            patient = next(entry["resource"] for entry in bundle["entry"] if entry["resource"]["resourceType"] == "Patient")
            self.assertNotIn("deceasedDateTime", patient)

        final_bundle = build_event_bundle(fixture, events[-1])
        patient = next(entry["resource"] for entry in final_bundle["entry"] if entry["resource"]["resourceType"] == "Patient")
        self.assertEqual(patient["deceasedDateTime"], fixture["patient"]["deceasedDateTime"])

    def test_condition_uses_clinical_status_and_fhir_encounter_finished_code(self) -> None:
        fixture = read_fixture(ARCHIVE_DIR / "case-c-acute-mi-cabg-v0.1.json")
        condition = next(
            entry["resource"]
            for entry in build_event_bundle(fixture, fixture["inputEvents"][1])["entry"]
            if entry["resource"]["resourceType"] == "Condition"
        )
        self.assertIn("clinicalStatus", condition)
        self.assertNotIn("status", condition)

        case_a = read_fixture(ARCHIVE_DIR / "case-a-pneumonia-v0.1.json")
        bundle = build_event_bundle(case_a, case_a["inputEvents"][2])
        statuses = {
            entry["resource"]["id"]: entry["resource"]["status"]
            for entry in bundle["entry"]
            if entry["resource"]["resourceType"] == "Encounter"
        }
        self.assertEqual(statuses["enc-syn-cap-emergency-001"], "finished")
        self.assertEqual(statuses["enc-syn-cap-ward-001"], "in-progress")


if __name__ == "__main__":
    unittest.main()
