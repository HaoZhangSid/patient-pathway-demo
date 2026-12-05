"""智能助手的固定规则：危险信号固定回复，涉及病历的回答必须有依据。"""
import unittest

from pathway_generator.assistant import AssistantReply, check_reply, is_danger, record_context


STEPS = [{"step_id": "step-1", "title": "Doctor's appointment", "status": "Completed",
          "time": "2026-02-04T09:20:00+02:00",
          "text": ["Influenza A is suspected but not yet confirmed.", "Take 500 mg paracetamol at most 3 times in 24 hours."]}]


class DangerSignTests(unittest.TestCase):
    def test_danger_signs_in_each_language(self):
        for text in ("I have chest pain", "I can't breathe properly", "我喘不上气", "胸口痛得厉害",
                     "لدي ألم في الصدر", "Мені важко дихати", "আমার বুকে ব্যথা"):
            with self.subTest(text=text):
                self.assertTrue(is_danger(text))

    def test_ordinary_questions_are_not_danger(self):
        for text in ("What does my test result mean?", "I'm confused about my result",
                     "What are the benefits of rest?", "化验结果是什么意思？"):
            with self.subTest(text=text):
                self.assertFalse(is_danger(text))


class ReplyCheckTests(unittest.TestCase):
    def test_record_answer_needs_citation_and_recorded_numbers(self):
        good = AssistantReply(answer="You can take 500 mg at most 3 times in 24 hours.", kind="record",
                              cited_step_ids=["step-1"])
        self.assertEqual(check_reply(good, STEPS, "How much paracetamol?"), [])
        invented = AssistantReply(answer="You can take 1000 mg.", kind="record", cited_step_ids=["step-1"])
        self.assertIn("number_not_in_record", check_reply(invented, STEPS, "How much?"))
        uncited = AssistantReply(answer="Influenza A is suspected.", kind="record")
        self.assertIn("record_answer_without_citation", check_reply(uncited, STEPS, "What did the doctor say?"))
        unknown = AssistantReply(answer="See the result.", kind="record", cited_step_ids=["step-9"])
        self.assertIn("unknown_step", check_reply(unknown, STEPS, "Result?"))

    def test_general_answers_may_use_general_numbers(self):
        general = AssistantReply(answer="Flu often improves within 7 days. This is general information.", kind="general")
        self.assertEqual(check_reply(general, STEPS, "How long does flu last?"), [])

    def test_record_context_keeps_each_step_once(self):
        view = {"patient_content": {"events": [{"event_id": "e1", "title": "Test result", "status_label": "Completed",
                                                "summary": {"text": "Influenza A was found."},
                                                "detail_sections": [{"text": "Influenza A was found."}]}]}}
        self.assertEqual(record_context(view)[0]["text"], ["Influenza A was found."])


if __name__ == "__main__":
    unittest.main()
