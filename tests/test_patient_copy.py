import unittest
import re
from unittest.mock import patch

from pathway_generator.patient_copy import patient_text, patient_title, reuse_patient_text


class PatientCopyTests(unittest.TestCase):
    def test_identical_text_reused_only_within_one_build_and_scope_ends_after_error(self):
        import pathway_generator.patient_copy as copy_rules
        @reuse_patient_text
        def build(fail=False):
            result = [patient_text("No purulence"), patient_text("No purulence"), patient_text("Purulence is present")]
            if fail:
                raise RuntimeError("interrupted")
            return result
        with patch.object(copy_rules, "_patient_text", wraps=copy_rules._patient_text) as convert:
            self.assertEqual(build()[:2], ["No pus", "No pus"])
            self.assertEqual(convert.call_count, 2)
            build()
            self.assertEqual(convert.call_count, 4)
            with self.assertRaises(RuntimeError):
                build(fail=True)
            patient_text("No purulence")
            self.assertEqual(convert.call_count, 7)

    def test_mid_sentence_patient_subject_becomes_second_person_without_changing_content(self):
        text = ("After individual review, no antiviral medicine is prescribed. Symptoms began on 1 February "
                "and are improving on illness day 4; the patient is stable for home care.")
        result = patient_text(text)
        self.assertIn("you are stable for home care", result)
        self.assertNotIn("the patient", result.lower())
        self.assertIn("no antiviral medicine is prescribed", result)
        self.assertIn("illness day 4", result)
        self.assertEqual(patient_text("The fever settled. The patient was discharged home."),
                         patient_text("The fever settled. The patient was discharged home.").replace("The patient was", "You were"))
        self.assertIn("You were discharged home", patient_text("The fever settled. The patient was discharged home."))
        self.assertIn("and you have", patient_text("Rest was advised and the patient has a callback route."))

    def test_dangling_lead_in_after_split_is_removed_but_single_label_is_kept(self):
        text = ("The call is now booked for 11 February 2026 at 10:00. The previous booking is replaced. "
                "Preparation recorded with the booking:")
        result = patient_text(text)
        self.assertTrue(result.endswith("The previous booking is replaced."))
        self.assertNotIn("Preparation recorded", result)
        # 没有前文时不能把整条内容删空。
        self.assertEqual(patient_text("Bring your medicine list:"), "Bring your medicine list")

    def test_wound_recovery_heading_does_not_assert_healing_or_end_other_care(self):
        source = 'The wound is not fully epithelialized. Type 1 diabetes care continues.'

        self.assertEqual(patient_title('Plantar wound healing'), 'Your foot wound recovery')
        result = patient_text(source)
        self.assertIn('not fully covered with new skin', result)
        self.assertIn('Type 1 diabetes care continues.', result)
        self.assertNotIn('healed', result)
        self.assertNotIn('ended', result)

    def test_pcr_test_phrases_do_not_repeat_the_ordinary_word_test(self):
        examples = {
            'A nose and throat PCR test for influenza A, influenza B, and SARS-CoV-2 was requested.':
                'A nose and throat test for influenza A, influenza B, and COVID-19 virus was requested.',
            'Laboratory PCR test results are pending.': 'Laboratory test results are pending.',
            'The PCR tests were not completed.': 'The tests were not completed.',
            'PCR testing was requested only if symptoms continue.': 'Testing was requested only if symptoms continue.',
            'A PCR panel was requested.': 'A test panel was requested.',
            'A laboratory PCR panel was requested.': 'A laboratory test panel was requested.',
        }
        for source, expected in examples.items():
            with self.subTest(source=source):
                result = patient_text(source)
                self.assertEqual(result, expected)
                self.assertNotRegex(result.lower(), r'\btest test(?:s|ing)?\b')
                self.assertEqual(patient_text(result), result)
        self.assertEqual(patient_title('Laboratory PCR test'), 'Laboratory test')
        self.assertEqual(patient_title('PCR panel'), 'Test panel')

    def test_explained_viral_genetic_material_keeps_its_meaning_without_duplicate_virus(self):
        examples = (
            'Influenza A genetic material (RNA) was detected.',
            'Influenza A virus genetic material (RNA) was detected.',
            'SARS-CoV-2 virus genetic material (RNA) was not detected.',
            'Genetic material (called RNA) from the SARS-CoV-2 virus was not detected.',
        )
        for source in examples:
            with self.subTest(source=source):
                result = patient_text(source)
                self.assertIn('genetic material' if source.startswith('Influenza') or source.startswith('SARS') else 'Genetic material', result)
                self.assertIn('RNA', result)
                if 'not detected' in source:
                    self.assertIn('not detected', result)
                self.assertNotIn('virus virus', result.lower())
                self.assertEqual(patient_text(result), result)

    def test_shared_terms_work_in_unseen_sentences_and_keep_uncertainty(self):
        sources = (
            'The specialist said osteomyelitis remains possible in the right foot.',
            'Early osteomyelitis cannot be excluded in the left foot.',
            'No evidence of osteomyelitis was recorded after the scan.',
        )
        for source in sources:
            with self.subTest(source=source):
                result = patient_text(source)
                self.assertIn('bone infection', result.lower())
                self.assertNotIn('osteomyelitis', result.lower())
                for phrase in ('remains possible', 'cannot be excluded', 'No evidence', 'right foot', 'left foot', 'after'):
                    if phrase in source:
                        self.assertIn(phrase, result)
                self.assertEqual(patient_text(result), result)

    def test_shared_term_rules_keep_number_condition_and_non_medical_words(self):
        source = 'If osteomyelitis remains possible after 2 weeks, the left-foot review is only on 18 November 2026 at 09:40.'

        result = patient_text(source)

        self.assertIn('If bone infection remains possible after 2 weeks', result)
        self.assertIn('only on 18 November 2026 at 09:40', result)
        self.assertEqual(re.findall(r'\d+(?:[.,]\d+)*', result), re.findall(r'\d+(?:[.,]\d+)*', source))
        self.assertEqual(patient_text('The computer was stable after its update.'), 'The computer was stable after its update.')

    def test_current_offloading_copy_keeps_the_review_limit_and_dressing_plan(self):
        source = "Continue off-loading and the nursing dressing plan until reassessment by the wound team."
        self.assertEqual(patient_text(source), "Continue reducing pressure on your foot and follow the nursing dressing plan until the wound team reviews it.")
        self.assertEqual(patient_text("Continue off-loading and wound dressings."),
                         "Continue reducing pressure on your foot and follow the wound dressing plan.")

    def test_shoe_wording_does_not_reinterpret_stopping_or_weight_bearing(self):
        source = "Wear the off-loading shoe only when standing; do not bear weight on the forefoot."
        self.assertEqual(patient_text(source), "Wear the protective shoe only when standing; do not bear weight on the forefoot.")
        self.assertEqual(patient_text("Stop off-loading only after the wound team reviews you."),
                         "Stop off-loading only after the wound team reviews you.")

    def test_direct_patient_packing_instruction_keeps_its_own_medicine_list(self):
        for action in ("bring", "take"):
            for noun in ("medicine", "medication"):
                source = f"The patient should {action} their current {noun} list to the review."
                with self.subTest(source=source):
                    result = patient_text(source)
                    self.assertEqual(result, f"You should {action} your current {noun} list to the review.")
                    self.assertEqual(patient_text(result), result)

    def test_other_people_and_medicine_doses_do_not_get_a_patient_possessive(self):
        for source in (
                "You should bring their current medicine list to the review.",
                "The nurse should bring their current medicine list to the review.",
                "The patient's spouse should bring their current medicine list.",
                "The patient should bring their mother's medicine list.",
                "The patient should take their medicine only if the nurse confirms it."):
            with self.subTest(source=source):
                result = patient_text(source)
                self.assertIn("their", result)
                self.assertNotIn("your current medicine list", result)

    def test_procedure_food_and_water_limits_remain_separate_and_keep_their_dates(self):
        food = (
            "For the procedure on 6 October 2025 morning, no solid food is allowed from midnight "
            "under the anaesthetist's instructions."
        )
        water = "Clear water is allowed until 07:30 on 6 October 2025 under the anaesthetist's instructions."

        food_copy, water_copy = patient_text(food), patient_text(water)

        self.assertEqual(food_copy, "Your procedure: 6 October 2025 (morning). No solid food from midnight.")
        self.assertEqual(water_copy, "You may drink clear water until 07:30 on 6 October 2025.")
        for source, result in ((food, food_copy), (water, water_copy)):
            self.assertEqual(re.findall(r"\d+(?:[.,]\d+)*", source), re.findall(r"\d+(?:[.,]\d+)*", result))
            self.assertLess(len(result.split()), len(source.split()))
        self.assertIn("solid food", food_copy)
        self.assertIn("clear water", water_copy)

    def test_procedure_preparation_is_not_tied_to_one_date_or_midnight(self):
        source = "For your procedure on 12 December 2026 afternoon, no solid food is allowed from 02:30."

        result = patient_text(source)

        self.assertIn("12 December 2026 (afternoon)", result)
        self.assertIn("No solid food from 02:30", result)
        self.assertNotIn("midnight", result)
        self.assertNotIn("07:30", result)

    def test_preparation_shortening_does_not_drop_conditions_or_other_instructions(self):
        sources = (
            "Clear water is allowed until 07:30 on 6 October 2025.",
            "Clear water is not allowed until 07:30 on 6 October 2025 under the anaesthetist's instructions.",
            "If the procedure goes ahead, clear water is allowed until 07:30 on 6 October 2025.",
            "Clear water is allowed until 07:30 on 6 October 2025 only if the nurse confirms it.",
            "For the procedure on 6 October 2025 morning, no solid food is allowed from midnight unless the anaesthetist changes this plan.",
            "Clear water is allowed until 07:30 on 6 October 2025. Do not drink juice.",
        )
        for source in sources:
            with self.subTest(source=source):
                self.assertEqual(patient_text(source), source)

    def test_asking_about_unclear_instructions_keeps_the_named_service(self):
        source = "The patient was instructed to ask the ward nurse about any unclear instructions."

        self.assertEqual(patient_text(source), "Ask the ward nurse about any unclear instructions.")

    def test_sample_collection_instruction_is_direct_and_keeps_recorded_details(self):
        source = (
            "The physician directed the patient to the same building ground-floor sampling reception "
            "after the assessment; the sample-collection slot was booked for 09:45 on 4 February "
            "and no fasting was requested."
        )

        result = patient_text(source)

        self.assertIn("After your assessment", result)
        self.assertIn("09:45", result)
        self.assertIn("4 February", result)
        self.assertIn("do not need to fast", result)
        self.assertNotIn("directed the patient", result)

    def test_lab_booking_splits_check_in_and_preparation_into_direct_actions(self):
        source = (
            "The requested blood and spot-urine collection was booked for 4 March at 09:50. "
            "The patient was told to check in at 09:40, bring identification and her glucose meter, "
            "and that no fasting was requested for these ordered tests."
        )

        result = patient_text(source)

        self.assertIn("Check in at 09:40.", result)
        self.assertIn("Bring identification and your glucose meter.", result)
        self.assertIn("You do not need to fast for these tests.", result)
        self.assertEqual(result.count("09:40"), 1)
        self.assertNotIn("her glucose meter", result)

    def test_insulin_safety_sentence_uses_patient_language_without_changing_conditions(self):
        source = (
            "Injection backup prescription: NovoRapid 100 units/mL. Give a single 2-unit bridge only "
            "if glucose is at least 8 mmol/L and no rapid-acting dose was given in the preceding four hours; "
            "otherwise the diabetes service must give the initial individual instruction by telephone. "
            "The patient must not calculate an extra bridge or correction herself. Check glucose one hour later."
        )

        result = patient_text(source)

        self.assertIn("single 2-unit bridge only if glucose is at least 8 mmol/L", result)
        self.assertIn("no rapid-acting dose was given in the preceding four hours", result)
        self.assertIn("otherwise the diabetes service must give the initial individual instruction by telephone", result)
        self.assertIn("Do not work out an extra insulin dose or correction yourself.", result)
        self.assertEqual(
            __import__("re").findall(r"\d+(?:[.,]\d+)*", source),
            __import__("re").findall(r"\d+(?:[.,]\d+)*", result),
        )
        self.assertNotIn("herself", result)

    def test_protective_shoe_instruction_replaces_clinical_weight_bearing_term(self):
        source = (
            "Wear the off-loading shoe whenever standing or walking, limit walking to essential short distances, "
            "use heel weight-bearing as demonstrated, and do not walk barefoot."
        )

        result = patient_text(source)

        self.assertIn("Wear the protective shoe whenever standing or walking", result)
        self.assertIn("put weight on your heel, as you were shown", result)
        self.assertIn("do not walk barefoot", result)
        self.assertNotIn("weight-bearing", result)

    def test_mri_summary_explains_bone_infection_without_claiming_it_was_ruled_out(self):
        source = "The MRI did not show findings diagnostic of osteomyelitis."

        result = patient_text(source)

        self.assertEqual(result, "The MRI did not show signs that confirm a bone infection.")
        self.assertNotIn("ruled out", result)
        self.assertNotIn("osteomyelitis", result)

    def test_recall_arrangement_speaks_directly_to_patient(self):
        source = (
            "The diabetes clinic placed the patient on the September 2026 nurse-review recall list. "
            "The clinic will contact her by 15 August to agree the booking; if she has not heard by then, "
            "she is to request a diabetes-nurse callback through this care record. A day and time have not yet been agreed."
        )

        result = patient_text(source)

        self.assertIn("You are on the September 2026 nurse-review recall list.", result)
        self.assertIn("The clinic will contact you by 15 August", result)
        self.assertIn("if you have not heard by then, you can request", result)
        self.assertIn("A day and time have not yet been agreed.", result)
        self.assertNotIn("the patient", result.lower())
        self.assertNotIn("her", result.lower())
        prefixed = "Recall responsibility: " + source
        self.assertTrue(patient_text(prefixed).startswith("You are on the September 2026 nurse-review recall list."))
        self.assertEqual(patient_text("If the patient has not heard from the clinic by 15 August 2026, she is to request a diabetes-nurse callback through this care record."),
                         "If you have not heard from the clinic by 15 August 2026, you can request a diabetes-nurse callback through this care record.")
        self.assertEqual(patient_text("The diabetes clinic will contact the patient by 15 August 2026 to agree the nurse-review booking."),
                         "The diabetes clinic will contact you by 15 August 2026 to agree the nurse-review booking.")

    def test_rescheduling_notice_uses_plain_local_date_and_keeps_the_change(self):
        source = (
            "Rescheduling notice: The service and patient agreed to move the appointment to "
            "2025-10-10T14:00:00+03:00. The old slot is replaced. "
            "No additional medicine or fasting instruction was issued."
        )

        result = patient_text(source)

        self.assertIn("The appointment was moved to Friday 10 October 2025 at 14:00.", result)
        self.assertIn("The earlier time is no longer active.", result)
        self.assertIn("No additional medicine or fasting instruction was issued.", result)
        self.assertNotIn("2025-10-10T14:00:00+03:00", result)
        self.assertIn("Friday 10 October 2025 at 14:00", result)

    def test_embedded_datetimes_are_shown_in_finnish_time_for_each_offset(self):
        cases = {
            "2026-02-11T10:00:00+02:00": "Wednesday 11 February 2026 at 10:00",
            "2026-02-11T10:00:00+03:00": "Wednesday 11 February 2026 at 09:00",
            "2026-07-01T14:00:00+03:00": "Wednesday 1 July 2026 at 14:00",
            "2026-02-11T10:00:00Z": "Wednesday 11 February 2026 at 12:00",
            "2026-02-11T10:00:00": "Wednesday 11 February 2026 at 10:00",
        }
        for source, expected in cases.items():
            with self.subTest(source=source):
                result = patient_text("Your appointment is recorded for " + source + ".")
                self.assertIn(expected, result)
                self.assertNotIn(source, result)

    def test_embedded_patient_datetimes_hide_seconds_and_fractional_seconds(self):
        cases = {
            "2026-02-11T10:04:07.123456+02:00": "Wednesday 11 February 2026 at 10:04",
            "2026-02-11T10:04:59.999999Z": "Wednesday 11 February 2026 at 12:04",
            "2026-02-11T10:04:07.123456": "Wednesday 11 February 2026 at 10:04",
        }
        for source, expected in cases.items():
            with self.subTest(source=source):
                result = patient_text("Your appointment is recorded for " + source + ".")
                self.assertIn(expected, result)
                self.assertNotIn(":07", result)
                self.assertNotIn(":59", result)
                self.assertNotIn(".123456", result)
                self.assertNotIn(".999999", result)

    def test_split_rescheduling_fact_is_readable_without_the_following_sentence(self):
        source = (
            "Rescheduling notice: The service and patient agreed to move the appointment to "
            "2026-02-11T10:00:00+02:00. "
        )

        result = patient_text(source)

        self.assertEqual(result, "The appointment was moved to Wednesday 11 February 2026 at 10:00.")
        self.assertNotIn("2026-02-11T10:00:00+02:00", result)

    def test_other_rescheduling_wording_still_localizes_embedded_datetime(self):
        source = "The appointment was moved to 2026-02-11T10:00:00+03:00 after we spoke."

        result = patient_text(source)

        self.assertIn("Wednesday 11 February 2026 at 09:00", result)
        self.assertNotIn("2026-02-11T10:00:00+03:00", result)

    def test_date_and_month_keep_the_recorded_precision(self):
        self.assertEqual(patient_text("Your visit is on 2026-02-11."), "Your visit is on 11 February 2026.")
        self.assertEqual(patient_text("The next review is in 2026-09."), "The next review is in September 2026.")

    def test_datetime_in_complex_medicine_text_is_formatted_without_rewriting_dose(self):
        result = patient_text("Use the pump at 2026-02-11T10:00:00Z with 2 units as prescribed.")
        self.assertEqual(result, "Use the pump on Wednesday 11 February 2026 at 12:00 with 2 units as prescribed.")

    def test_invalid_iso_datetime_is_not_shown_as_a_machine_timestamp(self):
        result = patient_text("The appointment is recorded for 2026-99-99T10:00:00+02:00.")
        self.assertNotIn("2026-99-99T10:00:00+02:00", result)
        self.assertIn("date and time need checking", result)

    def test_time_formatting_keeps_numeric_and_conditional_fallback_protection(self):
        source = "Contact the clinic by 2026-02-11T10:00:00Z if the value is 2."
        unsafe = "Contact the clinic by 2026-02-11T10:00:00Z if the value is 3."
        with patch.dict('pathway_generator.patient_copy._SENTENCES', {source: unsafe}):
            result = patient_text(source)
        self.assertEqual(result, "Contact the clinic by Wednesday 11 February 2026 at 12:00 if the value is 2.")
        self.assertEqual(patient_text(result), result)

    def test_iso_shaped_identifiers_links_and_measurement_ranges_are_not_dates(self):
        for source in ("Read https://example.test/2026-02-11.", "Record ID ARR-2026-02-11 is unchanged.",
                       "Dose limit 2026-09 mg."):
            with self.subTest(source=source):
                self.assertEqual(patient_text(source), source)

    def test_time_window_keeps_both_endpoints_and_midnight_date_change(self):
        source = "The call is planned from 2026-02-11T21:30:00Z to 2026-02-11T22:30:00Z."
        result = patient_text(source)
        self.assertIn("Wednesday 11 February 2026 at 23:30", result)
        self.assertIn("Thursday 12 February 2026 at 00:30", result)


if __name__ == "__main__":
    unittest.main()
