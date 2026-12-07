"""检查结果的“状态加句式”：只读结构化检验报告，逐项检出与否用固定句式，中文用固定译文。"""
import json
import unittest

from pathway_generator.appointment_phrases import fixed_translation
from pathway_generator.patient_content import apply_result_phrases
from pathway_generator.plain_language import plain_terms
from pathway_generator.presentation import _structured_result_lines
from pathway_generator.result_phrases import phrase_lines, report_state, restates_result

REPORT = {
    "reportId": "rx-pcr", "status": "final", "panel": "respiratory_virus_pcr_panel",
    "specimen": "nasopharyngeal_secretion", "issued": "2026-02-04T11:58:00+02:00",
    "results": [
        {"code": "influenza_a_rna", "value": "detected"},
        {"code": "influenza_b_rna", "value": "not_detected"},
        {"code": "sars_cov_2_rna", "value": "not_detected"},
    ],
}


def view_with(report=REPORT):
    details = [{"name": "diagnostic Report", "value": json.dumps(report), "evidence_quote": json.dumps(report)}]
    facts = [
        {"fact_id": "f-a", "source_key": "doc-lab", "fact_type": "result", "details": details,
         "text": "Influenza A RNA detected."},
        {"fact_id": "f-b", "source_key": "doc-lab", "fact_type": "result", "details": [],
         "text": "Influenza B RNA and SARS-CoV-2 RNA not detected."},
        {"fact_id": "f-next", "source_key": "doc-lab", "fact_type": "instruction", "details": []},
    ]
    return {"tracks": [{"activities": [{"id": "act", "facts": facts}]}]}


def result_event():
    return {
        "kind": "result", "title": "Respiratory virus test", "source_keys": ["doc-lab"],
        "fact_ids": ["f-a", "f-b", "f-next"],
        "summary": {"text": "A swab test from your nose and throat found the influenza A virus.", "fact_ids": ["f-a"]},
        "claims": [
            {"text": "The test found signs of the influenza A virus.", "fact_ids": ["f-a"]},
            {"text": "It did not find influenza B or the virus that causes COVID-19.", "fact_ids": ["f-b"]},
        ],
        "actions": [{"text": "The doctor will tell you what happens next.", "fact_ids": ["f-next"]}],
        "detail_sections": [],
    }


class ResultPhraseTests(unittest.TestCase):
    def test_each_result_uses_fixed_sentences_and_translations(self):
        lines = phrase_lines(report_state(REPORT))
        self.assertEqual(lines["results"], ["Influenza A virus: found.", "Influenza B virus: not found.",
                                            "COVID-19 virus: not found."])
        self.assertEqual(lines["summary"], ["Respiratory virus test: Influenza A virus found."])
        self.assertEqual(lines["report"], ["Respiratory virus test on a sample from the back of the nose. "
                                           "Report status: final."])
        self.assertEqual(fixed_translation("Influenza A virus: found. COVID-19 virus: not found.", "zh"),
                         "甲型流感病毒：检出。新冠病毒：未检出。")
        none = phrase_lines(report_state({**REPORT, "results": [{"code": "influenza_a_rna", "value": "not_detected"}]}))
        self.assertEqual(none["summary"], ["Respiratory virus test: none of the tested viruses were found."])

    def test_unknown_values_and_withdrawn_reports_keep_existing_display(self):
        self.assertIsNone(report_state({**REPORT, "status": "entered-in-error"}))
        self.assertIsNone(report_state({**REPORT, "results": [{"code": "hiv_rna", "value": "detected"}]}))
        self.assertIsNone(report_state({**REPORT, "results": [{"code": "influenza_a_rna", "value": "equivocal"}]}))
        self.assertIsNone(report_state({**REPORT, "specimen": "throat_swab"}))

    def test_result_step_restatements_are_replaced(self):
        event = result_event()
        apply_result_phrases([event], view_with())
        self.assertEqual([item["text"] for item in event["claims"]], [
            "Influenza A virus: found.", "Influenza B virus: not found.", "COVID-19 virus: not found.",
            "Respiratory virus test on a sample from the back of the nose. Report status: final."])
        self.assertEqual(event["summary"]["text"], "Respiratory virus test: Influenza A virus found.")
        self.assertEqual([item["text"] for item in event["actions"]], ["The doctor will tell you what happens next."])

    def test_report_card_lines_come_from_structured_report(self):
        activities = view_with()["tracks"][0]["activities"]
        self.assertEqual(_structured_result_lines(activities, ["doc-lab"])["results"][0], "Influenza A virus: found.")
        self.assertIsNone(_structured_result_lines(activities, ["doc-other"]))

    def test_restatement_detection(self):
        state = report_state(REPORT)
        self.assertTrue(restates_result("Influenza A was detected.", state))
        self.assertTrue(restates_result("No COVID-19 virus was found.", state))
        self.assertFalse(restates_result("Influenza can cause fever for several days.", state))

    def test_covid_virus_has_one_name(self):
        self.assertEqual(plain_terms("It did not find the virus that causes COVID-19."),
                         "It did not find the COVID-19 virus.")


if __name__ == "__main__":
    unittest.main()
