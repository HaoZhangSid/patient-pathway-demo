"""Contact requests are local product events tied to published care sources."""
from pathlib import Path
import unittest

from fastapi.testclient import TestClient

from pathway_generator.app import create_app
from pathway_generator.config import Settings
from pathway_generator.models import SourceEnvelope
from pathway_generator.service import GeneratorService
from pathway_generator.store import Store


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
        view = {'patient_id': 'patient', 'tracks': [{'id': 'respiratory', 'activities': [
            {'id': 'sample', 'track_id': 'respiratory', 'source_keys': keys},
            {'id': 'foot-operation', 'track_id': 'foot', 'source_keys': keys},
        ]}], 'source_state': {'current_keys': keys}}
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
        self.publish(['callback'])
        view = self.store.published_view('patient')
        view['source_state']['current_keys'] = ['new-instruction']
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


if __name__ == '__main__':
    unittest.main()
