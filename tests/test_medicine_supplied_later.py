"""后来的书面说明以明确来源关系替代“未写药名剂量”的那句用药说明时，不再提示缺药名剂量。"""
import unittest

from pathway_generator.patient_organization import _medicine_supplied_later

FACT = {"fact_id": "home-care", "source_key": "doc-005", "source_revision": "original",
        "source_identity": ["system-a", "local-1", "SRC-005"],
        "text": "Rest, drink fluids, and use symptom-relief medicine only as discussed with the clinician. No specific product or dose is recorded.",
        "evidence_quotes": []}


def documents(**link_overrides):
    link = {"relation": "replaces-instruction", "targetSystemId": "system-a", "targetSourcePatientId": "local-1",
            "targetRecordId": "SRC-005", "revisionId": "original",
            "targetText": "use symptom-relief medicine only as discussed with the clinician",
            "replacementQuote": "Paracetamol 500 mg tablets: take one tablet only if needed."}
    link.update(link_overrides)
    return {"clarification": {"links": [link]}}


class MedicineSuppliedLaterTests(unittest.TestCase):
    def test_exact_replacement_link_closes_the_missing_medicine_gap(self):
        self.assertTrue(_medicine_supplied_later(FACT, documents()))

    def test_other_record_revision_or_sentence_does_not_close_it(self):
        self.assertFalse(_medicine_supplied_later(FACT, documents(targetRecordId="SRC-999")))
        self.assertFalse(_medicine_supplied_later(FACT, documents(revisionId="amended")))
        self.assertFalse(_medicine_supplied_later(FACT, documents(targetText="take antibiotics")))
        self.assertFalse(_medicine_supplied_later(FACT, documents(relation="corroborates-same-arrangement")))
        self.assertFalse(_medicine_supplied_later(FACT, None))


if __name__ == "__main__":
    unittest.main()
