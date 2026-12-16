import asyncio
from copy import deepcopy
from pathlib import Path
import unittest
from fastapi.testclient import TestClient

from pathway_generator.app import create_app
from pathway_generator.config import Settings
from pathway_generator.demo_state import new_run
from pathway_generator.cases import load_cases
from pathway_generator.extraction import structured_extraction
from pathway_generator.models import BoundFact, Fact, SourceEnvelope
from pathway_generator.app import _reproject_published_view
from pathway_generator.knowledge_publication import load_published_knowledge_snapshot
from pathway_generator.presentation import PRESENTATION_VERSION, add_care_steps
from pathway_generator.projection import build_pathway
from pathway_generator.service import GeneratorService
from pathway_generator.store import Store
from test_generator_runtime import FakeExtractor, request, source


class ApiTests(unittest.TestCase):
    def catalog_signature(self):
        return self.client.get('/api/cases/influenza/demo-state').json()['scenario_catalog']['signature']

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

    def test_review_exposes_event_candidate_but_patient_pathway_does_not(self):
        response = self.client.post('/api/ingest', json=request([source(content='A new symptom was recorded.')]).model_dump())
        self.assertEqual(self.wait_job(response.json()['job_id'])['status'], 'completed')
        review = self.client.get('/api/patients/p/review').json()
        self.assertEqual(review['status'], 'pending')
        self.assertEqual(review['patient_content_candidate']['status'], 'draft')
        self.assertTrue(review['patient_content_candidate']['patient_content']['events_by_id'])
        preview = self.client.get('/api/patients/p/review/preview', params={
            'proposal_id': review['proposal']['proposal_id']}).json()
        self.assertNotIn('patient_content_candidate', preview['pathway'])
        self.confirm_pending('p')
        patient = self.client.get('/api/patients/p/pathway?audience=patient').json()
        self.assertNotIn('patient_content_candidate', patient)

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

    def test_saved_source_metadata_recovers_reason_from_exact_published_revision_only(self):
        original = source(content='The nurse discussed the report during the follow-up call.')
        original.sourcePayload.update(documentType='Nurse telephone note', amendmentReason='Clarify the report discussed.')
        job = self.client.post('/api/ingest', json=request([original]).model_dump()).json()
        self.assertEqual(self.wait_job(job['job_id'])['status'], 'completed')
        self.confirm_pending('p')
        saved = self.service.store.published_view('p')
        saved['source_documents']['report'].pop('metadata_version', None)
        saved['source_documents']['report'].pop('amendmentReason', None)
        self.assertTrue(self.service.store.save_view('p', self.service.store.revision('p'), saved))
        future = source(key='pending-note', revision='r2', predecessor='r1', operation='amend',
                        content='A different discussion was recorded.')
        future.sourcePayload.update(documentType='Nurse telephone note', amendmentReason='Pending reason must stay private.')
        job = self.client.post('/api/ingest', json=request([future], delivery='next').model_dump()).json()
        self.assertEqual(self.wait_job(job['job_id'])['status'], 'completed')
        before = deepcopy(self.service.store.published_view('p'))
        calls = len(self.extractor.calls)
        refreshed = self.client.get('/api/patients/p/pathway').json()
        self.assertEqual(refreshed['source_documents']['report']['amendmentReason'], 'Clarify the report discussed.')
        self.assertEqual(refreshed['source_documents']['report']['source_revision'], 'r1')
        self.assertNotIn('pending-note', refreshed['source_documents'])
        self.assertEqual(len(self.extractor.calls), calls)
        self.assertEqual(self.service.store.published_view('p'), before)

    def test_saved_machine_time_copy_refreshes_without_ai_or_republishing(self):
        timestamp = '2026-02-11T10:00:00Z'
        original = 'A result was recorded at ' + timestamp + '.'
        response = self.client.post('/api/ingest', json=request([source(content=original)]).model_dump())
        self.assertEqual(self.wait_job(response.json()['job_id'])['status'], 'completed')
        self.confirm_pending('p')
        view = self.service.store.published_view('p')
        view['summary']['presentation_version'] = 'generic-patient-overview-2.9.0'
        for track in view['tracks']:
            for activity in track['activities']:
                activity['patient_display']['facts_text'] = [original]
                activity['patient_display']['fact_copy'] = {f['fact_id']: original for f in activity['facts']}
        self.assertTrue(self.service.store.save_view('p', self.service.store.revision('p'), view))
        stored = deepcopy(self.service.store.published_view('p'))
        history = deepcopy(self.service.store.published_history('p'))
        sources = deepcopy(self.service.store.source_history('p'))
        calls = len(self.extractor.calls)

        refreshed = self.client.get('/api/patients/p/pathway?audience=patient').json()

        copies = [copy for track in refreshed['tracks'] for activity in track['activities']
                  for copy in activity['patient_display']['fact_copy'].values()]
        self.assertTrue(copies)
        self.assertTrue(all('Wednesday 11 February 2026 at 12:00' in copy for copy in copies))
        self.assertEqual(refreshed['version'], stored['version'])
        self.assertEqual(refreshed['summary']['presentation_version'], PRESENTATION_VERSION)
        self.assertEqual(len(self.extractor.calls), calls)
        self.assertEqual(self.service.store.published_view('p'), stored)
        self.assertEqual(self.service.store.published_history('p'), history)
        self.assertEqual(self.service.store.source_history('p'), sources)

    def test_published_reprojection_splits_only_confirmed_distinct_bookings(self):
        case = load_cases()["type1-diabetes"]
        source_records = [case.records[key] for key in (
            "arr-t1d-annual-labs-original", "arr-t1d-annual-review-original")]
        records = [record.model_copy(deep=True) for record in source_records]
        for record in records:
            record.identity.systemId = "synthetic"
            record.identity.sourcePatientId = "t1d"
        facts = []
        for source_record in records:
            extracted = structured_extraction(source_record)
            for index, fact in enumerate(extracted.facts, 1):
                facts.append(BoundFact(
                    **fact.model_dump(), fact_id=f"{source_record.key}-{index}",
                    source_key=source_record.key, source_revision=source_record.revisionId,
                    source_identity=source_record.identity.token(), organization_id=source_record.organizationId,
                    author_role=source_record.authorRole, authored_at=source_record.authoredAt,
                    clinical_time=source_record.clinicalTime, received_at="2026-03-06T12:00:00+02:00",
                    source_links=source_record.links))
        patient = "published-reprojection-patient"
        self.service.store.bind_patients(patient, [{"systemId": "synthetic", "sourcePatientId": "t1d", "patientId": patient}])
        self.service.store.ingest(patient, "published", "2026-03-06T12:00:00+02:00", records)
        published = add_care_steps(build_pathway(
            patient, facts, records, as_of="2026-03-06T12:00:00+02:00", version=1,
            knowledge_snapshot=load_published_knowledge_snapshot()))
        lab = next(activity for track in published["tracks"] for activity in track["activities"]
                   if any(f.get("scheduled_start") == "2026-03-05T07:30:00+02:00" for f in activity["facts"]))
        review = next(activity for track in published["tracks"] for activity in track["activities"]
                      if any(f.get("scheduled_start") == "2026-03-05T09:00:00+02:00" for f in activity["facts"]))
        merged = deepcopy(review)
        merged["facts"] = [*lab["facts"], *review["facts"]]
        merged["source_keys"] = sorted(set(lab["source_keys"] + review["source_keys"]))
        for track in published["tracks"]:
            if lab in track["activities"]:
                track["activities"].remove(lab)
            if review in track["activities"]:
                track["activities"].remove(review)
            if merged["track_id"] == track["id"]:
                track["activities"].append(merged)
        published["summary"]["projection_version"] = "2.1.5"
        published["source_state"] = {"current_keys": [record.key for record in records],
                                      "received_keys": [record.key for record in records],
                                      "received_count": len(records), "history_completeness": "full"}
        self.assertTrue(self.service.store.save_view(patient, self.service.store.revision(patient), published))
        before = deepcopy(self.service.store.published_view(patient))

        pending = records[1].model_copy(deep=True)
        pending.key = "pending-annual-labs-correction"
        pending.revisionId = "pending-r2"
        pending.operation = "correct"
        pending.predecessorRevisionId = records[1].revisionId
        self.service.store.ingest(patient, "pending", "2026-03-06T12:05:00+02:00", [pending], preserve_view=True)
        self.service.store.save_proposal(patient, self.service.store.revision(patient), deepcopy(before))
        response = self.client.get(f"/api/patients/{patient}/pathway?audience=patient")
        self.assertEqual(response.status_code, 200, response.text)
        rebuilt = response.json()
        self.assertIsNotNone(rebuilt)
        appointment_starts = sorted(
            activity.get("planned_start") for track in rebuilt["tracks"]
            for activity in track["activities"]
            if any(f.get("fact_type") == "appointment" for f in activity.get("facts", [])))
        self.assertIn("2026-03-05T07:30:00+02:00", appointment_starts)
        self.assertIn("2026-03-05T09:00:00+02:00", appointment_starts)
        self.assertNotIn("pending-annual-labs-correction", {
            fact.get("source_key") for track in rebuilt["tracks"]
            for activity in track["activities"] for fact in activity.get("facts", [])})
        self.assertTrue(rebuilt["review_pending"])
        self.assertEqual(self.service.store.published_view(patient), before)

    def test_saved_result_wait_refreshes_without_borrowing_transfer_or_pending_contact(self):
        transfer = "Ward staff will transfer you to the left-foot MRI at 10:40."
        done = "The left-foot MRI was performed from 11:05 to 11:35."
        record = source(content=transfer + " " + done)
        self.service.store.bind_patients('p', request([record]).patient_bindings)
        self.service.store.ingest('p', 'recorded-scan', '2026-05-01T11:40:00+03:00', [record])
        rows = [Fact(fact_type="work_plan", activity_type="care", activity_name="Left-foot MRI transfer",
                     care_track="foot", episode_id="foot-episode", phase="investigation", status="planned",
                     text=transfer, responsible_party="care_team", responsibility_text=transfer,
                     evidence_quotes=[transfer]),
                Fact(fact_type="procedure", activity_type="test", activity_name="Left-foot MRI",
                     care_track="foot", episode_id="foot-episode", phase="investigation", status="performed",
                     text=done, performed_start="2026-05-01T11:05:00+03:00",
                     performed_end="2026-05-01T11:35:00+03:00", evidence_quotes=[done])]
        facts = [BoundFact(**row.model_dump(), fact_id=f"scan-fact-{index}", source_key=record.key,
                           source_revision=record.revisionId, source_identity=record.identity.token(),
                           organization_id=record.organizationId, author_role=record.authorRole,
                           authored_at=record.authoredAt, clinical_time=record.clinicalTime,
                           received_at='2026-05-01T11:40:00+03:00', source_links=[])
                 for index, row in enumerate(rows)]
        view = add_care_steps(build_pathway('p', facts, [record],
            as_of='2026-05-01T11:40:00+03:00', version=1,
            knowledge_snapshot=load_published_knowledge_snapshot()))
        scan = next(a for t in view['tracks'] for a in t['activities'] if a['activity_type'] == 'test')
        scan['title'] = 'My recorded MRI'
        scan['patient_wording_overrides'] = {'title': scan['title']}
        view['summary']['presentation_version'] = 'generic-patient-overview-2.13.0'
        view['source_state'] = {'current_keys': [record.key], 'received_keys': [record.key],
                                'received_count': 1, 'history_completeness': 'full'}
        view['patient_summary']['home']['waiting'].update(
            responsibility_text=transfer, responsible_party='care_team')
        self.assertTrue(self.service.store.save_view('p', 1, view))
        before = deepcopy(self.service.store.published_view('p'))

        pending = record.model_copy(deep=True)
        pending.key, pending.revisionId = 'pending-result-contact', 'r2'
        pending.predecessorRevisionId, pending.operation = record.revisionId, 'correct'
        pending.sourcePayload['content'] = 'The doctor will call you about the MRI result at 15:00.'
        self.service.store.ingest('p', 'pending-result-contact', '2026-05-01T12:00:00+03:00',
                                  [pending], preserve_view=True)
        self.service.store.save_proposal('p', 2, deepcopy(view))
        history = deepcopy(self.service.store.published_history('p'))

        status = self.client.get('/api/patients/p/pathway-status').json()
        refreshed = self.client.get('/api/patients/p/pathway?audience=patient').json()

        self.assertEqual(status['presentation_version'], PRESENTATION_VERSION)
        waiting = refreshed['patient_summary']['home']['waiting']
        self.assertEqual(waiting['kind'], 'result')
        self.assertEqual(waiting['responsible_party'], 'unknown')
        self.assertNotIn(transfer, waiting['responsibility_text'])
        self.assertNotIn('15:00', waiting['responsibility_text'])
        self.assertTrue(refreshed['review_pending'])
        self.assertEqual(refreshed['version'], before['version'])
        self.assertEqual(refreshed['as_of'], before['as_of'])
        refreshed_scan = next(a for t in refreshed['tracks'] for a in t['activities'] if a['id'] == scan['id'])
        self.assertEqual(refreshed_scan['title'], 'My recorded MRI')
        self.assertEqual(self.service.store.published_view('p'), before)
        self.assertEqual(self.service.store.published_history('p'), history)
        self.assertFalse(self.extractor.calls)

    def test_published_reprojection_does_not_split_planned_and_completed_phone_facts(self):
        """A planned call and its completed record remain one phone story."""
        case = load_cases()["influenza"]
        patient = "published-phone-reprojection-patient"
        planned_source = case.records["arr-flu-follow-up-original"].model_copy(deep=True)
        completed_source = case.records["arr-flu-follow-up-fulfilled"].model_copy(deep=True)
        records = [planned_source, completed_source]
        self.service.store.bind_patients(patient, [{
            "systemId": planned_source.identity.systemId,
            "sourcePatientId": planned_source.identity.sourcePatientId,
            "patientId": patient,
        }])
        self.service.store.ingest(patient, "phone-reprojection", "2026-05-01T10:30:00+03:00", records)

        def bound(record, fact):
            return BoundFact(
                **fact.model_dump(), fact_id=record.key, source_key=record.key,
                source_revision=record.revisionId, source_identity=record.identity.token(),
                organization_id=record.organizationId, author_role=record.authorRole,
                authored_at=record.authoredAt, clinical_time=record.clinicalTime,
                received_at=record.authoredAt, source_links=record.links,
            )

        planned = Fact(
            fact_type="appointment", activity_type="contact", activity_name="Nurse follow-up call",
            care_track="influenza", phase="recovery", status="booked",
            text="A nurse follow-up call is booked.", evidence_quotes=[planned_source.sourcePayload["content"]],
            scheduled_start="2026-02-10T10:00:00+02:00", scheduled_end="2026-02-10T11:00:00+02:00",
            explicit_id="flu-follow-up",
            patient_action=True,
        )
        completed = Fact(
            fact_type="appointment", activity_type="contact", activity_name="Nurse follow-up call",
            care_track="influenza", phase="recovery", status="completed",
            text="The planned nurse follow-up call was completed.",
            evidence_quotes=[completed_source.sourcePayload["content"]],
            scheduled_start="2026-02-10T10:00:00+02:00", scheduled_end="2026-02-10T11:00:00+02:00",
            explicit_id="flu-follow-up",
        )
        facts = [bound(planned_source, planned), bound(completed_source, completed)]
        source_keys = [record.key for record in records]
        old_view = {
            "as_of": "2026-05-03T12:00:00+03:00",
            "version": 1,
            "issues": [],
            "summary": {"projection_version": "2.1.5"},
            "source_state": {
            "current_keys": [record.key for record in records],
            "received_keys": source_keys,
            "received_count": len(records), "history_completeness": "full",
            },
            "next_actions": [],
            "tracks": [{"id": "track", "activities": [{
                "id": "old-phone-card", "track_id": "track", "title": "Nurse follow-up call",
                "patient_explanation": "A nurse follow-up call is part of your care.",
                "source_keys": source_keys,
                "facts": [fact.model_dump(mode="json") for fact in facts],
            }]}],
        }
        before = deepcopy(old_view)
        self.assertIsNone(_reproject_published_view(
            patient, old_view, self.service.store, load_published_knowledge_snapshot(),
        ))
        self.assertEqual(old_view, before)

    def test_key_absent_from_health_static_and_openapi(self):
        for endpoint in ['/api/health','/','/app.js','/ui/base.css','/openapi.json']:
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
        self.assertEqual(self.client.post('/api/cases/influenza/scenario',json={'catalog_signature':self.catalog_signature(),'scenario_id':'missing'}).status_code,404)

    def test_scenario_continues_one_delivery_at_a_time_and_rejects_external_ingest(self):
        response=self.client.post('/api/cases/influenza/scenario',json={'catalog_signature':self.catalog_signature(),'scenario_id':'influenza-booking-cancel'})
        job=self.wait_job(response.json()['job_id']);self.assertEqual(job['status'],'completed',job)
        review=self.client.get('/api/patients/syn-patient-flu-001/review').json()
        self.assertEqual(review['status'],'pending')
        self.assertEqual(review['proposed']['scenario_progress']['completed'],1)
        self.confirm_pending('syn-patient-flu-001')
        first=self.client.get('/api/patients/syn-patient-flu-001/pathway').json()
        self.assertEqual(first['scenario_progress']['completed'],1)
        case=__import__('pathway_generator.cases',fromlist=['load_cases']).load_cases()['influenza']
        self.assertEqual(first['scenario_progress']['total'],len(case.source_deliveries(case.scenario_deliveries('influenza-booking-cancel'))))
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
        # 此测试明确建立新版运行检查点；旧数据本身不能自动冒充新版游标。
        run = new_run(case, patient, 'baseline', index=case.source_baseline_prefix('influenza-booking-reschedule'))
        self.assertTrue(self.service.store.save_demo_run(run))

        response=self.client.post('/api/cases/influenza/scenario',json={'catalog_signature':self.catalog_signature(),'scenario_id':'influenza-booking-reschedule'})
        self.assertEqual(response.status_code,202,response.text)
        job=self.wait_job(response.json()['job_id'])
        self.assertEqual(job['status'],'completed',job)
        # The proposed change is pending; the patient's last confirmed view remains visible.
        still_published=self.client.get(f'/api/patients/{patient}/pathway').json()
        self.assertEqual(still_published['version'],before['version'])
        proposal=self.client.get(f'/api/patients/{patient}/review').json()['proposed']
        # 从改期演示的检查点继续，只多收这一步改期记录。
        self.assertEqual(proposal['scenario_progress']['completed'],case.source_baseline_prefix('influenza-booking-reschedule')+1)
        self.confirm_pending(patient)
        updated=self.client.get(f'/api/patients/{patient}/pathway').json()
        self.assertEqual(updated['scenario_progress']['completed'],case.source_baseline_prefix('influenza-booking-reschedule')+1)
        self.assertTrue(old_keys.issubset({source['key'] for source in self.service.store.source_history(patient)}))

    def test_scenario_cannot_start_while_an_update_is_awaiting_review(self):
        # Receive one ordinary update and leave its proposal pending.
        response = self.client.post('/api/ingest', json=request([source()]).model_dump())
        self.assertEqual(self.wait_job(response.json()['job_id'])['status'], 'completed')
        patient = 'p'
        self.assertEqual(self.client.get(f'/api/patients/{patient}/review').json()['status'], 'pending')

        # Starting a separate demo branch must not replace that proposal.
        response = self.client.post('/api/cases/influenza/scenario', json={
            'catalog_signature': self.catalog_signature(),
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
        response=self.client.post('/api/cases/influenza/scenario',json={'catalog_signature':self.catalog_signature(),'scenario_id':'influenza-booking-reschedule'})
        self.assertEqual(response.status_code,409)
        after=self.client.get(f'/api/patients/{patient}/pathway').json()
        self.assertEqual(after['version'],before['version'])
        self.assertEqual({source['key'] for source in self.service.store.source_history(patient)},old_keys)

    def test_scenario_reaches_terminal_state_without_replaying_last_delivery(self):
        response=self.client.post('/api/cases/influenza/scenario',json={'catalog_signature':self.catalog_signature(),'scenario_id':'influenza-booking-cancel'})
        self.assertEqual(self.wait_job(response.json()['job_id'])['status'],'completed')
        self.confirm_pending('syn-patient-flu-001')
        patient='/api/patients/syn-patient-flu-001/pathway'
        case=__import__('pathway_generator.cases',fromlist=['load_cases']).load_cases()['influenza']
        total=len(case.source_deliveries(case.scenario_deliveries('influenza-booking-cancel')))
        for expected in range(2,total+1):
            response=self.client.post('/api/cases/influenza/advance',json={})
            self.assertEqual(self.wait_job(response.json()['job_id'])['status'],'completed')
            self.confirm_pending('syn-patient-flu-001')
            view=self.client.get(patient).json()
            self.assertEqual(view['scenario_progress']['completed'],expected)
        final=self.client.get(patient).json()
        response=self.client.post('/api/cases/influenza/advance',json={})
        self.assertEqual(response.status_code,409,response.text)
        after=self.client.get(patient).json()
        self.assertEqual(after['version'],final['version'])
        self.assertEqual(after['source_state']['received_count'],final['source_state']['received_count'])
        # Replaying must be explicit; merely selecting the running option cannot reset it.
        response=self.client.post('/api/cases/influenza/scenario',json={'catalog_signature':self.catalog_signature(),'scenario_id':'influenza-booking-cancel','reset':True})
        self.assertEqual(self.wait_job(response.json()['job_id'])['status'],'completed')
        self.confirm_pending('syn-patient-flu-001')
        restarted=self.client.get(patient).json()
        self.assertEqual(restarted['scenario_progress']['completed'],1)
        self.assertEqual(restarted['source_state']['received_count'],1)

    def test_scenario_retries_a_failed_step_without_advancing_the_cursor(self):
        self.extractor.fail.add('doc-flu-001-triage')
        response=self.client.post('/api/cases/influenza/scenario',json={'catalog_signature':self.catalog_signature(),'scenario_id':'influenza-sequential'})
        self.assertEqual(self.wait_job(response.json()['job_id'])['status'],'failed')
        proposed=self.client.get('/api/patients/syn-patient-flu-001/review').json()
        self.assertEqual(proposed['status'],'none')
        failed=self.client.get('/api/cases/influenza/demo-state').json()
        self.assertEqual(failed['progress']['received'],0)
        self.assertEqual(failed['progress']['inflight_step'],1)
        self.assertIsNone(self.service.store.published_view('syn-patient-flu-001'))
        self.extractor.fail.clear()
        response=self.client.post('/api/cases/influenza/advance',json={})
        self.assertEqual(self.wait_job(response.json()['job_id'])['status'],'completed')
        self.confirm_pending('syn-patient-flu-001')
        ready=self.client.get('/api/patients/syn-patient-flu-001/pathway').json()
        self.assertEqual(ready['status'],'ready')
        self.assertEqual(ready['scenario_progress']['completed'],1)

    def test_advance_retries_failed_final_extraction_after_full_import(self):
        case=__import__('pathway_generator.cases',fromlist=['load_cases']).load_cases()['influenza']
        patient=case.patient_id
        final_source=case.source_deliveries(case.baseline)[-1]['recordKeys'][-1]
        self.extractor.fail.add(final_source)
        response=self.client.post('/api/cases/influenza/import',json={'catalog_signature':self.catalog_signature()})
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
        self.assertIn(final_source,keys)

    def test_advance_retries_the_failed_baseline_update_before_moving_on(self):
        self.extractor.fail.add('doc-flu-001-triage')
        response=self.client.post('/api/cases/influenza/advance',json={})
        self.assertEqual(self.wait_job(response.json()['job_id'])['status'],'failed')
        proposed=self.client.get('/api/patients/syn-patient-flu-001/review').json()
        self.assertEqual(proposed['status'],'none')
        failed=self.client.get('/api/cases/influenza/demo-state').json()
        self.assertEqual(failed['progress']['received'],0)
        self.assertEqual(failed['progress']['inflight_step'],1)
        self.assertIsNone(self.service.store.published_view('syn-patient-flu-001'))
        received={s['key'] for s in self.service.store.source_history('syn-patient-flu-001')}
        self.extractor.fail.clear()
        response=self.client.post('/api/cases/influenza/advance',json={})
        self.assertEqual(self.wait_job(response.json()['job_id'])['status'],'completed')
        self.confirm_pending('syn-patient-flu-001')
        ready=self.client.get('/api/patients/syn-patient-flu-001/pathway').json()
        self.assertEqual(ready['status'],'ready')
        self.assertEqual(ready['delivery_progress']['completed'],1)
        self.assertEqual(ready['source_state']['received_count'],len(received))
        self.assertEqual({s['key'] for s in self.service.store.source_history('syn-patient-flu-001')},received)

if __name__=='__main__':unittest.main()


class OnDemandTranslationRetryTests(unittest.TestCase):
    """页面按需翻译：模型这次没译成的句子告诉页面“可以再试”；检查没通过的句子不必重试，按设计显示英文。"""
    setUp = ApiTests.setUp
    tearDown = ApiTests.tearDown
    wait_job = ApiTests.wait_job
    confirm_pending = ApiTests.confirm_pending

    def test_only_failed_model_calls_are_marked_for_retry(self):
        from unittest import mock
        from pathway_generator import content_translation
        # 两份记录，页面上才有两句需要模型翻译的句子（步骤名自带固定译文，不算）。
        xray = source(key="xray", content="X-ray performed. No fracture seen.").model_copy(
            update={"identity": {"systemId": "hospital", "sourcePatientId": "local", "recordId": "XR-1"}})
        response = self.client.post('/api/ingest', json=request([source(), xray]).model_dump())
        self.assertEqual(self.wait_job(response.json()['job_id'])['status'], 'completed')
        self.confirm_pending('p')
        from pathway_generator.appointment_phrases import fixed_translation
        # 步骤名等固定说法自带译文，不经模型；这里只看需要模型翻译的句子。
        texts = [text for text in content_translation.collect_texts(self.client.get('/api/patients/p/pathway?audience=patient').json())
                 if not fixed_translation(text, 'zh')]
        self.assertGreaterEqual(len(texts), 2)
        rejected, failed = texts[0], texts[1]
        self.service.store.put_cached(content_translation.cache_key(rejected, 'zh', self.settings.model),
                                      {'translation': '译文', 'back_translation': '回译不是英文',
                                       'issues': ['back_translation_not_english'], 'retried': True})

        async def nothing(*args, **kwargs):
            return {}

        with mock.patch.object(content_translation, 'translate_missing', nothing):
            result = self.client.post('/api/patients/p/translations/on-demand',
                                      json={'lang': 'zh', 'texts': [rejected, failed]}).json()
        self.assertEqual(result['translations'], {})
        self.assertEqual(result['retry_later'], [failed])

    def test_health_centre_directory_text_can_be_translated(self):
        """联系页卫生站目录里的开放时间和分线电话说明，患者看得到，必须允许按需翻译。"""
        from unittest import mock
        from pathway_generator import content_translation
        response = self.client.post('/api/ingest', json=request([source()]).model_dump())
        self.assertEqual(self.wait_job(response.json()['job_id'])['status'], 'completed')
        self.confirm_pending('p')
        directory = self.client.get('/api/health-centre-contacts').json()['cities'][0]['services']
        labels = [phone['label'] for service in directory for phone in service.get('phones', []) if phone.get('label')]
        hours = [line for service in directory for line in service.get('openingHours', [])]
        self.assertTrue(labels and hours)

        async def nothing(*args, **kwargs):
            return {}

        with mock.patch.object(content_translation, 'translate_missing', nothing):
            result = self.client.post('/api/patients/p/translations/on-demand',
                                      json={'lang': 'zh', 'texts': [labels[0], hours[0], 'Not on this page at all']}).json()
        self.assertEqual((result['accepted'], result['rejected']), (2, 1))

    def test_model_service_outage_asks_page_to_retry(self):
        """模型服务返回 502/503 或连不上时，不能变成 500 错误：没译成的句子交给页面稍后再试。"""
        from unittest import mock
        import httpx
        import openai
        from pathway_generator import content_translation
        response = self.client.post('/api/ingest', json=request([source()]).model_dump())
        self.assertEqual(self.wait_job(response.json()['job_id'])['status'], 'completed')
        self.confirm_pending('p')
        from pathway_generator.appointment_phrases import fixed_translation
        # 步骤名等固定说法自带译文，不经模型；这里只看需要模型翻译的句子。
        texts = [text for text in content_translation.collect_texts(self.client.get('/api/patients/p/pathway?audience=patient').json())
                 if not fixed_translation(text, 'zh')]

        async def outage(*args, **kwargs):
            raise openai.APIConnectionError(request=httpx.Request('POST', 'https://model.invalid/v1'))

        with mock.patch.object(content_translation, 'translate_missing', outage):
            reply = self.client.post('/api/patients/p/translations/on-demand', json={'lang': 'zh', 'texts': texts[:2]})
        self.assertEqual(reply.status_code, 200)
        self.assertEqual(reply.json()['retry_later'], texts[:2])
