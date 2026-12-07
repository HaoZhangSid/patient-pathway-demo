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

    def test_page_checks_read_what_the_patient_sees(self):
        pages = {"en": {
            "home": "This care pathway has ended\nCall 112 in an emergency.",
            "appointments": "Completed\nNurse follow-up call\nHow it happens\nThe nurse called you.\nView appointment details\n"
                            "Completed\nDoctor's appointment\nWhere\nNorth Health Centre\nView appointment details",
            "step:medication:1": "Overview\nWhat the instruction said\nClinical Notes\nUnsure about these medicine instructions?",
            "step:message:2": "Overview\nWhat you need to do\nRest. Rest well and drink plenty of fluids today.\n"
                              "Rest well and drink plenty of fluids today.",
        }}
        spec = {"checks": [
            {"id": "home", "kind": "page_required", "pages": ["home"], "patterns": ["\\b112\\b", "116117"]},
            {"id": "phone", "kind": "page_block_forbidden", "pages": ["appointments"], "start": "Nurse follow-up call",
             "end": "View appointment details", "patterns": ["\\bWhere\\b"]},
            {"id": "task", "kind": "page_block_forbidden", "pages": ["step:medication"], "start": "Overview",
             "end": "Clinical Notes", "patterns": ["What you need to do"]},
            {"id": "only", "kind": "page_only_on", "pages": ["step:medication"], "pattern": "Unsure about these medicine"},
            {"id": "staff", "kind": "page_forbidden", "pattern": "Clinical Notes"},
            {"id": "repeat", "kind": "repeated_sentences", "pages": ["step:*"]},
        ]}
        rows = run_checks(spec, view([]), [], {}, pages)
        self.assertEqual([row["passed"] for row in rows], [False, True, True, True, False, False])
        self.assertIn("116117", rows[0]["detail"])
        missing = run_checks(spec, view([]), [], {}, None)
        self.assertTrue(all(not row["passed"] and "没有采集" in row["detail"] for row in missing))

    def test_names_and_wording_variants(self):
        notifications = {"notifications": [
            {"kind": "appointment", "title": "New appointment: Nurse follow-up call"},
            {"kind": "appointment", "title": "Appointment completed: Booked doctor and 1 other appointment"},
            {"kind": "care", "title": "Care information updated: Anything"},
        ]}
        pages = {"en": {"step:result:1": "A sample from the back of your nose. The nose-and-throat swab."},
                 "zh": {"home": "北部健康中心（North Health Centre）。请联系health centre护士。"}}
        spec = {"checks": [
            {"id": "names", "kind": "appointment_names", "allowed": ["Nurse follow-up call", "Doctor's appointment"]},
            {"id": "site", "kind": "term_variants", "variants": ["back of (?:your|the) nose", "nose[- ]and[- ]throat"]},
            {"id": "zh", "kind": "page_forbidden", "lang": "zh",
             "pattern": "[一-鿿][^。]*(?<!North )health[- ]centre"},
        ]}
        rows = run_checks(spec, view([]), notifications, {}, pages)
        self.assertEqual([row["passed"] for row in rows], [False, False, False])
        self.assertIn("Booked doctor", rows[0]["detail"])
        self.assertIn("请联系", rows[2]["detail"])

    def test_second_opinion_records_disagreements_and_requires_conservative_result(self):
        spec = {"checks": [{"id": "judgment", "kind": "judgment_review"}]}
        agreed = {"fact_id": "a", "source_key": "note", "text": "Fever began.", "status": "reported",
                  "judgment_review": {"status": "agreed", "fields": []}}
        applied = {"fact_id": "b", "source_key": "note", "text": "Call booked.", "status": "unknown",
                   "judgment_review": {"status": "disagreed", "fields": ["timing"],
                                       "first": {"status": "booked"}, "second": {"timing": "happened"}}}
        structured = {"fact_id": "c", "source_key": "booking", "text": "Visit booked.", "status": "booked"}
        base = view([], [agreed, applied, structured])
        base["source_documents"] = {"booking": {"recordType": "HospitalArrangement"}, "note": {}}
        row = run_checks(spec, base, [], {})[0]
        self.assertTrue(row["passed"], row["detail"])
        self.assertIn("一致 1，分歧 1，未复核 0", row["detail"])
        self.assertIn("timing（booked→happened）", row["detail"])
        not_applied = view([], [agreed, {**applied, "status": "booked"}])
        self.assertFalse(run_checks(spec, not_applied, [], {})[0]["passed"])
        told = {**applied, "status": "booked", "report_events": [{"action": "contact", "recipient": "patient"}],
                "judgment_review": {"status": "disagreed", "fields": ["result_told"],
                                    "first": {"result_told": "told"}, "second": {"result_told": "no"}}}
        self.assertFalse(run_checks(spec, view([], [told]), [], {})[0]["passed"])
        self.assertTrue(run_checks(spec, view([], [{**told, "report_events": []}]), [], {})[0]["passed"])
        unchecked = view([], [agreed, {**agreed, "fact_id": "d", "judgment_review": None}])
        self.assertFalse(run_checks(spec, unchecked, [], {})[0]["passed"])

    def test_pattern_with_backspace_character_is_rejected(self):
        spec = {"checks": [{"id": "bad", "kind": "required_text", "pattern": chr(8) + "flu" + chr(8)}]}
        row = run_checks(spec, view([{"claims": [{"text": "flu"}]}]), [], {})[0]
        self.assertFalse(row["passed"])
        self.assertIn("退格", row["detail"])

    def test_influenza_answer_key_is_well_formed(self):
        path = Path(__file__).resolve().parents[1] / "data/synthetic/lifecycle/influenza.patient-view-checks.json"
        spec = json.loads(path.read_text(encoding="utf-8"))
        ids = [check["id"] for check in spec["checks"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue(all(check.get("kind") for check in spec["checks"]))


if __name__ == "__main__":
    unittest.main()
