"""离线检查安排在首页、历史与详情中的共同适用性，不代表患者体验验收。"""
from copy import deepcopy
import unittest

from pathway_generator.presentation import add_care_steps, _is_earlier_plan


SNAPSHOT = {
    "snapshot_id": "offline-arrangement-test",
    "links": {"version": "offline", "catalogId": "offline", "sources": [], "entries": []},
    "explanations": {"catalogId": "patient-explanations", "version": "offline", "entries": [], "sources": []},
}
RECORDED = "2026-02-04T09:30:00+02:00"


def arrangement(identifier="sample-booking", *, start="2026-02-04T09:45:00+02:00", end=None,
                status="booked", title="Sample collection", track="respiratory"):
    wording = "Go to the sampling reception. Your sample is booked for 09:45."
    booking = {
        "fact_id": identifier + "-appointment", "source_key": identifier,
        "fact_type": "appointment", "activity_type": "test", "activity_name": title,
        "status": status, "scheduled_start": start, "scheduled_end": end,
        "explicit_id": identifier, "patient_action": status == "booked",
        "text": wording, "evidence_quotes": [wording], "authored_at": RECORDED,
        "clinical_time": RECORDED, "details": [
            {"name": "Location", "value": "North Health Centre, sampling reception"},
        ],
    }
    preparation = {
        "fact_id": identifier + "-preparation", "source_key": identifier,
        "fact_type": "instruction", "activity_type": "test", "activity_name": title,
        "status": "planned", "patient_action": True, "text": "Bring your identification.",
        "evidence_quotes": ["Bring your identification."], "authored_at": RECORDED,
        "clinical_time": RECORDED, "explicit_id": identifier,
        # 2026-11-16 起，没有范围记录的准备事项不会因预约已约就当作这次预约的准备；
        # 这里按现行合同写明它属于这次预约。
        "instruction_scope": {"kind": "event", "reference_id": identifier,
                              "text": "Bring your identification.", "evidence_quotes": ["Bring your identification."]},
    }
    return {
        "id": identifier, "title": title, "track_id": track, "activity_type": "test",
        "phase": "investigation", "status": status, "clinical_time": RECORDED,
        "planned_start": start, "planned_end": end, "source_keys": [identifier],
        "arrival_time": "2026-02-04T09:40:00+02:00", "facts": [booking, preparation],
    }


def patient_view(items, as_of="2026-02-04T09:50:00+02:00"):
    actions = [{
        "activity_id": item["id"], "track_id": item["track_id"],
        "fact_id": item["facts"][0]["fact_id"], "fact_type": "appointment",
        "status": item["status"], "text": item["facts"][0]["text"],
        "scheduled_start": item.get("planned_start"), "scheduled_end": item.get("planned_end"),
        "source_keys": item["source_keys"],
    } for item in items if item["status"] in {"booked", "planned"}]
    return add_care_steps({
        "patient_id": "offline-patient", "as_of": as_of, "summary": {}, "next_actions": actions,
        "tracks": [{"id": "respiratory", "title": "Respiratory care", "status": "active",
                    "current_stage": "investigation", "activities": items}],
    }, SNAPSHOT)


class ArrangementContextTests(unittest.TestCase):
    def test_precision_and_full_windows_are_respected_without_inventing_times(self):
        for start, end, cutoff, earlier in [
            ("2026-02-04T09:45:00+02:00", None, "2026-02-04T09:45:00+02:00", False),
            ("2026-02-04T09:45:00+02:00", None, "2026-02-04T09:46:00+02:00", True),
            ("2026-02-04T12:00:00+02:00", "2026-02-04T14:00:00+02:00", "2026-02-04T12:30:00+02:00", False),
            ("2026-02-04T12:00:00+02:00", "2026-02-04T14:00:00+02:00", "2026-02-04T14:00:01+02:00", True),
            ("2026-02-04T12:00:00+02:00", "2026-02-05T14:00:00+02:00", "2026-02-05T10:00:00+02:00", False),
            ("2026-02-04T12:00:00+02:00", "2026-02-05T14:00:00+02:00", "2026-02-05T14:01:00+02:00", True),
            ("2026-02-04", None, "2026-02-04T23:59:00+02:00", False),
            ("2026-02-04", None, "2026-02-05T00:00:00+02:00", True),
            ("2026-02", None, "2026-02-28T23:59:00+02:00", False),
            ("2026-02", None, "2026-03-01T00:00:00+02:00", True),
            ("2026", None, "2026-12-31T23:59:00+02:00", False),
            ("2026", None, "2027-01-01T00:00:00+02:00", True),
            ("2026-07-01T21:30:00Z", None, "2026-07-02T00:20:00+03:00", False),
            ("2026-07-01T21:30:00Z", None, "2026-07-02T00:31:00+03:00", True),
            (None, None, "2026-02-04T09:50:00+02:00", False),
        ]:
            with self.subTest(start=start, end=end, cutoff=cutoff):
                self.assertEqual(_is_earlier_plan(start, end, {"as_of": cutoff}), earlier)

    def test_past_unconfirmed_has_one_message_in_summary_history_and_details(self):
        booking = arrangement()
        source_facts = deepcopy(booking["facts"])
        view = patient_view([booking])
        context = booking["arrangement_context"]
        self.assertEqual(booking["status"], "booked")
        self.assertEqual(booking["facts"], source_facts)
        self.assertEqual(context["state"], "past_unconfirmed")
        self.assertIn("does not confirm whether it took place", context["notice"])
        self.assertIn("whether it still needs to happen", context["notice"])
        self.assertFalse(context["is_current_arrangement"])
        display = booking["patient_display"]
        self.assertEqual(display["status_label"], "Earlier plan")
        self.assertEqual(display["preparation"], [])
        self.assertTrue(display["preparation_resolved"])
        self.assertIn("Bring your identification.", display["historical_preparation"])
        self.assertEqual(display["patient_text"], context["notice"])
        self.assertIsNone(view["patient_summary"]["next_arrangement"])
        history = next(card for card in view["tracks"][0]["journey"] if booking["id"] in card["activity_ids"])
        self.assertEqual(history["kind"], "earlier_plan")
        self.assertEqual(history["status_note"], context["notice"])
        self.assertEqual(history["highlights"], [])
        self.assertEqual(history["fact_ids"], sorted(f["fact_id"] for f in source_facts))

    def test_an_unlinked_actual_sample_does_not_complete_old_or_future_bookings(self):
        earlier = arrangement("earlier")
        later = arrangement("repeat", start="2026-02-05T09:45:00+02:00")
        actual = {
            "id": "collected", "title": "Sample collected", "track_id": "respiratory",
            "activity_type": "procedure", "phase": "investigation", "status": "performed",
            "clinical_time": "2026-02-04T09:47:00+02:00", "source_keys": ["collection-note"],
            "facts": [{"fact_id": "collected-fact", "source_key": "collection-note", "fact_type": "procedure",
                       "status": "performed", "text": "A sample was collected at 09:47.",
                       "clinical_time": "2026-02-04T09:47:00+02:00"}],
        }
        view = patient_view([earlier, later, actual])
        self.assertEqual(earlier["status"], "booked")
        self.assertEqual(earlier["arrangement_context"]["state"], "past_unconfirmed")
        self.assertEqual(later["status"], "booked")
        self.assertEqual(later["arrangement_context"]["state"], "scheduled")
        self.assertEqual(view["patient_summary"]["next_arrangement"]["activity_id"], "repeat")
        self.assertEqual(actual["status"], "performed")
        self.assertNotIn("arrangement_context", actual)

    def test_known_completion_cancellation_and_stop_do_not_turn_into_unknown(self):
        for status, state, label in [("completed", "completed", "Completed"),
                                     ("cancelled", "cancelled", "Cancelled"),
                                     ("stopped", "stopped", "Earlier plan ended")]:
            with self.subTest(status=status):
                booking = arrangement(status=status)
                patient_view([booking])
                self.assertEqual(booking["status"], status)
                self.assertEqual(booking["arrangement_context"]["state"], state)
                self.assertEqual(booking["patient_display"]["status_label"], label)
                self.assertEqual(booking["patient_display"]["preparation"], [])
                self.assertNotIn("does not confirm whether", booking["arrangement_context"]["notice"])

    def test_ongoing_or_conditional_care_is_not_closed_by_its_earlier_start(self):
        for status in ("active", "conditional"):
            with self.subTest(status=status):
                booking = arrangement(status=status)
                patient_view([booking])
                self.assertEqual(booking["status"], status)
                self.assertFalse(booking["arrangement_context"]["historical"])
                self.assertTrue(booking["arrangement_context"]["is_current_arrangement"])
                self.assertNotEqual(booking["patient_display"]["status_label"], "Earlier plan")

    def test_time_passage_keeps_history_identity_and_recomputes_saved_display(self):
        booking = arrangement()
        current = patient_view([booking], "2026-02-04T09:40:00+02:00")
        current_card = next(card for card in current["tracks"][0]["journey"] if booking["id"] in card["activity_ids"])
        identifier = current_card["id"]
        self.assertEqual(booking["arrangement_context"]["state"], "scheduled")
        current["as_of"] = "2026-02-04T09:50:00+02:00"
        add_care_steps(current, SNAPSHOT)
        past_card = next(card for card in current["tracks"][0]["journey"] if booking["id"] in card["activity_ids"])
        self.assertEqual(past_card["id"], identifier)
        self.assertEqual(past_card["kind"], "earlier_plan")
        self.assertEqual(booking["patient_display"]["status_label"], "Earlier plan")

    def test_date_only_is_current_for_that_day_and_month_stays_month_only(self):
        for start, cutoff in [("2026-02-04", "2026-02-04T23:59:00+02:00"),
                              ("2026-02", "2026-02-28T23:59:00+02:00")]:
            with self.subTest(start=start):
                booking = arrangement(start=start)
                view = patient_view([booking], cutoff)
                self.assertEqual(booking["arrangement_context"]["state"], "scheduled")
                self.assertEqual(booking["patient_display"]["scheduled_start"], start)
                self.assertEqual(view["patient_summary"]["next_arrangement"]["scheduled_start"], start)

    def test_evidenced_local_end_clock_keeps_a_call_window_current_until_its_end(self):
        for cutoff, expected in [("2026-02-04T12:30:00+02:00", "scheduled"),
                                 ("2026-02-04T14:01:00+02:00", "past_unconfirmed")]:
            with self.subTest(cutoff=cutoff):
                booking = arrangement(start="2026-02-04", title="Doctor results call")
                fact = booking["facts"][0]
                quote = "The doctor will call on 4 February between 12:00 and 14:00."
                fact["text"] = quote
                fact["evidence_quotes"] = [quote]
                fact["details"].extend([
                    {"name": "Scheduled local start time", "value": "12:00", "evidence_quote": quote},
                    {"name": "Scheduled local end time", "value": "14:00", "evidence_quote": quote},
                ])
                patient_view([booking], cutoff)
                self.assertEqual(booking["arrangement_context"]["state"], expected)
                self.assertEqual(booking["patient_display"]["scheduled_end"], "2026-02-04T14:00:00+02:00")
                self.assertEqual(fact["scheduled_start"], "2026-02-04")
                self.assertIsNone(booking["planned_end"])


if __name__ == "__main__":
    unittest.main()
