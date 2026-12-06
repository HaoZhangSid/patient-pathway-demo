"""内容翻译的检查：数字必须一致，否定和不确定说法不能在译文里丢失。"""
import unittest

from pathway_generator.content_translation import (
    apply_place_glossary, check_translation, collect_notification_texts, collect_texts, system_prompt,
)


class TranslationCheckTests(unittest.TestCase):
    def test_day_and_month_cannot_swap(self):
        source = "The nurse booked the appointment for 4 February at 09:20."
        back = "The nurse booked the appointment for 4 February at 09:20."
        self.assertIn("date_changed", check_translation(source, "护士为您预约了4月2日09:20的就诊。", back))
        self.assertNotIn("date_changed", check_translation(source, "护士为您预约了2月4日09:20的就诊。", back))

    def test_before_turned_into_then_is_rejected(self):
        source = ("If you still need medicine after this time, request a nurse callback before taking more "
                  "medicine under this instruction.")
        wrong = check_translation(source, "如果此时间之后仍需要，请申请护士回电，然后再按照此说明服用更多药物。",
                                  "If you still need medicine after this time, request a nurse callback, then take more medicine.")
        self.assertIn("order_or_condition_lost", wrong)
        right = check_translation(source, "如果此时间之后仍需要，在按此说明继续服药前，请申请护士回电。",
                                  "If you still need it after this time, request a nurse callback before taking more medicine.")
        self.assertEqual(right, [])

    def test_before_turned_into_first_then_is_rejected(self):
        self.assertIn("order_or_condition_lost", check_translation(
            "Request a nurse callback before taking more medicine under this instruction.",
            "请先申请护士回电，然后再按照本说明服用更多药物。",
            "First request a nurse callback, then take more medicine under this instruction."))

    def test_each_before_must_survive_not_just_one(self):
        self.assertIn("order_or_condition_lost", check_translation(
            "Request a callback before taking more medicine. If unsure, request a callback before taking more medicine.",
            "请申请回电，然后再继续服药。如果不确定，请在继续服药之前申请回电。",
            "Request a callback, then continue taking medicine. If unsure, request a callback before continuing medicine."))

    def test_dose_limits_must_survive(self):
        self.assertIn("order_or_condition_lost", check_translation(
            "Take no more than 3 doses in 24 hours.", "24小时内服用3次。", "Take 3 doses in 24 hours."))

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



class TranslationNameAndNumberRuleTests(unittest.TestCase):
    def test_ukrainian_name_stays_uninflected_after_a_case_marked_generic_noun(self):
        text = apply_place_glossary("Зателефонуйте до закладу North Health Centre сьогодні.", "uk")
        self.assertEqual(text, "Зателефонуйте до закладу «Північний центр здоров'я» (North Health Centre) сьогодні.")
        self.assertIn("generic noun", system_prompt("uk"))
        self.assertNotIn("generic noun", system_prompt("zh"))

    def test_every_language_is_told_to_keep_numbers_as_digits(self):
        for lang in ("zh", "ar", "uk", "bn"):
            self.assertIn("type 1 diabetes", system_prompt(lang))

    def test_appointment_count_suffix_leaves_only_the_name_to_translate(self):
        texts = collect_notification_texts([{"title": "New appointment: Blood and urine collection and 1 other appointment",
                                             "body": ""}])
        self.assertEqual(texts, ["Blood and urine collection"])


if __name__ == "__main__":
    unittest.main()
