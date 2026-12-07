"""用药说明的“状态加句式”：只读结构化用药医嘱，时态按此刻状态选择，中文用固定句式。"""
import json
import unittest

from pathway_generator.appointment_phrases import fixed_translation
from pathway_generator.medication_phrases import medication_state, phrase_lines, restates_medication
from pathway_generator.patient_content import apply_medication_phrases

REQUEST = {
    "requestId": "rx-1", "status": "active", "intent": "order", "medication": "Paracetamol (Panadol)",
    "ingredient": "paracetamol", "form": "tablet", "strength": "500 mg", "route": "oral",
    "dose": {"value": 1, "unit": "tablet"}, "asNeededFor": ["fever", "pain"], "minIntervalHours": 4,
    "maxDosesPer24Hours": 3, "maxAmountPer24Hours": "1500 mg",
    "validityPeriod": {"start": "2026-02-04T13:00:00+02:00", "end": "2026-02-06T23:59:00+02:00"},
    "additionalInstructions": ["do_not_combine_same_ingredient"],
}


def view_with(request=REQUEST):
    details = [{"name": "medication Request", "value": json.dumps(request), "evidence_quote": json.dumps(request)}]
    facts = [
        {"fact_id": "f-dose", "source_key": "doc-med", "fact_type": "instruction", "details": details},
        {"fact_id": "f-safety", "source_key": "doc-med", "fact_type": "instruction", "details": []},
        {"fact_id": "f-if", "source_key": "doc-med", "fact_type": "instruction", "details": []},
        {"fact_id": "f-other", "source_key": "doc-note", "fact_type": "instruction", "details": []},
    ]
    return {"tracks": [{"activities": [{"id": "act", "facts": facts}]}]}


def medication_event():
    return {
        "kind": "medication", "title": "Medication instruction clarified", "source_keys": ["doc-med"],
        "fact_ids": ["f-dose", "f-safety", "f-if"],
        "summary": {"text": "The doctor clarified your medicine. This replaces only the incomplete instruction.",
                    "fact_ids": ["f-dose"]},
        "actions": [
            {"text": "From 4 February 2026 at 13:00 until 6 February 2026 at 23:59, take one 500 mg Paracetamol "
                     "(Panadol) tablet by mouth only if needed for fever or pain.", "fact_ids": ["f-dose"]},
            {"text": "Do not take another product containing paracetamol at the same time.", "fact_ids": ["f-safety"]},
            {"text": "If fever or pain still needs medicine after this window, request a nurse callback.",
             "fact_ids": ["f-if"]},
        ],
        "claims": [], "waiting": [], "historical_plan_details": [],
        "detail_sections": [{"text": "It replaces only the incomplete instruction in the earlier note.",
                             "fact_ids": ["f-safety"]}],
    }


class MedicationPhraseTests(unittest.TestCase):
    def test_tense_comes_from_validity_at_view_time(self):
        before = medication_state(REQUEST, "doc-med", "2026-02-04T12:57:00+02:00")
        during = medication_state(REQUEST, "doc-med", "2026-02-05T09:00:00+02:00")
        after = medication_state(REQUEST, "doc-med", "2026-02-10T10:27:00+02:00")
        stopped = medication_state({**REQUEST, "status": "stopped"}, "doc-med", "2026-02-05T09:00:00+02:00")
        self.assertEqual([state["status"] for state in (before, during, after, stopped)],
                         ["not_started", "active", "ended", "stopped"])
        lines = phrase_lines(during)
        self.assertEqual(lines["dose"], [
            "Take one 500 mg Paracetamol (Panadol) tablet by mouth only if needed for fever or pain. "
            "Leave at least 4 hours between doses and take no more than 3 doses (1500 mg) in any 24 hours.",
            "Do not take another product containing paracetamol at the same time."])
        self.assertEqual(lines["validity"], ["This instruction applies from Wednesday 4 February 2026 at 13:00 "
                                             "until Friday 6 February 2026 at 23:59."])
        ended = phrase_lines(after)
        self.assertEqual(ended["validity"], ["This instruction applied from Wednesday 4 February 2026 at 13:00 "
                                             "until Friday 6 February 2026 at 23:59."])
        self.assertEqual(fixed_translation(lines["dose"][0], "zh"),
                         "只在发烧或疼痛需要时服用 Paracetamol (Panadol)：每次口服 1 片（每片 500 mg）。"
                         "两次服药之间至少间隔 4 小时，任何 24 小时内最多服用 3 次（共 1500 mg）。")
        # 通知正文是状态句加用法规则拼成的，整段也要用固定译文。
        body = " ".join([phrase_lines(before)["summary"][0], lines["dose"][0]])
        self.assertEqual(fixed_translation(body, "zh"),
                         "Paracetamol (Panadol)：用药说明，自2026年2月4日星期三 13:00起有效。"
                         "只在发烧或疼痛需要时服用 Paracetamol (Panadol)：每次口服 1 片（每片 500 mg）。"
                         "两次服药之间至少间隔 4 小时，任何 24 小时内最多服用 3 次（共 1500 mg）。")
        self.assertEqual(fixed_translation(ended["summary"][0], "zh"),
                         "Paracetamol (Panadol)：这份用药说明已于2026年2月6日星期五 23:59结束。")

    def test_unknown_or_incomplete_fields_keep_existing_display(self):
        self.assertIsNone(medication_state({**REQUEST, "route": "intravenous"}, "doc-med", "2026-02-05T09:00:00+02:00"))
        self.assertIsNone(medication_state({**REQUEST, "asNeededFor": ["anxiety"]}, "doc-med", "2026-02-05T09:00:00+02:00"))
        self.assertIsNone(medication_state({**REQUEST, "dose": {"value": 1, "unit": "capsule"}}, "doc-med",
                                           "2026-02-05T09:00:00+02:00"))
        event = medication_event()
        apply_medication_phrases([event], view_with({**REQUEST, "route": "intravenous"}), "2026-02-05T09:00:00+02:00")
        self.assertEqual(event["title"], "Medication instruction clarified")
        self.assertEqual(len(event["actions"]), 3)

    def test_restated_sentences_are_replaced_and_conditions_kept(self):
        event = medication_event()
        other = {"kind": "message", "title": "Message", "source_keys": ["doc-note"], "fact_ids": ["f-other"],
                 "actions": [{"text": "Take Paracetamol as discussed.", "fact_ids": ["f-other"]}],
                 "claims": [], "waiting": [], "historical_plan_details": [], "detail_sections": []}
        apply_medication_phrases([event, other], view_with(), "2026-02-10T10:27:00+02:00")
        texts = [item["text"] for item in event["actions"]]
        self.assertEqual(texts[0], "This instruction applied from Wednesday 4 February 2026 at 13:00 "
                                   "until Friday 6 February 2026 at 23:59.")
        self.assertEqual(texts[-1], "If fever or pain still needs medicine after this window, request a nurse callback.")
        self.assertEqual(sum("containing paracetamol" in text for text in texts), 1)
        self.assertEqual(event["summary"]["text"],
                         "Paracetamol (Panadol): these medicine instructions ended on Friday 6 February 2026 at 23:59.")
        self.assertEqual(event["title"], "Medicine instructions")
        self.assertEqual(event["instruction_ended_at"], "2026-02-06T23:59:00+02:00")
        # 写给病历系统的替换说明不显示给患者。
        self.assertEqual(event["detail_sections"], [])
        # 其他来源的步骤不动。
        self.assertEqual(other["actions"][0]["text"], "Take Paracetamol as discussed.")

    def test_summary_comes_from_the_request_even_without_an_ai_summary(self):
        event = medication_event()
        del event["summary"]
        apply_medication_phrases([event], view_with(), "2026-02-05T09:00:00+02:00")
        self.assertEqual(event["summary"]["text"],
                         "Paracetamol (Panadol): medicine instructions valid until Friday 6 February 2026 at 23:59.")
        self.assertNotIn("instruction_ended_at", event)

    def test_restatement_detection(self):
        state = medication_state(REQUEST, "doc-med", "2026-02-05T09:00:00+02:00")
        self.assertTrue(restates_medication("Leave at least 4 hours between doses.", state))
        self.assertTrue(restates_medication("The maximum is 1500 mg a day.", state))
        self.assertFalse(restates_medication("If fever continues after 6 February, call the nurse.", state))
        self.assertFalse(restates_medication("Rest and drink plenty of fluids.", state))


if __name__ == "__main__":
    unittest.main()
