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
           clinical: str = "2025-10-05T09:15:00+03:00") -> SourceEnvelope:
    return SourceEnvelope(
        key=key,
        identity={"systemId": "synthetic-hospital", "sourcePatientId": patient,
                  "recordId": record_id or key},
        revisionId="original", operation="create", organizationId="demo-org",
        unitId="demo-unit", authorRole="Registered nurse", authoredAt=clinical,
        clinicalTime=clinical, sourcePayload={"content": "Synthetic evidence."},
        links=links or [],
    )


def fact(src: SourceEnvelope, identifier: str, *, fact_type: str = "context",
         activity_type: str = "background", activity_name: str = "Recorded fact",
         status: str = "reported", text: str = "The patient has a recorded fact.",
         patient_action: bool = False, responsible_party: str = "unknown",
         explicit_id: str | None = None, encounter_id: str | None = None,
         scheduled_start: str | None = None, source_links=None,
         phase: str = "assessment", occurred_at: str | None = None) -> BoundFact:
    return BoundFact(
        fact_id=identifier, source_key=src.key, source_revision=src.revisionId,
        source_identity=src.identity.token(), organization_id=src.organizationId,
        author_role=src.authorRole, authored_at=src.authoredAt,
        clinical_time=src.clinicalTime, received_at=src.authoredAt,
        fact_type=fact_type, activity_type=activity_type,
        activity_name=activity_name, care_track="foot", phase=phase,
        status=status, text=text, evidence_quotes=[text],
        patient_action=patient_action, responsible_party=responsible_party,
        explicit_id=explicit_id, encounter_id=encounter_id,
        scheduled_start=scheduled_start, occurred_at=occurred_at,
        source_links=source_links or src.links,
    )


class PatientEventTests(unittest.TestCase):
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
        self.assertEqual(len(content.events_by_id), 1)
        event = next(iter(content.events_by_id.values()))
        self.assertEqual(event.kind, "appointment")
        self.assertEqual(set(event.fact_ids), {"diabetes", "reason", "booking", "preparation"})
        uses = {row.fact_id: set(row.uses) for row in content.fact_uses}
        self.assertIn("source_only", uses["diabetes"])
        self.assertIn("event_reason", uses["reason"])
        self.assertIn("action", uses["preparation"])
        self.assertIn("waiting", uses["booking"])
        self.assertEqual(event.responsibilities, ["care_team", "patient"])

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
                         status="active", text="Community nurses will check the dressing weekly.")
        closure_fact = fact(closure, "closure-fact", fact_type="context", activity_type="care",
                            status="completed", text="The temporary dressing service ended.")

        content = build_patient_content_draft("patient-1", [plan_fact, closure_fact], [plan, closure])

        self.assertEqual(len(content.events_by_id), 2)
        plan_event = next(event for event in content.events_by_id.values() if "weekly-plan-fact" in event.fact_ids)
        closure_event = next(event for event in content.events_by_id.values() if "closure-fact" in event.fact_ids)
        relation = next(row for row in closure_event.relations if row.kind == "closes-plan")
        self.assertEqual(relation.target_event_id, plan_event.event_id)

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

        self.assertEqual(len(content.events_by_id), 1)
        self.assertEqual(set(next(iter(content.events_by_id.values())).fact_ids),
                         {"booking", "reason", "preparation"})

    def test_encounter_only_facts_join_one_matching_explicit_event(self):
        src = source("triage")
        booking = fact(src, "booking", fact_type="appointment", activity_type="contact",
                        status="booked", explicit_id="appointment-1", encounter_id="enc-1",
                        text="The urgent assessment is booked.")
        reason = fact(src, "reason", fact_type="symptom", activity_type="contact",
                      encounter_id="enc-1", text="The patient reports a new foot wound.")

        content = build_patient_content_draft("patient-1", [booking, reason], [src])

        self.assertEqual(len(content.events_by_id), 1)
        self.assertEqual(set(next(iter(content.events_by_id.values())).fact_ids), {"booking", "reason"})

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

        self.assertEqual(len(content.events_by_id), 1)
        event = next(iter(content.events_by_id.values()))
        self.assertEqual(set(event.fact_ids), {row.fact_id for row in parts})
        self.assertEqual(len(content.fact_uses), len(parts))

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
