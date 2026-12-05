"""模型文字安全检查不能把正确的患者写法误判为漏信息。"""
import unittest

from pathway_generator.event_wording import (_UNCERTAIN_OUTPUT, _UNCERTAIN_SOURCE, _action_core,
                                             _content_tokens, _number_key)


class WordingCheckTests(unittest.TestCase):
    def test_leading_zero_is_the_same_number(self):
        self.assertEqual(_number_key("08"), _number_key("8"))
        self.assertEqual(_number_key("37,8"), _number_key("37.8"))
        self.assertNotEqual(_number_key("09"), _number_key("10"))

    def test_reporting_prefix_is_not_a_required_action_detail(self):
        text = "Preparation: The nurse asked the patient to bring identification and a list of medicines."
        tokens = _content_tokens(_action_core(text))
        self.assertNotIn("nurse", tokens)
        self.assertNotIn("preparation", tokens)
        self.assertTrue({"bring", "identification", "medicine"} <= tokens)
        # 患者版事实写作 “asked you to” 时同样只比对要做的事。
        patient_version = "The nurse asked you to bring identification. Tell reception about fever when you arrive."
        self.assertNotIn("nurse", _content_tokens(_action_core(patient_version)))
        # 真正要联系的人仍是必须写出的细节。
        self.assertIn("nurse", _content_tokens(_action_core("Call the nurse if breathing gets worse.")))

    def test_recorded_times_count_as_evidence(self):
        from types import SimpleNamespace
        from pathway_generator.event_wording import _fact_numbers
        fact = SimpleNamespace(text="Influenza A RNA detected.", occurred_at="2026-02-04T11:58:00+02:00",
                               authored_at="2026-02-04T12:02:00+02:00", details=[], evidence_quotes=[])
        numbers = _fact_numbers(fact)
        self.assertTrue({"11", "58", "12", "2"} <= numbers)

    def test_split_fact_is_recognised_inside_its_combined_fact(self):
        from pathway_generator.event_wording import _clause_text
        combined = ("Collection instructions: The physician directed the patient to the sampling reception; "
                    "the sample-collection slot was booked for 09:45 on 4 February and no fasting was requested.")
        self.assertIn(_clause_text("No fasting was requested."), _clause_text(combined))
        self.assertIn(_clause_text("the sample-collection slot was booked for 09:45 on 4 February and no fasting was requested."),
                      _clause_text(combined))
        self.assertNotIn(_clause_text("Fasting was requested."), _clause_text("The slot was booked for 09:45."))

    def test_permission_is_not_uncertainty_but_suspicion_is(self):
        self.assertIsNone(_UNCERTAIN_SOURCE.search("the doctor recorded that you could wait at home"))
        self.assertIsNone(_UNCERTAIN_SOURCE.search("you may eat normally"))
        for text in ("influenza a is suspected", "this could be influenza", "pneumonia cannot be excluded"):
            with self.subTest(text=text):
                self.assertIsNotNone(_UNCERTAIN_SOURCE.search(text))

    def test_patient_wording_may_keep_uncertainty_in_other_words(self):
        for text in ("influenza a is not yet confirmed", "it is likely flu", "influenza a is suspected"):
            with self.subTest(text=text):
                self.assertIsNotNone(_UNCERTAIN_OUTPUT.search(text))
        self.assertIsNone(_UNCERTAIN_OUTPUT.search("you have influenza a"))


class GenericStepTitleTests(unittest.TestCase):
    def test_visit_type_titles_are_kept_but_illness_names_are_not_generic(self):
        from pathway_generator.patient_content import _is_generic_step_title
        for title in ("Doctor's assessment", "Doctor's appointment", "Nurse follow-up call", "Nurse's message"):
            with self.subTest(title=title):
                self.assertTrue(_is_generic_step_title(title))
        for title in ("Acute influenza-like respiratory illness", "Influenza A test result"):
            with self.subTest(title=title):
                self.assertFalse(_is_generic_step_title(title))


if __name__ == "__main__":
    unittest.main()
