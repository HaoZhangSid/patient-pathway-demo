"""Contact requests are local product events tied to published care sources."""
from pathlib import Path
from copy import deepcopy
import json
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

# app 的默认实例也隔离到临时目录，不能初始化正在演示的数据库。
with tempfile.TemporaryDirectory(prefix='pathway-contact-import-') as _import_temp:
    with patch.dict(os.environ, {
        'PATHWAY_DATABASE': str(Path(_import_temp) / 'app.sqlite3'),
        'PATHWAY_KNOWLEDGE_ADMIN_DATABASE': str(Path(_import_temp) / 'knowledge.sqlite3'),
    }):
        from pathway_generator.app import create_app
from pathway_generator.config import Settings
from pathway_generator.models import SourceEnvelope
from pathway_generator.service import GeneratorService
from pathway_generator.store import Store
from pathway_generator.contacts import validate_contact_request
from pathway_generator.report_association import associate_reports
from pathway_generator.projection import source_document_metadata
from pathway_generator.source_coverage import resolve_published_sources


class NoNetworkExtractor:
    async def extract(self, *_args, **_kwargs):
        raise AssertionError('Contact requests must not call an extractor')

    async def close(self):
        pass


class PatientContactApiTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(':memory:')
        settings = Settings('https://example.invalid/v1', '', 'gpt-6.1-sol', Path(':memory:'))
        self.service = GeneratorService(settings, self.store, NoNetworkExtractor())
        self.client = TestClient(create_app(settings, self.service))
        self.client.__enter__()

    def tearDown(self):
        self.client.__exit__(None, None, None)

    def ingest_source(self, key, content, *, published=False, author_role='nurse'):
        source = SourceEnvelope(
            key=key, identity={'systemId': 'clinic', 'sourcePatientId': 'local', 'recordId': key},
            revisionId='v1', operation='create', organizationId='clinic', unitId='nursing',
            authorRole=author_role, authoredAt='2026-02-04T08:00:00+02:00',
            clinicalTime='2026-02-04T08:00:00+02:00', sourcePayload={'content': content},
        )
        self.store.bind_patients('patient', [{'systemId': 'clinic', 'sourcePatientId': 'local', 'patientId': 'patient'}])
        self.store.ingest('patient', key, '2026-02-04T08:30:00+02:00', [source],
                          preserve_view=True)
        if published:
            self.publish([key])

    def publish(self, keys):
        records = [SourceEnvelope.model_validate({name: value for name, value in row.items()
            if name in SourceEnvelope.model_fields}) for row in self.store.source_history('patient')
            if row['key'] in keys]
        facts = [{'fact_id': 'fact-' + row.key, 'fact_type': 'communication',
                  'activity_type': 'contact', 'text': row.sourcePayload['content'],
                  'activity_name': 'Nurse callback service', 'care_track': 'respiratory',
                  'phase': 'assessment', 'status': 'completed', 'evidence_quotes': [row.sourcePayload['content']],
                  'source_key': row.key, 'source_identity': list(row.identity.token()),
                  'source_revision': row.revisionId, 'clinical_time': row.clinicalTime,
                  'organization_id': row.organizationId, 'author_role': row.authorRole,
                  'authored_at': row.authoredAt, 'received_at': '2026-02-04T08:30:00+02:00'}
                 for row in records]
        view = {'patient_id': 'patient', 'version': self.store.revision('patient'),
            'as_of': '2026-02-04T08:30:00+02:00',
            'tracks': [{'id': 'respiratory', 'activities': [
            {'id': 'sample', 'track_id': 'respiratory', 'source_keys': keys, 'facts': facts},
            {'id': 'foot-operation', 'track_id': 'foot', 'source_keys': keys, 'facts': facts},
        ]}], 'source_state': {'current_keys': keys},
            'source_documents': source_document_metadata(records, set(keys))}
        self.store.save_view('patient', self.store.revision('patient'), view)

    def post(self, **values):
        return self.client.post('/api/patients/patient/contacts', json={
            'route_id': 'health-centre-nurse', 'activity_id': 'sample', 'message': 'Please call me.', **values})

    def make_available(self):
        self.ingest_source('callback', 'For non-urgent questions use the health centre nurse-callback action on weekdays 08:00-15:00.', published=True)

    def test_no_published_source_or_no_callback_instruction_is_rejected(self):
        self.assertEqual(self.post().status_code, 409)
        self.ingest_source('plain', 'The sample was collected.', published=True)
        self.assertEqual(self.client.get('/api/patients/patient/contacts').json()['routes'], [])
        self.assertEqual(self.post().status_code, 409)

    def test_unpublished_callback_instruction_does_not_create_patient_route(self):
        self.ingest_source('plain', 'The sample was collected.', published=True)
        self.ingest_source('pending', 'Use the health centre nurse-callback action on weekdays 08:00-15:00.')
        self.assertEqual(self.client.get('/api/patients/patient/contacts').json()['routes'], [])
        self.assertEqual(self.post().status_code, 409)
        self.assertEqual(self.store.contact_requests('patient'), [])

    def test_explicit_published_route_can_be_requested_and_completed(self):
        self.make_available()
        routes = self.client.get('/api/patients/patient/contacts').json()['routes']
        self.assertEqual(routes[0]['hours'], 'Weekdays 08:00–15:00')
        response = self.post(message='  Please call me.  ')
        self.assertEqual(response.status_code, 200, response.text)
        saved = response.json()['request']
        self.assertEqual(saved['status'], 'requested')
        self.assertEqual(saved['message'], 'Please call me.')

        self.assertEqual(saved['source_keys'], ['callback'])
        self.assertEqual(saved['activity_id'], 'sample')
        self.assertEqual(self.store.get_calls(), [])
        done = self.client.post('/api/patients/patient/contacts/' + saved['request_id'] + '/complete')
        self.assertEqual(done.status_code, 200, done.text)
        self.assertEqual(done.json()['request']['status'], 'handled')
        self.assertTrue(done.json()['request']['handled_at'])
        requests = self.client.get('/api/patients/patient/contacts').json()['requests']
        self.assertEqual(requests[0]['status'], 'handled')

    def test_current_contact_read_and_request_do_not_load_published_history(self):
        self.make_available()
        no_history = AssertionError('Current contact support must not load published history')
        with patch.object(self.store, 'published_history', side_effect=no_history), \
                patch.object(self.store, '_published_history_db', side_effect=no_history), \
                patch('pathway_generator.contacts.resolve_published_sources', wraps=resolve_published_sources) as resolve:
            response = self.client.get('/api/patients/patient/contacts')
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()['routes'][0]['route_id'], 'health-centre-nurse')
            self.assertEqual(resolve.call_count, 1)
            resolve.reset_mock()
            response = self.post()
            self.assertEqual(response.status_code, 200, response.text)
            self.assertTrue(response.json()['created'])
            # 表单提交与事务内保存各核验准确当前发布，不能复用旧授权。
            self.assertEqual(resolve.call_count, 2)
            self.assertTrue(all(call.kwargs.get('purpose') == 'current_support'
                and 'published_history' not in call.kwargs for call in resolve.call_args_list))

    def test_unknown_route_extra_destination_and_invalid_step_are_rejected(self):
        self.make_available()
        self.assertEqual(self.post(route_id='other-clinic').status_code, 409)
        self.assertEqual(self.post(destination='https://example.invalid/submit').status_code, 422)
        self.assertEqual(self.post(activity_id='missing').status_code, 409)
        self.assertEqual(self.post(activity_id='foot-operation').status_code, 409)
        self.assertEqual(self.store.contact_requests('patient'), [])

    def test_repeat_submission_keeps_one_request_and_reset_clears_it(self):
        self.make_available()
        first = self.post().json()
        second = self.post().json()
        self.assertTrue(first['created'])
        self.assertFalse(second['created'])
        self.assertEqual(first['request']['request_id'], second['request']['request_id'])
        self.assertEqual(len(self.store.contact_requests('patient')), 1)
        response = self.client.post('/api/patients/patient/reset')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.client.get('/api/patients/patient/contacts').json(), {'routes': [], 'requests': [], 'urgent_contacts': []})

    def test_plain_question_rechecks_route_inside_the_save_transaction(self):
        self.make_available()
        route = validate_contact_request(self.store.published_view('patient'),
            self.store.source_history('patient'), 'health-centre-nurse', 'sample')
        self.ingest_source('withdrawn-route', 'The health centre nurse-callback action is no longer available.', published=True)
        with self.assertRaisesRegex(ValueError, 'contact option.*not available'):
            self.store.create_contact_request('patient', route, 'sample', 'Please call me.')
        self.assertEqual(self.store.contact_requests('patient'), [])

    def test_negated_and_patient_authored_callback_text_do_not_offer_route(self):
        for index, content in enumerate([
            'Do not use the health centre nurse-callback action.',
            'The health centre nurse-callback action is no longer available.',
            'The health centre nurse-callback action has been withdrawn.',
        ]):
            with self.subTest(content=content):
                self.ingest_source('negative-' + str(index), content, published=True)
                self.assertEqual(self.client.get('/api/patients/patient/contacts').json()['routes'], [])
        self.ingest_source('patient-note', 'Use the health centre nurse-callback action.',
                           published=True, author_role='patient')
        self.assertEqual(self.client.get('/api/patients/patient/contacts').json()['routes'], [])

    def test_historical_route_reference_does_not_override_current_source_set(self):
        self.make_available()
        self.ingest_source('new-instruction', 'Please wait for the booked doctor call.')
        old = self.store.published_view('patient')
        self.publish(['new-instruction'])
        view = self.store.published_view('patient')
        view['history'] = [old]
        self.store.save_view('patient', self.store.revision('patient'), view)
        self.assertEqual(self.client.get('/api/patients/patient/contacts').json()['routes'], [])

    def test_urgent_numbers_need_explicit_published_clinician_instructions(self):
        self.ingest_source('plain', 'Your sample was collected.', published=True)
        self.ingest_source('urgent-pending', 'For urgent medical advice, call 116117. For a life-threatening emergency, call 112.')
        self.assertEqual(self.client.get('/api/patients/patient/contacts').json()['urgent_contacts'], [])
        self.publish(['urgent-pending'])
        numbers = self.client.get('/api/patients/patient/contacts').json()['urgent_contacts']
        self.assertEqual({row['number'] for row in numbers}, {'112', '116117'})
        self.assertTrue(all(row['source_keys'] == ['urgent-pending'] for row in numbers))
        self.ingest_source('unknown-phone', 'For urgent medical advice, call 5550101.', published=True)
        self.assertEqual(self.client.get('/api/patients/patient/contacts').json()['urgent_contacts'], [])
        self.ingest_source('patient-phone', 'For a life-threatening emergency, call 112.', published=True, author_role='patient')
        self.assertEqual(self.client.get('/api/patients/patient/contacts').json()['urgent_contacts'], [])


class ReportContactApiTests(PatientContactApiTests):
    """报告询问必须保留具体报告及版本，不能只依赖患者自行描述。"""

    def make_reports(self, *, revision='v1', publish=True):
        if self.store.published_view('patient') is None:
            self.make_available()
        reports = []
        metadata = {}
        for key, name, value in [('sodium', 'Sodium report', '139 mmol/L'),
                                 ('potassium', 'Potassium report', '4.2 mmol/L')]:
            source_key = key + '-' + revision
            source = SourceEnvelope(
                key=source_key, identity={'systemId': 'clinic', 'sourcePatientId': 'local', 'recordId': key},
                revisionId=revision, predecessorRevisionId='v1' if revision == 'v2' else None,
                operation='correct' if revision == 'v2' else 'create', organizationId='clinic', unitId='lab',
                authorRole='laboratory', authoredAt='2026-02-04T09:00:00+02:00',
                clinicalTime='2026-02-04T09:00:00+02:00',
                sourcePayload={'documentType': 'Laboratory report', 'title': name,
                               'content': f'{key}: {value}.'})
            self.store.ingest('patient', source_key, '2026-02-04T09:10:00+02:00', [source], preserve_view=True)
            reports.append({'fact_id': 'fact-' + source_key, 'fact_type': 'result', 'activity_type': 'test',
                            'activity_name': key, 'status': 'final', 'text': f'{key}: {value}.',
                            'care_track': 'respiratory', 'phase': 'assessment', 'evidence_quotes': [f'{key}: {value}.'],
                            'source_key': source_key, 'source_identity': ['clinic', 'local', key],
                            'source_revision': revision, 'clinical_time': source.clinicalTime,
                            'organization_id': source.organizationId, 'author_role': source.authorRole,
                            'authored_at': source.authoredAt, 'received_at': '2026-02-04T09:10:00+02:00',
                            'episode_id': 'respiratory-episode'})
            metadata[source_key] = {'key': source_key, 'source_identity': ['clinic', 'local', key], 'source_revision': revision,
                                    'documentType': 'Laboratory report', 'title': name,
                                    'clinical_time': source.clinicalTime}
        callback = [deepcopy(fact) for track in self.store.published_view('patient')['tracks']
                    for activity in track['activities'] for fact in activity.get('facts', [])
                    if fact['source_key'] == 'callback']
        metadata.update(deepcopy(self.store.published_view('patient')['source_documents']))
        view = {'patient_id': 'patient', 'version': self.store.revision('patient'),
            'as_of': '2026-02-04T09:10:00+02:00',
            'tracks': [{'id': 'respiratory', 'activities': [
            {'id': 'sample', 'track_id': 'respiratory', 'title': 'Blood tests', 'activity_type': 'test',
             'source_keys': [fact['source_key'] for fact in reports], 'facts': reports},
            {'id': 'other-step', 'track_id': 'respiratory', 'source_keys': ['callback'], 'facts': callback},
        ]}], 'source_documents': metadata,
            'source_state': {'current_keys': ['callback', *(fact['source_key'] for fact in reports)]}}
        rows = associate_reports(view['tracks'][0]['activities'], metadata)
        self.assertEqual(len(rows), 2)
        view['patient_summary'] = {'results': [
            {'report_id': row['report_id'], 'report_revision': row['revision'],
             'patient_title': row['meta']['title']} for row in rows]}
        if publish:
            self.store.save_view('patient', self.store.revision('patient'), view)
        return view, rows

    def report_post(self, row, **extra):
        return self.post(report_id=row['report_id'], report_revision=row['revision'], **extra)

    def test_report_question_saves_server_report_context(self):
        _view, reports = self.make_reports()
        response = self.report_post(reports[0])
        self.assertEqual(response.status_code, 200, response.text)
        saved = response.json()['request']
        context = saved['report_context']
        self.assertEqual(context['report_id'], reports[0]['report_id'])
        self.assertEqual(context['report_revision'], 'v1')
        self.assertEqual(context['patient_title'], reports[0]['meta']['title'])
        self.assertEqual(context['report_time'], reports[0]['time'])
        self.assertEqual(context['source_keys'], reports[0]['source_keys'])
        self.assertEqual(len(context['fact_ids']), 1)
        self.assertEqual(saved['source_keys'], ['callback'])
        listed = self.client.get('/api/patients/patient/contacts').json()['requests'][0]
        self.assertEqual(listed['report_context'], context)
        done = self.client.post('/api/patients/patient/contacts/' + saved['request_id'] + '/complete')
        self.assertEqual(done.json()['request']['report_context'], context)
        self.assertEqual(self.store.get_calls(), [])

    def test_report_question_uses_source_title_when_plain_language_summary_is_absent(self):
        view, reports = self.make_reports()
        view.pop('patient_summary')
        self.store.save_view('patient', self.store.revision('patient'), view)
        response = self.report_post(reports[0])
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['request']['report_context']['patient_title'], reports[0]['meta']['title'])

    def test_same_step_same_question_for_two_reports_remains_two_requests(self):
        _view, reports = self.make_reports()
        first = self.report_post(reports[0]).json()
        duplicate = self.report_post(reports[0]).json()
        second = self.report_post(reports[1]).json()
        self.assertTrue(first['created'])
        self.assertFalse(duplicate['created'])
        self.assertTrue(second['created'])
        self.assertNotEqual(first['request']['request_id'], second['request']['request_id'])
        plain = self.post().json()
        self.assertTrue(plain['created'])
        self.assertIsNone(plain['request']['report_context'])
        self.assertEqual(len(self.store.contact_requests('patient')), 3)

    def test_wrong_report_step_version_and_client_context_are_rejected(self):
        _view, reports = self.make_reports()
        self.assertEqual(self.report_post(reports[0], activity_id='other-step').status_code, 409)
        self.assertEqual(self.report_post(reports[0], activity_id=None).status_code, 409)
        self.assertEqual(self.post(report_id='another-patient-report', report_revision='v1').status_code, 409)
        changed = self.post(report_id=reports[0]['report_id'], report_revision='v2')
        self.assertEqual(changed.status_code, 409)
        self.assertIn('Go back to the test report', changed.json()['detail'])
        self.assertEqual(self.post(report_revision='v1').status_code, 409)
        self.assertEqual(self.report_post(reports[0], report_context={'patient_title': 'Client replacement'}).status_code, 422)
        self.assertEqual(self.store.contact_requests('patient'), [])

    def test_pending_correction_does_not_replace_published_report(self):
        _view, original = self.make_reports()
        new_view, corrected = self.make_reports(revision='v2', publish=False)
        response = self.report_post(original[0])
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.report_post(corrected[0]).status_code, 409)
        before = response.json()['request']['report_context']
        self.store.save_view('patient', self.store.revision('patient'), new_view)
        self.assertEqual(self.report_post(original[0]).status_code, 409)
        accepted = self.report_post(corrected[0])
        self.assertEqual(accepted.status_code, 200, accepted.text)
        old_request = next(row for row in self.store.contact_requests('patient')
                           if row['report_context']['report_revision'] == 'v1')
        self.assertEqual(old_request['report_context'], before)

    def test_changed_report_is_rechecked_inside_save_transaction(self):
        view, reports = self.make_reports()
        route = validate_contact_request(view, self.store.source_history('patient'),
            'health-centre-nurse', 'sample', report_id=reports[0]['report_id'], report_revision='v1')
        new_view, _ = self.make_reports(revision='v2')
        with self.assertRaisesRegex(ValueError, 'result has changed'):
            self.store.create_contact_request('patient', route, 'sample', 'Please explain this result.')
        self.assertEqual(self.store.contact_requests('patient'), [])

    def test_corrected_report_with_replaced_activity_directs_old_form_back_to_report(self):
        _view, original = self.make_reports()
        corrected_view, corrected = self.make_reports(revision='v2')
        corrected_view['tracks'][0]['activities'][0]['id'] = 'corrected-sample'
        self.store.save_view('patient', self.store.revision('patient'), corrected_view)
        response = self.report_post(original[0])
        self.assertEqual(response.status_code, 409)
        self.assertIn('This result has changed.', response.json()['detail'])
        self.assertIn('Go back to the test report', response.json()['detail'])
        self.assertEqual(self.store.contact_requests('patient'), [])
        accepted = self.report_post(corrected[0], activity_id='corrected-sample')
        self.assertEqual(accepted.status_code, 200, accepted.text)
        self.assertEqual(accepted.json()['request']['report_context']['report_revision'], 'v2')

    def test_same_report_version_with_replaced_activity_directs_old_form_back_to_report(self):
        view, reports = self.make_reports()
        view['tracks'][0]['activities'][0]['id'] = 'regrouped-sample'
        self.store.save_view('patient', self.store.revision('patient'), view)
        response = self.report_post(reports[0])
        self.assertEqual(response.status_code, 409)
        self.assertIn("This report's care details have changed.", response.json()['detail'])
        self.assertIn('Go back to the test report', response.json()['detail'])
        self.assertEqual(self.store.contact_requests('patient'), [])
        self.assertEqual(self.report_post(reports[0], activity_id='regrouped-sample').status_code, 200)

    def test_plain_question_keeps_original_missing_activity_error(self):
        self.make_available()
        response = self.post(activity_id='old-step')
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()['detail'], 'Choose a step that is visible in your current care pathway.')
        self.assertEqual(self.store.contact_requests('patient'), [])

    def test_report_not_in_current_published_sources_cannot_receive_a_question(self):
        view, reports = self.make_reports()
        source_key = reports[0]['source_keys'][0]
        view['source_state']['current_keys'].remove(source_key)
        view['source_documents'].pop(source_key)
        for activity in view['tracks'][0]['activities']:
            activity['facts'] = [fact for fact in activity['facts'] if fact['source_key'] != source_key]
        self.store.save_view('patient', self.store.revision('patient'), view)
        self.assertEqual(self.report_post(reports[0]).status_code, 409)
        self.assertEqual(self.report_post(reports[1]).status_code, 200)

    def test_report_from_another_track_is_not_sent_to_general_route(self):
        view, reports = self.make_reports()
        foot = deepcopy(view['tracks'][0]['activities'][0])
        foot['track_id'] = 'foot'
        view['tracks'] = [{'id': 'foot', 'activities': [foot]}]
        self.store.save_view('patient', self.store.revision('patient'), view)
        self.assertEqual(self.report_post(reports[0]).status_code, 409)


class LegacyReportContactMigrationTests(unittest.TestCase):
    def test_existing_requests_get_empty_report_context_without_losing_message(self):
        with tempfile.TemporaryDirectory(prefix='pathway-contact-migration-') as temp:
            path = Path(temp) / 'old.sqlite3'
            with sqlite3.connect(path) as db:
                db.execute('''CREATE TABLE patient_contact_requests (
                    request_id TEXT PRIMARY KEY, patient_id TEXT NOT NULL, route_id TEXT NOT NULL,
                    service_name TEXT NOT NULL, activity_id TEXT, message TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'requested', source_keys_json TEXT NOT NULL,
                    created_at TEXT NOT NULL, handled_at TEXT)''')
                db.execute("INSERT INTO patient_contact_requests VALUES(?,?,?,?,?,?,?,?,?,?)",
                    ('old', 'patient', 'health-centre-nurse', 'Nurse', 'sample', 'My original question',
                     'requested', json.dumps(['callback']), '2026-02-04T09:00:00Z', None))
            db.close()
            store = Store(path)
            try:
                request = store.contact_requests('patient')[0]
                self.assertEqual(request['message'], 'My original question')
                self.assertIsNone(request['report_context'])
                self.assertEqual(request['source_keys'], ['callback'])
            finally:
                store.close()


if __name__ == '__main__':
    unittest.main()
