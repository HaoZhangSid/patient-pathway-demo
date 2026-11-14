import unittest
import re

from pathway_generator.patient_copy import patient_text


class PatientCopyTests(unittest.TestCase):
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

        self.assertIn("The appointment was moved to 10 October 2025 at 14:00.", result)
        self.assertIn("The earlier time is no longer active.", result)
        self.assertIn("No additional medicine or fasting instruction was issued.", result)
        self.assertNotIn("2025-10-10T14:00:00+03:00", result)
        self.assertIn("10 October 2025 at 14:00", result)


if __name__ == "__main__":
    unittest.main()
