"""回归题库检查程序本身的测试：用小的假页面数据，不依赖运行中的服务。"""
import json
import unittest
from pathlib import Path

from pathway_generator.view_checks import run_checks


def view(events, facts=()):
    return {"patient_content": {"events": events},
            "tracks": [{"activities": [{"facts": list(facts), "patient_display": {"contact": {"mode": "phone"}}}]}]}


class ViewCheckTests(unittest.TestCase):
    def test_stale_call_and_internal_wording_are_reported(self):
        spec = {"checks": [
            {"id": "stale", "kind": "forbidden_current_text", "pattern": "\\bwill call you\\b"},
            {"id": "internal", "kind": "forbidden_text", "patterns": ["\\bthe patient\\b"]},
            {"id": "count", "kind": "event_count", "expected": 1},
        ]}
        bad = view([{"title": "Message", "summary": {"text": "A nurse will call you tomorrow. The patient rests."}}])
        good = view([{"title": "Message", "summary": {"text": "The nurse called you."},
                      "historical_plan_details": [{"text": "A nurse will call you tomorrow."}]}])
        self.assertEqual([row["passed"] for row in run_checks(spec, bad, [], {})], [False, False, True])
        self.assertEqual([row["passed"] for row in run_checks(spec, good, [], {})], [True, True, True])

    def test_result_polarity_and_appointment_window(self):
        facts = [{"fact_type": "result", "text": "Influenza A RNA was detected."},
                 {"fact_type": "result", "text": "Influenza B RNA was not detected."},
                 {"fact_type": "appointment", "scheduled_start": "2026-02-10T10:00:00+02:00",
                  "scheduled_end": "2026-02-10T11:00:00+02:00"}]
        spec = {"checks": [
            {"id": "a", "kind": "result_polarity", "name": "influenza A", "expected": "detected"},
            {"id": "b", "kind": "result_polarity", "name": "influenza B", "expected": "detected"},
            {"id": "call", "kind": "appointment_slot", "start": "2026-02-10T10:00", "end": "2026-02-10T11:00"},
            {"id": "mode", "kind": "contact_mode", "start": "2026-02-10T10:00", "expected": "phone"},
        ]}
        self.assertEqual([row["passed"] for row in run_checks(spec, view([], facts), [], {})], [True, False, True, True])

    def test_swapped_translation_date_is_reported(self):
        spec = {"checks": [{"id": "zh", "kind": "translation_dates", "lang": "zh"}]}
        swapped = {"The appointment is on 4 February at 09:20.": "预约在4月2日09:20。"}
        right = {"The appointment is on 4 February at 09:20.": "预约在2月4日09:20。"}
        self.assertFalse(run_checks(spec, view([]), [], swapped)[0]["passed"])
        self.assertTrue(run_checks(spec, view([]), [], right)[0]["passed"])

    def test_influenza_answer_key_is_well_formed(self):
        path = Path(__file__).resolve().parents[1] / "data/synthetic/lifecycle/influenza.patient-view-checks.json"
        spec = json.loads(path.read_text(encoding="utf-8"))
        ids = [check["id"] for check in spec["checks"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue(all(check.get("kind") for check in spec["checks"]))


if __name__ == "__main__":
    unittest.main()
