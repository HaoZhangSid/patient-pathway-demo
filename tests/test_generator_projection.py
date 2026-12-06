from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import unittest

from pathway_generator.cases import load_cases
from pathway_generator.extraction import structured_extraction
from pathway_generator.models import BoundFact, Fact, SourceEnvelope
from pathway_generator.presentation import add_care_steps
from pathway_generator.projection import build_pathway


AS_OF = "2026-05-20T12:00:00+03:00"


def source(key="note", *, record_id=None, revision="r1", system="hospital", clinical="2026-05-10T10:00:00+03:00", authored=None, links=None, operation="create", predecessor=None, effective=None, **kwargs):
    return SourceEnvelope(
        key=key, identity={"systemId": system, "sourcePatientId": "local-p", "recordId": record_id or key},
        revisionId=revision, predecessorRevisionId=predecessor, operation=operation, revisionEffectiveAt=effective, organizationId="hospital", unitId="clinic",
        authorRole="physician", authoredAt=authored or clinical, clinicalTime=clinical,
        sourcePayload={"content": "Synthetic source evidence."}, links=links or [], **kwargs,
    )


def fact(src=None, *, index=1, **kwargs):
    src = src or source()
    data = dict(
        fact_id=f"{src.key}-{index}", source_key=src.key, source_revision=src.revisionId,
        source_identity=src.identity.token(), organization_id=src.organizationId,
        author_role=src.authorRole, authored_at=src.authoredAt, clinical_time=src.clinicalTime,
        received_at=src.authoredAt, fact_type="appointment", activity_type="contact",
        activity_name="Wound clinic review", care_track="foot", phase="recovery", status="booked",
        text="Attend the wound clinic at the recorded appointment time.",
        evidence_quotes=["Synthetic source evidence."], source_links=src.links,
    )
    data.update(kwargs)
    return BoundFact(**data)


def standalone_condition(text, condition):
    """2026-11-19 起，条件本身不能证明说明现在适用；测试里的独立条件说明要带上复核结论。"""
    return {"kind": "condition", "condition": condition, "text": text, "evidence_quotes": [text],
            "context_basis": "standalone_condition", "context_evidence": [text]}


def cards(view):
    return [a for track in view["tracks"] for a in track["activities"]]


def semantic(view):
    value = deepcopy(view)
    for field in ("version", "as_of", "changes"):
        value.pop(field, None)
    for activity in cards(value):
        activity.pop("history", None)
    return value


class ProjectionTests(unittest.TestCase):
    def build(self, facts, sources=(), **kwargs):
        return build_pathway("patient", facts, list(sources), as_of=kwargs.pop("as_of", AS_OF), version=kwargs.pop("version", 1), **kwargs)

    def test_parallel_chronic_course_survives_foot_recovery(self):
        diabetes = source("diabetes")
        healing = source("healing", clinical="2026-05-15T10:00:00+03:00")
        healing.sourcePayload["content"] = "The wound has healed and dressing care is completed."
        facts = [
            fact(diabetes, fact_type="diagnosis", activity_type="diagnosis", activity_name="Type 1 diabetes", care_track="diabetes", phase="ongoing", status="active", text="Type 1 diabetes remains under ongoing care."),
            fact(healing, fact_type="outcome", activity_type="care", activity_name="Wound recovery", status="completed", text="The wound has healed and dressing care is completed.", occurred_at=healing.clinicalTime),
        ]
        view = self.build(facts, [diabetes, healing])
        tracks = {t["id"]: t for t in view["tracks"]}
        self.assertEqual(tracks["diabetes"]["status"], "active")
        self.assertEqual(tracks["foot"]["status"], "completed")
        self.assertEqual(view["summary"]["fact_count"], 2)
        self.assertEqual({k["knowledgeId"] for a in cards(view) for k in a["knowledge"]}, {"knowledge-t1d-patient", "knowledge-diabetic-foot-patient"})

    def test_future_recall_does_not_replace_current_ongoing_stage(self):
        current_source = source("current", clinical="2026-03-05T09:00:00+02:00")
        recall_source = source("recall", clinical="2026-03-05T09:00:00+02:00")
        current = fact(
            current_source,
            fact_type="diagnosis",
            activity_type="diagnosis",
            activity_name="Type 1 diabetes specialist follow-up",
            care_track="diabetes",
            phase="ongoing",
            status="active",
            text="Type 1 diabetes remains active under specialist follow-up.",
        )
        recall = fact(
            recall_source,
            fact_type="appointment",
            activity_type="contact",
            activity_name="Diabetes review",
            care_track="diabetes",
            phase="assessment",
            status="planned",
            scheduled_start="2026-09",
            patient_action=True,
            text="The diabetes clinic will contact the patient for a September 2026 review.",
        )
        view = self.build([current, recall], [current_source, recall_source], as_of="2026-03-05T09:10:00+02:00")
        diabetes = next(track for track in view["tracks"] if track["id"] == "diabetes")
        self.assertEqual(diabetes["current_stage"], "ongoing")

    def test_future_source_is_not_visible_but_known_future_booking_is(self):
        known = source("booking")
        future = source("later-result", clinical="2026-05-25T10:00:00+03:00")
        planned = fact(known, scheduled_start="2026-05-25T10:00:00+03:00", patient_action=True)
        result = fact(future, fact_type="result", activity_type="test", status="final", activity_name="MRI", occurred_at=future.clinicalTime)
        view = self.build([result, planned], [known, future])
        self.assertEqual([a["source_keys"] for a in cards(view)], [["booking"]])
        self.assertEqual(view["next_actions"][0]["scheduled_start"], planned.scheduled_start)

    def test_late_received_source_does_not_leak_into_as_of_view(self):
        src = source()
        late = fact(src, received_at="2026-05-21T10:00:00+03:00")
        self.assertEqual(self.build([late], [src])["tracks"], [])

    def test_elapsed_appointment_is_not_automatically_completed(self):
        src = source()
        view = self.build([fact(src, scheduled_start="2026-05-11T10:00:00+03:00", patient_action=True)], [src])
        self.assertEqual(cards(view)[0]["status"], "booked")
        self.assertEqual(len(view["next_actions"]), 1)

    def test_booked_arrangement_controls_mixed_preparation_group(self):
        note = source("assessment", clinical="2026-02-04T09:30:00+02:00")
        arrangement = source("sample-booking", clinical="2026-02-04T09:30:00+02:00")
        arrangement.sourcePayload["recordType"] = "HospitalArrangement"
        facts = [
            fact(note, fact_type="instruction", activity_type="test", activity_name="Nasopharyngeal sample collection", status="reported", phase="investigation", explicit_id="flu-sample", patient_action=True, text="No fasting was requested."),
            fact(arrangement, fact_type="appointment", activity_type="test", activity_name="Laboratory collection", status="booked", phase="investigation", explicit_id="flu-sample", patient_action=True, scheduled_start="2026-02-04T09:45:00+02:00", text="Attend the sampling reception at 09:45."),
        ]
        view = self.build(facts, [note, arrangement], as_of="2026-02-04T09:40:00+02:00")
        card = cards(view)[0]
        self.assertEqual(card["status"], "booked")
        self.assertEqual(view["next_actions"][0]["status"], "booked")
        self.assertEqual(view["next_actions"][0]["scheduled_start"], "2026-02-04T09:45:00+02:00")

    def test_completed_visit_removes_its_one_time_preparation_task(self):
        note = source("triage", clinical="2026-02-04T08:15:00+02:00")
        fulfilled = source("visit-fulfilled", clinical="2026-02-04T09:20:00+02:00")
        facts = [
            fact(note, fact_type="instruction", activity_type="communication", activity_name="Assessment preparation", care_track="respiratory", phase="assessment", status="active", patient_action=True, text="Bring identification to the reception."),
            fact(note, fact_type="appointment", activity_type="contact", activity_name="Physician assessment", care_track="respiratory", phase="assessment", status="booked", patient_action=True, explicit_id="visit", scheduled_start="2026-02-04T09:20:00+02:00", text="Attend the physician assessment."),
            fact(fulfilled, fact_type="appointment", activity_type="contact", activity_name="Physician assessment", care_track="respiratory", phase="assessment", status="completed", patient_action=False, explicit_id="visit", scheduled_start="2026-02-04T09:20:00+02:00", text="The physician assessment was completed."),
        ]
        view = self.build(facts, [note, fulfilled], as_of="2026-02-04T10:00:00+02:00")
        self.assertFalse(any("Bring identification" in action["text"] for action in view["next_actions"]))

    def test_two_same_day_tests_with_distinct_ids_are_not_merged(self):
        src = source()
        facts = [fact(src, index=i, fact_type="order", activity_type="test", activity_name="Blood glucose", status="ordered", phase="investigation", explicit_id=f"order-{i}", scheduled_start="2026-05-10") for i in (1, 2)]
        view = self.build(facts, [src])
        self.assertEqual(len(cards(view)), 2)
        self.assertEqual(len({a["id"] for a in cards(view)}), 2)

    def test_real_type1_diabetes_bookings_keep_sampling_and_review_separate(self):
        case = load_cases()["type1-diabetes"]
        note = case.records["doc-t1d-021-wound-healed"]
        labs = case.records["arr-t1d-annual-labs-original"]
        review = case.records["arr-t1d-annual-review-original"]
        quote = next(line for line in note.sourcePayload["content"].splitlines() if line.startswith("Continuing-care booking:"))

        note_facts = []
        for index, name, activity_type, start, arrival in (
            (1, "Laboratory collection", "test", "2026-03-05T07:30:00+02:00", "2026-03-05T07:20:00+02:00"),
            (2, "Diabetes review", "contact", "2026-03-05T09:00:00+02:00", "2026-03-05T08:50:00+02:00"),
        ):
            row = Fact(
                fact_type="appointment", activity_type=activity_type, activity_name=name,
                care_track="foot", phase="investigation" if activity_type == "test" else "assessment",
                status="booked", text=quote, evidence_quotes=[quote], scheduled_start=start,
                arrival_time=arrival, patient_action=True,
            )
            note_facts.append(BoundFact(
                **row.model_dump(), fact_id=f"note-{index}", source_key=note.key,
                source_revision=note.revisionId, source_identity=note.identity.token(),
                organization_id=note.organizationId, author_role=note.authorRole,
                authored_at=note.authoredAt, clinical_time=note.clinicalTime,
                received_at="2025-11-14T09:15:00+02:00", source_links=note.links,
            ))

        shared_preparation = Fact(
            fact_type="instruction", activity_type="care", activity_name="Diabetes appointment preparation",
            care_track="foot", phase="assessment", status="active",
            text="Arrive ten minutes before each appointment with identification, the medication list and meter; no fasting was requested for these ordered tests.",
            evidence_quotes=[quote], patient_action=True,
        )
        note_facts.append(BoundFact(
            **shared_preparation.model_dump(), fact_id="note-preparation", source_key=note.key,
            source_revision=note.revisionId, source_identity=note.identity.token(),
            organization_id=note.organizationId, author_role=note.authorRole,
            authored_at=note.authoredAt, clinical_time=note.clinicalTime,
            received_at="2025-11-14T09:15:00+02:00", source_links=note.links,
        ))

        def bind_arrangement(source_record):
            extracted = structured_extraction(source_record)
            rows = []
            for index, row in enumerate(extracted.facts, 1):
                rows.append(BoundFact(
                    **row.model_dump(), fact_id=f"{source_record.key}-{index}",
                    source_key=source_record.key, source_revision=source_record.revisionId,
                    source_identity=source_record.identity.token(),
                    organization_id=source_record.organizationId, author_role=source_record.authorRole,
                    authored_at=source_record.authoredAt, clinical_time=source_record.clinicalTime,
                    received_at="2025-11-14T09:15:00+02:00", source_links=source_record.links,
                ))
            return rows

        view = self.build(note_facts, [note], as_of="2025-11-15T12:00:00+02:00")
        view = self.build(note_facts + bind_arrangement(labs), [note, labs], previous=view, version=2,
                          as_of="2025-11-15T12:00:00+02:00")
        view = self.build(note_facts + bind_arrangement(labs) + bind_arrangement(review), [note, labs, review],
                          previous=view, version=3, as_of="2025-11-15T12:00:00+02:00")
        appointment_cards = [activity for activity in cards(view) if any(
            row["fact_type"] == "appointment" for row in activity["facts"])]
        self.assertEqual(len(appointment_cards), 2)
        by_start = {activity["planned_start"]: activity for activity in appointment_cards}
        self.assertEqual(set(by_start), {
            "2026-03-05T07:30:00+02:00", "2026-03-05T09:00:00+02:00"})
        self.assertEqual(by_start["2026-03-05T07:30:00+02:00"]["arrival_time"], "2026-03-05T07:20:00+02:00")
        self.assertEqual(by_start["2026-03-05T09:00:00+02:00"]["arrival_time"], "2026-03-05T08:50:00+02:00")
        lab = by_start["2026-03-05T07:30:00+02:00"]
        review_visit = by_start["2026-03-05T09:00:00+02:00"]
        lab_ids = {row.get("explicit_id") for row in lab["facts"]}
        review_ids = {row.get("explicit_id") for row in review_visit["facts"]}
        self.assertIn("t1d-annual-labs", lab_ids)
        self.assertNotIn("t1d-annual-review", lab_ids)
        self.assertIn("t1d-annual-review", review_ids)
        self.assertNotIn("t1d-annual-labs", review_ids)

        snapshot = {"snapshot_id": "offline", "links": {"version": "offline", "sources": [], "entries": []},
                    "explanations": {"catalogId": "offline", "version": "offline", "sources": [], "entries": []}}
        patient_view = add_care_steps(view, snapshot)
        display = {activity["planned_start"]: activity["patient_display"]
                   for activity in cards(patient_view) if any(row["fact_type"] == "appointment" for row in activity["facts"])}
        lab_display = display["2026-03-05T07:30:00+02:00"]
        review_display = display["2026-03-05T09:00:00+02:00"]
        self.assertIn("ground-floor sampling reception", lab_display["location"])
        self.assertNotIn("Diabetes Clinic reception 3", lab_display["location"])
        self.assertIn("Diabetes Clinic reception 3", review_display["location"])
        self.assertNotIn("ground-floor sampling reception", review_display["location"])
        self.assertEqual(set(action["activity_id"] for action in patient_view["next_actions"]),
                         {lab["id"], review_visit["id"]})
        self.assertFalse(any("09:00" in line or "Diabetes Clinic reception 3" in line
                             for line in lab_display["preparation"]))
        self.assertFalse(any("07:30" in line or "ground-floor sampling" in line or "No fasting" in line
                             for line in review_display["preparation"]))

    def test_split_activity_keeps_ids_unique_and_precise_child_keeps_parent_id(self):
        preparation_source = source("preparation", record_id="shared-record")
        review_source = source("review", record_id="review-record")
        preparation = fact(
            preparation_source,
            fact_type="instruction",
            activity_type="test",
            activity_name="Blood and spot-urine collection preparation",
            care_track="diabetes",
            phase="ongoing",
            status="active",
            patient_action=True,
            text="Attend the recorded blood and spot-urine collection.",
        )
        review = fact(
            review_source,
            fact_type="appointment",
            activity_type="contact",
            activity_name="Annual diabetes physician review",
            care_track="diabetes",
            phase="ongoing",
            status="booked",
            explicit_id="annual-review",
            patient_action=True,
            scheduled_start="2026-05-21T09:00:00+03:00",
            text="Attend the annual diabetes physician review.",
        )
        from pathway_generator.projection import _aliases
        parent = {
            "id": "act-parent-review",
            "identity_aliases": _aliases([preparation, review]),
            "history": [],
        }
        view = self.build([preparation, review], [preparation_source, review_source], previous={"tracks": [{"activities": [parent]}]}, version=2)
        activities = cards(view)
        self.assertEqual(len(activities), 2)
        self.assertEqual(len({activity["id"] for activity in activities}), 2)
        self.assertEqual(next(activity for activity in activities if activity["title"] == review.activity_name)["id"], parent["id"])
        self.assertNotEqual(next(activity for activity in activities if activity["title"] == preparation.activity_name)["id"], parent["id"])

    def test_unidentified_result_cannot_bridge_distinct_same_time_orders(self):
        order = source("orders")
        result = source("result")
        facts = [fact(order, index=i, fact_type="order", activity_type="test", activity_name="Blood glucose", status="ordered", explicit_id=f"order-{i}", occurred_at=order.clinicalTime, encounter_id="enc") for i in (1, 2)]
        facts.append(fact(result, fact_type="result", activity_type="test", activity_name="Blood glucose", status="final", occurred_at=order.clinicalTime, encounter_id="enc"))
        self.assertEqual(len(cards(self.build(facts, [order, result]))), 3)

    def test_multiple_document_links_cannot_bridge_distinct_orders(self):
        a, b = source("order-a"), source("order-b")
        result = source("result", links=[{"relation": "fulfills-order", "recordKey": s.key} for s in (a, b)])
        facts = [fact(s, fact_type="order", activity_type="test", activity_name="Blood glucose", status="ordered", explicit_id=s.key) for s in (a, b)]
        facts.append(fact(result, fact_type="result", activity_type="test", activity_name="Blood glucose", status="final"))
        view = self.build(facts, [a, b, result])
        self.assertEqual(len(cards(view)), 3)
        self.assertIn("ambiguous_activity_link", [i["code"] for i in view["issues"]])

    def test_explicit_fulfills_order_link_joins_different_test_wording_to_one_order(self):
        order_source = source("pcr-order")
        sample_source = source("pcr-sample", clinical="2026-05-10T09:47:00+03:00", links=[{"relation": "fulfills-order", "recordKey": order_source.key}])
        order = fact(order_source, fact_type="order", activity_type="test", activity_name="Nasopharyngeal respiratory virus PCR panel", care_track="respiratory", phase="investigation", status="ordered", explicit_id=None)
        sample_record_order = fact(sample_source, fact_type="order", activity_type="test", activity_name="Influenza A, influenza B and SARS-CoV-2 PCR panel", care_track="respiratory", phase="investigation", status="ordered", explicit_id=None)
        view = self.build([order, sample_record_order], [order_source, sample_source])
        self.assertEqual(len(cards(view)), 1)
        self.assertEqual(set(cards(view)[0]["source_keys"]), {"pcr-order", "pcr-sample"})

    def test_equal_local_ids_in_different_systems_are_not_identity(self):
        a, b = source("a", system="hospital-a"), source("b", system="hospital-b")
        facts = [fact(s, fact_type="procedure", activity_type="procedure", activity_name="Debridement", status="performed", explicit_id="operation-12", encounter_id="local-enc", occurred_at="2026-05-10T10:00:00+03:00") for s in (a, b)]
        self.assertEqual(len(cards(self.build(facts, [a, b]))), 2)

    def test_repeated_actions_in_one_record_have_unique_ids(self):
        src = source()
        facts = [fact(src, index=i, fact_type="measurement", activity_type="measurement", activity_name="Blood glucose", care_track="diabetes", status="reported", occurred_at=f"2026-05-10T{hour}:00:00+03:00") for i, hour in enumerate(("10", "12"), 1)]
        self.assertEqual(len({a["id"] for a in cards(self.build(facts, [src]))}), 2)

    def test_same_day_similarity_without_identity_is_reported_as_ambiguous(self):
        a, b = source("a"), source("b")
        facts = [fact(s, fact_type="procedure", activity_type="procedure", activity_name="Debridement", status="performed", occurred_at="2026-05-10") for s in (a, b)]
        view = self.build(facts, [a, b])
        self.assertEqual(len(cards(view)), 2)
        self.assertIn("ambiguous_activity_match", [issue["code"] for issue in view["issues"]])

    def test_exact_operation_and_encounter_evidence_can_combine_duplicate_notes(self):
        a = source("operation")
        b = source("summary", clinical="2026-05-13T10:00:00+03:00")
        facts = [fact(s, fact_type="procedure", activity_type="procedure", activity_name="Left foot debridement", status="performed", occurred_at="2026-05-10", encounter_id="encounter-7") for s in (a, b)]
        activity = cards(self.build(facts, [a, b]))[0]
        self.assertEqual(activity["source_keys"], ["operation", "summary"])
        self.assertEqual(len(activity["facts"]), 2)

    def test_document_link_matches_only_its_relevant_action(self):
        order = source("orders")
        performed = source("operative", links=[{"relation": "fulfills-order", "recordKey": "orders"}])
        facts = [
            fact(order, index=1, fact_type="order", activity_type="procedure", activity_name="Left foot debridement", status="ordered", phase="treatment"),
            fact(order, index=2, fact_type="order", activity_type="procedure", activity_name="Right knee aspiration", status="ordered", phase="treatment"),
            fact(performed, index=1, fact_type="procedure", activity_type="procedure", activity_name="Left foot debridement", status="performed", phase="treatment", performed_start="2026-05-10T11:00:00+03:00"),
            fact(performed, index=2, fact_type="procedure", activity_type="procedure", activity_name="Regional anaesthesia", status="performed", phase="treatment", performed_start="2026-05-10T10:45:00+03:00"),
        ]
        view = self.build(facts, [order, performed])
        self.assertEqual(len(cards(view)), 3)
        debridement = next(a for a in cards(view) if a["title"] == "Left foot debridement")
        self.assertEqual(len(debridement["facts"]), 2)
        self.assertEqual(debridement["status"], "performed")
        self.assertEqual(len(next(a for a in cards(view) if a["title"] == "Regional anaesthesia")["facts"]), 1)

    def test_consent_completion_does_not_complete_the_planned_procedure(self):
        src = source()
        facts = [
            fact(src, index=1, fact_type="procedure", activity_type="procedure", activity_name="Wound debridement", status="planned", scheduled_start="2026-05-21", patient_action=True),
            fact(src, index=2, fact_type="communication", activity_type="procedure", activity_name="Wound debridement", status="completed", text="The patient consented to the planned debridement."),
        ]
        view = self.build(facts, [src])
        self.assertEqual(cards(view)[0]["status"], "planned")
        self.assertIsNone(cards(view)[0]["performed_start"])

    def test_operative_facets_and_negative_findings_remain_one_operation(self):
        src = source()
        src.sourcePayload["documentType"] = "Operative note"
        facts = [
            fact(src, index=1, fact_type="procedure", activity_type="procedure", activity_name="Left foot incision drainage and debridement", status="performed", occurred_at="2026-05-10", text="Incision, drainage and debridement were performed."),
            fact(src, index=2, fact_type="procedure", activity_type="procedure", activity_name="Left foot soft tissue debridement", status="performed", occurred_at="2026-05-10", text="Non-viable soft tissue was removed."),
            fact(src, index=3, fact_type="procedure", activity_type="procedure", activity_name="Left foot bone removal", status="confirmed", occurred_at="2026-05-10", is_negated=True, text="No bone was removed."),
            fact(src, index=4, fact_type="result", activity_type="procedure", activity_name="Left foot wound exploration findings", status="confirmed", occurred_at="2026-05-10", text="The operative findings are recorded."),
        ]
        view = self.build(facts, [src])
        self.assertEqual(len(cards(view)), 1)
        self.assertEqual(cards(view)[0]["title"], facts[0].activity_name)
        self.assertEqual(cards(view)[0]["status"], "performed")
        self.assertEqual(len(cards(view)[0]["facts"]), len(facts))

    def test_ambiguous_link_does_not_merge_two_possible_orders(self):
        order = source("orders")
        actual = source("actual", links=[{"relation": "fulfills-order", "recordKey": "orders"}])
        facts = [fact(order, index=i, fact_type="order", activity_type="test", activity_name="Blood glucose", status="ordered", explicit_id=f"order-{i}") for i in (1, 2)]
        facts.append(fact(actual, fact_type="result", activity_type="test", activity_name="Blood glucose", status="final"))
        view = self.build(facts, [order, actual])
        self.assertEqual(len(cards(view)), 3)
        self.assertIn("ambiguous_activity_link", [issue["code"] for issue in view["issues"]])

    def test_planned_scan_and_actual_scan_keep_distinct_times_and_report_availability(self):
        booking = source("scan-order")
        completion = source("scan-completion", clinical="2026-05-12T13:45:00+03:00", links=[{"relation": "performance-of", "recordKey": "scan-order"}])
        report = source("scan-report", clinical="2026-05-13T09:00:00+03:00", links=[{"relation": "report-of", "recordKey": "scan-order"}])
        facts = [
            fact(booking, fact_type="order", activity_type="test", activity_name="Left foot MRI", status="booked", scheduled_start="2026-05-12T11:00:00+03:00", arrival_time="2026-05-12T10:30:00+03:00", patient_action=True),
            fact(completion, fact_type="procedure", activity_type="test", activity_name="Left foot MRI", status="performed", performed_start="2026-05-12T11:05:00+03:00", performed_end="2026-05-12T11:35:00+03:00"),
        ]
        earlier = self.build(facts, [booking, completion])
        self.assertEqual(len(cards(earlier)), 1)
        activity = cards(earlier)[0]
        self.assertEqual(activity["planned_start"], "2026-05-12T11:00:00+03:00")
        self.assertEqual(activity["performed_end"], "2026-05-12T11:35:00+03:00")
        self.assertEqual(activity["status"], "performed")
        self.assertEqual(earlier["next_actions"], [])
        facts.append(fact(report, fact_type="result", activity_type="test", activity_name="Left foot MRI report", status="final", text="The source report records the findings."))
        final = self.build(facts, [booking, completion, report], previous=earlier, version=2)
        self.assertEqual(cards(final)[0]["id"], activity["id"])
        self.assertEqual(cards(final)[0]["status"], "final")
        self.assertEqual(cards(final)[0]["performed_start"], "2026-05-12T11:05:00+03:00")

    def test_report_correction_does_not_refute_a_physicians_diagnosis(self):
        doctor = source("diagnosis", authored="2026-05-11T11:30:00+03:00")
        report = source("report", clinical="2026-05-11T12:00:00+03:00", authored="2026-05-11T12:55:00+03:00", operation="correct", predecessor="original", effective="2026-05-11T12:55:00+03:00")
        diagnosed = fact(doctor, fact_type="diagnosis", activity_type="diagnosis", activity_name="Influenza A", care_track="respiratory", phase="assessment", status="confirmed", text="The physician records confirmed influenza A.")
        corrected = fact(report, fact_type="result", activity_type="test", activity_name="Influenza PCR", care_track="respiratory", phase="investigation", status="final", text="Influenza A RNA was not detected in the corrected report.", is_negated=True)
        view = self.build([diagnosed, corrected], [doctor, report])
        self.assertEqual(view["summary"]["current_diagnoses"][0]["status"], "confirmed")
        self.assertTrue(any(a["knowledge"] for a in cards(view)))
        report_activity = next(a for a in cards(view) if a["source_keys"] == ["report"])
        self.assertEqual(report_activity["source_operations"], {"report": "correct"})
        patient_view = add_care_steps(view)
        alert = patient_view["patient_summary"]["assessment_alerts"][0]
        self.assertEqual(alert["source_keys"], ["report"])
        self.assertEqual(alert["fact_ids"], [corrected.fact_id])
        self.assertEqual(alert["activity_id"], report_activity["id"])

    def test_explicit_physician_reassessment_removes_corrected_report_alert(self):
        doctor = source("diagnosis", record_id="doctor-note", clinical="2026-05-11T11:30:00+03:00", authored="2026-05-11T11:30:00+03:00")
        report = source("report", record_id="lab-report", clinical="2026-05-11T12:00:00+03:00", authored="2026-05-11T12:55:00+03:00", operation="correct", predecessor="original", effective="2026-05-11T12:55:00+03:00")
        review = source("review", record_id="doctor-review", clinical="2026-05-11T13:00:00+03:00", authored="2026-05-11T13:00:00+03:00", links=[
            {"relation": "updates-current-diagnosis", "recordKey": "diagnosis"},
            {"relation": "based-on-report", "recordKey": "report"},
        ])
        doctor.sourcePayload["conditionEpisodeId"] = "episode"
        review.sourcePayload["conditionEpisodeId"] = "episode"
        diagnosed = fact(doctor, fact_type="diagnosis", activity_type="diagnosis", activity_name="Influenza A", care_track="respiratory", phase="assessment", status="confirmed", text="The physician records confirmed influenza A.")
        corrected = fact(report, fact_type="result", activity_type="test", activity_name="Influenza A RNA PCR", care_track="respiratory", phase="investigation", status="final", text="Influenza A RNA was not detected in the corrected report.", is_negated=True)
        withdrawn = fact(review, fact_type="diagnosis", activity_type="diagnosis", activity_name="Influenza A diagnostic review", care_track="respiratory", phase="assessment", status="refuted", is_negated=True, text="The physician withdraws the previous influenza A confirmation.")
        current = fact(review, index=2, fact_type="diagnosis", activity_type="diagnosis", activity_name="Acute respiratory illness assessment", care_track="respiratory", phase="assessment", status="confirmed", text="The current assessment is acute respiratory illness; its cause is not yet confirmed.")

        before_review = add_care_steps(self.build([diagnosed, corrected], [doctor, report]))
        self.assertEqual(len(before_review["patient_summary"]["assessment_alerts"]), 1)
        after_review = add_care_steps(self.build([diagnosed, corrected, withdrawn, current], [doctor, report, review], previous=before_review, version=2))
        self.assertFalse(after_review["patient_summary"]["assessment_alerts"])
        self.assertEqual(len(after_review["summary"]["current_diagnoses"]), 1)
        self.assertIn("cause is not yet confirmed", after_review["summary"]["current_diagnoses"][0]["text"])

    def test_explicit_physician_reassessment_updates_current_judgment_and_knowledge(self):
        doctor = source("diagnosis")
        review = source("review", clinical="2026-05-12T10:00:00+03:00", links=[{"relation": "updates-current-diagnosis", "recordKey": "diagnosis"}])
        diagnosed = fact(doctor, fact_type="diagnosis", activity_type="diagnosis", activity_name="Influenza A", care_track="respiratory", phase="assessment", status="confirmed", text="The physician records confirmed influenza A.")
        before = self.build([diagnosed], [doctor])
        withdrawn = fact(review, fact_type="diagnosis", activity_type="diagnosis", activity_name="Prior influenza confirmation", care_track="respiratory", phase="assessment", status="refuted", is_negated=True, text="The physician withdraws the previous confirmation; the respiratory illness remains unexplained.")
        view = self.build([diagnosed, withdrawn], [doctor, review], previous=before, version=2)
        self.assertEqual(len(cards(view)), 1)
        activity = cards(view)[0]
        self.assertEqual(activity["status"], "refuted")
        self.assertEqual(activity["knowledge"], [])
        self.assertEqual(view["summary"]["current_diagnoses"], [])
        self.assertEqual(len(activity["facts"]), 2)
        self.assertEqual(activity["history"][0]["activity"]["status"], "confirmed")
        self.assertEqual(view["changes"]["updated"], [activity["id"]])

    def test_symptoms_and_measurements_do_not_create_diagnosis_or_disease_knowledge(self):
        src = source()
        symptoms = fact(src, fact_type="symptom", activity_type="background", activity_name="Fever and cough", care_track="respiratory", phase="assessment", status="reported", text="The patient reports fever and cough.")
        view = self.build([symptoms], [src])
        self.assertEqual(view["summary"]["current_diagnoses"], [])
        self.assertEqual(cards(view)[0]["knowledge"], [])
        self.assertEqual(view["next_actions"], [])

    def test_current_summary_uses_latest_clinician_assessment_of_same_episode(self):
        early, later = source("early"), source("later", clinical="2026-05-12T10:00:00+03:00")
        early.sourcePayload["conditionEpisodeId"] = "episode"
        later.sourcePayload["conditionEpisodeId"] = "episode"
        facts = [
            fact(early, fact_type="diagnosis", activity_type="diagnosis", activity_name="Suspected influenza A", care_track="respiratory", status="suspected", phase="assessment", text="Influenza A is suspected, pending testing."),
            fact(later, fact_type="diagnosis", activity_type="diagnosis", activity_name="Influenza A diagnosis", care_track="respiratory", status="confirmed", phase="assessment", text="The physician confirms influenza A."),
        ]
        view = self.build(facts, [early, later])
        self.assertEqual([d["text"] for d in view["summary"]["current_diagnoses"]], [facts[1].text])
        earlier_card = next(a for a in cards(view) if a["status"] == "suspected")
        self.assertEqual(earlier_card["assessment_currency"], "earlier")
        self.assertEqual(earlier_card["facts"][0]["status"], "suspected")

    def test_confirmed_resolution_closes_episode_and_retires_earlier_tasks(self):
        early, final = source("early"), source("final", clinical="2026-05-12T10:00:00+03:00")
        final.sourcePayload["content"] = "The acute illness episode is resolved. Contact the health centre if symptoms return."
        facts = [
            fact(early, activity_type="communication", fact_type="instruction", activity_name="Visit preparation", care_track="respiratory", status="active", patient_action=True, phase="assessment"),
            fact(final, index=1, activity_type="diagnosis", fact_type="outcome", activity_name="Respiratory episode resolution", care_track="respiratory", status="confirmed", phase="recovery", text="The acute illness episode is resolved."),
            fact(final, index=2, activity_type="care", fact_type="instruction", activity_name="Return contact", care_track="respiratory", status="conditional", patient_action=True, phase="recovery", text="Contact the health centre if symptoms return.",
                 instruction_scope=standalone_condition("Contact the health centre if symptoms return.", "if symptoms return")),
        ]
        view = self.build(facts, [early, final])
        self.assertEqual(view["tracks"][0]["status"], "completed")
        self.assertEqual([a["text"] for a in view["next_actions"]], [facts[2].text])

    def test_discharge_does_not_mean_the_wound_episode_is_healed(self):
        src = source()
        discharged = fact(src, fact_type="care_transition", activity_type="care", activity_name="Hospital discharge", status="completed", phase="recovery", text="The patient was discharged home with ongoing wound care.")
        self.assertEqual(self.build([discharged], [src])["tracks"][0]["status"], "active")

    def test_acute_episode_closure_retires_perioperative_tasks_but_keeps_diabetes_plan(self):
        perioperative = source("perioperative")
        chronic = source("chronic")
        healed = source("healed", clinical="2026-05-15T10:00:00+03:00")
        perioperative.sourcePayload["conditionEpisodeId"] = "acute-foot"
        healed.sourcePayload["conditionEpisodeId"] = "acute-foot"
        healed.sourcePayload["content"] = "The wound episode has resolved."
        chronic.sourcePayload["conditionEpisodeId"] = "long-term-diabetes"
        facts = [
            fact(perioperative, activity_type="care", fact_type="instruction", activity_name="Perioperative fasting", care_track="diabetes", status="active", phase="treatment", patient_action=True, text="Follow the prescribed fasting instructions for this operation."),
            fact(chronic, activity_type="care", fact_type="instruction", activity_name="Continuing diabetes monitoring", care_track="diabetes", status="active", phase="ongoing", patient_action=True, text="Continue the existing home monitoring plan."),
            fact(healed, activity_type="care", fact_type="outcome", activity_name="Wound episode resolution", status="completed", phase="recovery", text="The wound episode has resolved."),
        ]
        view = self.build(facts, [perioperative, chronic, healed])
        self.assertEqual([a["text"] for a in view["next_actions"]], [facts[1].text])
        self.assertEqual(next(t for t in view["tracks"] if t["id"] == "diabetes")["status"], "active")

    def test_presentation_bundles_keep_all_facts_and_individual_conditions(self):
        src = source()
        facts = [
            fact(src, index=1, fact_type="symptom", activity_type="background", activity_name="Fever", status="reported", phase="assessment", text="The patient reports fever."),
            fact(src, index=2, fact_type="context", activity_type="background", activity_name="Living situation", status="reported", phase="assessment", text="The patient lives with family."),
            fact(src, index=3, fact_type="instruction", activity_type="communication", activity_name="Rest", status="active", phase="recovery", patient_action=True, text="Rest as advised."),
            fact(src, index=4, fact_type="instruction", activity_type="communication", activity_name="Urgent contact", status="conditional", phase="recovery", patient_action=True, text="Call if the recorded warning symptoms develop.",
                 instruction_scope=standalone_condition("Call if the recorded warning symptoms develop.", "if the recorded warning symptoms develop")),
        ]
        view = self.build(facts, [src])
        self.assertEqual(len(cards(view)), 2)
        self.assertEqual(sum(len(a["facts"]) for a in cards(view)), len(facts))
        self.assertEqual({a["display_kind"] for a in cards(view)}, {"context", "instructions"})
        actions = {a["text"]: a for a in view["next_actions"]}
        self.assertFalse(actions[facts[2].text]["conditional"])
        self.assertTrue(actions[facts[3].text]["conditional"])

    def test_wrong_patient_withdrawal_removes_mixed_snapshot_from_public_history(self):
        original, independent = source("report"), source("independent")
        withdrawn = original.model_copy(update={"key": "withdrawn", "revisionId": "r2", "predecessorRevisionId": "r1", "operation": "retract"})
        facts = [fact(s, fact_type="procedure", activity_type="procedure", activity_name="Left foot debridement", status="performed", occurred_at="2026-05-10", encounter_id="enc") for s in (original, independent)]
        before = self.build(facts, [original, independent])
        after = self.build(facts[1:], [original, independent, withdrawn], previous=before, version=2)
        self.assertEqual(cards(after)[0]["history"], [])
        self.assertNotIn('"report"', json.dumps(after["tracks"]))

    def test_replaced_antibiotic_stops_old_order_without_inventing_administration(self):
        old = source("old-order")
        new = source("new-order", clinical="2026-05-12T10:00:00+03:00", links=[{"relation": "replaces-order", "recordKey": "old-order"}])
        facts = [
            fact(old, fact_type="order", activity_type="medication", activity_name="Cefuroxime IV", status="active", phase="treatment", text="The IV cefuroxime order is active.", patient_action=True),
            fact(new, fact_type="order", activity_type="medication", activity_name="Flucloxacillin oral", status="ordered", phase="treatment", text="Start the oral course exactly as prescribed in the source.", patient_action=True),
        ]
        view = self.build(facts, [old, new])
        by_name = {a["title"]: a for a in cards(view)}
        self.assertEqual(by_name["Cefuroxime IV"]["status"], "stopped")
        self.assertEqual(by_name["Flucloxacillin oral"]["status"], "ordered")
        self.assertEqual([a["text"] for a in view["next_actions"]], [facts[1].text])
        self.assertTrue(all(a["performed_start"] is None for a in cards(view)))

    def test_dose_and_dispensing_are_not_evidence_of_whole_course_completion(self):
        prescription = source("prescription")
        administration = source("dose", clinical="2026-05-11T10:00:00+03:00", links=[{"relation": "administrations-of", "recordKey": "prescription"}])
        pharmacy = source("pharmacy", clinical="2026-05-11T11:00:00+03:00")
        facts = [
            fact(prescription, fact_type="order", activity_type="medication", activity_name="Cefuroxime", status="active", phase="treatment"),
            fact(administration, fact_type="administration", activity_type="medication", activity_name="Cefuroxime", status="completed", phase="treatment", text="One dose was witnessed.", performed_start=administration.clinicalTime),
            fact(pharmacy, fact_type="dispensing", activity_type="medication", activity_name="Flucloxacillin supply", status="completed", phase="treatment", text="The pharmacy supplied 32 tablets."),
        ]
        view = self.build(facts, [prescription, administration, pharmacy])
        self.assertEqual(next(a for a in cards(view) if a["title"] == "Cefuroxime")["status"], "active")
        self.assertEqual(next(a for a in cards(view) if "supply" in a["title"])["facts"][0]["fact_type"], "dispensing")

    def test_medication_links_target_order_not_same_drug_context_review(self):
        order = source("order")
        dose = source("dose", clinical="2026-05-11T10:00:00+03:00", links=[{"relation": "administrations-of", "recordKey": order.key}, {"relation": "stops-order", "recordKey": order.key}])
        facts = [
            fact(order, index=1, fact_type="order", activity_type="medication", activity_name="Cefuroxime prescription", status="ordered"),
            fact(order, index=2, fact_type="context", activity_type="medication", activity_name="Cefuroxime renal safety review", status="performed"),
            fact(dose, index=1, fact_type="administration", activity_type="medication", activity_name="Cefuroxime administration", status="performed", occurred_at=dose.clinicalTime),
            fact(dose, index=2, fact_type="order", activity_type="medication", activity_name="Cefuroxime discontinuation", status="stopped"),
        ]
        view = self.build(facts, [order, dose])
        prescription = next(a for a in cards(view) if any(f["fact_type"] == "order" for f in a["facts"]))
        self.assertEqual(prescription["status"], "stopped")
        self.assertEqual(len(prescription["facts"]), 3)
        self.assertEqual(next(a for a in cards(view) if "safety" in a["title"])["status"], "performed")
        self.assertEqual(view["issues"], [])

    def test_rescheduling_keeps_identity_and_preserves_prior_source_in_history(self):
        original = source("booking-r1", record_id="booking")
        moved = source("booking-r2", record_id="booking", revision="opaque-next", clinical="2026-05-11T10:00:00+03:00")
        before_fact = fact(original, explicit_id="appointment-44", patient_action=True, scheduled_start="2026-05-21T10:00:00+03:00")
        after_fact = fact(moved, explicit_id="appointment-44", patient_action=True, scheduled_start="2026-05-22T14:00:00+03:00", arrival_time="2026-05-22T13:40:00+03:00")
        before = self.build([before_fact], [original])
        after = self.build([after_fact], [original, moved], previous=before, version=2)
        self.assertEqual(cards(before)[0]["id"], cards(after)[0]["id"])
        self.assertEqual(after["next_actions"][0]["scheduled_start"], after_fact.scheduled_start)
        self.assertEqual(cards(after)[0]["history"][0]["activity"]["source_keys"], ["booking-r1"])
        self.assertEqual(after["changes"]["added"], [])
        self.assertEqual(len(after["changes"]["updated"]), 1)

    def test_rescheduled_unknown_end_and_arrival_are_not_copied_from_old_note(self):
        note = source("original-plan")
        booking = source("booking", clinical="2026-05-11T10:00:00+03:00", links=[{"relation": "corroborates-same-arrangement", "recordKey": note.key}])
        facts = [
            fact(note, status="planned", scheduled_start="2026-05-21T10:00:00+03:00", scheduled_end="2026-05-21T11:00:00+03:00", arrival_time="2026-05-21T09:40:00+03:00"),
            fact(booking, scheduled_start="2026-05-22T14:00:00+03:00", scheduled_end=None, arrival_time=None),
        ]
        view = self.build(facts, [note, booking])
        self.assertEqual(len(cards(view)), 1)
        self.assertEqual(cards(view)[0]["planned_start"], facts[1].scheduled_start)
        self.assertIsNone(cards(view)[0]["planned_end"])
        self.assertIsNone(cards(view)[0]["arrival_time"])

    def test_exact_origin_paragraph_binds_revised_booking_and_retires_old_logistics(self):
        note = source("note")
        old_quote = "The nurse call is booked for 10:00. If it has not arrived by 11:00, use the callback route."
        note.sourcePayload["content"] = old_quote
        booking = source("booking", clinical="2026-05-11T10:00:00+03:00", links=[{"relation": "corroborates-same-arrangement", "recordKey": note.key}])
        booking.sourcePayload.update(recordType="HospitalArrangement", originDocumentId=note.key, originQuote=old_quote)
        facts = [
            fact(note, index=1, activity_name="Nurse telephone call", scheduled_start="2026-05-21T10:00:00+03:00", scheduled_end="2026-05-21T11:00:00+03:00", patient_action=True, text="The nurse call is booked for 10:00.", evidence_quotes=["The nurse call is booked for 10:00."]),
            fact(note, index=2, fact_type="instruction", activity_type="communication", activity_name="Missed call callback", status="conditional", patient_action=True, text="If it has not arrived by 11:00, use the callback route.", evidence_quotes=["If it has not arrived by 11:00, use the callback route."]),
            fact(booking, activity_name="Care follow-up", explicit_id="appointment", scheduled_start="2026-05-22T09:30:00+03:00", patient_action=True, text="The corrected nurse call is booked for 09:30."),
        ]
        view = self.build(facts, [note, booking])
        self.assertEqual(len(cards(view)), 1)
        self.assertEqual(len(cards(view)[0]["facts"]), 3)
        self.assertEqual([a["text"] for a in view["next_actions"]], [facts[-1].text])
        self.assertEqual(view["next_actions"][0]["scheduled_start"], facts[-1].scheduled_start)
        self.assertEqual(view["issues"], [])

    def test_exact_origin_time_distinguishes_two_appointments_in_one_paragraph(self):
        note = source("note")
        quote = "Blood collection is booked at 07:30; the annual physician review is booked at 09:00."
        booked = source("booked", links=[{"relation": "corroborates-same-arrangement", "recordKey": "note"}])
        booked.sourcePayload.update(recordType="HospitalArrangement", originDocumentId="note", originQuote=quote)
        facts = [
            fact(note, index=1, activity_type="test", activity_name="Blood collection", scheduled_start="2026-05-21T07:30:00+03:00", evidence_quotes=[quote]),
            fact(note, index=2, activity_type="contact", activity_name="Annual physician review", scheduled_start="2026-05-21T09:00:00+03:00", evidence_quotes=[quote]),
            fact(booked, activity_type="contact", activity_name="Care follow-up", explicit_id="appointment", scheduled_start="2026-05-21T09:00:00+03:00"),
        ]
        view = self.build(facts, [note, booked])
        self.assertEqual(len(cards(view)), 2)
        self.assertEqual(len(next(a for a in cards(view) if "booked" in a["source_keys"])["facts"]), 2)
        self.assertEqual(view["issues"], [])

    def test_cancellation_and_conditional_plans_do_not_invent_completion(self):
        src = source()
        cancelled = fact(src, index=1, status="cancelled", patient_action=True)
        conditional = fact(src, index=2, activity_name="Conditional weekly dressing", activity_type="care", fact_type="instruction", status="conditional", patient_action=True, text="Reduce to weekly dressings only if the wound review authorizes it.",
                           instruction_scope=standalone_condition("Reduce to weekly dressings only if the wound review authorizes it.", "only if the wound review authorizes it"))
        view = self.build([cancelled, conditional], [src])
        self.assertEqual(len(view["next_actions"]), 1)
        self.assertTrue(view["next_actions"][0]["conditional"])
        self.assertEqual(view["next_actions"][0]["text"], conditional.text)

    def test_batch_and_sequential_final_semantics_are_equal(self):
        a = source("a")
        b = source("b", clinical="2026-05-11T10:00:00+03:00")
        facts = [fact(a, explicit_id="a", scheduled_start="2026-05-21T10:00:00+03:00"), fact(b, explicit_id="b", activity_name="Diabetes review", care_track="diabetes", scheduled_start="2026-05-23T10:00:00+03:00")]
        sequential = self.build([facts[0]], [a])
        sequential = self.build(facts, [a, b], previous=sequential, version=2)
        batch = self.build(list(reversed(facts)), [b, a])
        self.assertEqual(semantic(sequential), semantic(batch))

    def test_duplicate_operation_id_does_not_depend_on_summary_record_name(self):
        operation = source("z-operation")
        summary = source("a-summary", clinical="2026-05-12T10:00:00+03:00")
        facts = [fact(s, fact_type="procedure", activity_type="procedure", activity_name="Left foot debridement", status="performed", occurred_at="2026-05-10", encounter_id="encounter") for s in (operation, summary)]
        before = self.build(facts[:1], [operation])
        sequential = self.build(facts, [operation, summary], previous=before, version=2)
        batch = self.build(list(reversed(facts)), [summary, operation])
        self.assertEqual(cards(before)[0]["id"], cards(batch)[0]["id"])
        self.assertEqual(semantic(sequential), semantic(batch))

    def test_medical_knowledge_is_only_an_exact_fixed_catalog_entry(self):
        src = source()
        diagnosed = fact(src, fact_type="diagnosis", activity_type="diagnosis", activity_name="Influenza A", care_track="respiratory", status="confirmed", phase="assessment")
        view = self.build([diagnosed], [src])
        knowledge = cards(view)[0]["knowledge"][0]
        catalog = json.loads((Path(__file__).resolve().parents[1] / "data/knowledge/catalog-v0.2.json").read_text(encoding="utf-8"))
        entry = next(e for e in catalog["entries"] if e["knowledgeId"] == knowledge["knowledgeId"])
        self.assertEqual({key: knowledge[key] for key in entry}, entry)
        original_source = next(s for s in catalog["sources"] if s["sourceId"] == entry["sourceId"])
        self.assertEqual(knowledge["source"], original_source)
        self.assertNotIn("medical_text", knowledge)


if __name__ == "__main__":
    unittest.main()
