"""来源记录被修订时：只有患者能看到、能依靠的内容变了才发更正通知；步骤里如实写“谁在什么时候更新了记录”；
被后来书面说明明确替换的旧说明移出“要做的事”。"""
import unittest

from pathway_generator.appointment_phrases import fixed_translation
from pathway_generator.message_phrases import record_update_line
from pathway_generator.patient_content import apply_record_updates, retire_replaced_instructions
from pathway_generator.store import _revision_is_wording_only, _revision_time

IDENTITY = {"systemId": "clinic", "sourcePatientId": "local", "recordId": "note-1"}
ORIGINAL = ("Planned nurse follow-up call completed on 10 February 2026.\n"
            "The nurse reviewed the result and prior plan with the patient and discussed the recovery with the physician.\n"
            "The physician records the acute influenza episode as resolved.")
CLARIFIED = ORIGINAL.replace(
    "The nurse reviewed the result and prior plan with the patient and discussed the recovery with the physician.",
    "The nurse discussed the 4 February 2026 final PCR report with the patient: influenza A RNA was detected. "
    "The nurse reviewed the prior plan with the patient and discussed the recovery with the physician.")


def rows(new_content, *, operation="amend", with_predecessor=True):
    result = [{"key": "note-v2", "identity": IDENTITY, "revisionId": "v2", "predecessorRevisionId": "v1",
               "operation": operation, "authoredAt": "2026-02-10T10:25:00+02:00",
               "revisionEffectiveAt": "2026-02-10T10:25:00+02:00", "sourcePayload": {"content": new_content}}]
    if with_predecessor:
        result.append({"key": "note-v1", "identity": IDENTITY, "revisionId": "v1", "operation": "create",
                       "sourcePayload": {"content": ORIGINAL}})
    return result


def fact(fact_type, quote, **fields):
    return {"fact_type": fact_type, "text": quote, "evidence_quotes": [quote], **fields}


PREVIOUS = {"source_documents": {"pcr-report": {}, "note-v1": {}}}
OLD_FACTS = [fact("communication", "The nurse reviewed the result and prior plan with the patient"),
             fact("outcome", "The physician records the acute influenza episode as resolved.")]


class RevisionNotificationTests(unittest.TestCase):
    def test_clarifying_which_published_report_was_discussed_is_wording_only(self):
        new_facts = [fact("result", "The nurse discussed the 4 February 2026 final PCR report with the patient: influenza A RNA was detected.",
                          report_events=[{"report_reference": "pcr-report"}]),
                     fact("communication", "discussed the recovery with the physician"),
                     # 未改动的句子即使重新提取后措辞、分类不同，也不算改动。
                     fact("outcome", "The physician records the acute influenza episode as resolved.", status="completed")]
        self.assertTrue(_revision_is_wording_only(["note-v2"], OLD_FACTS, new_facts, rows(CLARIFIED), PREVIOUS))

    def test_changed_instruction_or_unknown_report_is_a_real_correction(self):
        changed = ORIGINAL + "\nTake one paracetamol tablet if needed."
        instruction = [fact("instruction", "Take one paracetamol tablet if needed.")]
        self.assertFalse(_revision_is_wording_only(["note-v2"], OLD_FACTS, instruction, rows(changed), PREVIOUS))
        unknown_report = [fact("result", "The nurse discussed the 4 February 2026 final PCR report with the patient: influenza A RNA was detected.",
                               report_events=[{"report_reference": "not-yet-published"}])]
        self.assertFalse(_revision_is_wording_only(["note-v2"], OLD_FACTS, unknown_report, rows(CLARIFIED), PREVIOUS))

    def test_changed_symptom_is_a_real_correction(self):
        changed = ORIGINAL.replace("as resolved.", "as resolved.\nShe reports chest pain.")
        self.assertFalse(_revision_is_wording_only(["note-v2"], OLD_FACTS, [fact("symptom", "She reports chest pain.")],
                                                   rows(changed), PREVIOUS))

    def test_without_the_earlier_wording_the_correction_is_still_sent(self):
        self.assertFalse(_revision_is_wording_only(["note-v2"], OLD_FACTS, [], rows(CLARIFIED, with_predecessor=False), PREVIOUS))
        self.assertFalse(_revision_is_wording_only(["note-v2"], OLD_FACTS, [], rows(CLARIFIED, operation="create"), PREVIOUS))

    def test_revision_time_is_when_the_record_was_updated(self):
        self.assertEqual(_revision_time(["note-v2"], rows(CLARIFIED)), "2026-02-10T10:25:00+02:00")


class RecordUpdateLineTests(unittest.TestCase):
    DOCUMENT = {"operation": "amend", "author_role": "Registered nurse", "authored_at": "2026-02-10T10:25:00+02:00"}

    def test_revised_record_names_role_and_time_in_fixed_wording(self):
        line = record_update_line(self.DOCUMENT)
        self.assertTrue(line.startswith("Your nurse updated this record on "), line)
        self.assertIn("10 February 2026", line)
        self.assertIn("10:25", line)
        self.assertIn("护士", fixed_translation(line, "zh"))

    def test_original_record_or_missing_time_has_no_line(self):
        self.assertIsNone(record_update_line({**self.DOCUMENT, "operation": "create"}))
        self.assertIsNone(record_update_line({**self.DOCUMENT, "authored_at": None}))
        # 预约系统把预约标记为已完成也是修订方式，但不是修订记录内容。
        self.assertIsNone(record_update_line({**self.DOCUMENT, "recordType": "HospitalArrangement"}))

    def test_step_lists_update_once_per_revised_source(self):
        events = [{"source_keys": ["note-v2", "note-v2", "other"]}, {"source_keys": ["other"]}]
        apply_record_updates(events, {"source_documents": {"note-v2": self.DOCUMENT, "other": {"operation": "create"}}})
        self.assertEqual(len(events[0]["record_updates"]), 1)
        self.assertNotIn("record_updates", events[1])


class ReplacedInstructionTests(unittest.TestCase):
    def view(self):
        return {"tracks": [{"activities": [{"instruction_applicability": {
            "old-medicine": {"state": "ended", "reason": "recorded_instruction_replaced", "replacement_fact_ids": ["paracetamol"]}}}]}]}

    def test_replaced_sentence_moves_to_earlier_plan_and_new_step_records_it(self):
        old_text = "Use symptom-relief medicine as discussed with your doctor."
        events = [
            {"event_id": "result-review", "kind": "care", "fact_ids": ["rest", "old-medicine"],
             "actions": [{"text": "Rest.", "fact_ids": ["rest"]}, {"text": old_text, "fact_ids": ["old-medicine"]}]},
            {"event_id": "medicine", "kind": "medication", "fact_ids": ["paracetamol"],
             "actions": [{"text": "Take one 500 mg tablet if needed.", "fact_ids": ["paracetamol"]}]},
            {"event_id": "message", "kind": "message", "fact_ids": ["old-medicine"],
             "actions": [{"text": old_text, "fact_ids": ["old-medicine"]}]},
        ]
        retire_replaced_instructions(events, self.view())
        self.assertEqual([item["text"] for item in events[0]["actions"]], ["Rest."])
        self.assertEqual([item["text"] for item in events[0]["historical_plan_details"]], [old_text])
        self.assertEqual(events[1]["replaces_instructions"][0]["text"], old_text)
        # 医护消息是原文，不改动。
        self.assertEqual(len(events[2]["actions"]), 1)

    def test_shared_action_with_a_still_current_fact_stays(self):
        events = [{"event_id": "e", "kind": "care", "fact_ids": ["rest", "old-medicine"],
                   "actions": [{"text": "Rest and use medicine as discussed.", "fact_ids": ["rest", "old-medicine"]}]}]
        retire_replaced_instructions(events, self.view())
        self.assertEqual(len(events[0]["actions"]), 1)


if __name__ == "__main__":
    unittest.main()
