"""Patient grouping keeps repeated care and imprecise narrative plans honest.

These unfamiliar technical fixtures exercise presentation only. They do not
establish the clinical validity or usability of a complete patient case.
"""
from copy import deepcopy
import unittest

from pathway_generator.presentation import add_care_steps, _is_repeated_monitoring_plan, _journey_highlights


WHEN = "2026-03-12T10:00:00+02:00"


def monitoring(identifier="monitoring", *, status="ordered", fact_type="order", text=None):
    text = text or "Nursing staff must continue blood pressure checks every four hours."
    return {
        "id": identifier, "title": "Blood pressure monitoring", "track_id": "unfamiliar-care",
        "activity_type": "test", "phase": "recovery", "status": status,
        "clinical_time": WHEN, "text": text, "source_keys": ["ward-order"],
        "facts": [{"fact_id": identifier + "-fact", "source_key": "ward-order",
                   "activity_name": "Blood pressure monitoring", "fact_type": fact_type,
                   "status": status, "patient_action": False, "text": text,
                   "clinical_time": WHEN}],
    }


def appointment(identifier, *, start, source, explicit_id=None):
    return {
        "id": identifier, "title": "Hearing-clinic review", "track_id": "unfamiliar-care",
        "activity_type": "contact", "phase": "recovery", "status": "planned",
        "clinical_time": WHEN, "planned_start": start, "source_keys": [source],
        "facts": [{"fact_id": identifier + "-fact", "source_key": source,
                   "activity_name": "Hearing-clinic review", "fact_type": "appointment",
                   "status": "planned", "scheduled_start": start, "explicit_id": explicit_id,
                   "text": "A hearing-clinic review is arranged for 20 March 2026.",
                   "patient_title": "Hearing-clinic review", "details": []}],
    }


def discharge():
    return {
        "id": "discharge", "title": "Discharge home", "track_id": "unfamiliar-care",
        "activity_type": "care", "phase": "recovery", "status": "completed",
        "clinical_time": WHEN, "source_keys": ["discharge-summary"],
        "facts": [{"fact_id": "discharge-fact", "source_key": "discharge-summary",
                   "fact_type": "care_transition", "status": "completed",
                   "text": "The patient is discharged home.", "clinical_time": WHEN}],
    }


def view_for(activities, actions=None):
    return {
        "patient_id": "technical-patient", "as_of": WHEN, "summary": {},
        "next_actions": actions if actions is not None else [
            {"activity_id": activity["id"], "track_id": activity["track_id"],
             "fact_id": activity["facts"][0]["fact_id"], "status": activity["status"],
             "text": activity["facts"][0]["text"], "scheduled_start": activity.get("planned_start"),
             "source_keys": activity["source_keys"]}
            for activity in activities if activity["status"] in {"planned", "ordered", "conditional"}
        ],
        "tracks": [{"id": "unfamiliar-care", "title": "Recorded care", "status": "active",
                    "current_stage": "recovery", "activities": activities}],
    }


def waiting_ids(summary):
    items = list(summary["sections"]["waiting"])
    primary = summary.get("primary_next_action")
    if primary and primary.get("bucket") == "waiting":
        items.append(primary)
    return {item["activity_id"] for item in items}


def scheduled_ids(summary):
    items = list(summary["sections"]["scheduled"])
    primary = summary.get("primary_next_action")
    if primary and primary.get("bucket") == "scheduled":
        items.append(primary)
    return {item["activity_id"] for item in items}


class PatientCareGroupingTests(unittest.TestCase):
    def test_staff_repeated_care_remains_a_dated_order_without_becoming_a_patient_task(self):
        activity = monitoring()
        original = deepcopy(activity)
        view = add_care_steps(view_for([activity]))
        summary = view["patient_summary"]
        self.assertNotIn(activity["id"], waiting_ids(summary))
        for bucket in ("ongoing", "information", "now"):
            self.assertFalse(any(item["activity_id"] == activity["id"]
                                 for item in summary["sections"][bucket]), bucket)
        self.assertFalse(any(item["activity_id"] == activity["id"]
                             for item in summary["home"]["actions"]))
        recorded = view["tracks"][0]["activities"][0]
        self.assertEqual(recorded["id"], activity["id"])
        self.assertEqual(recorded["clinical_time"], WHEN)
        self.assertEqual(recorded["source_keys"], ["ward-order"])
        self.assertEqual(recorded["facts"], original["facts"])
        self.assertEqual(activity["facts"], original["facts"])
        self.assertEqual(activity["status"], original["status"])

    def test_monitoring_without_patient_responsibility_is_kept_only_in_dated_care(self):
        activity = monitoring(text="Continue oxygen saturation measurements hourly.")
        original = deepcopy(activity)
        view = add_care_steps(view_for([activity], actions=[]))
        self.assertNotIn(activity["id"], waiting_ids(view["patient_summary"]))
        for bucket in ("ongoing", "information", "now"):
            self.assertFalse(any(item["activity_id"] == activity["id"]
                                 for item in view["patient_summary"]["sections"][bucket]), bucket)
        self.assertFalse(any(item["activity_id"] == activity["id"]
                             for item in view["patient_summary"]["home"]["actions"]))
        recorded = view["tracks"][0]["activities"][0]
        self.assertEqual(recorded["clinical_time"], WHEN)
        self.assertEqual(recorded["source_keys"], ["ward-order"])
        self.assertEqual(recorded["facts"], original["facts"])
        self.assertEqual(recorded["status"], "ordered")

    def test_one_off_investigation_still_waits_for_results(self):
        activity = monitoring(text="An ultrasound examination is ordered for the recorded concern.")
        activity["title"] = activity["facts"][0]["activity_name"] = "Ultrasound examination"
        activity["phase"] = "investigation"
        summary = add_care_steps(view_for([activity]))["patient_summary"]
        self.assertIn(activity["id"], waiting_ids(summary))
        self.assertFalse(any(row["activity_id"] == activity["id"]
                             for row in summary["sections"]["ongoing"]))

    def test_conditional_monitoring_does_not_become_a_current_plan(self):
        activity = monitoring(status="conditional", text="If admitted, measure blood pressure every four hours.")
        summary = add_care_steps(view_for([activity]))["patient_summary"]
        # 2026-11-19 起，原 status=conditional 不能单独把未复核背景的说明升级为“仅在需要时”；
        # 它既不是当前计划，也不冒充已确认的条件说明，仍保留在按日期的护理记录里。
        self.assertEqual(summary["sections"]["conditional"], [])
        self.assertEqual(summary["sections"]["ongoing"], [])
        self.assertEqual(summary["sections"]["now"], [])
        activity["status"] = "ordered"
        self.assertFalse(_is_repeated_monitoring_plan(activity))

    def test_recorded_results_and_finished_orders_are_not_new_monitoring_plans(self):
        for status, fact_type in [("completed", "order"), ("final", "result"), ("reported", "result")]:
            with self.subTest(status=status, fact_type=fact_type):
                activity = monitoring(status=status, fact_type=fact_type)
                self.assertFalse(_is_repeated_monitoring_plan(activity))
                summary = add_care_steps(view_for([activity], actions=[]))["patient_summary"]
                self.assertEqual(summary["sections"]["ongoing"], [])

    def test_negated_and_historical_instructions_are_not_current_plans(self):
        for flag in ("is_historical", "is_negated"):
            activity = monitoring()
            activity["facts"][0][flag] = True
            self.assertFalse(_is_repeated_monitoring_plan(activity))

    def test_cached_title_does_not_turn_discharge_context_into_another_booking(self):
        context = appointment("narrative-review", start="2026-03-20", source="discharge-summary")
        booking = appointment("detailed-booking", start="2026-03-20T11:00:00+02:00",
                              source="booking-record", explicit_id="hearing-follow-up-20")
        activities = [discharge(), context, booking]
        original_facts = {activity["id"]: deepcopy(activity["facts"]) for activity in activities}
        view = add_care_steps(view_for(activities))
        summary = view["patient_summary"]
        self.assertEqual(scheduled_ids(summary), {"detailed-booking"})
        self.assertEqual(len(summary["follow_up_information"]), 1)
        narrative = summary["follow_up_information"][0]
        self.assertEqual(narrative["activity_id"], "narrative-review")
        self.assertEqual(narrative["patient_title"], "Review noted in your discharge summary")
        self.assertTrue(narrative["context_only"])
        self.assertFalse(narrative["is_appointment"])
        self.assertEqual(narrative["source_keys"], ["discharge-summary"])
        self.assertEqual(narrative["fact_ids"], ["narrative-review-fact"])
        planned = [card for card in view["tracks"][0]["journey"] if card.get("kind") == "planned"]
        self.assertFalse(any("narrative-review" in card["activity_ids"] for card in planned))
        self.assertTrue(any("detailed-booking" in card["activity_ids"] for card in planned))
        for activity in activities:
            self.assertEqual(activity["facts"], original_facts[activity["id"]])

    def test_a_date_only_booking_with_an_explicit_identity_is_not_hidden(self):
        context = appointment("identified-review", start="2026-03-20", source="discharge-summary",
                              explicit_id="another-review")
        booking = appointment("detailed-booking", start="2026-03-20T11:00:00+02:00",
                              source="booking-record", explicit_id="hearing-follow-up-20")
        summary = add_care_steps(view_for([discharge(), context, booking]))["patient_summary"]
        self.assertEqual(scheduled_ids(summary), {"identified-review", "detailed-booking"})
        self.assertEqual(summary["follow_up_information"], [])

    def test_the_only_date_only_discharge_arrangement_stays_a_visible_arrangement(self):
        booking = appointment("only-review", start="2026-03-20", source="discharge-summary")
        original = deepcopy(booking["facts"])
        view = add_care_steps(view_for([discharge(), booking]))
        summary = view["patient_summary"]
        self.assertEqual(scheduled_ids(summary), {"only-review"})
        self.assertEqual(summary["follow_up_information"], [])
        item = summary["next_arrangement"]
        self.assertEqual(item["activity_id"], "only-review")
        self.assertEqual(item["item_type"], "appointment")
        self.assertEqual(item["patient_title"], "Hearing-clinic review")
        self.assertFalse(item.get("context_only", False))
        self.assertEqual(item["status"], "planned")
        self.assertEqual(item["scheduled_start"], "2026-03-20")
        self.assertEqual(booking["facts"], original)
        self.assertTrue(any(card["kind"] == "planned" and "only-review" in card["activity_ids"]
                            for card in view["tracks"][0]["journey"]))

    def test_a_date_only_plan_from_another_source_is_not_hidden(self):
        context = appointment("separate-review", start="2026-03-20", source="separate-assessment")
        booking = appointment("detailed-booking", start="2026-03-20T11:00:00+02:00",
                              source="booking-record", explicit_id="hearing-follow-up-20")
        summary = add_care_steps(view_for([discharge(), context, booking]))["patient_summary"]
        self.assertEqual(scheduled_ids(summary), {"separate-review", "detailed-booking"})
        self.assertEqual(summary["follow_up_information"], [])

    def test_same_day_different_subject_does_not_hide_a_date_only_arrangement(self):
        hearing = appointment("hearing-review", start="2026-03-20", source="discharge-summary")
        eye = appointment("eye-review", start="2026-03-20T11:00:00+02:00",
                          source="eye-clinic", explicit_id="eye-follow-up-20")
        eye["title"] = "Eye-clinic review"
        eye["facts"][0].update(activity_name="Eye-clinic review", patient_title="Eye-clinic review",
                                text="An eye-clinic review is arranged for 20 March 2026.")
        summary = add_care_steps(view_for([discharge(), hearing, eye]))["patient_summary"]
        self.assertEqual(scheduled_ids(summary), {"hearing-review", "eye-review"})
        self.assertEqual(summary["follow_up_information"], [])

    def test_same_event_highlights_keep_order_when_receipts_and_generated_ids_change(self):
        rows = []
        for identifier, name, text, fact_type in [
            ("z-first", "Hearing review preparation", "No fasting is required.", "instruction"),
            ("a-second", "Hearing review arrival", "Arrive 10 minutes early and bring your hearing aids.", "instruction"),
            ("m-third", "Hearing review outcome", "The hearing review was completed.", "outcome"),
        ]:
            activity = monitoring(identifier, status="completed", fact_type=fact_type, text=text)
            activity.update(title=name, activity_type="care", source_keys=["same-visit"])
            activity["facts"][0].update(activity_name=name, source_key="same-visit")
            rows.append({"activity": activity, "facts": activity["facts"], "time": WHEN,
                         "encounter": "one-visit", "title": "Hearing review", "event_kind": "follow_up"})
        reversed_rows = deepcopy(list(reversed(rows)))
        for index, row in enumerate(reversed_rows):
            row["activity"]["id"] = "new-generated-" + str(index)
            row["facts"][0]["fact_id"] = "new-generated-fact-" + str(index)
            row["facts"][0]["received_at"] = "2026-03-12T12:00:00+02:00"
        first = _journey_highlights(rows, [row["activity"] for row in rows], "follow_up")
        second = _journey_highlights(reversed_rows, [row["activity"] for row in reversed_rows], "follow_up")
        self.assertEqual([item["text"] for item in first], [item["text"] for item in second])
        self.assertEqual(first[0]["kind"], "outcome")
        self.assertEqual(first[1]["text"], "Arrive 10 minutes early and bring your hearing aids.")
        # The whole visit's detail order must be stable as well as its summary.
        first_view = add_care_steps(view_for([row["activity"] for row in rows]))
        second_view = add_care_steps(view_for([row["activity"] for row in reversed_rows]))
        def readable_order(view):
            activities = {activity["id"]: activity for activity in view["tracks"][0]["activities"]}
            return [{"title": card["title"], "texts": [h["text"] for h in card["highlights"]],
                     "detail_order": [activities[identifier]["title"] for identifier in card["activity_ids"]]}
                    for card in view["tracks"][0]["journey"]]
        self.assertEqual(readable_order(first_view), readable_order(second_view))

    def test_equal_priority_fact_selection_does_not_depend_on_array_order(self):
        activity = monitoring("instructions", fact_type="instruction")
        second = deepcopy(activity["facts"][0])
        second.update(fact_id="other-fact", activity_name="Arrival instructions",
                      text="Arrive 10 minutes early.")
        activity["facts"].append(second)
        rows = [{"activity": activity, "facts": activity["facts"]}]
        first = _journey_highlights(rows, [activity], "follow_up")
        activity["facts"].reverse()
        second = _journey_highlights(rows, [activity], "follow_up")
        self.assertEqual(first, second)


if __name__ == "__main__":
    unittest.main()
