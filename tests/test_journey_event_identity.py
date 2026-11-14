"""Patient-history event identity contracts, using small technical fixtures.

These records exercise display boundaries rather than accepted clinical cases.
The patient's title, time, facts and state must describe the same event even
when a source also arranges later care or an activity contains several entries.
"""
from copy import deepcopy
import unittest

from pathway_generator.presentation import _journey_cards


MORNING = "2026-02-04T08:15:00+02:00"
VISIT = "2026-02-04T09:20:00+02:00"
LATER = "2026-02-04T11:00:00+02:00"
TRACK = "recorded-care"


def fact(identifier, *, source="triage", when=MORNING, kind="communication",
         status="completed", text="The nurse spoke with the patient.",
         document="Telephone triage note", encounter=None, **extra):
    value = {
        "fact_id": identifier, "source_key": source,
        "source_identity": ["technical-hospital", "local-patient", source],
        "source_revision": "r1", "clinical_time": when,
        "activity_name": "Recorded contact", "fact_type": kind,
        "status": status, "text": text, "evidence_quotes": [text],
        "details": [{"name": "documentType", "value": document}],
    }
    if encounter:
        value["encounter_id"] = encounter
    value.update(extra)
    return value


def activity(identifier, *facts, title="Recorded contact", status="completed",
             kind="contact", when=None, **extra):
    value = {
        "id": identifier, "title": title, "text": facts[0]["text"],
        "track_id": TRACK, "activity_type": kind, "phase": "assessment",
        "status": status, "clinical_time": when or facts[0]["clinical_time"],
        "source_keys": list(dict.fromkeys(item["source_key"] for item in facts)),
        "facts": list(facts),
    }
    value.update(extra)
    return value


def journey(*activities):
    track = {"id": TRACK, "title": "Recorded care", "status": "active",
             "current_stage": "assessment", "activities": deepcopy(list(activities))}
    view = {"patient_id": "technical-patient", "as_of": LATER,
            "summary": {}, "patient_summary": {}, "tracks": [track]}
    return _journey_cards(track, view)


def containing(cards, fact_id):
    return next(card for card in cards if fact_id in card["fact_ids"])


def visible_text(card):
    return " ".join(item["text"] for item in card["highlights"])


class JourneyEventIdentityTests(unittest.TestCase):
    def test_completed_booking_amendment_does_not_mark_original_report_corrected(self):
        report_identity = ["technical-hospital", "local-patient", "lab-report"]
        report_result = fact(
            "lab-result", source="lab-report", when=VISIT, kind="result", status="final",
            text="The laboratory report records an HbA1c result of 58 mmol/mol.",
            document="Laboratory report", encounter="labs", source_identity=report_identity)
        completed_booking = fact(
            "lab-collection", source="lab-booking", when=VISIT, kind="appointment", status="completed",
            text="Blood and urine were collected at the booked laboratory appointment.",
            document="Laboratory collection fulfilment", encounter="labs",
            source_identity=["technical-hospital", "local-patient", "lab-booking"],
            details=[{"name": "completionSourceId", "value": "lab-report"}])
        lab_activity = activity(
            "lab-results", report_result, completed_booking, title="Test results", kind="test",
            status="completed", source_operations={"lab-report": "create", "lab-booking": "amend"})

        report = containing(journey(lab_activity), "lab-result")

        self.assertEqual(report["kind"], "completed")
        self.assertEqual(report["status_label"], "Completed")

    def test_corrected_report_source_still_marks_its_report_card_corrected(self):
        corrected_result = fact(
            "corrected-lab-result", source="corrected-lab-report", when=VISIT,
            kind="result", status="final",
            text="The corrected report records an HbA1c result of 57 mmol/mol.",
            document="Laboratory report", source_identity=["technical-hospital", "local-patient", "lab-report"])
        corrected_activity = activity(
            "corrected-lab-results", corrected_result, title="Test results", kind="test",
            status="final", source_operations={"corrected-lab-report": "correct"})

        report = containing(journey(corrected_activity), "corrected-lab-result")

        self.assertEqual(report["kind"], "corrected")
        self.assertEqual(report["status_label"], "Corrected report")

    def triage_plan(self):
        return activity("triage-plan", fact(
            "same-day-plan", kind="care_transition", status="planned",
            text="The nurse arranges a same-day face-to-face health centre assessment.",
            encounter="phone-encounter"), title="Same-day assessment arranged",
            status="planned", kind="care")

    def test_recorded_phone_does_not_inherit_the_future_visits_planned_state(self):
        call = activity("nurse-call", fact("call-done", encounter="phone-encounter"),
                        title="Nurse phone assessment")
        booking = activity("doctor-booking", fact(
            "visit-booking", source="booking", kind="appointment", status="booked",
            text="A health-centre assessment is booked for 09:20.",
            document="Appointment record", scheduled_start=VISIT),
            title="Health-centre assessment", status="booked", planned_start=VISIT)
        cards = journey(call, self.triage_plan(), booking)
        phone = containing(cards, "call-done")
        self.assertEqual(phone["clinical_time"], MORNING)
        self.assertNotIn(phone["kind"], {"planned", "earlier_plan"})
        plan = next(item for item in phone["highlights"]
                    if "same-day-plan" in item["fact_ids"])
        self.assertEqual(plan["status_label"], "Plan recorded at this contact",
                         "A plan made during a completed call is not a pending call")
        plan_details = phone["activity_states"]["triage-plan"]
        self.assertEqual(plan_details["status"], "planned",
                         "Patient wording must not alter the underlying recorded plan")
        self.assertEqual(plan_details["status_label"], "Plan recorded at this contact")
        future = containing(cards, "visit-booking")
        self.assertEqual(future["scheduled_start"], VISIT)
        self.assertIn(future["kind"], {"planned", "earlier_plan"})
        self.assertEqual(future["activity_states"]["doctor-booking"]["status"], "booked")
        self.assertNotEqual(future["activity_states"]["doctor-booking"]["status_label"],
                            "Plan recorded at this contact",
                            "An actual appointment must keep its own scheduling label")
        self.assertNotEqual(phone["id"], future["id"])

    def test_later_linked_visit_does_not_rewrite_what_the_earlier_phone_arranged(self):
        plan = self.triage_plan()
        before = containing(journey(plan), "same-day-plan")
        completed = activity("doctor-visit", fact(
            "visit-done", source="completed-booking", when=VISIT,
            kind="appointment", status="completed", scheduled_start=VISIT,
            activity_name="Health centre assessment",
            text="The health-centre assessment was completed.",
            document="Same-day physician assessment", encounter="visit-encounter",
            source_links=[{"relation": "corroborates-same-arrangement",
                           "recordKey": "triage"}]),
            title="Health centre assessment")
        after = containing(journey(plan, completed), "same-day-plan")
        self.assertEqual(after["title"], before["title"])
        self.assertEqual(after["clinical_time"], MORNING)
        self.assertEqual(visible_text(after), visible_text(before))
        self.assertNotIn("visit was completed", visible_text(after))
        self.assertEqual(after["fact_ids"], ["same-day-plan"])
        self.assertEqual(after["source_keys"], ["triage"])
        self.assertEqual(after["activity_states"], before["activity_states"])
        self.assertEqual(after["activity_states"]["triage-plan"]["status_label"],
                         "Plan recorded at this contact")

    def test_two_same_day_assessments_in_one_encounter_keep_their_own_times(self):
        first = activity("first-review", fact(
            "first-contact", source="first-note", document="Same-day physician assessment",
            encounter="shared-encounter", text="The doctor reviewed the patient at 08:15."))
        second = activity("second-review", fact(
            "second-contact", source="second-note", when=VISIT,
            document="Same-day physician assessment", encounter="shared-encounter",
            text="The doctor reviewed the patient again at 09:20."))
        cards = journey(first, second)
        self.assertEqual(len(cards), 2)
        early, late = containing(cards, "first-contact"), containing(cards, "second-contact")
        self.assertEqual(early["clinical_time"], MORNING)
        self.assertEqual(late["clinical_time"], VISIT)
        self.assertEqual(early["fact_ids"], ["first-contact"])
        self.assertEqual(late["fact_ids"], ["second-contact"])
        self.assertEqual(early["source_keys"], ["first-note"])
        self.assertEqual(late["source_keys"], ["second-note"])

    def test_a_date_only_contact_is_not_given_another_contacts_clock_time(self):
        day = "2026-02-04"
        dated = activity("dated-review", fact(
            "dated-contact", source="date-only-note", when=day,
            document="Same-day physician assessment", encounter="shared-encounter",
            text="An assessment is recorded on 4 February; its time is not recorded."))
        timed = activity("timed-review", fact(
            "timed-contact", source="timed-note", when=VISIT,
            document="Same-day physician assessment", encounter="shared-encounter",
            text="A separate assessment took place at 09:20."))
        cards = journey(dated, timed)
        self.assertEqual(len(cards), 2)
        no_clock = containing(cards, "dated-contact")
        self.assertEqual(no_clock["clinical_time"], day)
        self.assertEqual(no_clock["clinical_date"], day)
        self.assertEqual(no_clock["latest_clinical_time"], day)
        self.assertEqual(no_clock["timing_note"], "Time of day is not specified for this entry.")
        self.assertEqual(no_clock["fact_ids"], ["dated-contact"])
        self.assertEqual(no_clock["source_keys"], ["date-only-note"])
        self.assertEqual(containing(cards, "timed-contact")["clinical_time"], VISIT)

    def test_context_entries_in_one_activity_keep_their_own_state_and_evidence(self):
        chart = activity("chart", fact(
            "reading-pending", source="earlier-entry", kind="measurement", status="unknown",
            document="Same-day physician assessment", encounter="shared-encounter",
            text="No measurement result is recorded at the first assessment."), fact(
            "reading-done", source="later-entry", when=VISIT, kind="measurement",
            status="completed", document="Same-day physician assessment",
            encounter="shared-encounter", text="The measurement was completed at the later assessment."),
            title="Recorded measurements", status="completed", kind="measurement",
            display_kind="context")
        cards = journey(chart)
        self.assertEqual(len(cards), 2)
        early, late = containing(cards, "reading-pending"), containing(cards, "reading-done")
        self.assertEqual(early["fact_ids"], ["reading-pending"])
        self.assertEqual(late["fact_ids"], ["reading-done"])
        self.assertEqual(early["activity_states"]["chart"]["status"], "unknown")
        self.assertEqual(late["activity_states"]["chart"]["status"], "completed")
        self.assertNotEqual(early["activity_states"]["chart"]["status_label"], "Completed")
        self.assertEqual(early["source_keys"], ["earlier-entry"])
        self.assertEqual(late["source_keys"], ["later-entry"])

    def test_one_collected_sample_does_not_complete_or_hide_a_later_pending_sample(self):
        collected = activity("sample-one", fact(
            "collected-one", source="sample-chart", when=VISIT, kind="procedure",
            document="Specimen collection record", encounter="sample-encounter",
            text="A nose sample was collected and sent to the laboratory."),
            title="Nose sample collection", kind="procedure")
        pending = activity("sample-two", fact(
            "pending-two", source="sample-chart", when=LATER, kind="instruction",
            status="planned", document="Specimen collection record", encounter="sample-encounter",
            text="Proceed to the sampling reception for the later sample."),
            title="Later sample collection", status="planned", kind="procedure")
        cards = journey(collected, pending)
        self.assertEqual(len(cards), 2)
        done, waiting = containing(cards, "collected-one"), containing(cards, "pending-two")
        self.assertEqual(done["kind"], "completed")
        self.assertNotEqual(waiting["kind"], "completed")
        self.assertNotEqual(waiting["title"], "Sample collected")
        self.assertIn("later sample", visible_text(waiting))
        self.assertEqual(waiting["fact_ids"], ["pending-two"])

    def test_a_source_revision_updates_its_event_without_changing_another_contact(self):
        identity = ["technical-hospital", "local-patient", "FIRST-CONTACT"]
        first = activity("first-contact", fact(
            "original-fact", source="first-r1", source_identity=identity,
            document="Clinic assessment note", text="The nurse spoke with the patient."),
            title="First contact")
        other = activity("other-contact", fact(
            "other-fact", source="other-note", when=VISIT,
            document="Clinic assessment note", text="The doctor spoke with the patient later."),
            title="Second contact")
        before = journey(first, other)
        revised = deepcopy(first)
        revised["source_keys"] = ["first-r2"]
        revised["source_operations"] = {"first-r2": "correct"}
        revised_text = "The nurse corrected the recorded reason for this contact."
        revised["text"] = revised_text
        revised["facts"][0].update(
            fact_id="corrected-fact", source_key="first-r2", source_revision="r2",
            text=revised_text, evidence_quotes=[revised_text])
        after = journey(revised, other)
        old, current = containing(before, "original-fact"), containing(after, "corrected-fact")
        self.assertEqual(current["id"], old["id"], "A revision keeps the identity of its contact")
        self.assertEqual(current["clinical_time"], old["clinical_time"])
        self.assertIn("corrected the recorded reason", visible_text(current))
        self.assertEqual(current["source_keys"], ["first-r2"])
        self.assertEqual(containing(after, "other-fact"), containing(before, "other-fact"))

    def test_later_assessment_evidence_is_related_without_becoming_the_earlier_event(self):
        first = activity("suspected-diagnosis", fact(
            "early-suspicion", source="assessment-note", kind="diagnosis", status="suspected",
            activity_name="Suspected influenza A", document="Same-day physician assessment",
            encounter="first-assessment", text="The doctor suspects influenza A at this assessment."),
            title="Suspected influenza A", status="suspected", kind="diagnosis")
        cases = (
            ("diagnosis", "confirmed", "diagnosis", "Result review and telephone note",
             "The doctor confirmed influenza A at the later assessment."),
            ("report", "final", "result", "Final laboratory report",
             "Influenza A was detected in the sample."),
        )
        for label, status, kind, document, text in cases:
            with self.subTest(later_record=label):
                later = activity("later-" + label, fact(
                    "later-fact", source="later-note", when=LATER, kind=kind, status=status,
                    activity_name="Influenza A", document=document, text=text),
                    title="Influenza A", status=status,
                    kind="test" if label == "report" else "diagnosis")
                early = containing(journey(first, later), "early-suspicion")
                self.assertEqual(early["clinical_time"], MORNING)
                self.assertEqual(early["activity_ids"], ["suspected-diagnosis"])
                self.assertEqual(early["fact_ids"], ["early-suspicion"])
                self.assertEqual(early["source_keys"], ["assessment-note"])
                self.assertEqual(set(early["activity_states"]), {"suspected-diagnosis"})
                self.assertEqual(early["activity_states"]["suspected-diagnosis"]["status"], "suspected")
                self.assertEqual(len(early["related_records"]), 1)
                related = early["related_records"][0]
                self.assertEqual(related["activity_id"], later["id"])
                self.assertEqual(related["fact_ids"], ["later-fact"])
                self.assertEqual(related["source_keys"], ["later-note"])
                self.assertEqual(related["clinical_time"], LATER)
                self.assertEqual(related["status"], status)
                if label == "report":
                    self.assertIn("later test detected", early["status_note"])
                    self.assertNotIn("confirmed", early["status_note"].lower())
                    self.assertNotIn("confirmed", related.get("patient_text", "").lower())
                else:
                    self.assertIn("later assessment confirmed", early["status_note"])

    def test_a_fulfilled_booking_uses_the_actual_visit_time_and_keeps_its_evidence(self):
        recorded = "2026-02-04T08:19:00+02:00"
        planned = fact("booking-made", source="booking", when=recorded,
            kind="appointment", status="booked", scheduled_start=VISIT,
            document="Appointment record", text="The doctor visit was booked for 09:20.")
        fulfilled = fact("booking-fulfilled", source="booking-r2", when=recorded,
            kind="appointment", status="completed", scheduled_start=VISIT,
            document="Appointment record", text="The doctor appointment was fulfilled.")
        fulfilled["details"].extend([
            {"name": "completionSourceId", "value": "visit-note"},
            {"name": "completionEvidenceClinicalTime", "value": VISIT},
            {"name": "status", "value": "fulfilled"},
        ])
        booking = activity("doctor-booking", planned, fulfilled,
            title="Doctor visit", when=recorded, planned_start=VISIT)
        visit = activity("doctor-review", fact(
            "review-done", source="visit-note", when=VISIT,
            encounter="doctor-encounter", document="Same-day physician assessment",
            text="The doctor reviewed the patient at 09:20."), title="Doctor review")
        cards = journey(booking, visit)
        actual = containing(cards, "booking-fulfilled")
        self.assertEqual(actual["clinical_time"], VISIT)
        self.assertNotEqual(actual["clinical_time"], recorded)
        self.assertEqual(actual["kind"], "completed")
        self.assertIn("review-done", actual["fact_ids"])
        self.assertIn("booking-made", actual["fact_ids"])
        self.assertEqual(set(actual["source_keys"]), {"booking", "booking-r2", "visit-note"})

    def test_an_explicit_nursing_handover_period_stays_one_period(self):
        first = "2026-02-05T09:00:00+02:00"
        last = "2026-02-12T09:00:00+02:00"
        nursing = activity("nursing-course", fact(
            "nursing-start", source="handover", when=first, kind="care_transition",
            document="Community nursing wound-care handover summary", status="active",
            text="Community nursing began the recorded wound-care course."), fact(
            "nursing-end", source="handover", when=last, kind="outcome", status="completed",
            document="Community nursing wound-care handover summary",
            text="The recorded nursing course was completed."),
            title="Community nursing wound care", status="completed", kind="care",
            display_kind="context")
        cards = journey(nursing)
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["grouping"], "same_source_care_period")
        self.assertEqual(cards[0]["clinical_time"], first)
        self.assertEqual(cards[0]["latest_clinical_time"], last)
        self.assertEqual(set(cards[0]["fact_ids"]), {"nursing-start", "nursing-end"})
        self.assertEqual(cards[0]["source_keys"], ["handover"])


if __name__ == "__main__":
    unittest.main()
