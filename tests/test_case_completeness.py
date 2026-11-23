import json
import unittest
from datetime import datetime
from pathlib import Path

from scripts.export_fhir_fixtures import build_event_bundle

PATH = Path(__file__).resolve().parents[1] / 'data/synthetic/case-b-type1-diabetes-foot-debridement-v0.1.json'


class CaseCompletenessTests(unittest.TestCase):
    def setUp(self):
        self.case = json.loads(PATH.read_text(encoding='utf-8'))

    def test_standby_injections_are_conditional_orders_and_never_actual_administrations(self):
        prescriptions = [p for p in self.case['demoReviewedClinicalProjections'] if p['id'] in {'proj-assert-t1d-024-backup-basal', 'proj-assert-t1d-024-backup-rapid'}]
        self.assertEqual(len(prescriptions), 2)
        for prescription in prescriptions:
            self.assertEqual(prescription['resourceType'], 'MedicationRequest')
            self.assertTrue(prescription['dosageInstruction'][0].get('asNeededCodeableConcept'))
            self.assertFalse(any(p.get('resourceType') == 'MedicationAdministration' and prescription['id'] in str(p.get('request', '')) for p in self.case['demoReviewedClinicalProjections']))

    def test_mri_preparation_precedes_completion_and_diagnostic_report(self):
        events = self.case['inputEvents']
        def index(document):
            return next(i for i, event in enumerate(events) if document in event['sourceRecordIds'])
        planned = index('doc-t1d-033-mri-appointment-device-plan')
        completed = index('doc-t1d-034-mri-device-completion')
        report = index('doc-t1d-014-mri-report')
        self.assertLess(planned, completed)
        self.assertLess(completed, report)
        views = {v['basedOnEventId']: v['patientView'] for v in self.case['expectedPathway']['savedVersions']}
        before = next(n for n in views[events[planned]['eventId']]['nodes'] if n['nodeId'] == 'n-mri-device-management')
        after = next(n for n in views[events[completed]['eventId']]['nodes'] if n['nodeId'] == 'n-mri-device-management')
        self.assertEqual(before['status'], 'planned')
        self.assertNotIn('actualPeriod', before)
        self.assertEqual(after['status'], 'completed')
        self.assertLessEqual(datetime.fromisoformat(after['actualPeriod']['end']), datetime.fromisoformat(events[completed]['receivedAt']))

    def test_discharge_stage_does_not_infer_a_home_visit_for_daily_dressing_care(self):
        version = next(v for v in self.case['expectedPathway']['savedVersions']
                       if v['basedOnEventId'] == 't1d-run-024')
        view = version['patientView']
        self.assertNotIn('home care', view['currentStage'].casefold())
        daily_care = next(action for action in view['nextActions']
                          if 'change your dressing daily' in action['text'])
        self.assertIn('does not say where or at what time', daily_care['text'])
        self.assertIn('doc-t1d-029-discharge-care-instructions', daily_care['sourceReferences'])

    def test_sensor_plan_completes_with_its_handover_and_standby_plans_are_linked(self):
        planned_event = next(e for e in self.case['inputEvents'] if e['eventId'] == 't1d-run-mri-plan')
        completed_event = next(e for e in self.case['inputEvents'] if e['eventId'] == 't1d-run-mri-completed')
        def sensor(event):
            return next(x['resource'] for x in build_event_bundle(self.case, event)['entry'] if x['resource']['id'] == 'proj-assert-t1d-033-sensor')
        self.assertEqual(sensor(planned_event)['status'], 'active')
        self.assertEqual(sensor(completed_event)['status'], 'completed')
        history = next(p for p in self.case['demoReviewedClinicalProjections'] if p['id'] == 'proj-assert-t1d-033-sensor')['statusHistory']
        self.assertEqual(history[-1]['assertionId'], 'assert-t1d-034-handover')
        version = self.case['expectedPathway']['savedVersions'][-1]
        active = next(n for n in version['patientView']['nodes'] if n['nodeId'] == 'n-t1d-active')
        self.assertIn('MedicationRequest/proj-assert-t1d-024-backup-basal', active['referenceRefs'])
        self.assertIn('CarePlan/proj-assert-t1d-024-restart', active['referenceRefs'])
