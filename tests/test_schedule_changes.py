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


if __name__ == "__main__":
    unittest.main()
