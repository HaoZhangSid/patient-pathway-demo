import asyncio
from pathlib import Path
import unittest
from fastapi.testclient import TestClient

from pathway_generator.app import create_app
from pathway_generator.config import Settings
from pathway_generator.presentation import PRESENTATION_VERSION
from pathway_generator.service import GeneratorService
from pathway_generator.store import Store
from test_generator_runtime import FakeExtractor, request, source


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.settings=Settings('https://example.invalid/v1','test-private-key','gpt-6.1-sol',Path(':memory:'))
        self.extractor=FakeExtractor()
        self.service=GeneratorService(self.settings,Store(':memory:'),self.extractor)
        self.client=TestClient(create_app(self.settings,self.service))
        self.client.__enter__()
    def tearDown(self):self.client.__exit__(None,None,None)

    def wait_job(self,job_id):
        for _ in range(100):
            response=self.client.get('/api/jobs/'+job_id).json()
            if response['status'] in ['completed','failed']:return response
        self.fail('Task did not complete')

    def confirm_pending(self, patient_id='p'):
        review=self.client.get(f'/api/patients/{patient_id}/review').json()
        if review.get('status') == 'pending':
            result=self.client.post(f'/api/patients/{patient_id}/review/confirm',json={'proposal_id':review['proposal']['proposal_id']})
            self.assertEqual(result.status_code,200,result.text)

    def test_queued_ingest_and_read_only_refresh(self):
        response=self.client.post('/api/ingest',json=request([source()]).model_dump())
        self.assertEqual(response.status_code,202)
        job=self.wait_job(response.json()['job_id']);self.assertEqual(job['status'],'completed',job)
        self.confirm_pending('p')
        view=self.client.get('/api/patients/p/pathway').json()
        count=len(self.extractor.calls)
        for endpoint in ['/api/patients/p/pathway','/api/patients/p/sources','/api/patients/p/history','/api/patients/p/changes','/api/patients']:
            self.assertEqual(self.client.get(endpoint).status_code,200)
        self.assertEqual(len(self.extractor.calls),count)
        self.assertEqual(view['version'],1);self.assertEqual(view['status'],'ready')

    def test_patient_view_refreshes_an_older_saved_presentation_summary(self):
        response=self.client.post('/api/ingest',json=request([source()]).model_dump())
        self.assertEqual(self.wait_job(response.json()['job_id'])['status'],'completed')
        self.confirm_pending('p')
        view=self.service.store.latest_view('p')
        view['summary']['presentation_version']='care-steps-1.2'
        for track in view['tracks']:
            for activity in track['activities']:
                activity.pop('source_operations',None)
        self.assertTrue(self.service.store.save_view('p',self.service.store.revision('p'),view))
        refreshed=self.client.get('/api/patients/p/pathway').json()
        self.assertEqual(refreshed['summary']['presentation_version'],PRESENTATION_VERSION)
        self.assertIn('patient_summary',refreshed)
        operations={source['key']:source['operation'] for source in self.service.store.source_history('p')}
        for track in refreshed['tracks']:
            for activity in track['activities']:
                self.assertEqual(activity['source_operations'],{key:operations[key] for key in activity['source_keys']})

    def test_key_absent_from_health_static_and_openapi(self):
        for endpoint in ['/api/health','/','/app.js','/styles.css','/openapi.json']:
            result=self.client.get(endpoint);self.assertEqual(result.status_code,200)
            self.assertNotIn(self.settings.api_key,result.text)
        self.assertEqual(self.client.get('/api/health').json()['model'],'gpt-6.1-sol')

    def test_evaluation_answers_are_rejected_at_public_ingestion_boundary(self):
        body=request([source()]).model_dump();body['records'][0]['sourcePayload']['expectedPathway']={'text':'answer'}
        self.assertEqual(self.client.post('/api/ingest',json=body).status_code,422)
        self.assertFalse(self.extractor.calls)

    def test_explicit_reset_and_unknown_scenario(self):
        self.assertEqual(self.client.post('/api/patients/p/reset').status_code,200)
        self.assertEqual(self.client.get('/api/patients/p/pathway').json()['status'],'empty')
        self.assertEqual(self.client.post('/api/cases/influenza/scenario',json={'scenario_id':'missing'}).status_code,404)

    def test_scenario_continues_one_delivery_at_a_time_and_rejects_external_ingest(self):
        response=self.client.post('/api/cases/influenza/scenario',json={'scenario_id':'influenza-booking-cancel'})
        job=self.wait_job(response.json()['job_id']);self.assertEqual(job['status'],'completed',job)
        review=self.client.get('/api/patients/syn-patient-flu-001/review').json()
        self.assertEqual(review['status'],'pending')
        self.assertEqual(review['proposed']['scenario_progress']['completed'],1)
        self.confirm_pending('syn-patient-flu-001')
        first=self.client.get('/api/patients/syn-patient-flu-001/pathway').json()
        self.assertEqual(first['scenario_progress']['completed'],1)
        self.assertEqual(first['scenario_progress']['total'],7)
        # A generic delivery cannot be mixed into an active scenario branch.
        extra=request([source()]).model_dump();extra['patient_id']='syn-patient-flu-001'
        extra['patient_bindings'][0]['patientId']='syn-patient-flu-001'
        incoming=self.client.post('/api/ingest',json=extra)
        self.assertEqual(incoming.status_code,409)
        # The active scenario continues from its cursor rather than restarting.
        response=self.client.post('/api/cases/influenza/advance',json={})
        job=self.wait_job(response.json()['job_id']);self.assertEqual(job['status'],'completed',job)
        self.confirm_pending('syn-patient-flu-001')
        second=self.client.get('/api/patients/syn-patient-flu-001/pathway').json()
        self.assertEqual(second['scenario_progress']['completed'],2)
        self.assertGreater(second['version'],first['version'])
        response=self.client.post('/api/cases/influenza/advance',json={'reset':True})
        self.assertEqual(self.wait_job(response.json()['job_id'])['status'],'completed')

    def test_scenario_continues_from_its_existing_checkpoint_without_erasing_patient_view(self):
        case=__import__('pathway_generator.cases',fromlist=['load_cases']).load_cases()['influenza']
        patient=case.patient_id
        for delivery in case.baseline[:6]:
            asyncio.run(self.service.ingest(case.request(delivery,patient)))
        before=self.client.get(f'/api/patients/{patient}/pathway').json()
        old_keys={source['key'] for source in self.service.store.source_history(patient)}
        self.assertEqual(len(old_keys),sum(len(item['recordKeys']) for item in case.baseline[:6]))

        response=self.client.post('/api/cases/influenza/scenario',json={'scenario_id':'influenza-booking-reschedule'})
        self.assertEqual(response.status_code,202,response.text)
        job=self.wait_job(response.json()['job_id'])
        self.assertEqual(job['status'],'completed',job)
        # The proposed change is pending; the patient's last confirmed view remains visible.
        still_published=self.client.get(f'/api/patients/{patient}/pathway').json()
        self.assertEqual(still_published['version'],before['version'])
        proposal=self.client.get(f'/api/patients/{patient}/review').json()['proposed']
        self.assertEqual(proposal['scenario_progress']['completed'],7)
        self.confirm_pending(patient)
        updated=self.client.get(f'/api/patients/{patient}/pathway').json()
        self.assertEqual(updated['scenario_progress']['completed'],7)
        self.assertTrue(old_keys.issubset({source['key'] for source in self.service.store.source_history(patient)}))

    def test_scenario_cannot_start_while_an_update_is_awaiting_review(self):
        # Receive one ordinary update and leave its proposal pending.
        response = self.client.post('/api/ingest', json=request([source()]).model_dump())
        self.assertEqual(self.wait_job(response.json()['job_id'])['status'], 'completed')
        patient = 'p'
        self.assertEqual(self.client.get(f'/api/patients/{patient}/review').json()['status'], 'pending')

        # Starting a separate demo branch must not replace that proposal.
        response = self.client.post('/api/cases/influenza/scenario', json={
            'patient_id': patient,
            'scenario_id': 'influenza-booking-reschedule',
        })
        self.assertEqual(response.status_code, 409)
        self.assertIn('Publish or reject', response.json()['detail'])
        self.assertEqual(self.client.get(f'/api/patients/{patient}/review').json()['status'], 'pending')

    def test_advance_cannot_receive_another_update_while_review_is_pending(self):
        patient = 'syn-patient-flu-001'
        response = self.client.post('/api/cases/influenza/advance', json={})
        self.assertEqual(self.wait_job(response.json()['job_id'])['status'], 'completed')
        self.assertEqual(self.client.get(f'/api/patients/{patient}/review').json()['status'], 'pending')

        response = self.client.post('/api/cases/influenza/advance', json={})
        self.assertEqual(response.status_code, 409)
        self.assertIn('Publish or reject', response.json()['detail'])

    def test_scenario_refuses_a_different_story_without_explicit_reset(self):
        case=__import__('pathway_generator.cases',fromlist=['load_cases']).load_cases()['influenza']
        patient=case.patient_id
        asyncio.run(self.service.ingest(case.request(case.baseline[0],patient)))
        before=self.client.get(f'/api/patients/{patient}/pathway').json()
        old_keys={source['key'] for source in self.service.store.source_history(patient)}
        response=self.client.post('/api/cases/influenza/scenario',json={'scenario_id':'influenza-booking-reschedule'})
        self.assertEqual(response.status_code,409)
        after=self.client.get(f'/api/patients/{patient}/pathway').json()
        self.assertEqual(after['version'],before['version'])
        self.assertEqual({source['key'] for source in self.service.store.source_history(patient)},old_keys)

    def test_scenario_reaches_terminal_state_without_replaying_last_delivery(self):
        response=self.client.post('/api/cases/influenza/scenario',json={'scenario_id':'influenza-booking-cancel'})
        self.assertEqual(self.wait_job(response.json()['job_id'])['status'],'completed')
        self.confirm_pending('syn-patient-flu-001')
        patient='/api/patients/syn-patient-flu-001/pathway'
        for expected in range(2,8):
            response=self.client.post('/api/cases/influenza/advance',json={})
            self.assertEqual(self.wait_job(response.json()['job_id'])['status'],'completed')
            self.confirm_pending('syn-patient-flu-001')
            view=self.client.get(patient).json()
            self.assertEqual(view['scenario_progress']['completed'],expected)
        final=self.client.get(patient).json()
        response=self.client.post('/api/cases/influenza/advance',json={})
        job=self.wait_job(response.json()['job_id'])
        self.assertEqual(job['status'],'completed',job)
        after=self.client.get(patient).json()
        self.assertEqual(after['version'],final['version'])
        self.assertEqual(after['source_state']['received_count'],final['source_state']['received_count'])
        # Starting the same sequence is an explicit replay from its first step.
        response=self.client.post('/api/cases/influenza/scenario',json={'scenario_id':'influenza-booking-cancel'})
        self.assertEqual(self.wait_job(response.json()['job_id'])['status'],'completed')
        self.confirm_pending('syn-patient-flu-001')
        restarted=self.client.get(patient).json()
        self.assertEqual(restarted['scenario_progress']['completed'],1)
        self.assertEqual(restarted['source_state']['received_count'],2)

    def test_scenario_retries_a_failed_step_without_advancing_the_cursor(self):
        self.extractor.fail.add('doc-flu-001-triage')
        response=self.client.post('/api/cases/influenza/scenario',json={'scenario_id':'influenza-sequential'})
        self.assertEqual(self.wait_job(response.json()['job_id'])['status'],'completed')
        proposed=self.client.get('/api/patients/syn-patient-flu-001/review').json()
        self.assertEqual(proposed['status'],'pending')
        self.assertTrue(any(i['code']=='extraction_failed' for i in proposed['proposed']['issues']))
        self.confirm_pending('syn-patient-flu-001')
        partial=self.client.get('/api/patients/syn-patient-flu-001/pathway').json()
        self.assertEqual(partial['scenario_progress']['completed'],1)
        self.extractor.fail.clear()
        response=self.client.post('/api/cases/influenza/advance',json={})
        self.assertEqual(self.wait_job(response.json()['job_id'])['status'],'completed')
        self.confirm_pending('syn-patient-flu-001')
        ready=self.client.get('/api/patients/syn-patient-flu-001/pathway').json()
        self.assertEqual(ready['status'],'ready')
        self.assertEqual(ready['scenario_progress']['completed'],1)

    def test_advance_retries_failed_final_extraction_after_full_import(self):
        patient='syn-patient-flu-001';self.extractor.fail.add('doc-flu-007-follow-up')
        response=self.client.post('/api/cases/influenza/import',json={})
        self.assertEqual(self.wait_job(response.json()['job_id'])['status'],'completed')
        proposed=self.client.get('/api/patients/'+patient+'/review').json()
        self.assertTrue(any(i['code']=='extraction_failed' for i in proposed['proposed']['issues']))
        self.confirm_pending(patient)
        first=self.client.get('/api/patients/'+patient+'/pathway').json()
        self.assertEqual(first['status'],'partial')
        self.extractor.fail.clear()
        response=self.client.post('/api/cases/influenza/advance',json={})
        self.assertEqual(self.wait_job(response.json()['job_id'])['status'],'completed')
        self.confirm_pending(patient)
        second=self.client.get('/api/patients/'+patient+'/pathway').json()
        self.assertEqual(second['status'],'ready')
        self.assertGreaterEqual(second['as_of'],first['as_of'])
        keys={f['source_key'] for t in second['tracks'] for a in t['activities'] for f in a['facts']}
        self.assertIn('doc-flu-007-follow-up',keys)

    def test_advance_retries_the_failed_baseline_update_before_moving_on(self):
        self.extractor.fail.add('doc-flu-001-triage')
        response=self.client.post('/api/cases/influenza/advance',json={})
        self.assertEqual(self.wait_job(response.json()['job_id'])['status'],'completed')
        proposed=self.client.get('/api/patients/syn-patient-flu-001/review').json()
        self.assertEqual(proposed['status'],'pending')
        self.assertTrue(any(i['code']=='extraction_failed' for i in proposed['proposed']['issues']))
        self.confirm_pending('syn-patient-flu-001')
        partial=self.client.get('/api/patients/syn-patient-flu-001/pathway').json()
        self.assertEqual(partial['delivery_progress']['completed'],1)
        self.extractor.fail.clear()
        response=self.client.post('/api/cases/influenza/advance',json={})
        self.assertEqual(self.wait_job(response.json()['job_id'])['status'],'completed')
        self.confirm_pending('syn-patient-flu-001')
        ready=self.client.get('/api/patients/syn-patient-flu-001/pathway').json()
        self.assertEqual(ready['status'],'ready')
        self.assertEqual(ready['delivery_progress']['completed'],1)
        self.assertEqual(ready['source_state']['received_count'],partial['source_state']['received_count'])

if __name__=='__main__':unittest.main()
