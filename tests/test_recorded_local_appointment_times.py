"""Display sourced clock times without inventing a timezone or clinical instant."""
from copy import deepcopy
import unittest

from pathway_generator.presentation import add_care_steps, patient_display, _finnish_display_time


DATE = "2026-11-18"
QUOTE = "The review is booked for 18 November 2026, 09:00 to 09:30. Arrive at 08:50."


def booking():
    fact = {"fact_id": "current-booking", "fact_type": "appointment", "status": "booked",
        "source_key": "current-source", "scheduled_start": DATE, "scheduled_end": DATE,
        "arrival_time": DATE, "text": QUOTE, "evidence_quotes": [QUOTE], "details": [
            {"name": "Scheduled local start time", "value": "09:00", "evidence_quote": QUOTE},
            {"name": "Scheduled local end time", "value": "09:30", "evidence_quote": QUOTE},
            {"name": "Arrival local time", "value": "08:50", "evidence_quote": QUOTE},
            {"name": "Location", "value": "Health centre reception", "evidence_quote": "Health centre reception"}]}
    return {"id": "booking", "title": "Review appointment", "activity_type": "contact",
        "track_id": "recorded-care", "phase": "assessment", "status": "booked",
        "planned_start": DATE, "planned_end": DATE, "arrival_time": DATE,
        "planning_fact_id": fact["fact_id"], "planning_source_key": fact["source_key"],
        "clinical_time": "2026-11-12", "source_keys": [fact["source_key"]], "facts": [fact]}


class RecordedLocalAppointmentTimesTests(unittest.TestCase):
    def test_clock_times_reach_summary_home_and_journey_without_changing_facts(self):
        activity = booking()
        original = deepcopy(activity)
        view = {"patient_id": "technical-record", "as_of": "2026-11-12T10:00:00+02:00",
            "summary": {}, "next_actions": [{"activity_id": "booking", "track_id": "recorded-care",
                "fact_id": "current-booking", "status": "booked", "text": QUOTE,
                "scheduled_start": DATE, "scheduled_end": DATE, "source_keys": ["current-source"]}],
            "tracks": [{"id": "recorded-care", "title": "Recorded care", "status": "active",
                "current_stage": "assessment", "activities": [activity]}]}
        add_care_steps(view)
        arranged = next(card for card in view["tracks"][0]["journey"] if card["kind"] == "planned")
        for item in (activity["patient_display"], view["patient_summary"]["next_arrangement"],
                     view["patient_summary"]["home"]["next_arrangement"], arranged):
            self.assertEqual(item["scheduled_start"], DATE + "T09:00:00+02:00")
            self.assertEqual(item["scheduled_end"], DATE + "T09:30:00+02:00")
            self.assertEqual(item["arrival_time"], DATE + "T08:50:00+02:00")
            self.assertEqual(item["local_start_time"], "09:00")
            self.assertEqual(item["local_end_time"], "09:30")
            self.assertEqual(item["local_arrival_time"], "08:50")
            self.assertEqual(item["local_time_note"], "Finnish local time")
            self.assertEqual(item["local_time_fact_id"], "current-booking")
        self.assertIsNone(arranged["timing_note"])
        for key, value in original.items():
            self.assertEqual(activity[key], value, key)

    def test_date_only_without_clock_evidence_keeps_unknown_time(self):
        activity = booking()
        activity["facts"][0]["details"] = []
        display = patient_display(activity)
        self.assertEqual(display["scheduled_start"], DATE)
        self.assertIsNone(display["local_start_time"])
        self.assertIsNone(display["local_time_note"])

    def test_existing_offset_timestamps_are_not_overridden(self):
        activity = booking()
        activity["planned_start"] = DATE + "T09:00:00+02:00"
        display = patient_display(activity)
        self.assertEqual(display["scheduled_start"], activity["planned_start"])
        self.assertIsNone(display["local_start_time"])

    def test_finnish_display_offset_uses_event_date_and_keeps_dst_ambiguity(self):
        self.assertEqual(_finnish_display_time("2026-01-18", "09:00"), "2026-01-18T09:00:00+02:00")
        self.assertEqual(_finnish_display_time("2026-06-18", "09:00"), "2026-06-18T09:00:00+03:00")
        self.assertEqual(_finnish_display_time("2026-03-29", "03:30"), "2026-03-29")
        self.assertEqual(_finnish_display_time("2026-10-25", "03:30"), "2026-10-25")

    def test_same_day_appointments_use_clock_order_in_home_schedule_and_journey(self):
        morning, afternoon = booking(), booking()
        for activity, identifier, clock in ((morning, "z-morning", "09:00"), (afternoon, "a-afternoon", "14:00")):
            activity["id"] = identifier
            fact = activity["facts"][0]
            fact["fact_id"] = identifier + "-fact"
            fact["source_key"] = identifier + "-source"
            activity["planning_fact_id"] = fact["fact_id"]
            activity["planning_source_key"] = fact["source_key"]
            activity["source_keys"] = [fact["source_key"]]
            quote = "Review on 18 November 2026 at " + clock + "."
            fact["text"] = quote
            fact["evidence_quotes"] = [quote]
            fact["details"] = [{"name": "Scheduled local start time", "value": clock, "evidence_quote": quote}]
        view = {"patient_id": "technical-record", "as_of": "2026-11-12T10:00:00+02:00", "summary": {},
            "next_actions": [{"activity_id": a["id"], "track_id": "recorded-care", "fact_id": a["facts"][0]["fact_id"],
                "status": "booked", "text": a["facts"][0]["text"], "scheduled_start": DATE,
                "source_keys": a["source_keys"]} for a in (afternoon, morning)],
            "tracks": [{"id": "recorded-care", "title": "Recorded care", "status": "active",
                "current_stage": "assessment", "activities": [afternoon, morning]}]}
        add_care_steps(view)
        self.assertEqual(view["patient_summary"]["home"]["next_arrangement"]["activity_id"], "z-morning")
        self.assertEqual([item["activity_id"] for item in view["patient_summary"]["sections"]["scheduled"]], ["a-afternoon"],
                         "The morning booking is the primary card; only the later arrangement remains below")
        self.assertEqual([item["activity_ids"] for item in view["tracks"][0]["journey"]], [["z-morning"], ["a-afternoon"]])

    def test_no_time_borrowed_from_historical_or_other_appointment(self):
        activity = booking()
        old = deepcopy(activity["facts"][0])
        old.update(fact_id="old-booking", is_historical=True, source_key="old-source")
        activity["facts"][0]["details"] = []
        activity["facts"].append(old)
        self.assertIsNone(patient_display(activity)["local_start_time"])
        old["is_historical"] = False
        self.assertIsNone(patient_display(activity)["local_start_time"], "Planning identity controls selection")
        activity.pop("planning_fact_id")
        self.assertIsNone(patient_display(activity)["local_start_time"], "Ambiguous appointments cannot share times")

    def test_strict_clock_names_and_same_fact_evidence_required(self):
        for mutation in ("invalid_clock", "wrong_name", "no_fact_evidence", "unlinked_quote", "unsupported_value", "historical", "negated", "wrong_date"):
            with self.subTest(mutation=mutation):
                activity = booking()
                fact = activity["facts"][0]
                detail = fact["details"][0]
                fact["details"] = [detail]
                if mutation == "invalid_clock": detail["value"] = "29:00"
                elif mutation == "wrong_name": detail["name"] = "Some other time"
                elif mutation == "no_fact_evidence": fact["evidence_quotes"] = []
                elif mutation == "unlinked_quote": detail["evidence_quote"] = "Unrelated booking at 09:00"
                elif mutation == "unsupported_value": detail["value"] = "10:00"
                elif mutation == "historical": fact["is_historical"] = True
                elif mutation == "negated": fact["is_negated"] = True
                elif mutation == "wrong_date": fact["scheduled_start"] = "2026-11-19"
                self.assertIsNone(patient_display(activity)["local_start_time"])


if __name__ == "__main__":
    unittest.main()
