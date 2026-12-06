"""患者文字规则必须对没见过的病例同样有效。

这里故意使用两个现有病例之外的病名、检查和器具：通用规则应当照样工作，
而不是只认得流感或糖尿病足那几句原话。
"""
import unittest

from pathway_generator.meaning_guard import polarity_conflicts
from pathway_generator.patient_copy import patient_text, patient_title
from pathway_generator.presentation import (
    _merge_same_topic_instructions, _patient_result_detail_lines, _subject_words, _suspected_subject,
)


class UnseenCaseWordingTests(unittest.TestCase):
    def test_other_virus_panel_keeps_each_result_and_uses_plain_test_words(self):
        source = ("Respiratory PCR panel on nasopharyngeal swab: RSV RNA detected; "
                  "human metapneumovirus RNA and SARS-CoV-2 RNA not detected. Report status: Final.")
        lines = _patient_result_detail_lines([source])
        joined = " ".join(lines)
        self.assertEqual(polarity_conflicts(source, joined), [])
        self.assertIn("RSV virus was detected", joined)
        self.assertRegex(joined, r"metapneumovirus.*not detected")
        self.assertNotIn("RNA", joined)
        self.assertNotIn("PCR", joined)

    def test_titles_use_the_shared_glossary_not_a_case_table(self):
        self.assertEqual(patient_title("SARS-CoV-2 RNA PCR"), "COVID-19 virus test")
        self.assertEqual(patient_title("Capillary glucose monitoring"), "Finger-prick blood glucose monitoring")
        # 词库没有的名称原样保留，不编造新的说法。
        self.assertEqual(patient_title("Walking boot fitting"), "Walking boot fitting")

    def test_subject_grammar_works_for_any_instruction(self):
        self.assertEqual(patient_text("The physician told the patient to rest for three days."),
                         "Your doctor told you to rest for three days.")
        self.assertEqual(patient_text("The patient remained afebrile overnight."),
                         "You remained without a fever overnight.")
        self.assertEqual(patient_text("No respiratory distress was observed."),
                         "No difficulty breathing was observed.")

    def test_suspected_diagnosis_is_matched_by_its_own_name(self):
        subject = _suspected_subject("Suspected RSV bronchiolitis")
        self.assertEqual(subject, "RSV bronchiolitis")
        self.assertTrue(_subject_words(subject) <= _subject_words("RSV bronchiolitis was confirmed by the doctor."))
        self.assertFalse(_subject_words(_suspected_subject("Suspected hepatitis B")) <= _subject_words("Hepatitis A confirmed."))

    def test_same_topic_instructions_merge_without_losing_lines(self):
        items = [
            {"patient_title": "Using your walking boot", "patient_text": "Wear the boot when standing.",
             "texts": ["Wear the boot when standing."], "activity_id": "a1", "fact_ids": ["f1"], "source_keys": ["s1"]},
            {"patient_title": "Walking boot", "patient_text": "Do not walk barefoot.",
             "texts": ["Do not walk barefoot."], "activity_id": "a2", "fact_ids": ["f2"], "source_keys": ["s2"]},
            {"patient_title": "Eye drops", "patient_text": "Use the drops twice daily.",
             "texts": ["Use the drops twice daily."], "activity_id": "a3", "fact_ids": ["f3"], "source_keys": ["s3"]},
        ]
        merged = _merge_same_topic_instructions(items)
        self.assertEqual(len(merged), 2)
        self.assertEqual(merged[0]["texts"], ["Wear the boot when standing.", "Do not walk barefoot."])
        self.assertEqual(merged[0]["fact_ids"], ["f1", "f2"])
        self.assertEqual(merged[1]["patient_title"], "Eye drops")


if __name__ == "__main__":
    unittest.main()
