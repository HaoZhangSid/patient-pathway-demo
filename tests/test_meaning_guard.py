"""派生给患者的结果文字不能改变任何一项的“有/无”。

用同一意思的不同写法和不同检查项核对，避免只对流感报告的某一句话有效。
"""
import unittest

from pathway_generator.meaning_guard import polarity_conflicts
from pathway_generator.presentation import _patient_result_detail_lines


COMBINED = ("Respiratory-virus PCR panel on nasopharyngeal secretion: Influenza A RNA detected; "
            "Influenza B RNA and SARS-CoV-2 RNA not detected. Report status: Final.")


class PolarityGuardTests(unittest.TestCase):
    def test_flipped_item_is_caught_even_when_negation_count_matches(self):
        self.assertTrue(polarity_conflicts(COMBINED, "Influenza A was not detected."))
        self.assertTrue(polarity_conflicts(COMBINED, "COVID-19 was detected."))
        self.assertTrue(polarity_conflicts(COMBINED, "The test found influenza B."))
        self.assertTrue(polarity_conflicts(COMBINED, "The test found no influenza A."))

    def test_faithful_paraphrases_pass(self):
        for text in ("Influenza A was detected.", "The COVID-19 virus was not detected in your sample.",
                     "A test for influenza A, influenza B and the virus that causes COVID-19 found signs of influenza A, "
                     "but no signs of influenza B or the virus that causes COVID-19.",
                     "Influenza B and COVID-19 were not found, but influenza A was."):
            with self.subTest(text=text):
                self.assertEqual(polarity_conflicts(COMBINED, text), [])

    def test_other_reports_and_types(self):
        self.assertTrue(polarity_conflicts("Blood culture: no growth after 5 days.", "Blood culture showed growth."))
        self.assertEqual(polarity_conflicts("Type 1 diabetes was confirmed.", "Type 1 diabetes was confirmed."), [])
        self.assertTrue(polarity_conflicts("Staphylococcus aureus was isolated; MRSA was not detected.", "MRSA was detected."))

    def test_conditions_are_not_judged_as_results(self):
        self.assertEqual(polarity_conflicts("Contact the centre if symptoms have not improved.",
                                            "If your symptoms get worse, contact the centre."), [])

    def test_unrelated_text_is_not_judged(self):
        self.assertEqual(polarity_conflicts(COMBINED, "Your appointment was confirmed for Monday."), [])


class ResultDetailLineTests(unittest.TestCase):
    def test_combined_line_keeps_every_item_and_its_polarity(self):
        lines = _patient_result_detail_lines([COMBINED])
        joined = " ".join(lines)
        self.assertEqual(polarity_conflicts(COMBINED, joined), [])
        self.assertIn("Influenza A virus was detected", joined)
        self.assertRegex(joined, r"Influenza B.*not detected")
        self.assertIn("COVID-19", joined)
        self.assertNotIn("Final.", lines)

    def test_heading_is_kept_when_the_result_does_not_name_the_item(self):
        self.assertEqual(_patient_result_detail_lines(["Blood culture: no growth after 5 days."]),
                         ["Blood culture: no growth after 5 days."])

    def test_separate_lines_stay_separate(self):
        lines = _patient_result_detail_lines(["Influenza A RNA not detected.", "Influenza B RNA detected."])
        self.assertTrue(any("Influenza A" in line and "not detected" in line for line in lines))
        self.assertTrue(any("Influenza B" in line and "not" not in line for line in lines))


if __name__ == "__main__":
    unittest.main()
