"""Source-backed update messages, independent of APIs, models and saved databases."""
from copy import deepcopy
import unittest

from pathway_generator.presentation import _patient_updates
from pathway_generator.overview import build_overview


def activity(key, source="new", fact_type="instruction", text="Keep the recorded dressing dry.", **values):
    fact = {"fact_id": "fact-" + key, "source_key": source, "fact_type": fact_type,
            "activity_name": key, "text": text, "status": "active", **values.pop("fact", {})}
    return {"id": key, "title": key, "text": text, "activity_type": "care", "track_id": "general",
            "phase": "recovery", "status": fact["status"], "source_keys": [source], "facts": [fact], **values}


def update_view(items, operation="create", rows=None, document=None):
    return {"tracks": [{"id": "general", "status": "active", "current_stage": "recovery", "activities": items}],
            "last_update": {"source_keys": ["new"], "documents": [{"key": "new", "operation": operation, **(document or {})}],
                            "change_details": rows or []}}


def messages(view):
    return _patient_updates(view, {a["id"]: a for t in view["tracks"] for a in t["activities"]})


class PatientUpdateSummaryTests(unittest.TestCase):
    def test_sent_message_repeats_results_and_care_once_without_new_result_or_blanket_unchanged_claim(self):
        items = [activity("message", fact_type="communication", text="A secure message was sent to the patient.",
                          activity_type="contact", fact={"status": "completed"}),
                 activity("result", fact_type="result", text="The message reports the recorded test result."),
                 activity("advice", text="Rest as discussed with the clinician.", fact={"patient_action": True}),
                 activity("call", fact_type="appointment", text="The nurse call is booked for 10 February 10:00–11:00.",
                          fact={"status": "booked"})]
        view = update_view(items)
        before = deepcopy(view)
        result = messages(view)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["kind"], "message")
        self.assertEqual(result[0]["patient_text"], "A secure message was sent to you. It includes the recorded test results and your doctor's care advice.")
        self.assertEqual(result[0]["fact_ids"], ["fact-advice", "fact-call", "fact-message", "fact-result"])
        self.assertNotIn("new result", result[0]["patient_text"].lower())
        self.assertNotIn("unchanged", result[0]["patient_text"].lower())
        self.assertEqual(view, before)

    def test_a_message_with_a_new_instruction_does_not_hide_the_instruction(self):
        view = update_view([activity("message", fact_type="communication", text="A secure message was sent to the patient.",
                                    fact={"status": "completed"}),
                            activity("new-care", text="Bring your medicine list to the next review.",
                                     fact={"patient_action": True})])
        result = messages(view)[0]
        self.assertEqual(result["kind"], "message")
        self.assertIn("Bring your medicine list", result["patient_text"])
        self.assertNotIn("already", result["patient_text"])

    def test_plain_new_instruction_is_described_without_a_correction_label(self):
        view = update_view([activity("comfort-check", text="Record your comfort score before the next infusion.",
                                    fact={"patient_action": True})])
        result = messages(view)[0]
        self.assertEqual(result["kind"], "recorded")
        self.assertIn("Record your comfort score", result["patient_text"])

    def test_dispensing_is_supply_and_uses_the_actual_event_sentence(self):
        text = ("Discharge-pharmacy dispensing record. The pharmacist supplied 32 labelled tablets to the patient. "
                "This records supply, not ingestion; no dose was administered.")
        # 发药按结构化事实类型 dispensing 判断，不再凭文字里的 supplied 猜。
        view = update_view([activity("dispensing", fact_type="dispensing", text=text, activity_type="medication",
                                    fact={"status": "completed"})])
        result = messages(view)[0]
        self.assertEqual(result["kind"], "supplied")
        self.assertEqual(result["patient_text"], "The pharmacist supplied 32 labelled tablets to you.")
        self.assertNotIn("administered", result["patient_text"])

    def test_source_correction_reason_limits_a_whole_repeated_prescription_to_one_true_change(self):
        reason = "Counselling was performed by the ward nurse, not the prescribing doctor. Medicine, dose, quantity and dates are unchanged."
        items = [activity("quantity", text="The prescription specifies 32 tablets."),
                 activity("counselling", fact_type="communication", text="The ward nurse reviewed the instructions.",
                          fact={"status": "performed"})]
        rows = [{"id": "quantity", "type": "updated", "previous": {"text": "The prescription specifies dispensing 32 tablets."},
                 "current": {"text": items[0]["text"]}}]
        view = update_view(items, "correct", rows, {"change_reason": reason})
        result = messages(view)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["kind"], "corrected")
        self.assertEqual(result[0]["patient_text"], "The hospital corrected an earlier record. This page now shows the corrected version.")
        self.assertEqual(result[0]["hospital_note"], reason)
        self.assertIsNone(result[0]["previous_text"])
        self.assertIsNone(result[0]["current_text"])
        self.assertEqual(result[0]["change_count"], 1)

    def test_only_source_and_evidence_changes_do_not_become_patient_corrections(self):
        item = activity("care")
        before = {"text": item["text"], "status": "active", "source_keys": ["old"]}
        after = {**before, "source_keys": ["new"]}
        result = messages(update_view([item], "correct", [{"id": "care", "type": "updated", "previous": before, "current": after}]))
        self.assertEqual(result[0]["kind"], "recorded")
        self.assertEqual(result[0]["changed_fields"], [])

    def test_booking_correction_keeps_its_reason_and_unique_before_after_time_and_arrival(self):
        reason = "The booking time sent earlier was entered incorrectly; the corrected time is the slot that was actually agreed."
        visit = activity("wound-review", fact_type="appointment", activity_type="contact", fact={"status": "booked"},
                         planned_start="2025-10-10T10:30:00+03:00", arrival_time="2025-10-10T10:20:00+03:00")
        repeated = activity("medicine-quantity", text="The prescription specifies 32 tablets.")
        row = {"id": visit["id"], "type": "updated", "previous": {
            "planned_start": "2025-10-10T10:00:00+03:00", "arrival_time": "2025-10-10T09:50:00+03:00", "source_keys": ["old-booking"]},
            "current": {"planned_start": visit["planned_start"], "arrival_time": visit["arrival_time"]}}
        repeated_row = {"id": repeated["id"], "type": "updated", "previous": {"text": "The prescription specifies dispensing 32 tablets."},
                        "current": {"text": repeated["text"]}}
        result = messages(update_view([repeated, visit], "correct", [repeated_row, row], {"change_reason": reason}))[0]
        self.assertEqual(result["kind"], "corrected")
        self.assertEqual(result["patient_text"], "The hospital corrected an earlier record. This page now shows the corrected version.")
        self.assertEqual(result["hospital_note"], reason)
        self.assertEqual(result["activity_id"], visit["id"])
        self.assertEqual(result["previous_start"], "2025-10-10T10:00:00+03:00")
        self.assertEqual(result["scheduled_start"], "2025-10-10T10:30:00+03:00")
        self.assertEqual(result["previous_arrival_time"], "2025-10-10T09:50:00+03:00")
        self.assertEqual(result["arrival_time"], "2025-10-10T10:20:00+03:00")
        self.assertEqual(result["changed_fields"], ["arrival_time", "planned_start"])
        self.assertIsNone(result["previous_text"])
        self.assertIsNone(result["current_text"])

    def test_booking_reason_with_two_changed_appointments_does_not_pick_an_arbitrary_time_pair(self):
        first = activity("first-visit", fact_type="appointment", activity_type="contact", fact={"status": "booked"})
        second = activity("second-visit", fact_type="appointment", activity_type="contact", fact={"status": "booked"})
        rows = [{"id": item["id"], "type": "updated", "previous": {"planned_start": "2026-05-01T10:00:00+03:00"},
                 "current": {"planned_start": "2026-05-01T10:30:00+03:00"}} for item in [first, second]]
        result = messages(update_view([first, second], "correct", rows,
                                     {"change_reason": "The booking transcription was incorrect."}))[0]
        self.assertEqual(result["kind"], "corrected")
        self.assertIsNone(result["previous_start"])
        self.assertIsNone(result["scheduled_start"])
        self.assertEqual(result["field_changes"], [])

    def test_unknown_prior_value_is_not_presented_as_an_incorrect_old_value(self):
        item = activity("review", fact_type="appointment", fact={"status": "booked"}, planned_start="2026-05-03T10:00:00+03:00")
        row = {"id": "review", "type": "updated", "previous": {"status": "booked"},
               "current": {"status": "booked", "planned_start": item["planned_start"]}}
        result = messages(update_view([item], "correct", [row]))[0]
        self.assertEqual(result["kind"], "recorded")
        self.assertIsNone(result["previous_start"])

    def test_real_instruction_correction_preserves_before_after_and_source_links(self):
        item = activity("visits", text="The nurse will visit on Mondays, Wednesdays and Fridays.")
        row = {"id": "visits", "type": "updated", "previous": {"text": "The nurse will visit every day.", "source_keys": ["old"]},
               "current": {"text": item["text"], "source_keys": ["new"]}}
        result = messages(update_view([item], "correct", [row]))[0]
        self.assertEqual(result["kind"], "corrected")
        self.assertEqual(result["previous_text"], row["previous"]["text"])
        self.assertEqual(result["current_text"], item["text"])
        self.assertEqual(result["previous_source_keys"], ["old"])
        self.assertNotIn("cancel", result["patient_text"].lower())

    def test_real_reschedule_and_cancel_retain_their_specific_meaning(self):
        for operation, kind, status in [("reschedule", "rescheduled", "booked"), ("cancel", "cancelled", "cancelled")]:
            with self.subTest(operation=operation):
                item = activity("visit", fact_type="appointment", fact={"status": status}, planned_start="2026-05-04T11:00:00+03:00")
                row = {"id": "visit", "type": "updated", "previous": {"status": "booked", "planned_start": "2026-05-04T10:00:00+03:00"},
                       "current": {"status": status, "planned_start": item["planned_start"]}}
                result = messages(update_view([item], operation, [row]))[0]
                self.assertEqual(result["kind"], kind)
                self.assertEqual(result["previous_start"], "2026-05-04T10:00:00+03:00")

    def test_a_changed_care_plan_is_an_update_without_claiming_the_old_record_was_wrong(self):
        item = activity("visits", text="The nurse will visit on Mondays and Fridays.")
        row = {"id": "visits", "type": "updated", "previous": {"text": "The nurse will visit every day."},
               "current": {"text": item["text"]}}
        result = messages(update_view([item], "amend", [row]))[0]
        self.assertEqual(result["kind"], "updated")
        self.assertIn("Current plan:", result["patient_text"])
        self.assertNotIn("correct", result["patient_text"].lower())

    def test_actual_structured_dose_change_is_retained_when_the_short_text_is_identical(self):
        item = activity("medicine", text="Use the recorded dose.")
        before_fact = {"fact_type": "order", "activity_name": "medicine", "details": [{"name": "Dose", "value": "one tablet"}]}
        after_fact = {**before_fact, "details": [{"name": "Dose", "value": "two tablets"}]}
        row = {"id": "medicine", "type": "updated", "previous": {"text": item["text"], "facts": [before_fact]},
               "current": {"text": item["text"], "facts": [after_fact]}}
        result = messages(update_view([item], "correct", [row]))[0]
        self.assertEqual(result["kind"], "corrected")
        self.assertEqual(result["field_changes"], [{"field": "detail:dose", "previous": "one tablet", "current": "two tablets"}])
        self.assertIn("one tablet", result["patient_text"])
        self.assertIn("two tablets", result["patient_text"])

    def test_ambiguous_same_name_doses_are_not_paired_by_their_list_order(self):
        item = activity("medicine", text="Use the recorded doses.")
        five = {"fact_type": "order", "activity_name": "medicine", "details": [{"name": "Dose", "value": "5 mg"}]}
        ten = {**five, "details": [{"name": "Dose", "value": "10 mg"}]}
        row = {"id": "medicine", "type": "updated", "previous": {"text": item["text"], "facts": [five, ten]},
               "current": {"text": item["text"], "facts": [ten, five]}}
        result = messages(update_view([item], "correct", [row]))[0]
        self.assertEqual(result["kind"], "recorded")
        self.assertEqual(result["field_changes"], [])

    def test_create_message_with_an_actual_cancellation_or_move_explains_the_change_before_the_message(self):
        for status, when, expected in [("cancelled", "2026-05-04T10:00:00+03:00", "cancelled"),
                                       ("booked", "2026-05-04T11:00:00+03:00", "rescheduled")]:
            with self.subTest(expected=expected):
                message = activity("message", fact_type="communication", text="A secure message was sent to the patient.",
                                   fact={"status": "completed"})
                visit = activity("visit", fact_type="appointment", activity_type="contact", fact={"status": status}, planned_start=when)
                row = {"id": "visit", "type": "updated", "previous": {"status": "booked", "planned_start": "2026-05-04T10:00:00+03:00"},
                       "current": {"status": status, "planned_start": when}}
                result = messages(update_view([message, visit], "create", [row]))[0]
                self.assertEqual(result["kind"], expected)
                self.assertEqual(result["activity_id"], "visit")
                self.assertNotIn("message was sent", result["patient_text"])

    def test_completion_uses_the_completion_quote_and_does_not_repeat_the_old_waiting_plan(self):
        item = activity("call", fact_type="appointment", text="Wait for the report between 12:00 and 14:00.\nCompletion record: The nurse reviewed the symptoms.",
                        fact={"status": "completed", "details": [{"name": "completionSourceId", "value": "review"}, {"name": "status", "value": "fulfilled"}]})
        result = messages(update_view([item], "correct", document={"completion_quote": "The nurse reviewed the symptoms.", "event_source_key": "review"}))[0]
        self.assertEqual(result["kind"], "completed")
        self.assertEqual(result["patient_text"], "The nurse reviewed the symptoms.")
        self.assertNotIn("12:00", result["patient_text"])

    def test_fulfilled_non_contact_step_keeps_its_recorded_subject(self):
        item = activity("MRI scan", fact_type="procedure", activity_type="test", fact={"status": "performed", "details": [
            {"name": "completionSourceId", "value": "scan-note"}, {"name": "status", "value": "fulfilled"}]})
        result = messages(update_view([item], "correct", document={"completion_quote": "The MRI scan was performed."}))[0]
        self.assertEqual(result["kind"], "completed")
        self.assertNotIn("contact", result["patient_title"].lower())
        self.assertEqual(result["patient_text"], "The MRI scan was performed.")

    def test_history_import_after_a_published_baseline_still_explains_newly_shared_items(self):
        item = activity("new-care", text="Bring your medicine list to the review.")
        view = update_view([item])
        view["last_update"]["mode"] = "historical_import"
        view["last_update"]["patient_delta"] = {"baseline_version": 1, "source_keys": ["new"],
            "documents": [{"key": "new", "mode": "historical_import", "operation": "create"}],
            "change_details": [{"id": item["id"], "type": "added"}]}
        self.assertEqual(messages(view)[0]["patient_text"], item["text"])

    def test_receipts_for_one_implementation_event_are_grouped_without_reopening_the_old_plans(self):
        evidence = "Dressing care: The nurse recorded the completed daily dressing visits, followed by three visits weekly.\nLater care: Weekly review is continuing."
        items = [activity("care-" + str(i), source="receipt-" + str(i), text="Old plan: change the dressing daily.\nImplementation reported in community nursing handover:\n" + evidence,
                          fact={"details": [{"name": "implementationEvidenceSourceId", "value": "handover"},
                                            {"name": "status", "value": "implemented"}]}) for i in range(4)]
        view = update_view(items, "amend")
        view["last_update"]["source_keys"] = ["receipt-" + str(i) for i in range(4)]
        view["last_update"]["documents"] = [{"key": "receipt-" + str(i), "operation": "amend", "event_source_key": "handover",
                                              "implementation_evidence": evidence} for i in range(4)]
        result = messages(view)
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["kind"], "recorded")
        self.assertEqual(result[0]["patient_text"], "The nurse recorded the completed daily dressing visits, followed by three visits weekly.")
        self.assertEqual(len(result[0]["source_keys"]), 4)
        self.assertNotIn("Old plan", result[0]["patient_text"])

    def test_overview_reuses_the_patient_event_and_preserves_the_current_arrangement(self):
        item = activity("advice")
        call = activity("call", source="booking", fact_type="appointment", activity_type="contact",
                        fact={"status": "booked"})
        view = update_view([item, call])
        booking = {"activity_id": "call", "status": "booked", "scheduled_start": "2026-05-05T10:00:00+03:00",
                   "track_id": "general", "source_keys": ["booking"]}
        summary = {"updates": messages(view), "next_arrangement": booking}
        result = build_overview(view, summary)
        self.assertEqual(result["recent_change"], summary["updates"][0])
        self.assertEqual(result["next_arrangement"], booking)
        self.assertNotIn("unchanged", result["recent_change"]["patient_text"].lower())


if __name__ == "__main__":
    unittest.main()
