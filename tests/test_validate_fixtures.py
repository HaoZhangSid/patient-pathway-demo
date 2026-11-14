import copy
import contextlib
import io
import json
import unittest
from datetime import datetime
from pathlib import Path

from scripts.validate_fixtures import main, validate_coverage_ledger, validate_fixture


ROOT = Path(__file__).resolve().parents[1]
CASE_PATH = ROOT / "data" / "synthetic" / "case-a-influenza-v0.1.json"
FIXTURE_DIR = ROOT / "data" / "synthetic"
REGRESSION_CASE_PATH = ROOT / "data" / "archive" / "synthetic" / "case-a-pneumonia-v0.1.json"


class FixtureValidatorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # These mutation tests exercise older CAP edge cases (including its
        # intentionally unknown antibiotic period). Active-case checks below
        # always load and validate the two current cases independently.
        cls.case = json.loads(REGRESSION_CASE_PATH.read_text(encoding="utf-8"))

    def test_current_case_passes_with_documented_warnings(self):
        case = json.loads(CASE_PATH.read_text(encoding="utf-8"))
        errors, warnings = validate_fixture(case, str(CASE_PATH))
        errors.extend(validate_coverage_ledger(case, CASE_PATH))

        self.assertEqual(errors, [])
        self.assertGreater(len(warnings), 0)

    def test_all_scenario_fixtures_pass(self):
        fixture_paths = sorted(FIXTURE_DIR.glob("case-*.json"))

        self.assertEqual(len(fixture_paths), 2)
        for path in fixture_paths:
            with self.subTest(fixture=path.name):
                data = json.loads(path.read_text(encoding="utf-8"))
                errors, _ = validate_fixture(data, str(path))
                errors.extend(validate_coverage_ledger(data, path))
                self.assertEqual(errors, [])

    def test_cli_does_not_present_open_clinical_issues_as_case_acceptance(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            exit_code = main([str(REGRESSION_CASE_PATH)])
        self.assertEqual(exit_code, 0, "Exit code continues to describe structure, not clinical acceptance")
        self.assertIn("STRUCTURE PASS", output.getvalue())
        self.assertIn("BLOCKER", output.getvalue())
        self.assertIn("CASE ACCEPTANCE: BLOCKED", output.getvalue())
        self.assertIn("AI-reviewed draft", output.getvalue())
        self.assertNotRegex(output.getvalue(), r"(?m)^PASS |^  WARN ")

    def test_case_text_and_display_language_is_english(self):
        for path in sorted(FIXTURE_DIR.glob("case-*.json")):
            with self.subTest(fixture=path.name):
                data = json.loads(path.read_text(encoding="utf-8"))
                pathway = data["expectedPathway"]
                self.assertEqual(data["pathwayTemplate"]["language"], "en")
                self.assertEqual(pathway["patientFacingTextLanguage"], "en")
                self.assertTrue(all(source["language"] == "en" for source in data["sourceRecords"]))
                self.assertTrue(all(text["language"] == "en" for text in pathway["patientFacingTexts"]))
                self.assertTrue(all(reference["language"] == "en" for reference in pathway["knowledgeReferences"]))
                for source in data["sourceRecords"]:
                    medication_request = source.get("medicationRequest", {})
                    frequency_text = medication_request.get("frequencyText")
                    if frequency_text:
                        self.assertNotRegex(
                            frequency_text.casefold(),
                            r"\b(?:kertaa|vuorokaudessa)\b",
                            msg=f"{path.name}:{source['id']} has non-English medication frequency text",
                        )
                clinical_sources = {
                    source["sourceId"]: source.get("language", "en")
                    for source in data["clinicalSources"]
                }
                self.assertTrue(all(source["displayLanguage"] == "en" for source in data["clinicalSources"]))
                self.assertTrue(all(source["publisherDisplay"] for source in data["clinicalSources"]))
                self.assertTrue(all(reference["displayLanguage"] == "en" for reference in pathway["knowledgeReferences"]))
                self.assertTrue(all(
                    reference["sourceLanguage"] == clinical_sources[reference["sourceId"]]
                    for reference in pathway["knowledgeReferences"]
                ))

    def test_encounters_are_in_chronological_order(self):
        for path in sorted(FIXTURE_DIR.glob("case-*.json")):
            with self.subTest(fixture=path.name):
                data = json.loads(path.read_text(encoding="utf-8"))
                starts = [encounter.get("start", (encounter.get("period") or {}).get("start")) for encounter in data["encounters"]]
                self.assertTrue(all(isinstance(start, str) and start for start in starts))
                # Date-only care is not assumed to start at midnight.
                days = [value[:10] for value in starts]
                instants = [datetime.fromisoformat(value) for value in starts if "T" in value]
                self.assertEqual(days, sorted(days))
                self.assertEqual(instants, sorted(instants))

    def test_saved_versions_match_review_events_for_active_cases(self):
        for path in sorted(FIXTURE_DIR.glob("case-*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            pathway = data["expectedPathway"]
            event_to_version = {
                outcome["eventId"]: outcome["resultingPathwayVersionId"]
                for outcome in data["expectedDemoReviewOutcomes"]
            }
            versions = {version["versionId"]: version for version in pathway["savedVersions"]}
            self.assertEqual(len(event_to_version), len(data["inputEvents"]), path.name)
            for event_id, version_id in event_to_version.items():
                self.assertEqual(versions[version_id]["basedOnEventId"], event_id, path.name)

    def test_boundary_scenarios_keep_unknowns_and_outcomes_explicit(self):
        influenza = json.loads((FIXTURE_DIR / "case-a-influenza-v0.1.json").read_text(encoding="utf-8"))
        diabetes = json.loads((FIXTURE_DIR / "case-b-type1-diabetes-foot-debridement-v0.1.json").read_text(encoding="utf-8"))

        self.assertEqual(influenza["conditionEpisode"]["finalStatus"], "resolved")
        self.assertTrue(any("Influenza A RNA: Detected." in source["content"] for source in influenza["sourceRecords"]))
        self.assertIn("no antiviral medicine is prescribed", " ".join(
            source["content"] for source in influenza["sourceRecords"]
        ).casefold())
        self.assertEqual(diabetes["conditionEpisode"]["finalStatus"], "active")
        self.assertEqual(diabetes["conditionEpisode"]["episodeType"], "continuing_condition")
        foot_episodes = diabetes.get("relatedConditionEpisodes", [])
        self.assertTrue(foot_episodes)
        self.assertEqual(foot_episodes[0]["finalStatus"], "resolved")
        self.assertTrue(any("debridement" in source["content"].casefold() for source in diabetes["sourceRecords"]))

    def test_changed_source_text_fails_hash_check(self):
        case = copy.deepcopy(self.case)
        case["sourceRecords"][0]["content"] += " added text"

        errors, _ = validate_fixture(case, "changed-content")

        self.assertTrue(any("contentHash does not match" in error for error in errors))

    def test_dangling_pathway_reference_fails(self):
        case = copy.deepcopy(self.case)
        case["expectedPathway"]["nodes"][0]["referenceRefs"][0] = "Observation/missing-001"

        errors, _ = validate_fixture(case, "dangling-reference")

        self.assertTrue(any("references missing Observation/missing-001" in error for error in errors))

    def test_candidate_evidence_must_come_from_its_input_event(self):
        case = copy.deepcopy(self.case)
        assertion = case["inputEvents"][0]["candidateAssertions"][0]
        assertion["sourceDocumentIds"] = [case["sourceRecords"][-1]["id"]]

        errors, _ = validate_fixture(case, "candidate-source-not-in-event")

        self.assertTrue(any("is not listed by inputEvents[cap-run-001]" in error for error in errors))

    def test_unexplained_missing_actual_period_fails(self):
        case = copy.deepcopy(self.case)
        node = next(
            node for node in case["expectedPathway"]["nodes"]
            if node["templateStepId"] == "outpatient-antimicrobial-course"
        )
        node.pop("actualPeriodStatus")

        errors, _ = validate_fixture(case, "missing-actual-period-reason")

        self.assertTrue(any("without an actual period or explanation" in error for error in errors))

    def test_timestamp_without_offset_fails(self):
        case = copy.deepcopy(self.case)
        source = case["sourceRecords"][0]
        source["authoredAt"] = source["authoredAt"][:-6]

        errors, _ = validate_fixture(case, "missing-timezone")

        self.assertTrue(any("missing its UTC offset" in error for error in errors))

    def test_input_event_cannot_precede_source_receipt(self):
        case = copy.deepcopy(self.case)
        case["inputEvents"][0]["receivedAt"] = "2025-02-10T08:50:00+02:00"

        errors, _ = validate_fixture(case, "event-before-source-receipt")

        self.assertTrue(any("is earlier than source" in error for error in errors))

    def test_pathway_node_cannot_complete_before_actual_period(self):
        case = copy.deepcopy(self.case)
        event = next(event for event in case["inputEvents"] if event["eventId"] == "cap-run-004")
        event["receivedAt"] = "2025-02-12T10:29:00+02:00"

        errors, _ = validate_fixture(case, "pathway-completed-before-actual-end")

        self.assertTrue(any("marked completed before its actual period ends" in error for error in errors))

    def test_expected_pathway_deltas_are_kept_out_of_generator_inputs(self):
        self.assertTrue(all("expectedPathwayDelta" not in event for event in self.case["inputEvents"]))
        self.assertTrue(all("expectedPathwayDelta" in outcome for outcome in self.case["expectedDemoReviewOutcomes"]))

        case = copy.deepcopy(self.case)
        case["inputEvents"][0]["expectedPathwayDelta"] = {}
        errors, _ = validate_fixture(case, "answer-leaked-into-input")

        self.assertTrue(any("must not contain expectedPathwayDelta" in error for error in errors))

    def test_malformed_nested_fields_report_errors_instead_of_crashing(self):
        case = copy.deepcopy(self.case)
        case["inputEvents"][0]["sourceRecordIds"] = None
        case["expectedPathway"]["nodeIds"] = None
        case["expectedPathway"]["reviewedBy"] = None
        case["workflowReviewTrail"][0] = None
        case["expectedDemoReviewOutcomes"][0] = None
        case["knownDataQualityIssues"][0] = None
        case["sourceRecords"][0]["content"] = None

        errors, _ = validate_fixture(case, "malformed-nested-fields")

        self.assertTrue(any("inputEvents[cap-run-001].sourceRecordIds must be an array" in error for error in errors))
        self.assertTrue(any("expectedPathway.nodeIds must be an array" in error for error in errors))
        self.assertTrue(any("expectedPathway.reviewedBy must be an object" in error for error in errors))
        self.assertTrue(any("workflowReviewTrail[0] must be an object" in error for error in errors))
        self.assertTrue(any("expectedDemoReviewOutcomes[0] must be an object" in error for error in errors))
        self.assertTrue(any("knownDataQualityIssues[0] must be an object" in error for error in errors))

    def test_expected_outcomes_have_a_required_array_type(self):
        case = copy.deepcopy(self.case)
        case["expectedDemoReviewOutcomes"] = "not-an-array"

        errors, _ = validate_fixture(case, "invalid-expected-outcomes")

        self.assertTrue(any("expectedDemoReviewOutcomes must be an array" in error for error in errors))

    def test_every_input_event_needs_one_expected_outcome(self):
        case = copy.deepcopy(self.case)
        case["expectedDemoReviewOutcomes"].pop()

        errors, _ = validate_fixture(case, "missing-expected-outcome")

        self.assertTrue(any("exactly one outcome per input event" in error for error in errors))

    def test_demo_review_marker_must_not_claim_clinical_validation(self):
        case = copy.deepcopy(self.case)
        case["demoReviewOutcomesAreNotClinicalValidation"] = False

        errors, _ = validate_fixture(case, "misleading-review-marker")

        self.assertTrue(any("must be true" in error for error in errors))

    def test_malformed_data_quality_status_is_an_error_not_a_warning(self):
        case = copy.deepcopy(self.case)
        case["knownDataQualityIssues"][0]["status"] = []

        errors, _ = validate_fixture(case, "invalid-data-quality-status")

        self.assertTrue(any("knownDataQualityIssues[0].status must be a non-empty string" in error for error in errors))


if __name__ == "__main__":
    unittest.main()
