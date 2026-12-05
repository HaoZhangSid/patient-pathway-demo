"""内容翻译的检查：数字必须一致，否定和不确定说法不能在译文里丢失。"""
import unittest

from pathway_generator.content_translation import check_translation, collect_texts


class TranslationCheckTests(unittest.TestCase):
    def test_month_names_and_spelled_numbers_may_become_digits(self):
        self.assertEqual(check_translation(
            "A nurse will call you on 10 February 2026 between 10:00 and 11:00.",
            "护士将在2026年2月10日10:00至11:00之间给你打电话。",
            "The nurse will call you between 10:00 and 11:00 on 10 February 2026."), [])
        self.assertEqual(check_translation(
            "Contact the health centre if your symptoms have not clearly improved within two weeks.",
            "如果2周内症状没有明显好转，请联系健康中心。",
            "If symptoms have not clearly improved within 2 weeks, contact the health centre."), [])

    def test_changed_or_added_numbers_are_rejected(self):
        self.assertIn("number_missing", check_translation(
            "Arrive at 09:40.", "请在09:50到达。", "Please arrive at 09:50."))
        self.assertIn("number_added", check_translation(
            "Take one tablet.", "服用1片，每天3次。", "Take 1 tablet, 3 times a day."))

    def test_lost_negation_or_uncertainty_is_rejected(self):
        self.assertIn("negation_lost", check_translation(
            "No antibiotic was prescribed.", "医生开了抗生素。", "An antibiotic was prescribed."))
        self.assertIn("uncertainty_lost", check_translation(
            "Influenza A is suspected.", "确诊为甲型流感。", "Influenza A is confirmed."))
        self.assertEqual(check_translation(
            "Influenza A is suspected but not yet confirmed.", "怀疑是甲型流感，但尚未确认。",
            "Influenza A is suspected but not yet confirmed."), [])

    def test_back_translation_must_be_english(self):
        self.assertIn("back_translation_not_english", check_translation(
            "The call is completed.", "电话已完成。", "电话已完成。"))

    def test_collects_each_published_sentence_once(self):
        view = {"patient_content": {"events": [
            {"title": "Doctor's appointment", "summary": {"text": "You saw the doctor."},
             "actions": [{"text": "Rest."}], "detail_sections": [{"text": "You saw the doctor."}]}]}}
        self.assertEqual(collect_texts(view), ["Doctor's appointment", "You saw the doctor.", "Rest."])


if __name__ == "__main__":
    unittest.main()
