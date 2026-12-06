"""Patient polling and payloads preserve the publication boundary and evidence."""
from copy import deepcopy
from pathlib import Path
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from pathway_generator.app import create_app
from pathway_generator.config import Settings
from pathway_generator.presentation import PRESENTATION_VERSION
from pathway_generator.service import GeneratorService
from pathway_generator.store import Store
from test_generator_runtime import FakeExtractor, source


class PatientDeliveryApiTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(':memory:')
        settings = Settings('https://example.invalid/v1', '', 'gpt-6.1-sol', Path(':memory:'))
        self.service = GeneratorService(settings, self.store, FakeExtractor())
        self.client = TestClient(create_app(settings, self.service))
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)

    def seed(self):
        self.store.bind_patients('p', [{'systemId': 'hospital', 'sourcePatientId': 'local', 'patientId': 'p'}])
        self.store.ingest('p', 'first', '2026-05-01T10:30:00+03:00', [source()], preserve_view=True)
        self.view = {
            'patient_id': 'p', 'version': 1, 'as_of': '2026-05-01T10:30:00+03:00',
            'summary': {'presentation_version': PRESENTATION_VERSION}, 'issues': [],
            'tracks': [{'id': 'foot', 'title': 'Foot care', 'steps': [{'activity_ids': ['test']}],
                'activities': [{'id': 'test', 'title': 'Foot MRI', 'source_keys': ['report'],
                    'identity_aliases': ['internal-alias'],
                    'history': [{'activity': {'text': 'old audit value ' * 1000}}],
                    'facts': [{'fact_id': 'result', 'text': 'No bone infection seen.',
                        'source_key': 'report', 'evidence_quotes': ['No bone infection seen.']}],
                    'patient_display': {'patient_title': 'Foot scan'}}]}],
            'patient_summary': {'home': {'headline': 'Your report is available'},
                'updates': [{'title': 'Report received', 'source_keys': ['report']}]},
            'last_update': {'source_keys': ['report'], 'change_details': [{'old': 'audit data'}]},
            'generation': {'internal': 'metrics'}, 'changes': {'added': ['test'], 'updated': [], 'removed': []},
        }
        self.assertTrue(self.store.save_view('p', 1, self.view))

    def test_status_poll_does_not_decode_views_or_proposals(self):
        self.seed()
        with patch.object(self.store, 'published_view', side_effect=AssertionError('large view decoded')), \
                patch.object(self.store, 'pending_proposal', side_effect=AssertionError('proposal decoded')):
            status = self.client.get('/api/patients/p/pathway-status')
        self.assertEqual(status.status_code, 200)
        self.assertEqual(status.json()['version'], 1)
        self.assertFalse(status.json()['review_pending'])
        self.assertEqual(status.json()['presentation_version'], PRESENTATION_VERSION)
        self.assertLess(len(status.content), 400)

    def test_pathway_and_notification_api_expose_the_same_exact_publication_reference(self):
        empty_pathway = self.client.get('/api/patients/p/pathway?audience=patient').json()
        empty_notifications = self.client.get('/api/patients/p/notifications').json()
        self.assertIsNone(empty_pathway['publication_ref'])
        self.assertEqual(empty_notifications, {'patient_id': 'p', 'publication_ref': None,
                                               'notifications': [], 'unread_count': 0})
        self.seed()
        snapshot = self.store.published_snapshot('p')
        # 不允许接口重新分开读取列表与数量；必须使用store提供的同一快照。
        with patch.object(self.store, 'list_notifications', side_effect=AssertionError('separate list read')), \
                patch.object(self.store, 'unread_notification_count', side_effect=AssertionError('separate count read')):
            notifications = self.client.get('/api/patients/p/notifications').json()
        pathway = self.client.get('/api/patients/p/pathway?audience=patient').json()
        self.assertEqual(notifications['publication_ref'], snapshot['publication_ref'])
        self.assertEqual(pathway['publication_ref'], snapshot['publication_ref'])
        self.assertEqual(pathway['version'], snapshot['publication_ref']['source_revision'])
        self.assertEqual(pathway['publication_id'], snapshot['publication_ref']['publication_id'])
        self.assertNotIn('publication_ref', self.store.published_view('p'))

    def test_patient_response_omits_audit_payload_but_preserves_current_details_and_storage(self):
        self.seed()
        response = self.client.get('/api/patients/p/pathway?audience=patient')
        self.assertEqual(response.status_code, 200)
        patient = response.json()
        activity = patient['tracks'][0]['activities'][0]
        self.assertNotIn('history', activity)
        self.assertNotIn('identity_aliases', activity)
        self.assertNotIn('change_details', patient['last_update'])
        self.assertNotIn('generation', patient)
        for key in ['facts', 'source_keys', 'patient_display']:
            self.assertEqual(activity[key], self.view['tracks'][0]['activities'][0][key])
        self.assertEqual(patient['tracks'][0]['steps'], self.view['tracks'][0]['steps'])
        expected_summary = deepcopy(self.view['patient_summary'])
        expected_summary['profile_items'] = []
        self.assertEqual(patient['patient_summary'], expected_summary)
        # The compatibility projection belongs to the detached patient
        # response; an old published snapshot is not rewritten on read.
        self.assertNotIn('profile_items', self.store.published_view('p')['patient_summary'])
        self.assertEqual(self.store.published_view('p'), self.view)
        clinician = self.client.get('/api/patients/p/pathway').json()
        self.assertEqual(clinician['tracks'][0]['activities'][0]['history'], self.view['tracks'][0]['activities'][0]['history'])

    def test_poll_distinguishes_pending_from_published_and_rejected_changes(self):
        self.seed()
        revised = source('amended', 'r2', 'r1', 'correct')
        self.store.ingest('p', 'second', '2026-05-01T11:00:00+03:00', [revised], preserve_view=True)
        proposal = deepcopy(self.view)
        proposal['version'] = 2
        proposal_id = self.store.save_proposal('p', 2, proposal)
        status = self.client.get('/api/patients/p/pathway-status').json()
        self.assertEqual(status['version'], 1)
        self.assertTrue(status['review_pending'])
        self.store.decide_proposal('p', proposal_id, 'rejected')
        rejected = self.client.get('/api/patients/p/pathway-status').json()
        self.assertEqual(rejected['version'], 1)
        self.assertFalse(rejected['review_pending'])
        current_id = self.store.save_proposal('p', 2, proposal)
        # 正式批准要求可核对的来源事实（手工造的简化视图没有）；这里只检查状态轮询，
        # 用存储层同一发布写入模拟“第2版已发布、没有待审”。
        with self.store._transaction() as db:
            Store._publish_db(db, 'p', current_id, 2, proposal, '2026-05-01T11:30:00+03:00')
            db.execute("UPDATE pathway_proposals SET status='approved' WHERE proposal_id=?", (current_id,))
        published = self.client.get('/api/patients/p/pathway-status').json()
        self.assertEqual(published['version'], 2)
        self.assertFalse(published['review_pending'])

    def test_empty_poll_is_explicit_and_patient_option_is_validated(self):
        empty = self.client.get('/api/patients/missing/pathway-status').json()
        self.assertIsNone(empty['version'])
        self.assertEqual(empty['status'], 'empty')
        self.assertEqual(self.client.get('/api/patients/missing/pathway?audience=typo').status_code, 422)


if __name__ == '__main__':
    unittest.main()
