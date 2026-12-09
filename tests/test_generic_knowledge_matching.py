from copy import deepcopy
import unittest

from pathway_generator.knowledge_matching import (
    activity_concepts, knowledge_signature, match_explanations,
    match_legacy_knowledge, match_explanations_by_audience,
)
from knowledge_samples import library_with_samples


def matter(name="Knee ultrasound", kind="test", fact_type="order", **fact_fields):
    fact = {"activity_name": name, "activity_type": kind,
            "fact_type": fact_type, "status": "ordered",
            "text": "The recorded matter.", "is_negated": False,
            "is_historical": False, **fact_fields}
    return {"id": "matter-1", "title": name, "activity_type": kind,
            "status": fact["status"], "facts": [fact]}


class GenericKnowledgeMatchingTests(unittest.TestCase):
    def setUp(self):
        self.library = library_with_samples()

    def test_new_concept_is_supported_by_data_without_a_python_branch(self):
        entry = {"explanationId": "new-knee-ultrasound", "conceptKeys": ["knee_ultrasound"],
                 "supportedEventTypes": ["test"], "audiences": ["patient"], "status": "active"}
        library = {"language": "en", "entries": [entry]}
        activity = matter(concept_keys=["knee-ultrasound"])
        before = deepcopy(activity)
        self.assertEqual(match_explanations(activity, library), ["new-knee-ultrasound"])
        self.assertEqual(activity, before)

    def test_maintained_alias_handles_old_extractions_without_concept_keys(self):
        self.assertIn("sample-mri", match_explanations(matter("Knee MRI"), self.library))
        self.assertIn("mri", activity_concepts(matter("Knee magnetic resonance imaging"), self.library))

    def test_specific_video_does_not_match_every_test_or_generic_imaging(self):
        for activity in [matter(), matter("Chest X-ray", concept_keys=["imaging"]),
                         matter("MRI device management", kind="care", fact_type="instruction")]:
            with self.subTest(activity=activity):
                self.assertNotIn("sample-mri", match_explanations(activity, self.library))

    def test_details_and_other_matter_mentions_are_not_matching_vocabulary(self):
        activity = matter("Nurse appointment")
        activity["facts"][0].update(text="A previous MRI was reviewed; type 1 diabetes also recorded.",
                                     details=[{"name": "other appointment", "value": "MRI"}])
        self.assertEqual(match_explanations(activity, self.library), [])

    def test_unknown_matter_returns_no_generated_explanation(self):
        self.assertEqual(match_explanations(matter("A new unfamiliar test"), self.library), [])

    def test_diagnosis_introduction_keeps_uncertainty_and_excludes_refuted_items(self):
        suspected = matter("Influenza A", kind="diagnosis", fact_type="diagnosis", status="suspected")
        self.assertIn("explanation-influenza", match_explanations(suspected, self.library))
        for fields in [dict(is_negated=True), dict(status="refuted"), dict(is_historical=True)]:
            activity = matter("Influenza A", kind="diagnosis", fact_type="diagnosis", **fields)
            self.assertNotIn("explanation-influenza", match_explanations(activity, self.library))

    def test_influenza_like_symptoms_are_not_relabelled_as_influenza(self):
        activity = matter("Influenza-like illness", kind="diagnosis", fact_type="diagnosis", status="suspected")
        self.assertNotIn("explanation-influenza", match_explanations(activity, self.library))

    def test_negative_laboratory_result_still_has_general_report_information(self):
        activity = matter("Influenza A RNA PCR", fact_type="result", status="final", is_negated=True)
        self.assertIn("explanation-lab-result", match_explanations(activity, self.library))
        self.assertNotIn("explanation-influenza", match_explanations(activity, self.library))

    def test_imaging_report_does_not_gain_laboratory_specific_information(self):
        activity = matter("MRI report", fact_type="result", status="final", concept_keys=["mri", "test_result"])
        self.assertEqual(match_explanations(activity, self.library), ["sample-mri"])

    def test_wound_education_requires_recorded_diabetes_context(self):
        activity = matter("Plantar foot abscess", kind="diagnosis", fact_type="diagnosis", status="confirmed")
        self.assertNotIn("sample-foot-wound", match_explanations(activity, self.library))
        activity["context_concept_keys"] = ["type1_diabetes"]
        self.assertIn("sample-foot-wound", match_explanations(activity, self.library))

    def test_patient_and_caregiver_content_are_selected_separately(self):
        activity = matter("Wound dressing care", kind="care", fact_type="instruction", status="active")
        self.assertNotIn("sample-caregiver-wound-dressing", match_explanations(activity, self.library))
        self.assertIn("sample-caregiver-wound-dressing", match_explanations(activity, self.library, "caregiver"))
        self.assertEqual(match_explanations(activity, self.library, "unknown-audience"), [])

    def test_all_audiences_keep_independent_fixed_content(self):
        activity = matter("Wound dressing care", kind="care", fact_type="instruction", status="active")
        before = deepcopy((activity, self.library))
        selected = match_explanations_by_audience(activity, self.library)
        self.assertEqual(set(selected), {"patient", "caregiver", "professional"})
        self.assertEqual(selected["patient"], match_explanations(activity, self.library))
        self.assertNotIn("sample-caregiver-wound-dressing", selected["patient"])
        for audience in ("caregiver", "professional"):
            self.assertIn("sample-caregiver-wound-dressing", selected[audience])
        self.assertEqual((activity, self.library), before)

    def test_entry_audience_does_not_substitute_another_audiences_blocks(self):
        entry = {"explanationId": "topic", "audiences": ["patient", "professional"],
                 "conceptKeys": ["knee_ultrasound"], "body": "A patient-only short explanation.",
                 "contentBlocks": [{"type": "text", "text": "Patient explanation.", "audiences": ["patient"]}]}
        activity = matter(concept_keys=["knee_ultrasound"])
        library = {"entries": [entry]}
        self.assertEqual(match_explanations(activity, library), ["topic"])
        self.assertEqual(match_explanations(activity, library, "professional"), [])
        entry["contentBlocks"].append({"type": "document", "url": "https://example.org/reference",
                                        "audiences": ["professional"]})
        self.assertEqual(match_explanations(activity, library, "professional"), ["topic"])

    def test_retired_language_mismatch_and_individual_advice_are_not_published(self):
        base = {"explanationId": "new-knee-ultrasound", "conceptKeys": ["knee_ultrasound"],
                "supportedEventTypes": ["test"], "audiences": ["patient"]}
        activity = matter(concept_keys=["knee_ultrasound"])
        for replacement in [dict(status="retired"), dict(language="fi"), dict(patientSpecificAdvice=True)]:
            library = {"language": "en", "entries": [{**base, **replacement}]}
            self.assertEqual(match_explanations(activity, library), [])

    def test_generic_event_requires_explicit_configuration(self):
        entry = {"explanationId": "general-result", "conceptKeys": [], "supportedEventTypes": ["test_result"]}
        library = {"entries": [entry]}
        activity = matter("Unfamiliar test report", fact_type="result", status="final")
        self.assertEqual(match_explanations(activity, library), [])
        entry["matching"] = {"genericEvent": True}
        self.assertEqual(match_explanations(activity, library), ["general-result"])

    def test_matching_order_and_limit_are_maintained_data(self):
        entries = [{"explanationId": identifier, "conceptKeys": ["knee_ultrasound"],
                    "matching": {"priority": priority}}
                   for identifier, priority in [("last", 30), ("first", 10), ("middle", 20)]]
        library = {"entries": entries, "matchingPolicy": {"maxMatchesPerActivity": 2}}
        self.assertEqual(match_explanations(matter(concept_keys=["knee_ultrasound"]), library), ["first", "middle"])

    def test_invalid_pattern_fails_closed(self):
        entry = {"explanationId": "bad-pattern", "matching": {"namePatterns": ["("]}}
        self.assertEqual(match_explanations(matter(), {"entries": [entry]}), [])

    def test_legacy_links_keep_contextual_one_link_routing(self):
        import json
        from pathlib import Path
        catalog = json.loads((Path(__file__).resolve().parents[1] / "data/knowledge/catalog-v0.2.json").read_text(encoding="utf-8"))
        entries = {entry["knowledgeId"]: entry for entry in catalog["entries"]}
        activity = matter("Blood sample")
        activity.update(track_id="respiratory", phase="investigation")
        self.assertEqual(match_legacy_knowledge(activity, entries, {"current_flu": True}), ["knowledge-flu-testing-fi"])
        self.assertEqual(match_legacy_knowledge(activity, entries, {"current_flu": False}), [])
        activity["track_id"] = "diabetes"
        # 糖尿病链接已删除，换了照护线也不会借用流感链接。
        self.assertEqual(match_legacy_knowledge(activity, entries, {"known_diabetes": True, "current_flu": True}), [])

    def test_sample_collection_recorded_as_procedure_gets_the_sample_explanation(self):
        activity = matter("Nasopharyngeal specimen collection", kind="procedure",
                          fact_type="procedure", status="performed")
        self.assertIn("explanation-nose-sample", match_explanations(activity, self.library))
        unrelated = matter("Wound cleaning", kind="procedure", fact_type="procedure", status="performed")
        self.assertNotIn("explanation-nose-sample", match_explanations(unrelated, self.library))

    def test_waiting_for_results_explains_who_gives_the_result(self):
        activity = matter("Home pending test results", kind="care", fact_type="context", status="reported")
        self.assertIn("explanation-result-route", match_explanations(activity, self.library))
        recorded_absence = matter("Telephone contact for result review", kind="contact",
                                  fact_type="communication", status="reported", is_negated=True)
        self.assertNotIn("explanation-result-route", match_explanations(recorded_absence, self.library))

    def test_ordered_laboratory_test_explains_who_gives_the_result(self):
        ordered = matter("Influenza A, influenza B, and SARS-CoV-2 PCR panel", fact_type="order", status="ordered")
        self.assertIn("explanation-result-route", match_explanations(ordered, self.library))
        imaging = matter("Chest X-ray", fact_type="order", status="ordered")
        self.assertNotIn("explanation-result-route", match_explanations(imaging, self.library))

    def test_sample_collection_procedure_gets_testing_link_not_treatment_link(self):
        import json
        from pathlib import Path
        catalog = json.loads((Path(__file__).resolve().parents[1] / "data/knowledge/catalog-v0.2.json").read_text(encoding="utf-8"))
        entries = {entry["knowledgeId"]: entry for entry in catalog["entries"]}
        sampling = matter("Nasopharyngeal specimen collection", kind="procedure", fact_type="procedure")
        sampling.update(track_id="respiratory", phase="investigation")
        self.assertEqual(match_legacy_knowledge(sampling, entries, {"current_flu": True}), ["knowledge-flu-testing-fi"])
        treatment = matter("Inhaled bronchodilator", kind="procedure", fact_type="procedure")
        treatment.update(track_id="respiratory", phase="investigation")
        self.assertEqual(match_legacy_knowledge(treatment, entries, {"current_flu": True}), ["knowledge-flu-treatment-fi"])

    def test_signature_includes_both_maintained_catalogues(self):
        self.assertEqual(len(knowledge_signature()), 64)
        self.assertEqual(knowledge_signature(), knowledge_signature())


if __name__ == "__main__":
    unittest.main()
