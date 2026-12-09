"""Patient-output contracts for unfamiliar facts and recorded non-treatment.

These are small technical fixtures, not additional accepted clinical cases.
They exercise the actual projection and patient-summary builders without a
provider call, and do not establish clinical validity or patient usability.
"""
from copy import deepcopy
import unittest

from pathway_generator.models import BoundFact, SourceEnvelope
from pathway_generator.presentation import add_care_steps, build_patient_summary
from pathway_generator.presentation import _journey_highlights
from pathway_generator.projection import build_pathway

from knowledge_samples import sample_snapshot


WHEN = "2026-03-12T10:00:00+02:00"


def source_and_fact(text, **fields):
    source = SourceEnvelope(
        key="recorded-care", identity={"systemId": "technical-fixture",
            "sourcePatientId": "local-patient", "recordId": "NOTE-01"},
        revisionId="r1", operation="create", organizationId="technical-fixture",
        unitId="clinic", authorRole="physician", authoredAt=WHEN,
        clinicalTime=WHEN, sourcePayload={"content": text},
    )
    values = dict(
        fact_id="recorded-fact", source_key=source.key,
        source_revision=source.revisionId, source_identity=source.identity.token(),
        organization_id=source.organizationId, author_role=source.authorRole,
        authored_at=WHEN, clinical_time=WHEN, received_at=WHEN,
        care_track="hearing-assessment", care_track_title="Hearing assessment",
        activity_name="Pure-tone audiometry", activity_type="test",
        concept_keys=["pure_tone_audiometry"], fact_type="result",
        phase="investigation", status="reported", text=text,
        evidence_quotes=[text],
    )
    values.update(fields)
    return source, BoundFact(**values)


def patient_view(source, fact):
    return add_care_steps(build_pathway("technical-patient", [fact], [source],
                                       as_of=WHEN, version=1))


def activities(view):
    return [activity for track in view["tracks"] for activity in track["activities"]]


def arrangement(identifier, *, name="Hearing review", status="planned", start=WHEN,
                explicit_id=None, location=None, source_key="assessment", links=None, episode=None):
    fact = {"fact_id": identifier + "-fact", "source_key": source_key,
            "activity_name": name, "fact_type": "appointment", "status": status,
            "scheduled_start": start, "explicit_id": explicit_id,
            "episode_id": episode,
            "text": name + (" is complete." if status == "completed" else " is planned."),
            "source_links": links or [], "details": []}
    if location:
        fact["details"] = [{"name": "location", "value": location}]
    return {"id": identifier, "title": name, "track_id": "hearing-assessment",
            "activity_type": "contact", "phase": "investigation", "status": status,
            "clinical_time": WHEN, "planned_start": start,
            "source_keys": [source_key], "facts": [fact]}


class GenericPatientPresentationTests(unittest.TestCase):
    def test_discussed_result_stays_available_without_taking_home_back_to_result(self):
        report = {"id": "flu-report", "title": "Influenza A RNA PCR", "track_id": "respiratory",
            "activity_type": "test", "phase": "investigation", "status": "final",
            "clinical_time": "2026-03-12T10:00:00+02:00", "episode_ids": ["episode-1"],
            "source_keys": ["lab-report"], "facts": [{"fact_id": "report-result", "fact_type": "result",
                "status": "final", "source_key": "lab-report", "episode_id": "episode-1",
                "encounter_id": "sample-1", "activity_name": "Influenza A RNA PCR", "clinical_time": "2026-03-12T10:00:00+02:00",
                "text": "Influenza A RNA detected."}]}
        discussion = {"id": "result-call", "title": "Results call", "track_id": "respiratory",
            "activity_type": "contact", "phase": "assessment", "status": "completed",
            "clinical_time": "2026-03-12T11:00:00+02:00", "source_keys": ["result-call"],
            "facts": [{"fact_id": "call-fact", "fact_type": "communication", "status": "completed",
                "source_key": "result-call", "source_links": [{"relation": "explains-report", "recordKey": "lab-report"}], "text": "The results call explained the report to the patient."}]}
        message = {"id": "portal-message", "title": "Message about your test results", "track_id": "respiratory",
            "activity_type": "test", "phase": "investigation", "status": "reported",
            "clinical_time": "2026-03-12T12:00:00+02:00", "episode_ids": ["episode-1"],
            "source_keys": ["portal-message"], "facts": [{"fact_id": "message-result", "fact_type": "result",
                "status": "reported", "source_key": "portal-message", "episode_id": "episode-1",
                "encounter_id": "message-1", "activity_name": "Influenza A RNA PCR", "clinical_time": "2026-03-12T12:00:00+02:00",
                "text": "The message reports that influenza A RNA was detected in the sample."}]}
        view = add_care_steps({"patient_id": "technical-patient", "as_of": "2026-03-12T12:00:00+02:00",
            "summary": {}, "next_actions": [], "tracks": [{"id": "respiratory", "title": "Respiratory care",
                "status": "active", "current_stage": "treatment", "activities": [report, discussion, message]}]})
        self.assertEqual(len(view["patient_summary"]["results"]), 1)
        self.assertEqual(view["patient_summary"]["results"][0]["review_status"], "discussed")
        self.assertNotEqual(view["patient_summary"]["home"]["kind"], "result")

    def test_same_result_words_on_a_later_date_remain_a_separate_report(self):
        first = {"id": "flu-report-1", "title": "Influenza A RNA PCR", "track_id": "respiratory",
            "activity_type": "test", "phase": "investigation", "status": "final",
            "clinical_time": "2026-03-12T10:00:00+02:00", "episode_ids": ["episode-1"],
            "source_keys": ["lab-report-1"], "facts": [{"fact_id": "result-1", "fact_type": "result",
                "status": "final", "source_key": "lab-report-1", "episode_id": "episode-1",
                "encounter_id": "sample-1", "clinical_time": "2026-03-12T10:00:00+02:00",
                "text": "Influenza A RNA detected."}]}
        later = {"id": "flu-message-2", "title": "Message about a later test", "track_id": "respiratory",
            "activity_type": "test", "phase": "investigation", "status": "reported",
            "clinical_time": "2026-03-15T10:00:00+02:00", "episode_ids": ["episode-1"],
            "source_keys": ["portal-message-2"], "facts": [{"fact_id": "result-2", "fact_type": "result",
                "status": "reported", "source_key": "portal-message-2", "episode_id": "episode-1",
                "encounter_id": "sample-2", "clinical_time": "2026-03-15T10:00:00+02:00",
                "text": "The message reports that influenza A RNA was detected in the sample."}]}
        view = add_care_steps({"patient_id": "technical-patient", "as_of": "2026-03-15T10:00:00+02:00",
            "summary": {}, "next_actions": [], "tracks": [{"id": "respiratory", "title": "Respiratory care",
                "status": "active", "current_stage": "investigation", "activities": [first, later]}]})
        self.assertEqual(len(view["patient_summary"]["results"]), 2)

    def test_report_metadata_amendment_is_not_presented_as_a_new_clinical_result(self):
        report = {"id": "flu-report", "title": "Respiratory virus PCR", "track_id": "respiratory",
            "activity_type": "test", "phase": "investigation", "status": "final",
            "clinical_time": WHEN, "episode_ids": ["episode-1"],
            "source_keys": ["amended-report"],
            "source_operations": {"amended-report": "amend"},
            "facts": [{"fact_id": "amended-result", "fact_type": "result", "status": "final",
                "source_key": "amended-report", "source_identity": "lab|patient|report-1",
                "episode_id": "episode-1", "clinical_time": WHEN,
                "text": "Influenza A RNA was detected.",
                "evidence_quotes": ["Influenza A RNA: Detected."]}]}
        view = add_care_steps({"patient_id": "technical-patient", "as_of": WHEN,
            "summary": {}, "next_actions": [], "last_update": {
                "source_keys": ["amended-report"],
                "documents": [{"key": "amended-report", "operation": "amend"}],
                "change_details": [{"id": report["id"], "type": "updated"}]},
            "tracks": [{"id": "respiratory", "title": "Respiratory care",
                "status": "active", "current_stage": "ongoing", "activities": [report]}]})
        result = view["patient_summary"]["results"][0]
        self.assertTrue(result["corrected"])
        self.assertEqual(result["correction_kind"], "amendment")
        self.assertIn("The current report is shown below", view["patient_summary"]["updates"][0]["patient_text"])
        self.assertNotIn("have not changed", view["patient_summary"]["updates"][0]["patient_text"])
        self.assertFalse(view["patient_summary"]["assessment_alerts"])

    def test_discharge_home_takes_priority_over_earlier_or_same_time_report_recaps(self):
        for report_time in ("2026-03-11T10:00:00+02:00", WHEN):
            with self.subTest(report_time=report_time):
                discharge = {"id": "discharge", "title": "Hospital discharge home",
                    "track_id": "hearing-assessment", "activity_type": "care", "phase": "recovery",
                    "status": "completed", "clinical_time": WHEN, "source_keys": ["discharge-note"],
                    "facts": [{"fact_id": "home", "fact_type": "care_transition", "status": "completed",
                        "source_key": "discharge-note", "clinical_time": WHEN, "occurred_at": WHEN,
                        "text": "The patient was discharged home."}]}
                report = {"id": "report", "title": "MRI report", "track_id": "hearing-assessment",
                    "activity_type": "test", "phase": "investigation", "status": "reported",
                    "clinical_time": report_time, "source_keys": ["discharge-note"], "facts": [{
                        "fact_id": "report-fact", "fact_type": "result", "status": "reported",
                        "activity_name": "MRI report", "source_key": "discharge-note",
                        "clinical_time": report_time, "text": "The discharge note records the MRI findings."}]}
                view = add_care_steps({"patient_id": "technical-patient", "as_of": WHEN,
                    "summary": {}, "next_actions": [], "tracks": [{"id": "hearing-assessment",
                        "title": "Recorded care", "status": "active", "current_stage": "recovery",
                        "activities": [report, discharge]}]})
                self.assertEqual(view["patient_summary"]["home"]["kind"], "home_care")
                self.assertEqual(view["patient_summary"]["home"]["headline"], "Your care at home")
                self.assertEqual(view["patient_summary"]["home"]["fact_ids"], ["home"])
                self.assertEqual(len(view["patient_summary"]["results"]), 1,
                                 "The report stays available without displacing discharge instructions")

    def test_discharge_summary_report_recap_does_not_displace_home_care_when_charted_later(self):
        # A discharge summary may be signed after the discharge sentence and
        # still repeat an earlier result. The patient should first see the
        # home-care instructions, while the report remains available below.
        discharge_time = "2026-03-11T10:00:00+02:00"
        discharge = {"id": "discharge", "title": "Hospital discharge home",
            "track_id": "foot", "activity_type": "care", "phase": "recovery",
            "status": "completed", "clinical_time": discharge_time, "source_keys": ["discharge-note"],
            "facts": [{"fact_id": "home", "fact_type": "care_transition", "status": "completed",
                "source_key": "discharge-note", "clinical_time": discharge_time, "occurred_at": discharge_time,
                "text": "The patient was discharged home with wound-care instructions."}]}
        report = {"id": "report", "title": "Foot MRI report", "track_id": "foot",
            "activity_type": "test", "phase": "investigation", "status": "reported",
            "clinical_time": "2026-03-11T15:00:00+02:00", "source_keys": ["discharge-note"],
            "facts": [{"fact_id": "report-fact", "fact_type": "result", "status": "reported",
                "activity_name": "Foot MRI report", "source_key": "discharge-note",
                "clinical_time": "2026-03-11T15:00:00+02:00",
                "text": "The discharge summary records the MRI findings."}]}
        view = add_care_steps({"patient_id": "technical-patient", "as_of": "2026-03-11T16:00:00+02:00",
            "summary": {}, "next_actions": [], "tracks": [{"id": "foot", "title": "Foot care",
                "status": "active", "current_stage": "recovery", "activities": [discharge, report]}]})
        self.assertEqual(view["patient_summary"]["home"]["kind"], "home_care")
        self.assertEqual(view["patient_summary"]["home"]["headline"], "Your care at home")
        self.assertEqual(len(view["patient_summary"]["results"]), 1)

    def test_genuinely_new_report_after_discharge_can_become_the_home_update(self):
        later = "2026-03-13T10:00:00+02:00"
        discharge = {"id": "discharge", "title": "Hospital discharge home",
            "track_id": "hearing-assessment", "activity_type": "care", "phase": "recovery",
            "status": "completed", "clinical_time": WHEN, "source_keys": ["discharge-note"],
            "facts": [{"fact_id": "home", "fact_type": "care_transition", "status": "completed",
                "source_key": "discharge-note", "clinical_time": WHEN, "occurred_at": WHEN,
                "text": "The patient was discharged home."}]}
        report = {"id": "new-report", "title": "MRI report", "track_id": "hearing-assessment",
            "activity_type": "test", "phase": "investigation", "status": "reported",
            "clinical_time": later, "source_keys": ["new-report"], "facts": [{
                "fact_id": "new-report-fact", "fact_type": "result", "status": "reported",
                "activity_name": "MRI report", "source_key": "new-report", "clinical_time": later,
                "text": "A new MRI report is available after discharge."}]}
        view = add_care_steps({"patient_id": "technical-patient", "as_of": later,
            "summary": {}, "next_actions": [], "tracks": [{"id": "hearing-assessment",
                "title": "Recorded care", "status": "active", "current_stage": "recovery",
                "activities": [discharge, report]}]})
        self.assertEqual(view["patient_summary"]["home"]["kind"], "result")
        self.assertEqual(view["patient_summary"]["home"]["fact_ids"], ["new-report-fact"])

    def test_result_card_time_uses_report_fact_not_earlier_test_performance(self):
        for time_field in ("clinical_time", "authored_at"):
            with self.subTest(time_field=time_field):
                report = {"id": "report", "title": "MRI report", "track_id": "hearing-assessment",
                    "activity_type": "test", "phase": "investigation", "status": "reported",
                    "clinical_time": "2026-03-11T09:00:00+02:00",
                    "performed_start": "2026-03-11T09:00:00+02:00", "source_keys": ["report"],
                    "facts": [{"fact_id": "result", "fact_type": "result", "status": "reported",
                        "activity_name": "MRI report", "source_key": "report", time_field: WHEN,
                        "text": "The MRI report records the findings."}]}
                view = add_care_steps({"patient_id": "technical-patient", "as_of": WHEN,
                    "summary": {}, "next_actions": [], "tracks": [{"id": "hearing-assessment",
                        "title": "Recorded care", "status": "active", "current_stage": "investigation",
                        "activities": [report]}]})
                self.assertEqual(view["patient_summary"]["results"][0]["clinical_time"], WHEN)
                self.assertEqual(report["performed_start"], "2026-03-11T09:00:00+02:00")

    def test_separate_named_preparation_reaches_its_booking_card_with_evidence(self):
        booking = arrangement("hearing-booking", status="booked")
        preparation = {"id": "hearing-preparation", "title": "Hearing review preparation",
            "track_id": "hearing-assessment", "activity_type": "care", "phase": "investigation",
            "display_kind": "activity", "status": "planned", "clinical_time": WHEN,
            "source_keys": ["assessment"], "facts": [{"fact_id": "bring-medicines",
                "fact_type": "instruction", "status": "planned", "patient_action": True,
                "source_key": "assessment", "activity_name": "Hearing review preparation",
                "text": "Bring your current medicine list to the hearing review."}]}
        view = add_care_steps({"patient_id": "technical-patient", "as_of": WHEN,
            "summary": {}, "next_actions": [{"activity_id": booking["id"],
                "track_id": "hearing-assessment", "fact_id": booking["facts"][0]["fact_id"],
                "status": "booked", "text": "Attend the hearing review.",
                "scheduled_start": WHEN, "source_keys": ["assessment"]}],
            "tracks": [{"id": "hearing-assessment", "title": "Hearing assessment",
                "current_stage": "investigation", "status": "active",
                "activities": [booking, preparation]}]})
        display = booking["patient_display"]
        self.assertIn("Bring your current medicine list to the hearing review.", display["preparation"])
        self.assertIn("bring-medicines", display["fact_ids"])
        self.assertEqual(view["patient_summary"]["next_arrangement"]["preparation"], display["preparation"])

    def test_named_preparation_binds_only_to_the_unique_matching_booking(self):
        hearing = arrangement("hearing-booking", status="booked")
        wound = arrangement("wound-booking", name="Wound review", status="booked",
                            start="2026-03-19T10:00:00+02:00")
        preparation = {"id": "hearing-preparation", "title": "Hearing review preparation",
            "track_id": "hearing-assessment", "activity_type": "care", "phase": "investigation",
            "display_kind": "activity", "status": "planned", "clinical_time": WHEN,
            "source_keys": ["assessment"], "facts": [{"fact_id": "bring-medicines",
                "fact_type": "instruction", "status": "planned", "patient_action": True,
                "source_key": "assessment", "activity_name": "Hearing review preparation",
                "text": "Bring your current medicine list to the hearing review."}]}
        view = add_care_steps({"patient_id": "technical-patient", "as_of": WHEN,
            "summary": {}, "next_actions": [], "tracks": [{"id": "hearing-assessment",
                "title": "Hearing assessment", "current_stage": "investigation", "status": "active",
                "activities": [hearing, wound, preparation]}]})
        self.assertIn("Bring your current medicine list to the hearing review.", hearing["patient_display"]["preparation"])
        self.assertIn("bring-medicines", hearing["patient_display"]["fact_ids"])
        self.assertNotIn("Bring your current medicine list to the hearing review.", wound["patient_display"]["preparation"])
        self.assertNotIn("bring-medicines", wound["patient_display"]["fact_ids"])

    def test_same_source_without_a_unique_named_booking_does_not_bind_preparation(self):
        first = arrangement("first-review", status="booked")
        second = arrangement("second-review", status="booked", start="2026-03-19T10:00:00+02:00")
        preparation = {"id": "preparation", "title": "Appointment preparation",
            "track_id": "hearing-assessment", "activity_type": "care", "phase": "investigation",
            "display_kind": "activity", "status": "planned", "clinical_time": WHEN,
            "source_keys": ["assessment"], "facts": [{"fact_id": "bring-medicines",
                "fact_type": "instruction", "status": "planned", "patient_action": True,
                "source_key": "assessment", "activity_name": "Appointment preparation",
                "text": "Bring your current medicine list to your appointment."}]}
        view = add_care_steps({"patient_id": "technical-patient", "as_of": WHEN,
            "summary": {}, "next_actions": [], "tracks": [{"id": "hearing-assessment",
                "title": "Hearing assessment", "current_stage": "investigation", "status": "active",
                "activities": [first, second, preparation]}]})
        for booking in (first, second):
            self.assertNotIn("Bring your current medicine list to your appointment.", booking["patient_display"]["preparation"])
            self.assertNotIn("bring-medicines", booking["patient_display"]["fact_ids"])
        # 2026-11-25 起首页显示最早的已约安排（Figma 首页卡片）；它照常出现，但不能带上这条归属不明的准备事项。
        upcoming = view["patient_summary"]["next_arrangement"]
        self.assertEqual(upcoming["activity_id"], "first-review")
        self.assertNotIn("bring-medicines", upcoming.get("fact_ids") or [])
        self.assertNotIn("medicine list", str(upcoming.get("preparation") or ""))

    def test_saved_view_rebuild_refreshes_preparation_in_the_nested_summary(self):
        booking = arrangement("hearing-booking", status="booked")
        preparation = {"id": "preparation", "title": "Hearing review preparation",
            "track_id": "hearing-assessment", "activity_type": "care", "phase": "investigation",
            "display_kind": "activity", "status": "planned", "clinical_time": WHEN,
            "source_keys": ["assessment"], "facts": [{"fact_id": "bring-medicines",
                "fact_type": "instruction", "status": "planned", "patient_action": True,
                "source_key": "assessment", "activity_name": "Hearing review preparation",
                "text": "Bring your current medicine list to the hearing review."}]}
        original_facts = deepcopy([booking["facts"], preparation["facts"]])
        view = {"patient_id": "technical-patient", "as_of": WHEN,
            "summary": {}, "next_actions": [{"activity_id": booking["id"],
                "track_id": "hearing-assessment", "fact_id": booking["facts"][0]["fact_id"],
                "status": "booked", "text": "Attend the hearing review.",
                "scheduled_start": WHEN, "source_keys": ["assessment"]}],
            "tracks": [{"id": "hearing-assessment", "title": "Hearing assessment",
                "current_stage": "investigation", "status": "active", "activities": [booking, preparation]}]}
        add_care_steps(view)
        booking["patient_display"]["preparation"] = []
        booking["patient_item"] = {"preparation": []}
        view["patient_summary"]["next_arrangement"]["preparation"] = []
        # Reopening a previously saved view must update all derived cards,
        # including the summary that previously reused an old display object.
        add_care_steps(view)
        expected = ["Bring your current medicine list to the hearing review."]
        self.assertEqual(booking["patient_display"]["preparation"], expected)
        self.assertEqual(view["patient_summary"]["next_arrangement"]["preparation"], expected)
        self.assertEqual([booking["facts"], preparation["facts"]], original_facts)

    def test_reschedule_notice_points_only_to_the_active_booking_new_time(self):
        new_time = "2026-03-19T13:00:00+02:00"
        booking = arrangement("moved-booking", status="booked", start=new_time, source_key="moved")
        cancelled = arrangement("old-booking", status="cancelled", start=WHEN, source_key="moved")
        work = {"id": "staff-review", "title": "Hearing test report review",
            "track_id": "hearing-assessment", "activity_type": "care", "phase": "investigation",
            "status": "planned", "clinical_time": WHEN, "planned_start": "2026-03-19",
            "source_keys": ["moved"], "facts": [{"fact_id": "staff-review-fact", "fact_type": "work_plan",
                "status": "planned", "source_key": "moved", "activity_name": "Hearing test report review",
                "text": "The audiologist will review the report with the patient."}]}
        items = [booking, cancelled, work]
        view = add_care_steps({"patient_id": "technical-patient", "as_of": WHEN,
            "summary": {}, "next_actions": [], "last_update": {
                "source_keys": ["moved"], "documents": [{"key": "moved", "operation": "reschedule"}],
                "change_details": [{"id": item["id"], "type": "updated",
                                    "previous": {"planned_start": WHEN}} for item in items]},
            "tracks": [{"id": "hearing-assessment", "title": "Hearing assessment",
                "current_stage": "investigation", "status": "active", "activities": items}]})
        updates = view["patient_summary"]["updates"]
        self.assertEqual(len(updates), 1)
        self.assertEqual(updates[0]["activity_id"], booking["id"])
        self.assertEqual(updates[0]["kind"], "rescheduled")
        self.assertEqual(updates[0]["previous_start"], WHEN)
        self.assertEqual(updates[0]["scheduled_start"], new_time)

    def test_ambiguous_preparation_is_not_copied_to_multiple_bookings(self):
        first = arrangement("first-review", status="booked")
        second = arrangement("second-review", status="booked", start="2026-03-19T10:00:00+02:00")
        preparation = {"id": "preparation", "title": "Hearing review preparation",
            "track_id": "hearing-assessment", "activity_type": "care", "phase": "investigation",
            "display_kind": "activity", "status": "planned", "clinical_time": WHEN,
            "source_keys": ["assessment"], "facts": [{"fact_id": "bring-medicines",
                "fact_type": "instruction", "status": "planned", "patient_action": True,
                "source_key": "assessment", "activity_name": "Hearing review preparation",
                "text": "Bring your current medicine list to the hearing review."}]}
        view = add_care_steps({"patient_id": "technical-patient", "as_of": WHEN,
            "summary": {}, "next_actions": [], "tracks": [{"id": "hearing-assessment",
                "title": "Hearing assessment", "current_stage": "investigation",
                "status": "active", "activities": [first, second, preparation]}]})
        for activity in activities(view):
            if activity["id"] in {first["id"], second["id"]}:
                self.assertEqual(activity["patient_display"]["preparation"], [])
                self.assertNotIn("bring-medicines", activity["patient_display"]["fact_ids"])

    def test_reception_and_floor_are_visible_with_the_named_health_centre(self):
        booking = arrangement("hearing-booking", status="booked", location="Example Health Centre")
        booking["facts"][0]["details"].extend([
            {"name": "Reception", "value": "audiology reception B, ground floor"},
            {"name": "Floor", "value": "ground floor"},
        ])
        view = add_care_steps({"patient_id": "technical-patient", "as_of": WHEN,
            "summary": {}, "next_actions": [{"activity_id": booking["id"],
                "track_id": "hearing-assessment", "fact_id": booking["facts"][0]["fact_id"],
                "status": "booked", "text": "Attend the hearing review.",
                "scheduled_start": WHEN, "source_keys": ["assessment"]}],
            "tracks": [{"id": "hearing-assessment", "title": "Hearing assessment",
                "current_stage": "investigation", "status": "active", "activities": [booking]}]})
        expected = "Example Health Centre, audiology reception B, ground floor"
        self.assertEqual(booking["patient_display"]["location"], expected)
        self.assertEqual(view["patient_summary"]["next_arrangement"]["location"], expected)

    def test_completed_sampling_does_not_complete_a_future_call_in_the_same_note(self):
        call = arrangement("future-call", name="Doctor results call",
            start="2026-03-12T12:00:00+02:00", explicit_id="RESULTS-CALL", location="Telephone")
        sample = arrangement("sample", name="Sample collection", status="completed",
            start="2026-03-12T09:45:00+02:00", explicit_id="SAMPLE",
            location="Clinic sampling reception", source_key="sample-completed",
            links=[{"relation": "corroborates-same-arrangement", "recordKey": "assessment"}])
        sample["activity_type"] = "test"
        view = add_care_steps({"patient_id": "technical-patient", "as_of": WHEN,
            "summary": {}, "next_actions": [], "tracks": [{"id": "hearing-assessment",
                "title": "Hearing assessment", "current_stage": "investigation",
                "status": "active", "activities": [call, sample]}]})
        call_highlights = [highlight for card in view["tracks"][0]["journey"]
                           for highlight in card["highlights"]
                           if "future-call" in highlight.get("activity_ids", [])]
        self.assertTrue(call_highlights)
        self.assertTrue(all(item["status_label"] == "Planned" for item in call_highlights))
        self.assertEqual(call["facts"][0]["status"], "planned")

    def test_a_separate_completion_never_rewrites_a_historical_booking_statement(self):
        cases = [
            ("different IDs", {"explicit_id": "FOLLOWUP-01"}, {"explicit_id": "FOLLOWUP-02"}, False),
            ("same ID but different date", {"explicit_id": "FOLLOWUP-01"},
             {"explicit_id": "FOLLOWUP-01", "start": "2026-03-19T10:00:00+02:00"}, False),
            ("different date without IDs", {}, {"start": "2026-03-19T10:00:00+02:00"}, False),
            ("same ID but different mode", {"explicit_id": "FOLLOWUP-01", "location": "Telephone"},
             {"explicit_id": "FOLLOWUP-01", "location": "Clinic reception"}, False),
            ("same name but no time or ID", {"start": None}, {"start": None}, False),
            ("date only without ID", {"start": "2026-03-12"}, {"start": "2026-03-12"}, False),
            ("different episodes", {"explicit_id": "FOLLOWUP-01", "episode": "earlier-episode"},
             {"explicit_id": "FOLLOWUP-01", "episode": "later-episode"}, False),
            ("same time and subject", {}, {}, True),
            ("equivalent timezone instants", {}, {"start": "2026-03-12T08:00:00Z"}, True),
            ("same ID and compatible details", {"explicit_id": "FOLLOWUP-01"},
             {"explicit_id": "FOLLOWUP-01"}, True),
        ]
        for label, planned_fields, completed_fields, _compatible in cases:
            with self.subTest(label=label):
                planned = arrangement("planned-review", **planned_fields)
                completed = arrangement("completed-review", status="completed", source_key="completed",
                    links=[{"relation": "corroborates-same-arrangement", "recordKey": "assessment"}],
                    **completed_fields)
                highlights = _journey_highlights([{"activity": planned, "facts": planned["facts"]}],
                                                [planned, completed], "planned")
                self.assertEqual(highlights[0]["status_label"], "Planned")
                self.assertEqual(highlights[0]["text"], planned["facts"][0]["text"])
                self.assertEqual(highlights[0]["fact_ids"], [planned["facts"][0]["fact_id"]])
                self.assertEqual(highlights[0]["source_keys"], ["assessment"])

    def test_completion_cannot_borrow_another_fact_link_to_the_source(self):
        planned = arrangement("planned-review", explicit_id="FOLLOWUP-01")
        completed = arrangement("completed-review", status="completed", source_key="completed",
                                explicit_id="FOLLOWUP-01")
        completed["facts"].append({"fact_id": "unrelated-instruction", "fact_type": "instruction",
            "status": "reported", "text": "Preparation was reviewed.",
            "source_links": [{"relation": "corroborates-same-arrangement", "recordKey": "assessment"}]})
        highlights = _journey_highlights([{"activity": planned, "facts": planned["facts"]}],
                                        [planned, completed], "planned")
        self.assertEqual(highlights[0]["status_label"], "Planned")

    def test_ambiguous_same_source_assessments_do_not_automatically_close_a_handoff(self):
        plan = arrangement("triage-handoff", name="Same-day visit arranged", start=None)
        plan["facts"][0].update(fact_type="care_transition",
            text="The nurse arranges a same-day face-to-face health centre assessment.")
        other_plan = deepcopy(plan)
        other_plan.update(id="other-handoff")
        other_plan["facts"][0]["fact_id"] = "other-handoff-fact"
        completed = arrangement("completed-review", name="Doctor assessment", status="completed",
            source_key="completed", start=None,
            links=[{"relation": "corroborates-same-arrangement", "recordKey": "assessment"}])
        highlights = _journey_highlights([{"activity": plan, "facts": plan["facts"]}],
                                        [plan, other_plan, completed], "assessment")
        self.assertEqual(highlights[0]["status_label"], "Plan recorded at this contact")
        self.assertIn("arranges a same-day", highlights[0]["text"])

    def test_reported_hearing_result_is_visible_without_becoming_final_or_diagnosis(self):
        text = "The hearing report records reduced hearing; the cause remains uncertain."
        plain = "Your hearing test records reduced hearing; the cause is still uncertain."
        source, fact = source_and_fact(text, patient_title="Your hearing test report",
                                       patient_text=plain)
        view = patient_view(source, fact)
        activity = activities(view)[0]
        self.assertEqual(activity["status"], "reported")
        self.assertEqual(activity["facts"][0]["status"], "reported")
        self.assertEqual(activity["facts"][0]["text"], text)
        self.assertEqual(activity["facts"][0]["evidence_quotes"], [text])
        self.assertEqual(activity["patient_display"]["status_label"], "Result recorded")
        self.assertEqual(activity["patient_display"]["patient_text"], plain)
        self.assertEqual(activity["patient_display"]["explanation_ids"], [],
                         "Audiometry must not acquire laboratory or disease-specific education")
        result = view["patient_summary"]["results"][0]
        self.assertEqual(result["status"], "reported")
        self.assertEqual(result["status_label"], "Result recorded")
        self.assertEqual(result["patient_text"], plain)
        self.assertEqual(result["source_keys"], [source.key])
        self.assertEqual(result["fact_ids"], [fact.fact_id])
        self.assertEqual(view["patient_summary"]["home"]["kind"], "result")
        self.assertEqual(view["summary"]["current_diagnoses"], [])
        self.assertEqual(view["patient_summary"]["completed_count"], 0)
        self.assertEqual(view["next_actions"], [])
        # The standalone summary uses the same visibility/status contract.
        standalone = build_patient_summary(deepcopy(view))
        self.assertEqual(standalone["results"][0]["status"], "reported")
        self.assertEqual(standalone["home"]["kind"], "result")

    def test_requested_hearing_test_does_not_fabricate_an_available_result(self):
        source, fact = source_and_fact("A hearing test was requested.",
                                       fact_type="order", status="ordered")
        view = patient_view(source, fact)
        self.assertEqual(activities(view)[0]["status"], "ordered")
        self.assertEqual(view["patient_summary"]["results"], [])
        self.assertNotEqual(view["patient_summary"]["home"]["kind"], "result")
        self.assertEqual(view["summary"]["current_diagnoses"], [])
        self.assertEqual(view["patient_summary"]["completed_count"], 0)
        self.assertEqual(view["next_actions"], [])

    def test_not_prescribed_medicine_remains_a_recorded_decision_without_a_task(self):
        text = "Antibiotics were not prescribed."
        source, fact = source_and_fact(text, activity_type="medication",
            activity_name="Antibiotic prescribing decision", fact_type="order",
            concept_keys=["antibiotic"], phase="treatment", status="refuted",
            is_negated=True, patient_title="Antibiotics were not prescribed")
        view = patient_view(source, fact)
        activity = activities(view)[0]
        self.assertEqual(activity["status"], "refuted")
        self.assertTrue(activity["facts"][0]["is_negated"])
        display = activity["patient_display"]
        self.assertEqual(display["status_label"], "Recorded decision")
        self.assertNotIn("Earlier assessment", display["status_label"])
        self.assertIn("not prescribed", display["patient_title"].lower())
        self.assertEqual(view["next_actions"], [])
        self.assertEqual(view["patient_summary"]["today"], [])
        self.assertIsNone(view["patient_summary"]["primary_next_action"])
        self.assertEqual(view["patient_summary"]["completed_count"], 0)
        self.assertEqual(view["summary"]["current_diagnoses"], [])
        self.assertEqual(display["explanation_ids"], [])
        self.assertEqual(activity["knowledge"], [])

    def test_unnamed_symptom_relief_keeps_a_direct_confirmation_route(self):
        activity = {"id": "symptom-note", "title": "Recorded care instructions",
            "track_id": "respiratory", "activity_type": "communication",
            "phase": "treatment", "status": "active", "clinical_time": WHEN,
            "source_keys": ["message"], "facts": [{
                "fact_id": "symptom-fact", "fact_type": "instruction", "status": "active",
                "source_key": "message", "text": "Use symptom relief as discussed with the clinician.",
                "patient_action": True, "details": []}]}
        view = add_care_steps({"patient_id": "technical-patient", "as_of": WHEN,
            "summary": {}, "next_actions": [{"activity_id": "symptom-note",
                "track_id": "respiratory", "fact_id": "symptom-fact", "status": "active",
                "text": "Use symptom relief as discussed with the clinician."}],
            "tracks": [{"id": "respiratory", "title": "Respiratory care", "status": "active",
                "current_stage": "treatment", "activities": [activity]}]})
        item = next(item for item in view["patient_summary"]["today"]
                    if item.get("activity_id") == "symptom-note")
        self.assertTrue(item["needs_medication_confirmation"])
        self.assertIn("does not name a medicine or dose", item["patient_text"])

    def test_refuted_diagnosis_is_distinct_from_a_non_prescribing_decision(self):
        source, fact = source_and_fact("A middle-ear infection was not confirmed.",
            activity_type="diagnosis", activity_name="Middle-ear infection",
            fact_type="diagnosis", concept_keys=["middle_ear_infection"],
            phase="assessment", status="refuted", is_negated=True)
        view = patient_view(source, fact)
        self.assertEqual(activities(view)[0]["patient_display"]["status_label"], "Not confirmed")
        self.assertEqual(view["summary"]["current_diagnoses"], [])
        self.assertEqual(view["next_actions"], [])

    def test_fixed_education_explains_a_requested_test_without_adding_treatment(self):
        source, fact = source_and_fact("A knee MRI was requested.",
            activity_name="Knee MRI", fact_type="order", status="ordered",
            care_track="knee-assessment", care_track_title="Knee assessment",
            concept_keys=["mri"], patient_title="Your knee MRI")
        snapshot = sample_snapshot()
        view = add_care_steps(build_pathway("technical-patient", [fact], [source], as_of=WHEN, version=1,
                                            knowledge_snapshot=snapshot), snapshot)
        activity = activities(view)[0]
        self.assertIn("sample-mri", activity["patient_display"]["explanation_ids"])
        self.assertEqual(activity["facts"], [fact.model_dump(mode="json")],
                         "Fixed education must not add source facts")
        self.assertEqual(activity["status"], "ordered")
        self.assertEqual(view["summary"]["current_diagnoses"], [])
        self.assertEqual(view["next_actions"], [])
        self.assertEqual(view["patient_summary"]["today"], [])
        self.assertEqual(view["patient_summary"]["results"], [])
        self.assertEqual(view["patient_summary"]["completed_count"], 0)


if __name__ == "__main__":
    unittest.main()
