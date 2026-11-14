import copy
import json
import unittest
from pathlib import Path

from scripts.validate_knowledge_catalog import CATALOG_PATH, validate_catalog

ROOT = Path(__file__).resolve().parents[1]


class KnowledgeCatalogTests(unittest.TestCase):
    def setUp(self):
        self.catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
        self.fixtures = [json.loads(path.read_text(encoding="utf-8"))
                         for path in sorted((ROOT / "data" / "synthetic").glob("case-*.json"))]

    def test_both_cases_use_the_same_versioned_source_catalog(self):
        self.assertEqual(validate_catalog(self.catalog, self.fixtures), [])

    def test_case_cannot_silently_switch_source_or_entry_version(self):
        for field, value in (("url", "https://example.org/unreviewed"), ("knowledgeVersion", "unreviewed")):
            cases = copy.deepcopy(self.fixtures)
            cases[0]["expectedPathway"]["knowledgeReferences"][0][field] = value
            self.assertTrue(any(field in error for error in validate_catalog(self.catalog, cases)))

    def test_link_catalog_cannot_publish_unreleased_medical_text(self):
        self.catalog["entries"][0]["generatedMedicalText"] = "Unreviewed treatment instructions"
        self.assertTrue(any("unreleased medical content" in error
                            for error in validate_catalog(self.catalog, self.fixtures)))


if __name__ == "__main__":
    unittest.main()
