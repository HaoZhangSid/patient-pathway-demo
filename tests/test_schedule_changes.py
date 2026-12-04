"""同一预约在两次发布之间的计划时间变化：只按结构化时间和来源记录身份比较，不解析文字。"""
import unittest

from pathway_generator.patient_content import schedule_changes


def view(planned, *, identity=("system-a", "local-1", "ARR-1"), status="planned", kind="appointment", event_id="event-1"):
    fact = {"fact_id": f"fact-{planned}", "fact_type": "appointment", "source_identity": list(identity)}
    return {
        "tracks": [{"id": "t", "activities": [{"id": "a", "facts": [fact]}]}],
        "patient_content": {"events_by_id": {event_id: {
            "event_id": event_id, "kind": kind, "clinical_status": status,
            "fact_ids": [fact["fact_id"]], "planned_time": {"value": planned}}}},
    }


class ScheduleChangeTests(unittest.TestCase):
    def test_time_only_change_is_recorded_with_both_times(self):
        before = view("2026-02-04T09:20:00+02:00")
        after = view("2026-02-04T10:00:00+02:00", event_id="event-2")
        self.assertEqual(schedule_changes(before, after), {"event-2": {
            "previous_start": "2026-02-04T09:20:00+02:00", "current_start": "2026-02-04T10:00:00+02:00",
            "date_changed": False, "time_changed": True}})

    def test_date_change_is_marked(self):
        change = schedule_changes(view("2026-02-10T10:00:00+02:00"), view("2026-02-11T10:00:00+02:00"))["event-1"]
        self.assertTrue(change["date_changed"])
        self.assertFalse(change["time_changed"])

    def test_no_change_without_previous_publication_or_same_time(self):
        self.assertEqual(schedule_changes(None, view("2026-02-04T10:00:00+02:00")), {})
        self.assertEqual(schedule_changes(view("2026-02-04T10:00:00+02:00"), view("2026-02-04T10:00:00+02:00")), {})

    def test_different_bookings_are_not_compared(self):
        before = view("2026-02-04T09:20:00+02:00", identity=("system-a", "local-1", "ARR-1"))
        after = view("2026-02-04T10:00:00+02:00", identity=("system-a", "local-1", "ARR-2"))
        self.assertEqual(schedule_changes(before, after), {})

    def test_cancelled_or_completed_bookings_have_no_new_time(self):
        for status in ("cancelled", "completed"):
            with self.subTest(status=status):
                self.assertEqual(schedule_changes(view("2026-02-04T09:20:00+02:00"),
                                                  view("2026-02-04T10:00:00+02:00", status=status)), {})



class CollapsedRescheduleTests(unittest.TestCase):
    """同一预约合并成一步时，改期后以最新版的时间为准，旧版的待办只作早先安排保留。"""

    def test_latest_version_sets_time_and_old_actions_become_earlier_plan(self):
        from pathway_generator.patient_content import _collapse_same_arrangement_events
        triage = {"event_id": "triage", "kind": "appointment", "status": "planned", "title": "Doctor's appointment",
                  "recorded_at": "2026-02-04T08:19:00+02:00", "planned_time": {"value": "2026-02-04T09:20:00+02:00"},
                  "actions": [{"text": "Arrive at 09:10.", "fact_ids": ["a"]}, {"text": "Bring identification.", "fact_ids": ["b"]}],
                  "claims": [], "waiting": [], "changes": [], "detail_sections": [], "historical_plan_details": [],
                  "missing_fields": [], "fact_ids": ["a", "b"], "source_keys": ["triage"], "relations": []}
        change = {"event_id": "change", "kind": "appointment", "status": "planned", "title": "Physician assessment appointment",
                  "recorded_at": "2026-02-04T08:24:00+02:00", "planned_time": {"value": "2026-02-04T10:00:00+02:00"},
                  "schedule_change": {"previous_start": "2026-02-04T09:20:00+02:00", "current_start": "2026-02-04T10:00:00+02:00",
                                      "date_changed": False, "time_changed": True},
                  "actions": [{"text": "Bring identification.", "fact_ids": ["c"]}],
                  "claims": [], "waiting": [], "changes": [], "detail_sections": [], "historical_plan_details": [],
                  "missing_fields": [], "fact_ids": ["c"], "source_keys": ["change"],
                  "relations": [{"kind": "corroborates-same-arrangement", "target_event_id": "triage"}]}
        [step] = _collapse_same_arrangement_events([triage, change], {})
        self.assertEqual(step["title"], "Doctor's appointment")
        self.assertEqual(step["planned_time"]["value"], "2026-02-04T10:00:00+02:00")
        self.assertEqual(step["schedule_change"]["previous_start"], "2026-02-04T09:20:00+02:00")
        self.assertEqual([item["text"] for item in step["actions"]], ["Bring identification."])
        self.assertIn("Arrive at 09:10.", [item["text"] for item in step["historical_plan_details"]])


if __name__ == "__main__":
    unittest.main()
