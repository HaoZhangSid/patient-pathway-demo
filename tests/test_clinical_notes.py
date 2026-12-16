"""Clinical Notes 结构化分节、按结果起的步骤名和确诊概述（2026-12-10 按 Figma influenza-more details）。"""
import json
import unittest

from pathway_generator.appointment_phrases import fixed_translation
from pathway_generator.clinical_notes import note_sections
from pathway_generator.patient_copy import patient_voice
from pathway_generator.step_names import care_summary, step_identity


def measurement(key, name, value):
    return {"fact_id": f"m-{key}", "fact_type": "measurement", "activity_name": name, "concept_keys": [key],
            "status": "reported", "details": [{"name": name, "value": value}]}


ORDER = {"fact_id": "order", "fact_type": "order", "status": "ordered",
         "concept_keys": ["pcr", "influenza_a", "influenza_b", "sars_cov_2"]}
SAMPLE = {"fact_id": "sample", "fact_type": "procedure", "status": "performed", "performed_start": "2026-02-04T09:47:00+02:00",
          "details": [{"name": "Specimen type", "value": "Nasopharyngeal secretion"}]}
REPORT = {"issued": "2026-02-04T11:58:00+02:00", "panel": "respiratory_virus_pcr_panel", "reportId": "r1", "specimen": "nasopharyngeal_secretion",
          "status": "final", "results": [{"code": "influenza_a_rna", "value": "detected"}, {"code": "influenza_b_rna", "value": "not_detected"}]}
DOCTOR = "General practitioner"


class ClinicalNotesTest(unittest.TestCase):
    def test_measurements_table_uses_structured_values_in_design_order(self):
        facts = [measurement("pulse", "Pulse", "92/min"), measurement("temperature", "Temperature", "37.8 C"),
                 measurement("temperature", "Maximum home temperature", "39.1 C")]
        sections = note_sections({"kind": "assessment"}, facts)
        table = next(section for section in sections if section["key"] == "measurements")
        self.assertEqual([(row["label"], row["value"]) for row in table["rows"]],
                         [("Temperature at the clinic", "37.8 °C"), ("Pulse", "92 /min")])
        self.assertEqual(fixed_translation("Temperature at the clinic", "zh"), "就诊时体温")

    def test_tests_ordered_lists_targets_with_explanation_and_diagram(self):
        section = next(item for item in note_sections({"kind": "assessment"}, [ORDER]) if item["key"] == "tests_ordered")
        self.assertEqual(section["items"], ["Influenza A", "Influenza B", "COVID-19 (SARS-CoV-2)"])
        self.assertTrue(section["image"]["url"].endswith(".svg"))

    def test_sample_step_has_tested_for_why_and_sample_information(self):
        sections = note_sections({"kind": "procedure"}, [ORDER, SAMPLE])
        self.assertEqual([item["key"] for item in sections], ["sample_tested_for", "why_test", "sample_information"])
        rows = {row["label"]: row["value"] for row in sections[-1]["rows"]}
        self.assertEqual(rows, {"Sample type": "Nasopharyngeal secretion", "Collection date": "4 February 2026",
                                "Collection time": "09:47", "Test": "Respiratory virus PCR"})

    def test_result_rows_carry_detected_tone(self):
        fact = {"fact_id": "report", "fact_type": "procedure", "details": [{"name": "diagnostic Report", "value": json.dumps(REPORT)}]}
        section = note_sections({"kind": "result"}, [fact])[0]
        self.assertEqual([(row["label"], row["value"], row["tone"]) for row in section["rows"]],
                         [("Influenza A", "Detected", "positive"), ("Influenza B", "Not detected", "neutral")])

    def test_unknown_report_codes_are_not_tabled(self):
        report = {**REPORT, "results": [{"code": "unknown_rna", "value": "detected"}]}
        fact = {"fact_id": "report", "fact_type": "procedure", "details": [{"name": "diagnostic Report", "value": json.dumps(report)}]}
        self.assertEqual(note_sections({"kind": "result"}, [fact]), [])

    def test_treatment_decisions_need_explicit_negated_orders(self):
        facts = [{"fact_id": "home", "fact_type": "care_transition", "concept_keys": ["home_care"]},
                 {"fact_id": "av", "fact_type": "order", "is_negated": True, "concept_keys": ["antiviral"]},
                 {"fact_id": "ab", "fact_type": "order", "is_negated": False, "concept_keys": ["antibiotic"]}]
        section = note_sections({"kind": "contact"}, facts)[0]
        self.assertEqual([(row["text"], row["tone"]) for row in section["rows"]],
                         [("Home care: you can recover at home", "yes"), ("No antiviral medicine prescribed", "no")])


class StepNamesByResultTest(unittest.TestCase):
    def test_pcr_names_and_confirmed_diagnosis(self):
        result = {"fact_id": "r", "fact_type": "result", "author_role": DOCTOR, "concept_keys": ["influenza_a", "pcr"],
                  "text": "The laboratory PCR detected influenza A RNA. The result confirms influenza A for this episode."}
        key, title = step_identity({"kind": "contact"}, [result], first_step=False, arrangements={})
        self.assertEqual((key, title), ("doctor_reviewed_result", "Doctor confirms influenza A"))
        unconfirmed = {**result, "text": "The laboratory PCR detected influenza A RNA."}
        self.assertEqual(step_identity({"kind": "contact"}, [unconfirmed], first_step=False, arrangements={})[1],
                         "Doctor reviewed your test result")
        self.assertEqual(step_identity({"kind": "result"}, [ORDER], first_step=False, arrangements={})[1], "PCR test results")

    def test_care_summary_needs_confirmation_and_home_care(self):
        result = {"fact_id": "r", "fact_type": "result", "author_role": DOCTOR, "concept_keys": ["influenza_a"],
                  "text": "The result confirms influenza A for this episode."}
        home = {"fact_id": "h", "fact_type": "care_transition", "concept_keys": ["home_care"]}
        sent = {"fact_id": "s", "fact_type": "communication", "status": "completed", "concept_keys": ["patient_message"]}
        self.assertIsNone(care_summary([result]))
        self.assertEqual(care_summary([result, home]), "The doctor confirmed influenza A and recommended home care.")
        summary = care_summary([result, home, sent])
        self.assertTrue(summary.endswith("sent to you in a secure message."))
        self.assertEqual(fixed_translation(summary, "zh"), "医生确诊了甲型流感，建议居家护理。检测结果和护理说明已通过安全消息发给您。")

    def test_fixed_names_keep_pcr(self):
        self.assertEqual(patient_voice("PCR test results"), "PCR test results")


if __name__ == "__main__":
    unittest.main()
