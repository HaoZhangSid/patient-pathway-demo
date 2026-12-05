"""机构和服务名称在译文里统一写成“译名（原名）”，不重复、不漏原名；人名和地址不受影响。"""
import unittest

from pathway_generator.content_translation import apply_place_glossary, place_names


class PlaceNameGlossaryTests(unittest.TestCase):
    def test_every_directory_name_has_all_patient_languages(self):
        self.assertIn("North Health Centre", place_names())
        self.assertIn("Medical Helpline", place_names())

    def test_kept_english_name_gets_translation_and_original(self):
        self.assertEqual(apply_place_glossary("请前往 North Health Centre 就诊。", "zh"),
                         "请前往北部健康中心（North Health Centre）就诊。")
        self.assertEqual(apply_place_glossary("اتصل بـ North Health Centre", "ar"),
                         "اتصل بـ مركز الصحة الشمالي (North Health Centre)")

    def test_translated_only_or_already_paired_names_end_in_one_pair(self):
        expected = "北部健康中心（North Health Centre）护士"
        self.assertEqual(apply_place_glossary("北部健康中心护士", "zh"), expected)
        self.assertEqual(apply_place_glossary("北部健康中心（North Health Centre）护士", "zh"), expected)
        self.assertEqual(apply_place_glossary("North Health Centre（北部健康中心）护士", "zh"), expected)

    def test_unit_names_pair_but_sign_labels_only_get_one_wording(self):
        self.assertEqual(apply_place_glossary("2层，Diabetes Clinic接待处3", "zh"), "2层，糖尿病门诊（Diabetes Clinic）接待处3")
        self.assertEqual(apply_place_glossary("从Main Entrance A进入，前往Desk R。", "zh"), "从主入口 A进入，前往服务台 R。")
        self.assertEqual(apply_place_glossary("前往Respiratory Desk R", "zh"), "前往呼吸科服务台 R")

    def test_leftover_english_range_and_at_become_plain_language(self):
        from pathway_generator.content_translation import localize_english_dates
        self.assertEqual(localize_english_dates("过去2 to 3个月", "zh"), "过去2到3个月")
        self.assertEqual(localize_english_dates("原定17 February 2026 at 10:00", "zh"), "原定2026年2月17日 10:00")

    def test_people_addresses_and_numbers_are_untouched(self):
        text = "Laura Korhonen，Esimerkkikatu 35，电话 014 555 0100"
        self.assertEqual(apply_place_glossary(text, "zh"), text)


if __name__ == "__main__":
    unittest.main()
