"""患者文字规则必须对没见过的病例同样有效。

这里故意使用两个现有病例之外的病名、检查和器具：通用规则应当照样工作，
而不是只认得流感或糖尿病足那几句原话。
"""
import unittest

from pathway_generator.meaning_guard import polarity_conflicts
from pathway_generator.patient_content import brief_text
from pathway_generator.patient_copy import patient_text, patient_title, patient_voice, voice_display_tree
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


class SharedPatientVoiceTests(unittest.TestCase):
    """列表、通知、首页卡共用的患者口吻：同样的句子在哪里显示都一样。"""

    def test_internal_source_ids_are_never_shown(self):
        text = patient_voice("The nurse discussed the 2 March asthma review letter (source doc-ast-002-letter, revision original) with the patient.")
        self.assertEqual(text, "The nurse discussed the 2 March asthma review letter with you.")

    def test_clauses_about_what_the_record_says_are_removed(self):
        self.assertEqual(patient_voice("The source says inhaler technique was reviewed; it does not record a new prescription."),
                         "Inhaler technique was reviewed.")
        self.assertEqual(patient_voice("The scan showed no fracture. No scan time is stated in the note."),
                         "The scan showed no fracture.")
        self.assertEqual(patient_voice("The result was final when reviewed, but its original finalization time is not provided."),
                         "The result was final when reviewed.")

    def test_safety_note_about_an_unnamed_medicine_is_kept(self):
        text = "This record does not name a medicine or dose. Ask a nurse before using a medicine."
        self.assertEqual(patient_voice(text), text)

    def test_negative_results_survive_meta_clause_removal(self):
        source = "Streptococcus A antigen not detected; the source does not name the specific test."
        self.assertEqual(polarity_conflicts(source, patient_voice(source)), [])
        self.assertIn("not detected", patient_voice(source))

    def test_patient_possessives_only_change_when_the_clause_is_about_the_patient(self):
        self.assertEqual(patient_voice("Bring identification and her inhaler"), "Bring identification and your inhaler")
        self.assertEqual(patient_voice("The appointment was booked; the patient confirmed his preferred phone number."),
                         "The appointment was booked; you confirmed your preferred phone number.")
        # 句中还有别人时“her”可能指那个人，不改。
        self.assertEqual(patient_voice("The nurse told her daughter to bring her inhaler."),
                         "The nurse told her daughter to bring her inhaler.")
        self.assertEqual(patient_voice("Your doctor called her yesterday."), "Your doctor called her yesterday.")

    def test_voice_is_idempotent_and_leaves_titles_and_other_languages_alone(self):
        for text in ("Bring identification and her inhaler", "Walking boot fitting",
                     "The source says rest is advised; it does not record a sick note.", "请带上身份证。"):
            self.assertEqual(patient_voice(patient_voice(text)), patient_voice(text))
        self.assertEqual(patient_voice("Walking boot fitting"), "Walking boot fitting")
        self.assertEqual(patient_voice("请带上身份证。"), "请带上身份证。")

    def test_display_tree_changes_display_text_but_not_evidence(self):
        tree = {"patient_text": "The physician told the patient to rest.",
                "record_roles": {"f1": {"evidence_quotes": ["The physician told the patient to rest."]}},
                "preparation": ["Bring her inhaler"],
                "hospital_note": "Told the patient to rest."}
        voice_display_tree(tree)
        self.assertEqual(tree["patient_text"], "Your doctor told you to rest.")
        self.assertEqual(tree["preparation"], ["Bring your inhaler"])
        self.assertEqual(tree["record_roles"]["f1"]["evidence_quotes"], ["The physician told the patient to rest."])
        self.assertEqual(tree["hospital_note"], "Told the patient to rest.")

    def test_record_section_labels_are_dropped_before_a_full_sentence(self):
        self.assertEqual(patient_voice("Referral destination: The referral was accepted at the eye hospital."),
                         "The referral was accepted at the eye hospital.")
        self.assertEqual(patient_voice("The nurse booked the patient into the evening clinic."),
                         "The nurse booked you into the evening clinic.")
        # 标签后面不是完整句子时保留原样。
        self.assertEqual(patient_voice("Diagnosis: Asthma flare."), "Diagnosis: Asthma flare.")

    def test_unknowns_keep_their_meaning_in_plain_words(self):
        self.assertEqual(patient_voice("The responsible party is not stated, and the end time is not recorded."),
                         "Your records do not show who is responsible or the end time.")

    def test_patient_pronouns_change_only_when_no_one_else_is_mentioned(self):
        self.assertEqual(patient_voice("The clinic gave you a map and told her to check in at reception."),
                         "The clinic gave you a map and told you to check in at reception.")
        self.assertEqual(patient_voice("Seek urgent help if the sugar stays low or he cannot swallow."),
                         "Seek urgent help if the sugar stays low or you cannot swallow.")
        self.assertEqual(patient_voice("You and your daughter were told her to wait."),
                         "You and your daughter were told her to wait.")
        self.assertEqual(patient_voice("The nurse will call if he cannot attend."),
                         "The nurse will call if he cannot attend.")

    def test_record_metadata_and_internal_ids_are_not_shown(self):
        text = ("The eye drops were started. The source identifies the episode as episode-syn-eye-002. "
                "This note was authored on 3 May 2026 at 10:15+03:00.")
        self.assertEqual(patient_voice(text), "The eye drops were started.")
        self.assertEqual(patient_voice("Booking notice: the slot is cancelled. This does not record recovery."),
                         "The slot is cancelled.")
        # 医学数字仍受保护。
        self.assertEqual(patient_voice("Your HbA1c was 58 mmol/mol. This record was signed on 5 March."),
                         "Your HbA1c was 58 mmol/mol.")

    def test_offsets_hours_and_stacked_labels(self):
        self.assertEqual(patient_voice("The nurse wrote at 12:42 (UTC+02:00)."), "The nurse wrote at 12:42.")
        self.assertEqual(patient_voice("Weekdays 08:00-15:00; outside those hours use 116117."),
                         "Weekdays 08:00-15:00; outside those hours use 116117.")
        self.assertEqual(patient_voice("For urgent advice outside those hours use 116117."),
                         "For urgent advice outside opening hours use 116117.")
        self.assertEqual(patient_voice("Visit record: Reason for visit: The patient had a cough."), "You had a cough.")
        self.assertEqual(patient_voice("Diagnosis: Influenza A."), "Diagnosis: Influenza A.")

    def test_internal_markers_handover_titles_and_pronouns(self):
        self.assertEqual(patient_voice("Your potassium was 4.1 mmol/L [fact-1a2b3c4d5e6f]."), "Your potassium was 4.1 mmol/L.")
        self.assertEqual(patient_voice("Handover note: Document: Ward handover summary. Wound care: The nurses changed the dressing daily."),
                         "The nurses changed the dressing daily.")
        self.assertEqual(patient_voice("The clinic will phone you. If she has not heard by Friday, she is to call the clinic."),
                         "The clinic will phone you. If you have not heard by Friday, you are to call the clinic.")
        self.assertEqual(patient_voice("The nurse said she would phone you."), "The nurse said she would phone you.")
        self.assertEqual(patient_voice("Temperature was 38.4 C."), "Temperature was 38.4 °C.")

    def test_unattributed_pronouns_and_mid_sentence_patient(self):
        self.assertEqual(patient_voice("The clinic will contact her by 1 June."), "The clinic will contact you by 1 June.")
        self.assertEqual(patient_voice("Resume the plan when the patient is awake and eating."),
                         "Resume the plan when you are awake and eating.")

    def test_home_brief_keeps_whole_sentences(self):
        text = ("The nurse completed a follow-up call on 10 February. You reported that your fever resolved. "
                "Your energy is returning and a mild cough remains but is improving after several days of rest, "
                "and you can return to your usual activities when you feel well enough.")
        self.assertEqual(brief_text(text), "The nurse completed a follow-up call on 10 February. You reported that your fever resolved.")
        long_first = "A" * 200 + ". Second."
        self.assertEqual(brief_text(long_first), "A" * 200 + ".")


if __name__ == "__main__":
    unittest.main()
