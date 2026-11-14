import copy
import unittest

from scripts.validate_patient_views import validate_patient_views
from scripts.validate_fixtures import parse_time


def example():
    source = {"id": "doc-one", "sourceRecordId": "source-one", "authoredAt": "2026-02-04T08:00:00+02:00", "receivedAt": "2026-02-04T08:02:00+02:00", "content": "Assessment booked for tomorrow."}
    later = {**source, "id": "doc-two", "sourceRecordId": "source-two", "authoredAt": "2026-02-05T10:00:00+02:00", "receivedAt": "2026-02-05T10:02:00+02:00", "content": "Assessment completed."}
    events = [{"eventId": str(index), "receivedAt": item["receivedAt"], "sourceRecordIds": [item["id"]]} for index, item in enumerate([source, later])]
    versions = []
    for index, event in enumerate(events):
        node = {"nodeId": "assessment", "title": "Assessment", "status": "planned" if index == 0 else "completed", "text": source["content"] if index == 0 else later["content"], "sourceReferences": event["sourceRecordIds"], "referenceRefs": []}
        if index:
            node["actualPeriod"] = {"start": "2026-02-05"}
        versions.append({"basedOnEventId": event["eventId"], "nodeStates": [{"nodeId": node["nodeId"], "status": node["status"]}], "patientView": {"asOf": event["receivedAt"], "currentStage": node["text"], "nextActions": [], "nodes": [node]}})
    return {"fixtureFormatVersion": "0.3", "dataset": {"scenarioId": "test"}, "patient": {"id": "patient"}, "inputEvents": events, "sourceRecords": [source, later], "encounters": [], "demoReviewedClinicalProjections": [], "expectedPathway": {"nodes": [{"nodeId": "assessment"}], "savedVersions": versions}}


class PatientViewTests(unittest.TestCase):
    def setUp(self):
        self.fixture = example()
        self.early = self.fixture["expectedPathway"]["savedVersions"][0]

    def test_planned_care_can_be_displayed_before_it_happens(self):
        self.assertEqual(validate_patient_views(self.fixture), [])

    def test_missing_view_is_rejected(self):
        del self.early["patientView"]
        self.assertTrue(any("missing patientView" in error for error in validate_patient_views(self.fixture)))

    def test_early_view_cannot_cite_a_future_source(self):
        self.early["patientView"]["nodes"][0]["sourceReferences"] = ["doc-two"]
        self.assertTrue(any("has not been delivered" in error for error in validate_patient_views(self.fixture)))

    def test_old_timestamp_does_not_make_a_withheld_source_available(self):
        for field in ("authoredAt", "receivedAt"):
            self.fixture["sourceRecords"][1][field] = "2026-02-03T08:00:00+02:00"
        self.early["patientView"]["nodes"][0]["sourceReferences"] = ["doc-two"]
        self.assertTrue(any("has not been delivered" in error for error in validate_patient_views(self.fixture)))

    def test_completion_with_a_future_actual_date_is_rejected(self):
        node = self.early["patientView"]["nodes"][0]
        node.update(status="completed", actualPeriod={"start": "2026-02-05"})
        self.early["nodeStates"][0]["status"] = "completed"
        self.assertTrue(any("future actual care" in error for error in validate_patient_views(self.fixture)))

    def test_undelivered_clinical_resource_is_rejected(self):
        self.early["patientView"]["nodes"][0]["referenceRefs"] = ["DiagnosticReport/tomorrow"]
        self.assertTrue(any("resource 'DiagnosticReport/tomorrow' has not been delivered" in error for error in validate_patient_views(self.fixture)))

    def test_status_mismatch_is_rejected(self):
        self.early["patientView"]["nodes"][0]["status"] = "completed"
        self.assertTrue(any("differs from nodeStates" in error for error in validate_patient_views(self.fixture)))

    def test_every_update_needs_its_own_view(self):
        self.fixture["expectedPathway"]["savedVersions"].pop()
        self.assertTrue(any("exactly one" in error for error in validate_patient_views(self.fixture)))

    def test_check_does_not_change_authored_expectations(self):
        original = copy.deepcopy(self.fixture)
        validate_patient_views(self.fixture)
        self.assertEqual(self.fixture, original)

    def test_month_only_arrangement_keeps_its_documented_precision(self):
        errors = []
        self.assertIsNone(parse_time("2026-09", "node.plannedPeriod.start", errors))
        self.assertEqual(errors, [])
        parse_time("2026-13", "node.plannedPeriod.start", errors)
        self.assertTrue(errors)
