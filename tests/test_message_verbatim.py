"""医护写给患者的消息原样显示：正文逐行照来源记录，只有“谁在什么时候发来”用固定句式。"""
import unittest

from pathway_generator.appointment_phrases import fixed_translation
from pathway_generator.message_phrases import message_document, phrase_lines
from pathway_generator.patient_content import apply_message_verbatim

CONTENT = ("From: Laura Korhonen, registered nurse, North Health Centre\n"
           "Subject: Your test result and home care instructions\n"
           "Hello Marja,\n"
           "Your nose and throat sample showed influenza A.\n"
           "\n"
           "A nurse will call you on 10 February 2026 between 10:00 and 11:00.\n"
           "Best wishes,\n"
           "Laura Korhonen, registered nurse")

DOCUMENT = {"documentType": "Secure patient portal message", "content": CONTENT, "author_role": "Registered nurse",
            "authored_at": "2026-02-04T12:42:00+02:00"}


def message_event():
    return {
        "kind": "message", "title": "Message: influenza A test result", "source_keys": ["doc-msg"],
        "fact_ids": ["f-1", "f-2"],
        "summary": {"text": "The nurse said your sample showed influenza A.", "fact_ids": ["f-1"]},
        "claims": [{"text": "The nose and throat sample showed influenza A.", "fact_ids": ["f-1"]}],
        "actions": [{"text": "If no call has come by 11:00, request a nurse callback.", "fact_ids": ["f-2"]}],
        "waiting": [], "historical_plan_details": [], "detail_sections": [],
    }


class MessageVerbatimTests(unittest.TestCase):
    def test_message_body_is_kept_line_by_line(self):
        message = message_document(DOCUMENT)
        self.assertEqual(message["from_line"], "From: Laura Korhonen, registered nurse, North Health Centre")
        self.assertEqual(message["subject_line"], "Subject: Your test result and home care instructions")
        self.assertEqual(message["lines"], ["Hello Marja,", "Your nose and throat sample showed influenza A.",
                                            "A nurse will call you on 10 February 2026 between 10:00 and 11:00.",
                                            "Best wishes,", "Laura Korhonen, registered nurse"])
        self.assertIsNone(message_document({**DOCUMENT, "documentType": "Nurse follow-up telephone note"}))

    def test_step_shows_original_and_fixed_summary_only(self):
        event = message_event()
        apply_message_verbatim([event], {"source_documents": {"doc-msg": DOCUMENT}})
        self.assertEqual(event["title"], "Message from your nurse")
        self.assertEqual(event["summary"]["text"],
                         "On Wednesday 4 February 2026 at 12:42, your nurse sent you the message below.")
        self.assertEqual(fixed_translation(event["summary"]["text"], "zh"),
                         "2026年2月4日星期三 12:42，护士给您发来了下面这条消息。")
        self.assertEqual(event["verbatim_message"]["lines"][1], "Your nose and throat sample showed influenza A.")
        self.assertEqual([event[field] for field in ("claims", "actions", "waiting", "detail_sections")], [[], [], [], []])

    def test_other_steps_and_mixed_sources_are_left_alone(self):
        mixed = {**message_event(), "source_keys": ["doc-msg", "doc-note"]}
        apply_message_verbatim([mixed], {"source_documents": {"doc-msg": DOCUMENT}})
        self.assertNotIn("verbatim_message", mixed)
        self.assertEqual(len(mixed["claims"]), 1)
        unknown = phrase_lines({**message_document(DOCUMENT), "author_role": "Physiotherapist"})
        self.assertEqual(unknown["title"], "Message from your care team")


if __name__ == "__main__":
    unittest.main()
