"""R2 的患者事件阅读模型边界。

这些测试只验证已确认事实如何被组织，不调用模型、不读取数据库，也不
证明患者页面已经完成迁移。它们防止背景事实冒充主要事件、不同对象被
凭同日或标题合并，以及取消状态被错误地显示成已记录。
"""
from __future__ import annotations

import unittest

from pathway_generator.models import BoundFact, SourceEnvelope
from pathway_generator.patient_events import build_patient_content_draft


def source(key: str, *, record_id: str | None = None, patient: str = "local-patient",
           links: list[dict[str, str]] | None = None,
           clinical: str = "2025-10-05T09:15:00+03:00",
           content: str = "Synthetic evidence.", source_payload: dict | None = None,
           operation: str = "create", revision: str = "original") -> SourceEnvelope:
    return SourceEnvelope(
        key=key,
        identity={"systemId": "synthetic-hospital", "sourcePatientId": patient,
                  "recordId": record_id or key},
        revisionId=revision, operation=operation, organizationId="demo-org",
        unitId="demo-unit", authorRole="Registered nurse", authoredAt=clinical,
        clinicalTime=clinical, sourcePayload=source_payload or {"content": content},
        links=links or [],
    )


def fact(src: SourceEnvelope, identifier: str, *, fact_type: str = "context",
         activity_type: str = "background", activity_name: str = "Recorded fact",
         status: str = "reported", text: str = "The patient has a recorded fact.",
         patient_action: bool = False, responsible_party: str = "unknown",
         explicit_id: str | None = None, encounter_id: str | None = None,
         scheduled_start: str | None = None, arrival_time: str | None = None, source_links=None,
         phase: str = "assessment", occurred_at: str | None = None,
         evidence_quotes: list[str] | None = None,
         patient_use: str | None = None) -> BoundFact:
    return BoundFact(
        fact_id=identifier, source_key=src.key, source_revision=src.revisionId,
        source_identity=src.identity.token(), organization_id=src.organizationId,
        author_role=src.authorRole, authored_at=src.authoredAt,
        clinical_time=src.clinicalTime, received_at=src.authoredAt,
        fact_type=fact_type, activity_type=activity_type,
        activity_name=activity_name, care_track="foot", phase=phase,
        status=status, text=text, evidence_quotes=evidence_quotes or [text],
        patient_action=patient_action, responsible_party=responsible_party,
        patient_use=patient_use,
        explicit_id=explicit_id, encounter_id=encounter_id,
        scheduled_start=scheduled_start, arrival_time=arrival_time, occurred_at=occurred_at,
        source_links=source_links or src.links,
    )


class PatientEventTests(unittest.TestCase):
    def test_arrangement_completion_closes_matching_booking(self):
        booking = source(
            "booking",
            record_id="ARR-1",
            source_payload={
                "recordType": "HospitalArrangement", "arrangementId": "arr-1",
                "kind": "appointment", "status": "booked",
            },
        )
        completion = source(
            "completion",
            record_id="ARR-1",
            source_payload={
                "recordType": "HospitalArrangement", "arrangementId": "arr-1",
                "kind": "appointment", "status": "fulfilled",
                "completionSourceId": "result-1",
            },
        )
        planned = fact(
            booking, "booking-fact", fact_type="appointment", activity_type="contact",
            activity_name="Blood collection", status="booked", explicit_id="arr-1",
            scheduled_start="2025-03-04T09:50:00+02:00",
        )
        done = fact(
            completion, "completion-fact", fact_type="appointment", activity_type="contact",
            activity_name="Blood collection", status="completed", explicit_id="arr-1",
            occurred_at="2025-03-04T09:50:00+02:00",
        )

        content = build_patient_content_draft("patient-1", [planned, done], [booking, completion])

        booking_event = next(event for event in content.events_by_id.values() if "booking-fact" in event.fact_ids)
        completion_event = next(event for event in content.events_by_id.values() if "completion-fact" in event.fact_ids)
        self.assertEqual(booking_event.clinical_status, "ended")
        relation = next(row for row in completion_event.relations if row.kind == "closes-plan")
        self.assertEqual(relation.target_event_id, booking_event.event_id)
        self.assertEqual(relation.evidence_fact_ids, ["completion-fact"])

    def test_patient_message_restating_a_booking_stays_one_message_event(self):
        # 患者消息转述已约好的回访：不另成一项“已计划”的预约，也不产生等待或行动。
        src = source("portal-message", source_payload={"documentType": "Secure patient portal message",
                                                       "content": "Your result is ready. A nurse call is arranged for 10 February."})
        result = fact(src, "result", fact_type="communication", activity_type="contact",
                      activity_name="Result message", status="completed", text="Your result is ready.")
        booking = fact(src, "booking", fact_type="appointment", activity_type="contact",
                       activity_name="Nurse follow-up call", status="booked", explicit_id="follow-up",
                       scheduled_start="2026-02-10", responsible_party="care_team",
                       text="A nurse call is arranged for 10 February.")

        content = build_patient_content_draft("patient-1", [result, booking], [src])

        self.assertEqual(len(content.events_by_id), 1)
        event = next(iter(content.events_by_id.values()))
        self.assertEqual(event.kind, "message")
        self.assertEqual(event.clinical_status, "recorded")
        uses = {row.fact_id: row.uses for row in content.fact_uses}
        self.assertEqual(uses["booking"], ["detail"])

    def test_completion_source_superseded_by_a_later_revision_still_links(self):
        # 医院预约记录指明的完成记录后来有补充版本；当前来源只剩新版本，原版只作身份参考。
        quote = "Planned nurse follow-up call completed on 10 February 2026."
        original = source("follow-up-note", record_id="DOC-follow-up", content=quote)
        revised = source("follow-up-note-clarified", record_id="DOC-follow-up", revision="clarified",
                         operation="amend", content=quote + "\nClarification: fever resolved.")
        arrangement = source("follow-up-fulfilled", record_id="ARR-follow-up", revision="fulfilled",
                             source_payload={"recordType": "HospitalArrangement", "arrangementId": "follow-up",
                                             "kind": "appointment", "status": "fulfilled",
                                             "completionSourceId": "follow-up-note", "completionQuote": quote})
        booking = fact(arrangement, "booking", fact_type="appointment", activity_type="contact",
                       activity_name="Nurse follow-up call", status="completed", explicit_id="follow-up",
                       text="The nurse follow-up call took place.")
        outcome = fact(revised, "outcome", fact_type="outcome", activity_type="contact",
                       activity_name="Follow-up call", status="completed", text=quote, evidence_quotes=[quote])

        without_history = build_patient_content_draft("patient-1", [booking, outcome], [arrangement, revised])
        with_history = build_patient_content_draft("patient-1", [booking, outcome], [arrangement, revised],
                                                   reference_sources=[original, revised, arrangement])

        def fulfills(content):
            return [relation for event in content.events_by_id.values()
                    for relation in event.relations if relation.kind == "fulfills"]
        self.assertEqual(fulfills(without_history), [])
        self.assertEqual(len(fulfills(with_history)), 1)

    def test_arrangement_completion_closes_linked_phone_booking_representation(self):
        phone = source("phone", record_id="PHONE-1")
        booking = source(
            "booking", record_id="ARR-1",
            links=[{"relation": "corroborates-same-arrangement", "recordKey": "phone"}],
            source_payload={
                "recordType": "HospitalArrangement", "arrangementId": "arr-1",
                "kind": "appointment", "status": "booked",
            },
        )
        completion = source(
            "completion", record_id="ARR-1",
            source_payload={
                "recordType": "HospitalArrangement", "arrangementId": "arr-1",
                "kind": "appointment", "status": "fulfilled",
            },
        )
        phone_fact = fact(phone, "phone-booking", fact_type="appointment", activity_type="contact",
                          activity_name="Urgent foot assessment", status="booked",
                          scheduled_start="2025-10-05T10:05:00+03:00")
        booking_fact = fact(booking, "structured-booking", fact_type="appointment", activity_type="contact",
                            activity_name="Urgent foot assessment", status="booked",
                            explicit_id="arr-1", scheduled_start="2025-10-05T10:05:00+03:00")
        completion_fact = fact(completion, "completion-fact", fact_type="appointment", activity_type="contact",
                               activity_name="Urgent foot assessment", status="completed",
                               explicit_id="arr-1", occurred_at="2025-10-05T10:05:00+03:00")

        content = build_patient_content_draft("patient-1", [phone_fact, booking_fact, completion_fact],
                                             [phone, booking, completion])

        phone_event = next(event for event in content.events_by_id.values() if "phone-booking" in event.fact_ids)
        self.assertEqual(phone_event.clinical_status, "ended")

    def test_completed_same_arrangement_link_closes_phone_target_without_original_booking(self):
        phone = source("phone", record_id="PHONE-2")
        completion = source(
            "completion", record_id="ARR-2",
            links=[{"relation": "corroborates-same-arrangement", "recordKey": "phone"}],
            source_payload={
                "recordType": "HospitalArrangement", "arrangementId": "arr-2",
                "kind": "appointment", "status": "fulfilled",
            },
        )
        phone_fact = fact(phone, "phone-booking", fact_type="appointment", activity_type="contact",
                          activity_name="Urgent foot assessment", status="booked",
                          scheduled_start="2025-10-05T10:05:00+03:00")
        completion_fact = fact(completion, "completion-fact", fact_type="appointment", activity_type="contact",
                               activity_name="Urgent foot assessment", status="completed",
                               explicit_id="arr-2", occurred_at="2025-10-05T10:05:00+03:00")

        content = build_patient_content_draft("patient-1", [phone_fact, completion_fact],
                                             [phone, completion])

        phone_event = next(event for event in content.events_by_id.values() if "phone-booking" in event.fact_ids)
        completion_event = next(event for event in content.events_by_id.values() if "completion-fact" in event.fact_ids)
        self.assertEqual(phone_event.clinical_status, "ended")
        self.assertTrue(any(row.kind == "closes-plan" and row.target_event_id == phone_event.event_id
                            for row in completion_event.relations))

    def test_arrangement_cancellation_invalidates_matching_booking(self):
        booking = source(
            "booking",
            record_id="ARR-2",
            source_payload={
                "recordType": "HospitalArrangement", "arrangementId": "arr-2",
                "kind": "appointment", "status": "booked",
            },
        )
        cancellation = source(
            "cancellation",
            record_id="ARR-2",
            source_payload={
                "recordType": "HospitalArrangement", "arrangementId": "arr-2",
                "kind": "appointment", "status": "cancelled",
            },
        )
        planned = fact(
            booking, "booking-fact", fact_type="appointment", activity_type="contact",
            activity_name="Nurse review", status="booked", explicit_id="arr-2",
        )
        cancelled = fact(
            cancellation, "cancelled-fact", fact_type="appointment", activity_type="contact",
            activity_name="Nurse review", status="cancelled", explicit_id="arr-2",
        )

        content = build_patient_content_draft("patient-1", [planned, cancelled], [booking, cancellation])

        booking_event = next(event for event in content.events_by_id.values() if "booking-fact" in event.fact_ids)
        cancellation_event = next(event for event in content.events_by_id.values() if "cancelled-fact" in event.fact_ids)
        self.assertEqual(booking_event.clinical_status, "cancelled")
        relation = next(row for row in cancellation_event.relations if row.kind == "cancels")
        self.assertEqual(relation.target_event_id, booking_event.event_id)

    def test_same_arrangement_without_terminal_status_does_not_close_booking(self):
        booking = source(
            "booking",
            record_id="ARR-3",
            source_payload={
                "recordType": "HospitalArrangement", "arrangementId": "arr-3",
                "kind": "appointment", "status": "booked",
            },
        )
        update = source(
            "update",
            record_id="ARR-3",
            source_payload={
                "recordType": "HospitalArrangement", "arrangementId": "arr-3",
                "kind": "appointment", "status": "booked",
            },
        )
        planned = fact(booking, "booking-fact", fact_type="appointment", activity_type="contact",
                       activity_name="Nurse review", status="booked", explicit_id="arr-3")
        update_fact = fact(update, "update-fact", fact_type="appointment", activity_type="contact",
                           activity_name="Nurse review", status="booked", explicit_id="arr-3")

        content = build_patient_content_draft("patient-1", [planned, update_fact], [booking, update])

        booking_event = next(event for event in content.events_by_id.values() if "booking-fact" in event.fact_ids)
        self.assertEqual(booking_event.clinical_status, "planned")
        self.assertFalse(any(event.relations for event in content.events_by_id.values()))

    def test_reschedule_operation_invalidates_the_previous_booking(self):
        original = source(
            "original", record_id="ARR-4",
            source_payload={"recordType": "HospitalArrangement", "arrangementId": "arr-4",
                            "kind": "appointment", "status": "booked"},
        )
        moved = source(
            "moved", record_id="ARR-4", operation="reschedule", revision="moved",
            source_payload={"recordType": "HospitalArrangement", "arrangementId": "arr-4",
                            "kind": "appointment", "status": "booked"},
        )
        old_fact = fact(original, "old-fact", fact_type="appointment", activity_type="contact",
                        activity_name="Wound review", status="booked", explicit_id="arr-4",
                        scheduled_start="2025-10-10T10:00:00+03:00")
        new_fact = fact(moved, "new-fact", fact_type="appointment", activity_type="contact",
                        activity_name="Wound review", status="booked", explicit_id="arr-4",
                        scheduled_start="2025-10-10T14:00:00+03:00")

        content = build_patient_content_draft("patient-1", [old_fact, new_fact], [original, moved])

        old_event = next(event for event in content.events_by_id.values() if "old-fact" in event.fact_ids)
        new_event = next(event for event in content.events_by_id.values() if "new-fact" in event.fact_ids)
        self.assertEqual(old_event.clinical_status, "cancelled")
        self.assertEqual(next(row for row in new_event.relations if row.kind == "replaces").target_event_id,
                         old_event.event_id)

    def test_preparation_role_overrides_shared_booking_status(self):
        src = source("mixed-preparation")
        facts = [
            fact(src, "staff", fact_type="instruction", activity_type="care",
                 status="active", text="The wound-care service changes the dressing daily.",
                 patient_action=False, responsible_party="care_team", patient_use="detail"),
            fact(src, "caregiver", fact_type="instruction", activity_type="contact",
                 status="booked", text="The spouse drives the patient to the clinic.",
                 patient_action=False, responsible_party="caregiver", patient_use="detail"),
            fact(src, "patient", fact_type="instruction", activity_type="care",
                 status="active", text="Do not soak the wound.", patient_action=True,
                 responsible_party="patient", patient_use="action"),
            fact(src, "waiting", fact_type="instruction", activity_type="contact",
                 status="booked", text="The clinic will call the patient by 15 August.",
                 patient_action=False, responsible_party="care_team", patient_use="waiting"),
            fact(src, "unknown", fact_type="instruction", activity_type="contact",
                 status="booked", text="A callback arrangement is recorded.",
                 patient_action=False, responsible_party="unknown", patient_use="detail"),
        ]
        content = build_patient_content_draft("patient-1", facts, [src])
        roles = {row.fact_id: set(row.uses) for row in content.fact_uses}

        self.assertEqual(roles["staff"], {"detail"})
        self.assertEqual(roles["caregiver"], {"detail"})
        self.assertEqual(roles["patient"], {"action"})
        self.assertEqual(roles["waiting"], {"waiting"})
        self.assertEqual(roles["unknown"], {"detail"})

    def test_same_source_keeps_background_and_action_facts_with_separate_uses(self):
        src = source("triage")
        facts = [
            fact(src, "diabetes", text="The patient has type 1 diabetes."),
            fact(src, "reason", fact_type="symptom", activity_type="background",
                 activity_name="New foot problem", text="The patient reports a new foot wound."),
            fact(src, "booking", fact_type="appointment", activity_type="contact",
                 activity_name="Urgent assessment", status="booked",
                 scheduled_start="2025-10-05T10:05:00+03:00",
                 text="The urgent assessment is booked for 10:05.",
                 patient_action=True, responsible_party="care_team"),
            fact(src, "preparation", fact_type="instruction", activity_type="contact",
                 activity_name="Appointment preparation", status="planned",
                 text="Bring your medication list and insulin pump.",
                 patient_action=True, responsible_party="patient"),
        ]
        content = build_patient_content_draft("patient-1", facts, [src])
        # 临床文档本身是一次接触；其中提到的预约只带走与预约有关的准备事项。
        self.assertEqual(len(content.events_by_id), 2)
        by_facts = {frozenset(event.fact_ids): event for event in content.events_by_id.values()}
        self.assertEqual(by_facts[frozenset({"booking", "preparation"})].kind, "appointment")
        self.assertIn(frozenset({"diabetes", "reason"}), by_facts)
        uses = {row.fact_id: set(row.uses) for row in content.fact_uses}
        self.assertIn("source_only", uses["diabetes"])
        self.assertIn("event_reason", uses["reason"])
        self.assertIn("action", uses["preparation"])
        self.assertIn("detail", uses["booking"])
        self.assertNotIn("waiting", uses["booking"])
        self.assertEqual(by_facts[frozenset({"booking", "preparation"})].responsibilities, ["care_team", "patient"])

    def test_linked_booking_and_visit_stay_distinct_but_have_relation(self):
        booking = source("booking")
        visit = source("visit", links=[{"relation": "fulfills", "recordKey": "booking"}])
        booking_fact = fact(booking, "booking-fact", fact_type="appointment",
                            activity_type="contact", activity_name="Urgent visit",
                            status="booked", scheduled_start="2025-10-05T10:05:00+03:00",
                            text="The urgent visit is booked.")
        visit_fact = fact(visit, "visit-fact", fact_type="appointment",
                          activity_type="contact", activity_name="Urgent visit",
                          status="completed", occurred_at=visit.clinicalTime,
                          text="The urgent visit took place.")
        content = build_patient_content_draft("patient-1", [booking_fact, visit_fact], [booking, visit])
        self.assertEqual(len(content.events_by_id), 2)
        visit_event = next(event for event in content.events_by_id.values() if "visit-fact" in event.fact_ids)
        relation = next((row for row in visit_event.relations if row.kind == "fulfills"), None)
        self.assertIsNotNone(relation)
        booking_event = next(event for event in content.events_by_id.values() if "booking-fact" in event.fact_ids)
        self.assertEqual(relation.target_event_id, booking_event.event_id)

    def test_explicit_closes_plan_link_is_kept_between_distinct_events(self):
        plan = source("weekly-plan")
        closure = source("plan-closure", links=[{"relation": "closes-plan", "recordKey": "weekly-plan"}])
        plan_fact = fact(plan, "weekly-plan-fact", fact_type="work_plan", activity_type="care",
                         status="active", patient_action=True, responsible_party="patient",
                         text="Continue the recorded dressing plan for now.")
        closure_fact = fact(closure, "closure-fact", fact_type="care_transition", activity_type="care",
                            status="stopped", text="The temporary dressing service ended. Type 1 diabetes care continues.")
        continued_condition = fact(closure, "continuing-condition", fact_type="context", activity_type="diagnosis",
                                  status="active", phase="ongoing", text="Type 1 diabetes care continues.")

        content = build_patient_content_draft("patient-1", [plan_fact, closure_fact, continued_condition], [plan, closure])

        self.assertEqual(len(content.events_by_id), 2)
        plan_event = next(event for event in content.events_by_id.values() if "weekly-plan-fact" in event.fact_ids)
        closure_event = next(event for event in content.events_by_id.values() if "closure-fact" in event.fact_ids)
        relation = next(row for row in closure_event.relations if row.kind == "closes-plan")
        self.assertEqual(relation.target_event_id, plan_event.event_id)
        self.assertEqual(relation.evidence_fact_ids, ["closure-fact"])
        self.assertEqual(len(closure_event.relations), 1)
        self.assertEqual(plan_event.clinical_status, "ended")
        self.assertEqual(closure_event.clinical_status, "ended")
        closure_copy = build_patient_content_draft("patient-1", [closure_fact, continued_condition], [closure])
        closure_fact_use = {row.fact_id: row.uses for row in closure_copy.fact_uses}
        self.assertIn("source_only", closure_fact_use["continuing-condition"])
        self.assertIn("Type 1 diabetes care continues", closure_fact.text)

    def test_closes_plan_requires_current_terminal_evidence(self):
        plan = source("weekly-plan")
        closure = source("plan-closure", links=[{"relation": "closes-plan", "recordKey": "weekly-plan"}])
        plan_fact = fact(plan, "weekly-plan-fact", fact_type="work_plan", activity_type="care",
                         status="active", text="Community dressing care is planned.")
        nonterminal = fact(closure, "nonterminal-closure-fact", fact_type="care_transition",
                           activity_type="care", status="active", text="The dressing plan may change.")

        content = build_patient_content_draft("patient-1", [plan_fact, nonterminal], [plan, closure])

        plan_event = next(event for event in content.events_by_id.values() if "weekly-plan-fact" in event.fact_ids)
        closure_event = next(event for event in content.events_by_id.values() if "nonterminal-closure-fact" in event.fact_ids)
        self.assertEqual(plan_event.clinical_status, "active")
        self.assertFalse(any(row.kind == "closes-plan" for row in closure_event.relations))

    def test_same_day_different_sources_are_not_merged_without_link(self):
        first = source("first")
        second = source("second")
        facts = [
            fact(first, "first-fact", fact_type="appointment", activity_type="contact",
                 activity_name="Diabetes review", status="completed", text="First review."),
            fact(second, "second-fact", fact_type="appointment", activity_type="contact",
                 activity_name="Diabetes review", status="completed", text="Second review."),
        ]
        content = build_patient_content_draft("patient-1", facts, [first, second])
        self.assertEqual(len(content.events_by_id), 2)

    def test_cancelled_contact_is_not_marked_recorded(self):
        src = source("cancelled")
        cancelled = fact(src, "cancelled-fact", fact_type="appointment", activity_type="contact",
                         status="cancelled", text="The appointment was cancelled.")
        content = build_patient_content_draft("patient-1", [cancelled], [src])
        event = next(iter(content.events_by_id.values()))
        self.assertEqual(event.clinical_status, "cancelled")

    def test_date_only_appointment_remains_available_when_no_clock_was_recorded(self):
        quote = "The assessment was arranged for 5 October."
        src = source("date-only-arrangement", content=quote)
        appointment = fact(
            src, "appointment", fact_type="appointment", activity_type="contact",
            activity_name="Health centre assessment", status="planned",
            scheduled_start="2025-10-05", text=quote, evidence_quotes=[quote],
        )

        content = build_patient_content_draft("patient-1", [appointment], [src])

        self.assertEqual(len(content.events_by_id), 1)
        event = next(iter(content.events_by_id.values()))
        self.assertEqual(event.planned_time.value, "2025-10-05")
        self.assertEqual(event.planned_time.precision, "date")

    def test_missing_time_keeps_unknown_precision(self):
        src = source("unknown-time")
        row = fact(src, "unknown-fact", text="The date is not recorded.")
        row.clinical_time = "2025-10"
        content = build_patient_content_draft("patient-1", [row], [src])
        event = next(iter(content.events_by_id.values()))
        self.assertEqual(event.occurred_time.precision, "month")
        self.assertEqual(event.occurred_time.value, "2025-10")

    def test_care_tracks_do_not_split_one_source_and_background_has_source_only_use(self):
        src = source("triage")
        diabetes = fact(src, "diabetes", text="The patient has type 1 diabetes.")
        reason = fact(src, "reason", fact_type="symptom", activity_type="contact",
                      activity_name="New foot problem", text="The patient reports a new foot wound.")
        reason.care_track = "foot"
        content = build_patient_content_draft("patient-1", [diabetes, reason], [src])

        self.assertEqual(len(content.events_by_id), 1)
        uses = {row.fact_id: set(row.uses) for row in content.fact_uses}
        self.assertIn("source_only", uses["diabetes"])
        self.assertIn("event_reason", uses["reason"])

    def test_unanchored_facts_join_the_only_explicit_event_in_that_source(self):
        src = source("triage")
        booking = fact(src, "booking", fact_type="appointment", activity_type="contact",
                        status="booked", explicit_id="appointment-1",
                        scheduled_start="2025-10-05T10:05:00+03:00",
                        text="The urgent assessment is booked.")
        reason = fact(src, "reason", fact_type="symptom", activity_type="contact",
                      text="The patient reports a new foot wound.")
        preparation = fact(src, "preparation", fact_type="instruction", activity_type="contact",
                           patient_action=True, responsible_party="patient",
                           text="Bring the insulin pump.")

        content = build_patient_content_draft("patient-1", [booking, reason, preparation], [src])

        # 原文没有把准备事项指向这次预约时，不猜测归属：它留在文档本身的接触中。
        self.assertEqual({frozenset(event.fact_ids) for event in content.events_by_id.values()},
                         {frozenset({"booking"}), frozenset({"reason", "preparation"})})

    def test_booking_record_keeps_unanchored_facts_with_its_only_appointment(self):
        src = source("booking-record")
        src.sourcePayload["recordType"] = "HospitalArrangement"
        booking = fact(src, "booking", fact_type="appointment", activity_type="contact",
                        status="booked", explicit_id="appointment-1",
                        text="The urgent assessment is booked.")
        reason = fact(src, "reason", fact_type="symptom", activity_type="contact",
                      text="The patient reports a new foot wound.")
        preparation = fact(src, "preparation", fact_type="instruction", activity_type="contact",
                           patient_action=True, responsible_party="patient",
                           text="Bring the insulin pump.")

        content = build_patient_content_draft("patient-1", [booking, reason, preparation], [src])

        self.assertEqual(len(content.events_by_id), 1)
        self.assertEqual(set(next(iter(content.events_by_id.values())).fact_ids),
                         {"booking", "reason", "preparation"})

    def test_appointment_date_and_arrival_instruction_keep_the_exact_booking_time(self):
        paragraph = (
            "Booking and arrival: The assessment is booked for 5 October at 10:05. "
            "Arrive at 10:00."
        )
        src = source("booking-and-arrival", content=paragraph)
        booking = fact(
            src, "booking", fact_type="appointment", activity_type="contact",
            activity_name="Health centre assessment", status="booked",
            encounter_id="enc-1", scheduled_start="2025-10-05T10:05:00+03:00",
            text=paragraph, evidence_quotes=[paragraph],
        )
        arrival = fact(
            src, "arrival", fact_type="instruction", activity_type="contact",
            activity_name="Arrival for assessment", status="booked",
            encounter_id="enc-1", scheduled_start="2025-10-05",
            arrival_time="2025-10-05T10:00:00+03:00",
            patient_action=True, responsible_party="patient",
            text="Arrive at 10:00.", evidence_quotes=[paragraph],
        )

        content = build_patient_content_draft("patient-1", [booking, arrival], [src])

        self.assertEqual(len(content.events_by_id), 1)
        event = next(iter(content.events_by_id.values()))
        self.assertEqual(event.planned_time.value, "2025-10-05T10:05:00+03:00")
        self.assertEqual(event.planned_time.precision, "instant")
        self.assertEqual(event.planned_time.evidence_fact_ids, ["booking"])
        self.assertFalse(any("More than one planned time" in issue
                             for issue in event.validation_issues))

    def test_arrival_clock_is_not_counted_as_a_second_appointment_time(self):
        paragraph = (
            "The physician assessment is booked for 5 October at 10:05. "
            "The patient was told to arrive at 10:00."
        )
        src = source("booking-with-arrival-clock", content=paragraph)
        booking = fact(
            src, "booking", fact_type="appointment", activity_type="contact",
            activity_name="Physician assessment", status="booked", encounter_id="enc-1",
            scheduled_start="2025-10-05T10:05:00+03:00",
            text="The physician assessment is booked for 5 October at 10:05.",
            evidence_quotes=[paragraph],
        )
        arrival = fact(
            src, "arrival", fact_type="instruction", activity_type="contact",
            activity_name="Arrival for physician assessment", status="booked",
            encounter_id="enc-1", scheduled_start="2025-10-05T10:00:00+03:00",
            arrival_time="2025-10-05T10:00:00+03:00",
            patient_action=True, responsible_party="patient",
            text="Arrive at 10:00.", evidence_quotes=[paragraph],
        )

        content = build_patient_content_draft("patient-1", [booking, arrival], [src])

        self.assertEqual(len(content.events_by_id), 1)
        event = next(iter(content.events_by_id.values()))
        self.assertEqual(event.planned_time.value, "2025-10-05T10:05:00+03:00")
        self.assertEqual(event.planned_time.evidence_fact_ids, ["booking"])
        self.assertFalse(any("More than one planned time" in issue
                             for issue in event.validation_issues))

    def test_distinct_unidentified_planned_times_remain_a_review_issue(self):
        src = source("conflicting-instructions")
        facts = [
            fact(src, "first", fact_type="instruction", scheduled_start="2025-10-05T09:00:00+03:00",
                 text="First planned instruction."),
            fact(src, "second", fact_type="instruction", scheduled_start="2025-10-05T09:30:00+03:00",
                 text="Second planned instruction."),
        ]

        content = build_patient_content_draft("patient-1", facts, [src])

        event = next(iter(content.events_by_id.values()))
        self.assertIsNone(event.planned_time.value)
        self.assertEqual(set(event.planned_time.evidence_fact_ids), {"first", "second"})
        self.assertTrue(any("More than one planned time" in issue
                            for issue in event.validation_issues))

    def test_encounter_only_facts_join_one_matching_explicit_event(self):
        src = source("triage")
        booking = fact(src, "booking", fact_type="appointment", activity_type="contact",
                        status="booked", explicit_id="appointment-1", encounter_id="enc-1",
                        text="The urgent assessment is booked.")
        reason = fact(src, "reason", fact_type="symptom", activity_type="contact",
                      encounter_id="enc-1", text="The patient reports a new foot wound.")

        content = build_patient_content_draft("patient-1", [booking, reason], [src])

        # 同一 encounter 只说明属于同一份临床记录，不说明症状是预约本身的内容。
        self.assertEqual({frozenset(event.fact_ids) for event in content.events_by_id.values()},
                         {frozenset({"booking"}), frozenset({"reason"})})

    def test_same_encounter_with_two_explicit_events_does_not_guess_membership(self):
        src = source("triage")
        first = fact(src, "first", fact_type="appointment", activity_type="contact",
                     explicit_id="appointment-1", encounter_id="enc-1", text="First booking.")
        second = fact(src, "second", fact_type="appointment", activity_type="contact",
                      explicit_id="appointment-2", encounter_id="enc-1", text="Second booking.")
        reason = fact(src, "reason", fact_type="symptom", activity_type="contact",
                      encounter_id="enc-1", text="A symptom was reported.")

        content = build_patient_content_draft("patient-1", [first, second, reason], [src])

        self.assertEqual(len(content.events_by_id), 3)
        ambiguous = next(event for event in content.events_by_id.values() if event.fact_ids == ["reason"])
        self.assertTrue(any("could not be assigned" in issue for issue in ambiguous.validation_issues))

    def test_distinct_unlabelled_appointments_use_unique_source_passages(self):
        lab = "Laboratory booking: Blood and urine collection is booked for 4 March at 09:50. Check in at 09:40 and bring identification."
        nurse_plan = "Plan: A diabetes nurse review was planned for June 2025."
        nurse_booking = "Nurse-review booking: The review was booked for 18 June 2025 at 14:00. Arrive ten minutes early and bring the pump."
        src = source("baseline", content="\n".join([lab, nurse_plan, nurse_booking]))
        facts = [
            fact(src, "lab-booking", fact_type="appointment", activity_type="test",
                 activity_name="Blood and urine collection", status="booked",
                 scheduled_start="2025-03-04T09:50:00+02:00", encounter_id="enc-review",
                 text="Blood and urine collection is booked.", evidence_quotes=[lab]),
            fact(src, "nurse-booking", fact_type="appointment", activity_type="contact",
                 activity_name="Diabetes nurse review", status="booked",
                 scheduled_start="2025-06-18T14:00:00+03:00", encounter_id="enc-review",
                 text="The diabetes nurse review is booked.",
                 evidence_quotes=[nurse_plan, nurse_booking]),
            fact(src, "lab-preparation", fact_type="instruction", activity_type="test",
                 activity_name="Appointment preparation", status="booked", encounter_id="enc-review",
                 text="Check in at 09:40 and bring identification.",
                 evidence_quotes=["Check in at 09:40 and bring identification."]),
            fact(src, "nurse-preparation", fact_type="instruction", activity_type="contact",
                 activity_name="Appointment preparation", status="booked", encounter_id="enc-review",
                 text="Arrive ten minutes early and bring the pump.",
                 evidence_quotes=["Arrive ten minutes early and bring the pump."]),
        ]

        content = build_patient_content_draft("patient-1", facts, [src])

        self.assertEqual(len(content.events_by_id), 2)
        lab_event = next(event for event in content.events_by_id.values() if "lab-booking" in event.fact_ids)
        nurse_event = next(event for event in content.events_by_id.values() if "nurse-booking" in event.fact_ids)
        self.assertIn("lab-preparation", lab_event.fact_ids)
        self.assertIn("nurse-preparation", nurse_event.fact_ids)
        self.assertNotIn("lab-preparation", nurse_event.fact_ids)
        self.assertNotIn("nurse-preparation", lab_event.fact_ids)
        self.assertNotEqual(lab_event.event_id, nurse_event.event_id)
        self.assertFalse(lab_event.validation_issues)
        self.assertFalse(nurse_event.validation_issues)

    def test_shared_or_ambiguous_appointment_evidence_remains_separate_for_review(self):
        shared = "Bring the glucose meter."
        first = "Laboratory booking: Blood collection is booked for 4 March at 09:50."
        second = "Nurse booking: Review is booked for 18 June at 14:00."
        src = source("shared-preparation", content="\n".join([first, second, shared]))
        facts = [
            fact(src, "first", fact_type="appointment", activity_type="test", status="booked",
                 scheduled_start="2025-03-04T09:50:00+02:00", encounter_id="enc-1",
                 text="First appointment.", evidence_quotes=[first, shared]),
            fact(src, "second", fact_type="appointment", activity_type="contact", status="booked",
                 scheduled_start="2025-06-18T14:00:00+03:00", encounter_id="enc-1",
                 text="Second appointment.", evidence_quotes=[second, shared]),
            fact(src, "shared-prep", fact_type="instruction", activity_type="contact", status="booked",
                 activity_name="Appointment preparation",
                 encounter_id="enc-1", text=shared, evidence_quotes=[shared]),
        ]

        content = build_patient_content_draft("patient-1", facts, [src])

        self.assertEqual(len(content.events_by_id), 3)
        shared_event = next(event for event in content.events_by_id.values() if "shared-prep" in event.fact_ids)
        self.assertTrue(any("remain separate for review" in issue for issue in shared_event.validation_issues))
        appointment_events = [event for event in content.events_by_id.values()
                              if {"first", "second"} & set(event.fact_ids)]
        self.assertEqual(len(appointment_events), 2)
        self.assertNotEqual(appointment_events[0].event_id, appointment_events[1].event_id)

    def test_unmatched_fact_in_shared_encounter_requires_review(self):
        lab = "Laboratory booking: Blood collection is booked for 4 March at 09:50."
        nurse = "Nurse booking: Review is booked for 18 June at 14:00."
        src = source("missing-appointment-evidence", content="\n".join([lab, nurse]))
        facts = [
            fact(src, "lab", fact_type="appointment", activity_type="test", status="booked",
                 scheduled_start="2025-03-04T09:50:00+02:00", encounter_id="enc-1",
                 text="Laboratory appointment.", evidence_quotes=[lab]),
            fact(src, "nurse", fact_type="appointment", activity_type="contact", status="booked",
                 scheduled_start="2025-06-18T14:00:00+03:00", encounter_id="enc-1",
                 text="Nurse appointment.", evidence_quotes=[nurse]),
            fact(src, "unmatched-preparation", fact_type="instruction", activity_type="contact",
                 activity_name="Appointment preparation", status="booked", encounter_id="enc-1",
                 text="Bring the glucose meter.",
                 evidence_quotes=[]),
        ]

        content = build_patient_content_draft("patient-1", facts, [src])

        self.assertEqual(len(content.events_by_id), 3)
        preparation_event = next(event for event in content.events_by_id.values()
                                 if "unmatched-preparation" in event.fact_ids)
        self.assertEqual(preparation_event.fact_ids, ["unmatched-preparation"])
        self.assertTrue(any("remain separate for review" in issue
                            for issue in preparation_event.validation_issues))

    def test_source_level_encounter_does_not_mark_general_facts_as_appointment_ambiguous(self):
        assessment = "Assessment: Type 1 diabetes was reviewed."
        background = "Background: The patient uses an insulin pump."
        orders = "Plan: Routine blood and urine tests were requested."
        lab = "Laboratory booking: Blood and urine collection is booked for 4 March at 09:50."
        nurse = "Nurse-review booking: A diabetes nurse appointment is booked for 18 June at 14:00."
        src = source("source-level-encounter", content="\n".join([assessment, background, orders, lab, nurse]))
        facts = [
            fact(src, "lab", fact_type="appointment", activity_type="test", status="booked",
                 scheduled_start="2025-03-04T09:50:00+02:00", encounter_id="enc-1",
                 text="Laboratory appointment.", evidence_quotes=[lab]),
            fact(src, "nurse", fact_type="appointment", activity_type="contact", status="booked",
                 scheduled_start="2025-06-18T14:00:00+03:00", encounter_id="enc-1",
                 text="Nurse appointment.", evidence_quotes=[nurse]),
            fact(src, "assessment", fact_type="diagnosis", activity_type="diagnosis",
                 encounter_id="enc-1", text="Type 1 diabetes was reviewed.",
                 evidence_quotes=[assessment]),
            fact(src, "background", fact_type="context", activity_type="background",
                 encounter_id="enc-1", text="The patient uses an insulin pump.",
                 evidence_quotes=[background]),
            fact(src, "orders", fact_type="order", activity_type="test",
                 encounter_id="enc-1", text="Routine blood and urine tests were requested.",
                 evidence_quotes=[orders]),
        ]

        content = build_patient_content_draft("patient-1", facts, [src])

        self.assertEqual(len(content.events_by_id), 3)
        lab_event = next(event for event in content.events_by_id.values() if "lab" in event.fact_ids)
        nurse_event = next(event for event in content.events_by_id.values() if "nurse" in event.fact_ids)
        general_event = next(event for event in content.events_by_id.values()
                             if "assessment" in event.fact_ids)
        self.assertEqual(set(general_event.fact_ids), {"assessment", "background", "orders"})
        self.assertFalse(lab_event.validation_issues)
        self.assertFalse(nurse_event.validation_issues)
        self.assertFalse(general_event.validation_issues)

    def test_encounter_preparation_follows_the_unique_named_appointment(self):
        src = source("triage", source_payload={"encounterId": "enc-1"})
        contact = fact(src, "contact", fact_type="communication", activity_type="contact",
                       activity_name="Urgent-care telephone triage", explicit_id="enc-1",
                       encounter_id="enc-1", status="performed", text="The nurse handled the triage call.")
        appointment = fact(src, "appointment", fact_type="appointment", activity_type="contact",
                           activity_name="Urgent foot assessment", status="booked",
                           encounter_id="enc-1",
                           scheduled_start="2025-10-05T10:05:00+03:00",
                           text="The urgent foot assessment was booked.")
        preparation = fact(src, "preparation", fact_type="instruction", activity_type="care",
                           activity_name="Urgent foot assessment fasting preparation", status="active",
                           encounter_id="enc-1",
                           patient_action=True, text="No fasting was requested for the urgent foot assessment.")

        content = build_patient_content_draft("patient-1", [contact, appointment, preparation], [src])

        appointment_event = next(event for event in content.events_by_id.values()
                                 if "appointment" in event.fact_ids)
        self.assertIn("preparation", appointment_event.fact_ids)
        self.assertFalse(any("remain separate for review" in issue
                             for issue in appointment_event.validation_issues))

    def test_unanchored_appointments_remain_separate_for_review(self):
        src = source("unanchored-appointments")
        facts = [
            fact(src, "first", fact_type="appointment", activity_type="test", status="booked",
                 scheduled_start="2025-03-04T09:50:00+02:00", encounter_id="enc-1",
                 text="Blood collection is booked.", evidence_quotes=["Missing lab booking quote."]),
            fact(src, "second", fact_type="appointment", activity_type="contact", status="booked",
                 scheduled_start="2025-06-18T14:00:00+03:00", encounter_id="enc-1",
                 text="Nurse review is booked.", evidence_quotes=["Missing nurse booking quote."]),
        ]

        content = build_patient_content_draft("patient-1", facts, [src])

        self.assertEqual(len(content.events_by_id), 2)
        self.assertEqual(len({event.event_id for event in content.events_by_id.values()}), 2)
        for event in content.events_by_id.values():
            self.assertEqual(len(event.fact_ids), 1)
            self.assertTrue(any("remain separate for review" in issue
                                for issue in event.validation_issues))
        rerun = build_patient_content_draft("patient-1", list(reversed(facts)), [src])
        self.assertEqual(set(content.events_by_id), set(rerun.events_by_id))

    def test_undated_booking_detail_joins_the_only_dated_booking_of_that_record(self):
        # 分诊记录把一次预约拆成两句：“09:20 看医生”和“预约的医生：Dr K”。后一句没有时间，
        # 是同一次预约的细节，不能成为第二个“看医生”步骤；同一记录里的准备事项也就只有一个预约可归。
        booked = "The nurse booked the physician assessment for 4 February at 09:20."
        doctor = "Clinician booked: General practitioner Dr K."
        prepare = "Bring identification and a list of medicines."
        src = source("triage", content="\n".join([booked, prepare, doctor]))
        facts = [
            fact(src, "dated", fact_type="appointment", activity_type="contact", status="booked",
                 activity_name="Physician assessment", scheduled_start="2026-02-04T09:20:00+02:00",
                 encounter_id="enc-1", text=booked, evidence_quotes=[booked]),
            fact(src, "detail", fact_type="appointment", activity_type="contact", status="booked",
                 activity_name="Booked physician", encounter_id="enc-1", text=doctor, evidence_quotes=[doctor]),
            fact(src, "prepare", fact_type="instruction", activity_type="care", status="planned",
                 activity_name="Assessment preparation", encounter_id="enc-1", text=prepare,
                 evidence_quotes=[prepare]),
        ]

        content = build_patient_content_draft("patient-1", facts, [src])

        appointment = [event for event in content.events_by_id.values() if "dated" in event.fact_ids]
        self.assertEqual(len(appointment), 1)
        self.assertEqual(set(appointment[0].fact_ids), {"dated", "detail", "prepare"})
        self.assertEqual(len(content.events_by_id), 1)

    def test_undated_booking_in_another_stage_or_status_stays_separate(self):
        booked = "Blood collection is booked for 4 March at 09:50."
        later = "A physiotherapy visit will be arranged."
        src = source("two-bookings", content="\n".join([booked, later]))
        facts = [
            fact(src, "dated", fact_type="appointment", activity_type="test", status="booked",
                 scheduled_start="2025-03-04T09:50:00+02:00", encounter_id="enc-1",
                 text=booked, evidence_quotes=[booked]),
            fact(src, "later", fact_type="appointment", activity_type="contact", status="planned",
                 encounter_id="enc-1", text=later, evidence_quotes=[later]),
        ]

        content = build_patient_content_draft("patient-1", facts, [src])

        self.assertEqual(len(content.events_by_id), 2)

    def test_two_appointments_in_one_source_paragraph_are_not_joined_by_shared_boundary(self):
        first = "Blood collection is booked for 4 March at 09:50."
        second = "Nurse review is booked for 18 June at 14:00."
        shared_paragraph = first + " " + second
        src = source("same-paragraph", content=shared_paragraph)
        facts = [
            fact(src, "first", fact_type="appointment", activity_type="test", status="booked",
                 scheduled_start="2025-03-04T09:50:00+02:00", encounter_id="enc-1",
                 text="Blood collection.", evidence_quotes=[first]),
            fact(src, "second", fact_type="appointment", activity_type="contact", status="booked",
                 scheduled_start="2025-06-18T14:00:00+03:00", encounter_id="enc-1",
                 text="Nurse review.", evidence_quotes=[second]),
        ]

        content = build_patient_content_draft("patient-1", facts, [src])

        self.assertEqual(len(content.events_by_id), 2)
        self.assertEqual(len({event.event_id for event in content.events_by_id.values()}), 2)
        for event in content.events_by_id.values():
            self.assertTrue(any("remain separate for review" in issue
                                for issue in event.validation_issues))

    def test_structured_arrangement_origin_quote_selects_one_source_appointment(self):
        lab = "Laboratory booking: Blood collection is booked for 4 March at 09:50."
        nurse = "Nurse booking: Review is booked for 18 June at 14:00."
        baseline = source("baseline", content="\n".join([lab, nurse]))
        linked = source("arrangement", record_id="ARR-1",
                        links=[{"relation": "corroborates-same-arrangement", "recordKey": "baseline"}],
                        source_payload={"content": lab, "originDocumentId": "baseline", "originQuote": lab})
        facts = [
            fact(baseline, "lab", fact_type="appointment", activity_type="test", status="booked",
                 scheduled_start="2025-03-04T09:50:00+02:00", encounter_id="enc-1",
                 text="Laboratory appointment.", evidence_quotes=[lab]),
            fact(baseline, "nurse", fact_type="appointment", activity_type="contact", status="booked",
                 scheduled_start="2025-06-18T14:00:00+03:00", encounter_id="enc-1",
                 text="Nurse appointment.", evidence_quotes=[nurse]),
            fact(linked, "arrangement", fact_type="appointment", activity_type="test", status="booked",
                 scheduled_start="2025-03-04T09:50:00+02:00", explicit_id="labs-1",
                 text="Structured laboratory arrangement."),
        ]

        content = build_patient_content_draft("patient-1", facts, [baseline, linked])

        lab_event = next(event for event in content.events_by_id.values() if "lab" in event.fact_ids)
        nurse_event = next(event for event in content.events_by_id.values() if "nurse" in event.fact_ids)
        linked_event = next(event for event in content.events_by_id.values() if "arrangement" in event.fact_ids)
        relation = next(row for row in linked_event.relations
                        if row.kind == "corroborates-same-arrangement")
        self.assertEqual(relation.target_event_id, lab_event.event_id)
        self.assertNotEqual(relation.target_event_id, nurse_event.event_id)

    def test_missing_duplicate_or_wrong_origin_quote_cannot_select_source_appointment(self):
        lab = "Laboratory booking: Blood collection is booked for 4 March at 09:50."
        nurse = "Nurse booking: Review is booked for 18 June at 14:00."
        for name, origin_quote, baseline_content in (
            ("missing", None, "\n".join([lab, nurse])),
            ("wrong", "Nurse booking is the lab booking.", "\n".join([lab, nurse])),
            ("duplicate", lab, "\n".join([lab, nurse, lab])),
        ):
            with self.subTest(name=name):
                baseline = source("baseline", content=baseline_content)
                payload = {"content": lab, "originDocumentId": "baseline"}
                if origin_quote is not None:
                    payload["originQuote"] = origin_quote
                linked = source("arrangement", record_id="ARR-1",
                                links=[{"relation": "corroborates-same-arrangement", "recordKey": "baseline"}],
                                source_payload=payload)
                facts = [
                    fact(baseline, "lab", fact_type="appointment", activity_type="test", status="booked",
                         scheduled_start="2025-03-04T09:50:00+02:00", encounter_id="enc-1",
                         text="Laboratory appointment.", evidence_quotes=[lab]),
                    fact(baseline, "nurse", fact_type="appointment", activity_type="contact", status="booked",
                         scheduled_start="2025-06-18T14:00:00+03:00", encounter_id="enc-1",
                         text="Nurse appointment.", evidence_quotes=[nurse]),
                    fact(linked, "arrangement", fact_type="appointment", activity_type="test", status="booked",
                         scheduled_start="2025-03-04T09:50:00+02:00", explicit_id="labs-1",
                         text="Structured laboratory arrangement."),
                ]

                content = build_patient_content_draft("patient-1", facts, [baseline, linked])

                linked_event = next(event for event in content.events_by_id.values()
                                    if "arrangement" in event.fact_ids)
                self.assertFalse(any(row.kind == "corroborates-same-arrangement"
                                      for row in linked_event.relations))
                self.assertTrue(any("could not identify one target event" in issue
                                    for issue in linked_event.validation_issues))

    def test_flu_results_call_keeps_all_recorded_parts_of_one_contact(self):
        src = source("flu-results-call")
        parts = [
            fact(src, "flu-symptom", fact_type="symptom", activity_type="contact",
                 text="Symptoms are improving."),
            fact(src, "flu-assessment", fact_type="diagnosis", activity_type="contact",
                 text="The clinician confirmed influenza A."),
            fact(src, "flu-report", fact_type="result", activity_type="test",
                 text="The influenza A result was positive."),
            fact(src, "flu-doctor-call", fact_type="communication", activity_type="contact",
                 text="The doctor discussed the result by phone."),
            fact(src, "flu-rest", fact_type="instruction", activity_type="care",
                 text="Rest at home.", patient_action=True, responsible_party="patient"),
            fact(src, "flu-fluid", fact_type="instruction", activity_type="care",
                 text="Drink fluids.", patient_action=True, responsible_party="patient"),
            fact(src, "flu-medicine", fact_type="instruction", activity_type="medication",
                 text="Medicine details are not recorded.", patient_action=True, responsible_party="patient"),
            fact(src, "flu-nurse-window", fact_type="appointment", activity_type="contact",
                 status="booked", text="A nurse will call between 12:00 and 14:00.",
                 patient_action=True, responsible_party="care_team"),
            fact(src, "flu-callback", fact_type="instruction", activity_type="contact",
                 text="Ask for a callback if the nurse has not called by 14:00.",
                 patient_action=True, responsible_party="patient"),
            fact(src, "flu-location", fact_type="communication", activity_type="contact",
                 text="The earlier visit was at North Health Centre."),
            fact(src, "flu-preparation", fact_type="instruction", activity_type="care",
                 text="No fasting is needed.", patient_action=True, responsible_party="patient"),
            fact(src, "flu-background", fact_type="context", activity_type="background",
                 phase="ongoing", text="The patient has a recorded respiratory history."),
        ]

        content = build_patient_content_draft("patient-1", parts, [src])

        # 结果电话的全部临床内容仍是一次接触；电话里约好的护士回访是另一项安排。
        self.assertEqual(len(content.events_by_id), 2)
        booking = next(event for event in content.events_by_id.values() if "flu-nurse-window" in event.fact_ids)
        contact = next(event for event in content.events_by_id.values() if "flu-nurse-window" not in event.fact_ids)
        self.assertEqual(booking.kind, "appointment")
        self.assertTrue({"flu-symptom", "flu-assessment", "flu-report", "flu-doctor-call", "flu-rest",
                         "flu-fluid", "flu-medicine"} <= set(contact.fact_ids))
        self.assertEqual(set(booking.fact_ids) | set(contact.fact_ids), {row.fact_id for row in parts})
        self.assertEqual(len(content.fact_uses), len(parts))
        use_by_fact = {row.fact_id: set(row.uses) for row in content.fact_uses}
        self.assertIn("waiting", use_by_fact["flu-nurse-window"])

    def test_booked_nurse_call_is_waiting_but_staff_booked_visit_is_not(self):
        call_source = source("nurse-call", source_payload={
            "recordType": "HospitalArrangement", "arrangementId": "nurse-call-1",
            "kind": "appointment", "status": "booked", "location": "Telephone",
            "content": "The nurse follow-up call was booked for 10 February between 10:00 and 11:00.",
        })
        call = fact(call_source, "nurse-call-fact", fact_type="appointment",
                    activity_type="contact", activity_name="Nurse follow-up call",
                    status="booked", responsible_party="care_team",
                    text="The nurse follow-up call was booked for 10 February between 10:00 and 11:00.",
                    scheduled_start="2026-02-10T10:00:00+02:00")
        call_content = build_patient_content_draft("patient-1", [call], [call_source])
        call_uses = {row.fact_id: set(row.uses) for row in call_content.fact_uses}
        self.assertIn("waiting", call_uses["nurse-call-fact"])

        visit_source = source("clinic-visit", source_payload={
            "recordType": "HospitalArrangement", "arrangementId": "clinic-visit-1",
            "kind": "appointment", "status": "booked", "location": "North Health Centre",
            "content": "The nurse booked the health centre assessment for 10:00.",
        })
        visit = fact(visit_source, "clinic-visit-fact", fact_type="appointment",
                     activity_type="contact", activity_name="Health centre assessment",
                     status="booked", responsible_party="care_team",
                     text="The nurse booked the health centre assessment for 10:00.",
                     scheduled_start="2026-02-10T10:00:00+02:00")
        arrival = fact(visit_source, "arrival-fact", fact_type="instruction",
                       activity_type="contact", activity_name="Health centre assessment",
                       status="booked", responsible_party="patient", patient_action=True,
                       text="Arrive at 09:50 for the assessment.",
                       evidence_quotes=["Arrive at 09:50 for the assessment."],
                       scheduled_start="2026-02-10T09:50:00+02:00")
        visit_content = build_patient_content_draft("patient-1", [visit, arrival], [visit_source])
        visit_uses = {row.fact_id: set(row.uses) for row in visit_content.fact_uses}
        self.assertNotIn("waiting", visit_uses["clinic-visit-fact"])
        self.assertIn("action", visit_uses["arrival-fact"])

    def test_different_patients_do_not_share_event_identity(self):
        src = source("triage")
        row = fact(src, "fact", text="The nurse recorded a contact.")
        first = build_patient_content_draft("patient-1", [row], [src])
        second = build_patient_content_draft("patient-2", [row], [src])
        self.assertNotEqual(next(iter(first.events_by_id)), next(iter(second.events_by_id)))

    def test_ambiguous_link_is_recorded_as_validation_issue_without_relation(self):
        phone = source("phone")
        report_one = source("report", record_id="report-one")
        report_two = source("report", record_id="report-two")
        link = {"relation": "explains_report", "recordKey": "report"}
        call = fact(phone, "call", fact_type="communication", activity_type="contact",
                    text="The nurse discussed a report.", source_links=[link])
        reports = [fact(report_one, "report-1", fact_type="result", activity_type="test",
                        text="One report was final."),
                   fact(report_two, "report-2", fact_type="result", activity_type="test",
                        text="Another report was final.")]
        content = build_patient_content_draft("patient-1", [call, *reports],
                                              [phone, report_one, report_two])
        event = next(event for event in content.events_by_id.values() if "call" in event.fact_ids)
        self.assertEqual(event.relations, [])
        self.assertTrue(event.validation_issues)

    def test_builder_does_not_mutate_facts_and_contract_rejects_unknown_fields(self):
        src = source("triage")
        row = fact(src, "fact", text="The nurse recorded a contact.")
        before = row.model_dump(mode="json")
        content = build_patient_content_draft("patient-1", [row], [src])
        self.assertEqual(row.model_dump(mode="json"), before)
        with self.assertRaises(Exception):
            type(content).model_validate({**content.model_dump(mode="json"), "unexpected": True})


if __name__ == "__main__":
    unittest.main()


class AppointmentStatusTests(unittest.TestCase):
    def test_booked_call_stays_planned_when_a_confirmation_fact_already_happened(self):
        from types import SimpleNamespace
        from pathway_generator.patient_events import _status
        booking = SimpleNamespace(is_negated=False, fact_type="appointment", status="booked")
        confirmed = SimpleNamespace(is_negated=False, fact_type="communication", status="completed")
        # 同一步里“患者已确认联系方式”已经发生，但电话本身还没打：仍是计划中的预约。
        self.assertEqual(_status([booking, confirmed], "appointment"), "planned")
        done = SimpleNamespace(is_negated=False, fact_type="appointment", status="completed")
        self.assertEqual(_status([booking, done, confirmed], "appointment"), "completed")
        # 不是预约的步骤维持原来的判断。
        self.assertEqual(_status([booking, confirmed], "care"), "completed")


class EventTimePrecisionTests(unittest.TestCase):
    def test_same_day_instant_wins_over_date_only_value(self):
        from types import SimpleNamespace
        from pathway_generator.patient_events import _first_time
        dated = SimpleNamespace(fact_id="a", occurred_at="2026-02-04")
        timed = SimpleNamespace(fact_id="b", occurred_at="2026-02-04T12:25:00+02:00")
        # 只写日期的值按字符串排在前面，但同一天另有具体时刻时用具体时刻。
        self.assertEqual(_first_time([dated, timed], "occurred_at"), ("2026-02-04T12:25:00+02:00", ["b"]))
        earlier = SimpleNamespace(fact_id="c", occurred_at="2026-02-03")
        self.assertEqual(_first_time([earlier, timed], "occurred_at"), ("2026-02-03", ["c"]))

    def test_date_only_event_uses_its_own_facts_clinical_time_on_that_day(self):
        from types import SimpleNamespace
        from pathway_generator.patient_events import _same_day_instant
        visit = SimpleNamespace(fact_id="v", clinical_time="2026-02-04T09:20:00+02:00")
        other = SimpleNamespace(fact_id="o", clinical_time="2026-02-04T08:15:00+02:00")
        self.assertEqual(_same_day_instant([visit, other], "2026-02-04", ["v"]), ("2026-02-04T09:20:00+02:00", ["v"]))
        # 时刻在另一天、或只来自别的事实时，保持只有日期，不编造时刻。
        later = SimpleNamespace(fact_id="l", clinical_time="2026-02-10T10:15:00+02:00")
        self.assertEqual(_same_day_instant([later], "2026-02-04", ["l"]), ("2026-02-04", ["l"]))
        self.assertEqual(_same_day_instant([visit, other], "2026-02-04", ["x"]), ("2026-02-04", ["x"]))
