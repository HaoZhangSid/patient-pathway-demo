"""词义转换须保持患者事实，不用固定病例句子证明通用性。"""
import json
from pathlib import Path
import re
import unittest

from pathway_generator.plain_language import LANGUAGE_VERSION, language_issues, plain_terms, term_explanations


class PlainLanguageTests(unittest.TestCase):
    def test_terms_work_in_different_sentences_without_upgrading_certainty(self):
        cases = {
            "Cannot exclude early osteomyelitis in the left foot.": "Cannot exclude early bone infection in the left foot.",
            "The MRI did not show findings diagnostic of osteomyelitis.": "The MRI did not show findings diagnostic of bone infection.",
            "There may be osteomyelitis; this is not confirmed.": "There may be bone infection; this is not confirmed.",
            "The small wound is not fully epithelialized yet.": "The small wound is not fully covered with new skin yet.",
            "Only the heel wound was fully epithelialised on 14 November.": "Only the heel wound was fully covered with new skin on 14 November.",
            "She was haemodynamically stable at 09:30.": "She was stable in terms of blood circulation at 09:30.",
            "He was not hemodynamically stable after the procedure.": "He was not stable in terms of blood circulation after the procedure.",
        }
        for source, expected in cases.items():
            with self.subTest(source=source):
                result = plain_terms(source)
                self.assertEqual(result, expected)
                self.assertEqual(plain_terms(result), result)
                self.assertEqual(re.findall(r"\d+(?:[.,]\d+)*", source), re.findall(r"\d+(?:[.,]\d+)*", result))
                self.assertNotIn("ruled out", result)
                self.assertNotIn("diabetes has ended", result)

    def test_common_words_do_not_reinterpret_recorded_measurements(self):
        source = "No spreading erythema or hypoglycaemia was recorded; hyperglycemia remained at 16.2 mmol/L."
        result = plain_terms(source)
        self.assertEqual(result, "No spreading skin redness or low blood sugar was recorded; high blood sugar remained at 16.2 mmol/L.")
        self.assertIn("No", result)
        self.assertIn("16.2 mmol/L", result)
        self.assertEqual(plain_terms("A trace of purulence was seen, but no spreading erythema."),
                         "A trace of pus was seen, but no spreading skin redness.")

    def test_complex_medicine_and_pump_instructions_stay_exact(self):
        sources = (
            "NovoRapid pump basal 0.7 units/hour; bolus only if glucose is above 8 mmol/L and no hypoglycaemia was recorded.",
            "Take flucloxacillin 500 mg only after the nurse reviews the erythema; stop only if instructed.",
        )
        for source in sources:
            with self.subTest(source=source):
                self.assertEqual(plain_terms(source), source)
                self.assertEqual(language_issues(source), [])
        explanations = term_explanations(sources[0])
        self.assertIn("basal-insulin", {item["term_id"] for item in explanations})
        self.assertIn("bolus-insulin", {item["term_id"] for item in explanations})

    def test_explanations_have_provenance_and_do_not_issue_new_personal_instructions(self):
        items = term_explanations("HbA1c and debridement were discussed; debridement is recorded twice.")
        self.assertEqual([item["term_id"] for item in items], ["hba1c", "debridement"])
        for item in items:
            self.assertTrue(item["source_url"].startswith("https://"))
            self.assertTrue(item["source_title"])
            self.assertTrue(item["publisher"])
            self.assertIn(item["mode"], {"replace", "explain"})
            self.assertNotIn("you need surgery", item["explanation"].lower())
        negated = term_explanations("The wound is not fully epithelialized.")
        self.assertEqual(len(negated), 1)
        self.assertTrue(negated[0]["explanation"].startswith("Fully epithelialized means"))
        self.assertIn("unexplained_term:epithelialization", language_issues("Epithelialization was recorded."))

    def test_already_explained_medical_word_stays_meaningful_and_idempotent(self):
        source = "Bone infection (osteomyelitis) has not been confirmed."
        self.assertEqual(plain_terms(source), source)
        self.assertEqual(language_issues(source), [])
        self.assertEqual(language_issues("Debridement means removing dead tissue from the wound."), [])

    def test_ordinary_scan_titles_and_clear_results_do_not_require_an_ai_rewrite(self):
        for text in ("MRI report", "MRI performed. No bone infection seen.", "CT scan booked for 09:30.", "You do not need to fast.", "HbA1c shows average blood sugar over the past months."):
            with self.subTest(text=text):
                self.assertEqual(language_issues(text), [])

    def test_general_difficulty_checks_work_without_a_disease_template(self):
        self.assertIn("unexplained_abbreviation:ABPI", language_issues("ABPI was performed."))
        self.assertIn("medical_word:nephrectomy", language_issues("Nephrectomy is planned."))
        self.assertIn("unexplained_term:paraesthesia", language_issues("Paraesthesia was reported."))
        self.assertIn("impersonal_language", language_issues("The patient should bring the letter."))
        self.assertIn("long_sentence", language_issues("You should bring the letter and the glucose meter and your current medicine list to the appointment at the health centre where the nurse will review the information with you."))
        self.assertIn("dense_clause", language_issues("Wait until you are called if the ward confirms this unless the doctor changes it."))
        self.assertEqual(language_issues("You have a test called the ankle brachial pressure index (ABPI)."), [])

    def test_clinical_sentence_patterns_still_need_work_after_a_term_is_simplified(self):
        source = "The left-foot MRI showed no bone marrow signs diagnostic of osteomyelitis."
        result = plain_terms(source)
        self.assertEqual(result, "The left-foot MRI showed no bone marrow signs diagnostic of bone infection.")
        for text in (source, result, "No findings diagnostic of a fracture were seen in the right hand."):
            with self.subTest(text=text):
                self.assertIn("clinical_phrase:diagnostic_of", language_issues(text))
        self.assertIn("clinical_phrase:marrow_findings", language_issues(result))
        self.assertIn("unexplained_term:bone-marrow", language_issues(result))
        for text in ("There may be subtle marrow signal changes.", "No marrow signal abnormality was recorded."):
            with self.subTest(text=text):
                self.assertIn("clinical_phrase:marrow_findings", language_issues(text))
                self.assertEqual(plain_terms(text), text)
        self.assertNotIn("ruled out", result)

    def test_short_professional_phrases_do_not_pass_just_because_they_are_short(self):
        cases = {
            "Repeat imaging is not clinically indicated.": "clinical_phrase:clinically_indicated",
            "Further testing is clinically indicated if symptoms persist.": "clinical_phrase:clinically_indicated",
            "Oral intake was tolerated after the procedure.": "clinical_phrase:oral_intake",
            "No oral intake until the nurse confirms it is safe.": "clinical_phrase:oral_intake",
        }
        for text, issue in cases.items():
            with self.subTest(text=text):
                self.assertIn(issue, language_issues(text))
                self.assertEqual(plain_terms(text), text)
        for text in ("You can eat and drink again.", "The scan did not show signs that confirm a bone infection.",
                     "MRI report", "MRI performed. No bone infection seen."):
            with self.subTest(text=text):
                self.assertEqual(language_issues(text), [])

    def test_bone_marrow_explanation_is_general_and_has_a_checked_source(self):
        items = term_explanations("No bone marrow changes were recorded.")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["term_id"], "bone-marrow")
        self.assertEqual(items[0]["explanation"], "Bone marrow is the soft, spongy tissue inside most bones.")
        self.assertIn("cancer.gov", items[0]["source_url"])
        self.assertNotIn("infection", items[0]["explanation"])
        self.assertEqual(language_issues("Bone marrow means the soft tissue inside most bones."), [])

    def test_current_clinical_adjectives_have_explanations_without_new_findings(self):
        cases = {
            "No new plantar wound was recorded on the right foot.": "plantar",
            "The left-foot wound was not granulating yet.": "granulation",
            "No haemodynamic deterioration was recorded.": "haemodynamic",
            "No diabetic ketoacidosis was recorded at admission.": "ketoacidosis",
            "No complications were recorded during anaesthesia.": "anaesthesia",
        }
        for source, term_id in cases.items():
            with self.subTest(source=source):
                self.assertEqual(plain_terms(source), source)
                entries = term_explanations(source)
                self.assertIn(term_id, {item["term_id"] for item in entries})
                item = next(item for item in entries if item["term_id"] == term_id)
                self.assertEqual(item["mode"], "explain")
                self.assertIn("unexplained_term:" + term_id, language_issues(source))
                self.assertNotIn("you need", item["explanation"].lower())
        self.assertIn("anaesthesia", {item["term_id"] for item in term_explanations("No anesthesia complication was recorded.")})
        self.assertIn("haemodynamic", {item["term_id"] for item in term_explanations("Hemodynamic assessment was completed.")})

    def test_device_model_fragments_do_not_mask_genuine_medical_abbreviations(self):
        for source in ("The nurse inserted a new Dexcom G6 sensor at 11:45.", "Your G7 sensor is ready.", "The A12 device was checked."):
            with self.subTest(source=source):
                self.assertEqual(language_issues(source), [])
                self.assertEqual(plain_terms(source), source)
        self.assertIn("unexplained_abbreviation:ABPI", language_issues("ABPI was performed."))
        self.assertIn("unexplained_term:hba1c", language_issues("HbA1c was requested."))

    def test_report_terms_get_sourced_notes_without_reinterpreting_patient_results(self):
        cases = {
            "No methicillin-susceptible Staphylococcus aureus was detected.": {"antibiotic-susceptibility", "staphylococcus-aureus"},
            "The flucloxacillin-susceptible culture result was recorded.": {"antibiotic-susceptibility", "culture-test"},
            "A soft-tissue defect was seen on the left foot.": {"soft-tissue"},
            "Estimated glomerular filtration rate was 88 mL/min/1.73 m2.": {"glomerular-filtration-rate"},
            "eGFR was not available yet.": {"glomerular-filtration-rate"},
        }
        for source, expected in cases.items():
            with self.subTest(source=source):
                self.assertEqual(plain_terms(source), source)
                notes = term_explanations(source)
                self.assertTrue(expected.issubset({item["term_id"] for item in notes}))
                for item in notes:
                    self.assertEqual(item["mode"], "explain")
                    self.assertTrue(item["source_url"].startswith("https://"))
                for term_id in expected:
                    self.assertIn("unexplained_term:" + term_id, language_issues(source))

    def test_antibiotic_susceptibility_is_not_a_personal_treatment_promise(self):
        notes = term_explanations("The bacteria were flucloxacillin-susceptible.")
        note = next(item for item in notes if item["term_id"] == "antibiotic-susceptibility")
        self.assertIn("in the laboratory", note["explanation"])
        self.assertIn("does not guarantee", note["explanation"])
        self.assertNotIn("take flucloxacillin", note["explanation"].lower())
        self.assertEqual(term_explanations("You may be susceptible to falls."), [])
        self.assertEqual(term_explanations("Culture and music events are planned."), [])
        self.assertEqual(language_issues("The antibiotic susceptibility test showed the medicine stopped the growth of bacteria."), [])

    def test_laboratory_explanations_do_not_add_a_kidney_or_wound_diagnosis(self):
        renal = term_explanations("Estimated glomerular filtration rate was 88.")[0]["explanation"]
        tissue = term_explanations("No soft-tissue defect was identified.")[0]["explanation"]
        for text in (renal, tissue):
            self.assertNotIn("normal", text.lower())
            self.assertNotIn("kidney disease", text.lower())
            self.assertNotIn("you have", text.lower())
        self.assertNotIn("removed", tissue.lower())
        self.assertEqual(language_issues("eGFR estimates how well your kidneys filter waste."), [])

    def test_explained_anaesthesia_and_wound_terms_are_not_flagged_again(self):
        cases = (
            "Anaesthesia means using medicine to prevent pain during surgery.",
            "Plantar means the bottom of your foot.",
            "Granulation means new healing tissue growing in a wound.",
            "Haemodynamic refers to blood circulation.",
            "Diabetic ketoacidosis allows ketones to build up in the blood.",
        )
        for text in cases:
            with self.subTest(text=text):
                self.assertEqual(language_issues(text), [])

    def test_context_and_word_boundaries_prevent_unrelated_replacements(self):
        self.assertEqual(plain_terms("osteomyelitis_reference and post-osteomyelitis review"), "osteomyelitis_reference and post-osteomyelitis review")
        self.assertEqual(term_explanations("Basal cell skin changes."), [])
        self.assertEqual(plain_terms("A medicine named Erythema-Plus was mentioned."), "A medicine named Erythema-Plus was mentioned.")

    def test_catalog_version_and_sources_are_maintainable(self):
        path = Path(__file__).resolve().parents[1] / "data" / "knowledge" / "patient-language-v1.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["version"], LANGUAGE_VERSION)
        sources = {item["sourceId"] for item in data["sources"]}
        self.assertEqual(len(sources), len(data["sources"]))
        identities = {item["termId"] for item in data["terms"]}
        self.assertEqual(len(identities), len(data["terms"]))
        self.assertTrue(all(item["sourceId"] in sources for item in data["terms"]))
        self.assertTrue(all(item["evidenceExcerpts"] for item in data["sources"]))


if __name__ == "__main__":
    unittest.main()
