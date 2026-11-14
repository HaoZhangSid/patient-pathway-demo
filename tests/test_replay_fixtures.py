import copy
import json
import unittest
from pathlib import Path

from scripts.replay_fixtures import build_generator_input, index_sources, replay_fixture


ROOT = Path(__file__).resolve().parents[1]
FIXTURE_DIR = ROOT / "data" / "synthetic"
ARCHIVE_DIR = ROOT / "data" / "archive" / "synthetic"


def load_case(name: str) -> dict:
    path = FIXTURE_DIR / name
    if not path.exists():
        path = ARCHIVE_DIR / name
    return json.loads(path.read_text(encoding="utf-8"))


class FixtureReplayTests(unittest.TestCase):
    def test_all_fixtures_replay_without_input_errors(self):
        paths = sorted(FIXTURE_DIR.glob("case-*.json"))

        self.assertEqual(len(paths), 2)
        for path in paths:
            with self.subTest(fixture=path.name):
                report = replay_fixture(load_case(path.name), str(path))
                self.assertEqual(report.errors, [])
                self.assertTrue(all(
                    event.input_key_set == sorted({
                        "dataOrigin",
                        "eventId",
                        "ingestionEventId",
                        "patientId",
                        "receivedAt",
                        "sourceRecordIds",
                    })
                    for event in report.events
                ))

    def test_expected_answers_are_only_comparison_data(self):
        case = load_case("case-a-pneumonia-v0.1.json")
        report = replay_fixture(case, "pneumonia")
        output = report.as_dict()

        self.assertFalse(output["inputBoundary"]["expectedPathwayUsedAsInput"])
        self.assertFalse(output["inputBoundary"]["expectedDemoReviewOutcomesUsedAsInput"])
        self.assertTrue(all(
            "expectedPathwayDelta" not in event.input_key_set
            for event in report.events
        ))
        self.assertEqual(
            output["events"][0]["expectedComparison"]["decision"],
            "approve_supported_items_as_provisional",
        )
        self.assertTrue(output["inputBoundary"]["candidateAssertionIdsAreComparisonOnly"])
        self.assertFalse(output["inputBoundary"]["authoredAssertionsUsedAsInput"])

    def test_source_extraction_input_contains_no_authored_answers_or_case_template(self):
        case = load_case("case-a-influenza-v0.1.json")
        event = case["inputEvents"][0]
        before = copy.deepcopy(case)
        bounded = build_generator_input(case, event, index_sources(case))

        self.assertEqual(bounded["inputMode"], "source_extraction")
        self.assertNotIn("candidateAssertions", bounded["event"])
        self.assertNotIn("pathwayTemplate", bounded)
        self.assertNotIn("demoReviewedClinicalProjections", bounded)
        self.assertNotIn("authoringRevision", bounded["sourceRecords"][0])
        self.assertEqual(bounded["sourceRecords"][0]["content"], case["sourceRecords"][0]["content"])
        self.assertEqual(case, before)

    def test_assertion_answer_sentinel_does_not_reach_source_input(self):
        case = load_case("case-a-influenza-v0.1.json")
        case["inputEvents"][0]["candidateAssertions"][0]["answerSentinel"] = "DO_NOT_FEED_AUTHORED_EXTRACTION"
        case["pathwayTemplate"]["answerSentinel"] = "DO_NOT_FEED_CASE_TEMPLATE"
        bounded = build_generator_input(case, case["inputEvents"][0], index_sources(case))
        serialized = json.dumps(bounded)

        self.assertNotIn("DO_NOT_FEED_AUTHORED_EXTRACTION", serialized)
        self.assertNotIn("DO_NOT_FEED_CASE_TEMPLATE", serialized)

    def test_nested_source_answer_fields_are_rejected_before_input_is_returned(self):
        for forbidden_key in (
            "expectedPathway", "expectedPathwayDelta", "expectedDemoReviewOutcomes",
            "candidateAssertions", "demoReviewedClinicalProjections", "patientView",
            "pathwayTemplate", "expectedUnrecognizedAnswer",
        ):
            with self.subTest(key=forbidden_key):
                case = load_case("case-a-influenza-v0.1.json")
                case["sourceRecords"][0]["structuredPayload"] = [{"nested": {forbidden_key: "answer"}}]
                with self.assertRaisesRegex(ValueError, "forbidden evaluation-answer fields"):
                    build_generator_input(case, case["inputEvents"][0], index_sources(case))
                report = replay_fixture(case)
                self.assertTrue(any(forbidden_key in error for error in report.errors))
                self.assertNotIn(case["inputEvents"][0]["eventId"], [event.event_id for event in report.events])
                self.assertTrue(report.as_dict()["inputBoundary"]["rejectedInputBoundaryErrors"])

    def test_fhir_expected_supply_duration_is_preserved_as_raw_source_data(self):
        case = load_case("case-b-type1-diabetes-foot-debridement-v0.1.json")
        source = next(source for source in case["sourceRecords"] if source["id"] == "doc-t1d-018-antibiotic-order")
        duration = {"value": 8, "unit": "days", "system": "http://unitsofmeasure.org", "code": "d"}
        source["structuredPayload"] = {
            "resourceType": "MedicationRequest", "status": "active", "intent": "order",
            "medicationCodeableConcept": {"text": "Flucloxacillin 750 mg"},
            "subject": {"reference": "Patient/" + case["patient"]["id"]},
            "dispenseRequest": {"expectedSupplyDuration": duration},
        }
        event = next(event for event in case["inputEvents"] if source["id"] in event["sourceRecordIds"])
        bounded = build_generator_input(case, event, index_sources(case))
        delivered = next(item for item in bounded["sourceRecords"] if item["id"] == source["id"])
        self.assertEqual(delivered["structuredPayload"]["dispenseRequest"]["expectedSupplyDuration"], duration)
        self.assertEqual(replay_fixture(case).errors, [])

    def test_duplicate_content_is_reported_without_creating_new_hash(self):
        case = load_case("case-d-type2-diabetes-v0.1.json")
        report = replay_fixture(case, "diabetes")
        duplicate_event = next(
            event for event in report.events if event.event_id == "dm2-run-004-duplicate"
        )

        self.assertEqual(len(duplicate_event.new_source_hashes), 0)
        self.assertEqual(len(duplicate_event.duplicate_source_hashes), 1)
        self.assertEqual(report.duplicate_source_hash_count, 1)

    def test_expected_delta_in_input_is_reported_as_boundary_error(self):
        case = load_case("case-a-pneumonia-v0.1.json")
        case["inputEvents"][0]["expectedPathwayDelta"] = {}

        report = replay_fixture(case, "answer-leak")

        self.assertTrue(any("expectedPathwayDelta" in error for error in report.errors))

    def test_replay_test_is_declared_but_not_claimed_as_generator_result(self):
        case = load_case("case-a-pneumonia-v0.1.json")
        report = replay_fixture(copy.deepcopy(case), "pneumonia")
        replay_test = report.as_dict()["replayTests"][0]

        self.assertEqual(replay_test["status"], "declared_not_run_generator_not_implemented")
        self.assertTrue(replay_test["replayEventIdIsSynthetic"])

    def test_complete_timeline_requires_all_events_once_in_received_order(self):
        case = load_case("case-a-influenza-v0.1.json")
        ordered = [event["eventId"] for event in sorted(case["inputEvents"], key=lambda e: e["receivedAt"])]
        for declared in (ordered[:-1], list(reversed(ordered)), ordered + [ordered[0]]):
            with self.subTest(declared=declared):
                changed = copy.deepcopy(case)
                changed["replayTests"] = [{"testId": "complete", "completeTimeline": True, "eventIds": declared}]
                report = replay_fixture(changed)
                self.assertTrue(any("completeTimeline eventIds" in error for error in report.errors))
                self.assertFalse(report.as_dict()["replayTests"][0]["completeTimelineMatchesReceivedOrder"])

    def test_complete_timeline_matches_sorted_received_order(self):
        case = load_case("case-a-influenza-v0.1.json")
        ordered = [event["eventId"] for event in sorted(case["inputEvents"], key=lambda e: e["receivedAt"])]
        case["inputEvents"] = list(reversed(case["inputEvents"]))
        case["replayTests"] = [{"testId": "complete", "completeTimeline": True, "eventIds": ordered}]
        report = replay_fixture(case)

        self.assertEqual(report.errors, [])
        self.assertTrue(report.as_dict()["replayTests"][0]["completeTimelineMatchesReceivedOrder"])
        self.assertEqual(report.as_dict()["replayTests"][0]["status"], "declared_not_run_generator_not_implemented")

    def test_partial_scenario_is_allowed_without_complete_timeline_claim(self):
        case = load_case("case-a-influenza-v0.1.json")
        case["replayTests"] = [{"testId": "partial", "eventIds": [case["inputEvents"][0]["eventId"]]}]
        self.assertEqual(replay_fixture(case).errors, [])

    def test_duplicate_delivery_ids_are_not_silently_accepted(self):
        case = load_case("case-a-influenza-v0.1.json")
        case["inputEvents"].append(copy.deepcopy(case["inputEvents"][0]))
        self.assertTrue(any("duplicate eventId" in error for error in replay_fixture(case).errors))


if __name__ == "__main__":
    unittest.main()
