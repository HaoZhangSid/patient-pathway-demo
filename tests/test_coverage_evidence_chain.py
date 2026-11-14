import copy
import json
import unittest
from pathlib import Path

from scripts.validate_fixtures import validate_coverage_ledger

ROOT = Path(__file__).resolve().parents[1]
PATH = ROOT / "data" / "synthetic" / "case-a-influenza-v0.1.json"


class CoverageEvidenceChainTests(unittest.TestCase):
    def setUp(self):
        self.fixture = json.loads(PATH.read_text(encoding="utf-8"))
        self.fixture["fixtureFormatVersion"] = "0.3"
        ledger = json.loads((ROOT / self.fixture["internalMetadata"]["coverageLedgerPath"]).read_text(encoding="utf-8"))
        self.fact = ledger["sourceRecords"][0]["facts"][0]
        self.projection = next(item for item in self.fixture["demoReviewedClinicalProjections"] if f"{item['resourceType']}/{item['id']}" in self.fact["projectionIds"])

    def test_existing_projection_id_cannot_hide_a_missing_assertion_link(self):
        other_assertion = self.fixture["inputEvents"][-1]["candidateAssertions"][-1]["assertionId"]
        self.projection["reviewedAssertionIds"] = [other_assertion]
        self.projection.pop("assertionIds", None)
        errors = validate_coverage_ledger(self.fixture, PATH)
        self.assertTrue(any("is not linked to this fact's assertions" in error for error in errors), errors)

    def test_existing_projection_id_cannot_hide_a_wrong_source(self):
        self.projection["sourceRecordIds"] = [self.fixture["sourceRecords"][-1]["id"]]
        self.projection.pop("sourceEvidence", None)
        errors = validate_coverage_ledger(self.fixture, PATH)
        self.assertTrue(any("has no evidence from this source" in error for error in errors), errors)

    def test_unaccounted_projection_is_rejected(self):
        extra = copy.deepcopy(self.projection)
        extra["id"] = "unaccounted-observation"
        self.fixture["demoReviewedClinicalProjections"].append(extra)
        errors = validate_coverage_ledger(self.fixture, PATH)
        self.assertTrue(any("coverage ledger omits clinical projections: Observation/unaccounted-observation" in error for error in errors), errors)
