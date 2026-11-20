"""验证本地配置和环境覆盖不会让病例库、知识库意外分流。"""
from contextlib import ExitStack
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pathway_generator import config, knowledge_admin, knowledge_publication


class StorageConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.stack.enter_context(patch.object(config, "ROOT", self.root))
        self.stack.enter_context(patch.object(knowledge_admin, "ROOT", self.root))
        self.stack.enter_context(patch.object(knowledge_publication, "ROOT", self.root))
        self.stack.enter_context(patch.dict(os.environ))
        os.environ.pop("PATHWAY_DATABASE", None)
        os.environ.pop("PATHWAY_KNOWLEDGE_ADMIN_DATABASE", None)

    def write_configuration(self, patient, knowledge):
        (self.root / ".env.local").write_text(
            f'PATHWAY_DATABASE="{patient}"\n'
            f'PATHWAY_KNOWLEDGE_ADMIN_DATABASE="{knowledge}"\n', encoding="utf-8")

    def assert_paths(self, patient, knowledge):
        self.assertEqual(config.Settings.load().database, patient)
        self.assertEqual(knowledge_admin.default_database_path(), knowledge)
        self.assertEqual(knowledge_publication.default_database_path(), knowledge)

    def test_absolute_local_paths_are_shared_by_real_knowledge_stores(self):
        patient = self.root / "data" / "patient.sqlite3"
        knowledge = self.root / "data" / "knowledge.sqlite3"
        self.write_configuration(patient, knowledge)
        self.assert_paths(patient, knowledge)
        drafts = knowledge_admin.DraftStore()
        published = knowledge_publication.KnowledgeSnapshotStore()
        self.assertEqual(Path(drafts.path), knowledge)
        self.assertEqual(Path(drafts.snapshots.path), knowledge)
        self.assertEqual(Path(published.path), knowledge)
        self.assertEqual(drafts.snapshots.current(), published.current())
        self.assertTrue(knowledge.exists())
        self.assertFalse((self.root / ".runtime").exists())

    def test_process_environment_overrides_both_local_paths(self):
        self.write_configuration(self.root / "old-patient.sqlite3", self.root / "old-knowledge.sqlite3")
        patient, knowledge = self.root / "patient.sqlite3", self.root / "knowledge.sqlite3"
        os.environ["PATHWAY_DATABASE"] = str(patient)
        os.environ["PATHWAY_KNOWLEDGE_ADMIN_DATABASE"] = str(knowledge)
        self.assert_paths(patient, knowledge)

    def test_relative_paths_still_resolve_against_project_root(self):
        self.write_configuration(".runtime/patient.sqlite3", ".runtime/knowledge.sqlite3")
        self.assert_paths(self.root / ".runtime" / "patient.sqlite3", self.root / ".runtime" / "knowledge.sqlite3")

    def test_explicit_store_path_is_not_replaced_by_local_configuration(self):
        self.write_configuration(self.root / "patient.sqlite3", self.root / "configured.sqlite3")
        explicit = self.root / "explicit.sqlite3"
        drafts = knowledge_admin.DraftStore(explicit)
        self.assertEqual(Path(drafts.path), explicit)
        self.assertEqual(Path(drafts.snapshots.path), explicit)
        self.assertFalse((self.root / "configured.sqlite3").exists())


if __name__ == "__main__":
    unittest.main()
