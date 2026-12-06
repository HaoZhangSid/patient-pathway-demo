from copy import deepcopy
import unittest
from pathway_generator.presentation import (
    add_care_steps, build_patient_summary, patient_display, recorded_date,
    _group_medicine_instructions, _merge_protective_shoe_instructions,
    _patient_dressing_instructions, _journey_highlights, _summary_action,
    _fact_patient_text, _revision_result_changes, _result_change_evidence, _result_cards,
    _recent_completed, _compact_preparation, _practical_preparation,
    _copy_patient_item,
    _source_excerpt_patient_text, _ordinary_update, _patient_updates,
    _separate_procedure_responsibilities,
)


def activity(identifier,date,encounter=None):
    return {'id':identifier,'phase':'investigation','clinical_time':date,
        'source_keys':['source-'+identifier],'facts':[{'fact_id':'fact-'+identifier,'encounter_id':encounter}]}


def make_test_activity(identifier,title,status,fact_type,fact_status,when,track='diabetes',encounter=None):
    return {
        'id': identifier, 'title': title, 'track_id': track, 'activity_type': 'test',
        'phase': 'investigation', 'status': status, 'clinical_time': when,
        'facts': [{'fact_id': f'fact-{identifier}', 'activity_name': title,
            'fact_type': fact_type, 'status': fact_status, 'encounter_id': encounter}],
    }


class PresentationTests(unittest.TestCase):
    def test_staff_preparation_cannot_be_reintroduced_as_a_message_action(self):
        sent = {'fact_id': 'message', 'fact_type': 'communication', 'status': 'completed',
                'text': 'A message was sent to the patient.'}
        nurse = {'fact_id': 'nurse-task', 'fact_type': 'instruction', 'status': 'planned',
                 'text': 'The nurse will change the dressing daily.', 'patient_action': True,
                 'responsible_party': 'care_team', 'patient_use': 'detail'}
        patient = {'fact_id': 'patient-task', 'fact_type': 'instruction', 'status': 'planned',
                   'text': 'Do not soak the wound.', 'patient_action': True,
                   'responsible_party': 'patient', 'patient_use': 'action'}
        activity = {'id': 'care', 'instruction_applicability': {}, 'facts': [sent, nurse, patient]}

        _, kind, _, text = _ordinary_update([(activity, sent), (activity, nurse), (activity, patient)], {})

        self.assertEqual(kind, 'message')
        self.assertIn('Do not soak the wound', text)
        self.assertNotIn('nurse will change the dressing', text.lower())

    def test_procedure_preparation_keeps_staff_detail_out_of_patient_tasks(self):
        team = {'fact_id': 'team-plan', 'fact_type': 'order', 'status': 'planned',
                'text': 'The surgeon plans the wound procedure tomorrow.', 'patient_action': False}
        staff = {'fact_id': 'staff-preparation', 'fact_type': 'instruction', 'status': 'planned',
                 'text': 'The nurse manages insulin and glucose checks before transfer.',
                 'patient_action': True, 'responsible_party': 'care_team', 'patient_use': 'detail'}
        patient = {'fact_id': 'patient-preparation', 'fact_type': 'instruction', 'status': 'planned',
                   'text': 'Do not eat solid food from midnight.', 'patient_action': True,
                   'responsible_party': 'patient', 'patient_use': 'action'}
        activity = {'id': 'procedure', 'title': 'Wound debridement', 'activity_type': 'procedure',
                    'status': 'planned', 'facts': [team, staff, patient],
                    'instruction_applicability': {}}
        item = {'activity_id': 'procedure', 'patient_text': patient['text'],
                'texts': [patient['text']], 'fact_ids': [fact['fact_id'] for fact in (team, staff, patient)]}
        buckets = {'now': [item], 'waiting': []}

        _separate_procedure_responsibilities(buckets, {'procedure': activity})

        patient_items = [row for row in buckets['now'] if row.get('activity_id') == 'procedure']
        self.assertEqual(len(patient_items), 1)
        self.assertEqual(patient_items[0]['fact_ids'], ['patient-preparation'])
        self.assertIn('Do not eat solid food', patient_items[0]['patient_text'])
        self.assertNotIn('nurse manages', str(patient_items[0]).lower())

    def test_future_patient_instruction_is_visible_without_becoming_a_current_dose(self):
        text = ('From 4 February 2026 at 13:00 until 6 February 2026 at 23:59, '
                'take Recorded medicine 250 mg by mouth only if needed for pain, '
                'at least 6 hours apart, no more than 3 doses in 24 hours. '
                'No dose is required without pain.')
        medicine = {'fact_id': 'future-dose', 'fact_type': 'instruction', 'status': 'conditional',
                    'activity_name': 'Recorded medicine instructions', 'source_key': 'clarification',
                    'text': text, 'patient_action': True, 'responsible_party': 'patient',
                    'instruction_scope': {'kind': 'time_window', 'text': text, 'condition': 'Only if needed for pain',
                        'starts_at': '2026-02-04T13:00:00+02:00', 'ends_at': '2026-02-06T23:59:00+02:00'}}
        unrelated = [
            {**medicine, 'fact_id': 'staff', 'source_key': 'staff-source', 'responsible_party': 'care_team'},
            {**medicine, 'fact_id': 'historical', 'is_historical': True},
            {**medicine, 'fact_id': 'negated', 'is_negated': True},
            {**medicine, 'fact_id': 'ended', 'text': 'Earlier finished instruction.'},
        ]
        care = {'id': 'mixed-care', 'title': 'Recorded care', 'track_id': 'general',
                'activity_type': 'medication', 'phase': 'treatment', 'status': 'active',
                'clinical_time': '2026-02-04T12:55:00+02:00', 'source_keys': ['clarification', 'staff-source'],
                'facts': [medicine, *unrelated],
                'instruction_applicability': {fact['fact_id']: {'state': 'upcoming', 'reason': 'recorded_scope_not_started', 'scope_text': fact['text']}
                    for fact in [medicine, *unrelated]},
                'record_roles': {'staff': {'responsible_party': 'care_team'}}}
        care['instruction_applicability']['ended']['state'] = 'ended'
        # Current-only copies intentionally have no text for a future dose.
        care['temporal_instructions'] = {'future-dose': {'items': [{'state': 'upcoming', 'display_text': text}]}}
        view = {'tracks': [{'id': 'general', 'title': 'Recorded care', 'status': 'active',
                            'current_stage': 'treatment', 'activities': [care]}],
                'as_of': '2026-02-04T12:57:00+02:00', 'next_actions': []}
        original = deepcopy(medicine)

        summary = build_patient_summary(view)
        future = summary['upcoming_instructions']

        self.assertEqual(len(future), 1)
        item = future[0]
        self.assertEqual(item['fact_ids'], ['future-dose'])
        self.assertEqual(item['source_keys'], ['clarification'])
        self.assertEqual(item['instruction_lines'], [text])
        self.assertEqual(item['status_label'], 'Starts later')
        self.assertTrue(item['hide_activity_time'])
        self.assertFalse(item['patient_action'])
        self.assertIsNone(item['responsibility_label'])
        self.assertEqual(summary['today'], [])
        self.assertIsNone(summary['primary_next_action'])
        _copy_patient_item(item, {care['id']: care})
        self.assertEqual(item['instruction_lines'], [text])
        self.assertEqual(item['patient_text'], text)
        self.assertEqual(medicine, original)
        # It leaves the future entrance when its real applicability changes;
        # visibility must not freeze the earlier status into the fact.
        care['instruction_applicability']['future-dose']['state'] = 'conditional'
        self.assertEqual(build_patient_summary(view)['upcoming_instructions'], [])

    def test_supply_update_requires_an_actual_nonnegated_dispensing_fact(self):
        context = {'fact_id': 'supply-context', 'fact_type': 'context', 'status': 'confirmed',
                   'text': 'This instruction records no pharmacy dispensing, medicine administration or dose taken.',
                   'is_negated': True}
        act = {'id': 'supply', 'title': 'Medicine record', 'activity_type': 'medication', 'facts': [context]}
        self.assertNotEqual(_ordinary_update([(act, context)], {})[1], 'supplied')
        supplied = {'fact_id': 'supply-event', 'fact_type': 'dispensing', 'status': 'completed',
                    'text': 'The pharmacy supplied 12 tablets.'}
        self.assertEqual(_ordinary_update([(act, supplied)], {})[1], 'supplied')
        for invalid in ({'status': 'planned'}, {'is_historical': True}, {'is_negated': True}, {'fact_type': 'instruction'}):
            with self.subTest(invalid=invalid):
                self.assertNotEqual(_ordinary_update([(act, {**supplied, **invalid})], {})[1], 'supplied')

    def test_verified_replacement_update_prefers_the_new_instruction_over_receipt_and_negative_supply(self):
        text = 'From 13:00, take Recorded medicine 250 mg only if needed for pain; no more than 3 doses in 24 hours.'
        new = {'fact_id': 'new-instruction', 'fact_type': 'instruction', 'status': 'conditional',
               'source_key': 'clarification', 'text': text, 'patient_action': True}
        negative_supply = {'fact_id': 'no-supply', 'fact_type': 'context', 'status': 'confirmed',
                           'source_key': 'clarification', 'is_negated': True,
                           'text': 'No pharmacy dispensing or medicine use is recorded.'}
        receipt = {'fact_id': 'receipt', 'fact_type': 'communication', 'status': 'completed',
                   'source_key': 'clarification', 'text': 'Written clarification recorded.'}
        old = {'id': 'old-care', 'title': 'Earlier advice', 'activity_type': 'care',
               'facts': [{'fact_id': 'old-instruction', 'fact_type': 'instruction', 'source_key': 'old', 'text': 'Earlier advice.'}],
               'instruction_applicability': {'old-instruction': {'state': 'ended', 'reason': 'recorded_instruction_replaced',
                    'replacement_fact_ids': ['new-instruction'], 'replacement_source_keys': ['clarification']}}}
        medicine = {'id': 'new-care', 'track_id': 'general', 'title': 'Medicine advice', 'activity_type': 'medication',
                    'facts': [new, negative_supply]}
        communication = {'id': 'receipt-care', 'title': 'Clarification receipt', 'activity_type': 'communication',
                         'facts': [receipt]}
        acts = {a['id']: a for a in (old, medicine, communication)}
        view = {'last_update': {'source_keys': ['clarification'], 'documents': [{'key': 'clarification', 'operation': 'create'}]}}

        update = _patient_updates(view, acts)[0]

        self.assertEqual(update['kind'], 'updated')
        self.assertEqual(update['activity_id'], 'new-care')
        self.assertEqual(update['activity_ids'], ['new-care'])
        self.assertEqual(update['fact_ids'], ['new-instruction'])
        self.assertEqual(update['patient_title'], 'Your medicine instructions were clarified')
        self.assertIn('Earlier instructions were replaced', update['patient_text'])
        self.assertIn(text, update['patient_text'])
        self.assertNotIn('medicine supply', update['patient_title'])
        # Raw links or arrival alone are not a verified replacement.
        old['instruction_applicability'].clear()
        update = _patient_updates(view, acts)[0]
        self.assertNotEqual(update['patient_title'], 'Your medicine instructions were clarified')
        self.assertNotIn('Earlier instructions were replaced', update['patient_text'])
        old['instruction_applicability'] = {'old-instruction': {'state': 'ended', 'reason': 'recorded_instruction_replaced',
            'replacement_fact_ids': ['new-instruction']}}
        medicine['activity_type'] = 'care'
        self.assertEqual(_patient_updates(view, acts)[0]['patient_title'], 'Your care instructions were updated')

    def test_note_amendment_uses_source_reason_instead_of_incidental_wording_diff(self):
        reason = 'This note identifies the report discussed during the earlier call; the care plan is unchanged.'
        before = {'id': 'followup', 'title': 'Nurse follow-up', 'text': 'Fever ended on 6 February.',
                  'source_keys': ['original'], 'status': 'completed', 'activity_type': 'contact',
                  'facts': [{'fact_id': 'old', 'fact_type': 'outcome', 'text': 'Fever ended on 6 February.'}]}
        after = {**before, 'text': 'Fever ended on 6 February 2026.', 'track_id': 'respiratory',
                 'source_keys': ['clarification'], 'source_operations': {'clarification': 'amend'},
                 'facts': [{'fact_id': 'new', 'source_key': 'clarification', 'fact_type': 'outcome',
                            'activity_name': 'Fever ended', 'text': 'Fever ended on 6 February 2026.'}]}
        view = {'source_documents': {'clarification': {'amendmentReason': reason}},
                'last_update': {'patient_delta': {'source_keys': ['clarification'],
                    'documents': [{'key': 'clarification', 'operation': 'amend'}],
                    'change_details': [{'id': 'followup', 'type': 'updated', 'previous': before, 'current': after}]}}}
        update = _patient_updates(view, {'followup': after})[0]
        self.assertEqual(update['patient_text'], 'The hospital updated an earlier record. This page now shows the current version.')
        self.assertEqual(update['hospital_note'], reason)
        self.assertEqual(update['kind'], 'updated')
        self.assertEqual(update['patient_title'], 'Your care information was updated')
        self.assertIsNone(update['previous_text'])
        self.assertIsNone(update['current_text'])

    def test_completed_source_excerpt_reuses_only_its_unique_full_fact_wording(self):
        fact = {
            'fact_id': 'wound-finding', 'text': 'The nurse reviewed the left foot wound.',
            'patient_text': 'Your nurse checked the wound on your left foot.',
        }
        pair = ({'id': 'review'}, fact)
        source = deepcopy(fact)

        self.assertEqual(_source_excerpt_patient_text('Wound assessment: The nurse reviewed the left foot wound.', [pair]),
                         'Your nurse checked the wound on your left foot.')
        # A larger excerpt has another assertion. The wording for its first
        # sentence cannot silently replace the whole source passage.
        longer = 'The nurse reviewed the left foot wound. No fever was recorded.'
        self.assertIn('No fever was recorded.', _source_excerpt_patient_text(longer, [pair]))
        self.assertNotEqual(_source_excerpt_patient_text(longer, [pair]), fact['patient_text'])
        ambiguous = ({'id': 'another'}, {**fact, 'fact_id': 'another-finding'})
        self.assertNotEqual(_source_excerpt_patient_text(fact['text'], [pair, ambiguous]), fact['patient_text'])
        self.assertEqual(fact, source)

    def test_completion_update_uses_checked_wording_without_changing_booking_or_source(self):
        completed = {'fact_id': 'booking', 'fact_type': 'appointment', 'status': 'completed',
                     'text': 'Completion record: The nurse reviewed the left foot wound.',
                     'details': [{'name': 'Completion source id', 'value': 'review-source'},
                                 {'name': 'Status', 'value': 'fulfilled'}]}
        finding = {'fact_id': 'finding', 'fact_type': 'outcome', 'status': 'final',
                   'text': 'The nurse reviewed the left foot wound.',
                   'patient_text': 'Your nurse checked the wound on your left foot.'}
        # The completion fact also matches after its label is removed. Its
        # broader booking identity must not become a second patient rewrite.
        completed['text'] = 'Booking completed. Completion record: The nurse reviewed the left foot wound.'
        activity = {'id': 'booking-activity', 'title': 'Wound clinic review', 'facts': [completed]}
        pairs = [(activity, completed), ({'id': 'review'}, finding)]
        before = deepcopy(pairs)

        _, kind, _, text = _ordinary_update(pairs, {'completion_quote': finding['text']})

        self.assertEqual(kind, 'completed')
        self.assertEqual(text, finding['patient_text'])
        self.assertEqual(pairs, before)

    def test_display_language_covers_nested_messages_and_scope_but_keeps_evidence_original(self):
        raw = 'Early osteomyelitis cannot be excluded in the left foot.'
        evidence = {'scope_text': raw, 'evidence_quotes': [raw]}
        message = {'text': raw, 'source': {'content': raw}, 'patient_title': 'Osteomyelitis review'}
        item = {'patient_text': raw, 'facts_text': [raw], 'applicability': evidence,
                'related_messages': [message], 'references': [{'patient_text': raw, 'evidence_quotes': [raw]}]}

        _copy_patient_item(item, {})

        for text in (item['patient_text'], item['facts_text'][0], item['applicability']['scope_text'],
                     item['related_messages'][0]['patient_text'], item['references'][0]['patient_text']):
            self.assertIn('bone infection', text)
            self.assertIn('cannot be excluded', text)
            self.assertIn('left foot', text)
            self.assertNotIn('osteomyelitis', text.lower())
        self.assertIn('language_status', item)
        self.assertEqual(evidence, {'scope_text': raw, 'evidence_quotes': [raw]})
        self.assertEqual(message, {'text': raw, 'source': {'content': raw}, 'patient_title': 'Osteomyelitis review'})
        self.assertEqual(item['references'][0]['evidence_quotes'], [raw])

    def test_complex_insulin_keeps_dose_conditions_and_supplies_separate_term_explanations(self):
        raw = 'NovoRapid insulin pump basal rate 0.80 units/hour; give a correction bolus only if blood glucose is above 12 mmol/L.'
        item = {'patient_text': raw, 'fact_ids': []}

        _copy_patient_item(item, {})

        self.assertEqual(item['patient_text'], raw)
        self.assertTrue(item['language_explanations'])
        self.assertTrue(any('basal' in row['term'].lower() for row in item['language_explanations']))

    def test_report_linked_message_uses_its_own_fact_identity_and_fresh_wording(self):
        raw = 'The nurse reviewed the left foot wound.'
        message_fact = {'fact_id': 'message-fact', 'source_key': 'message-source', 'text': raw,
                        'patient_text': 'Your nurse checked the wound on your left foot.'}
        activities = {
            'report': {'facts': [{'fact_id': 'report-fact', 'source_key': 'report-source', 'text': raw,
                                  'patient_text': 'This is the report wording, not the message.'}]},
            'message': {'facts': [message_fact]},
        }
        linked = {'activity_id': 'message', 'activity_ids': ['message'], 'fact_ids': ['message-fact'],
                  'source_keys': ['message-source'], 'text': raw,
                  'patient_text': 'Earlier wording that should be refreshed.'}
        item = {'activity_id': 'report', 'fact_ids': ['report-fact'], 'related_messages': [linked],
                'references': [deepcopy(linked)]}
        original = deepcopy(linked)

        _copy_patient_item(item, activities)

        self.assertEqual(item['related_messages'][0]['patient_text'], message_fact['patient_text'])
        self.assertEqual(item['references'][0]['patient_text'], message_fact['patient_text'])
        self.assertEqual(linked, original)
        # An identity mismatch cannot borrow another record's checked copy.
        wrong = {**original, 'source_keys': ['different-revision']}
        second = {'related_messages': [wrong]}
        _copy_patient_item(second, activities)
        self.assertEqual(second['related_messages'][0]['patient_text'], original['patient_text'])

    def test_approved_human_title_and_explanation_are_kept_verbatim(self):
        title = 'Osteomyelitis check agreed with you'
        explanation = 'Your team explained this osteomyelitis assessment with you.'
        source = {'fact_id': 'finding', 'fact_type': 'result', 'status': 'final',
                  'text': 'Osteomyelitis was not confirmed.'}
        activity = {'id': 'review', 'track_id': 'foot', 'activity_type': 'test', 'status': 'final',
                    'title': title, 'text': source['text'], 'facts': [source],
                    'source_keys': ['review-source'],
                    'patient_wording_overrides': {'title': title, 'patient_explanation': explanation}}

        display = patient_display(activity)
        _copy_patient_item(display, {'review': activity})

        self.assertEqual(display['patient_title'], title)
        self.assertEqual(display['patient_text'], explanation)
        self.assertEqual(source['text'], 'Osteomyelitis was not confirmed.')

    def test_rebuilt_saved_view_uses_same_language_in_home_history_and_fact_details(self):
        raw = 'On 14 November, the left plantar wound was fully epithelialized with no drainage.'
        fact = {'fact_id': 'healing', 'fact_type': 'outcome', 'status': 'completed',
                'source_key': 'review', 'text': raw, 'patient_text': raw, 'evidence_quotes': [raw]}
        care = {'id': 'wound-review', 'title': 'Wound review', 'track_id': 'foot',
                'activity_type': 'care', 'phase': 'recovery', 'status': 'completed',
                'clinical_time': '2025-11-14T09:00:00+02:00', 'source_keys': ['review'],
                'text': raw, 'facts': [fact], 'patient_display': {'patient_text': raw}}
        view = {'patient_id': 'p', 'summary': {'presentation_version': 'old'}, 'next_actions': [],
                'as_of': '2025-11-14T09:15:00+02:00',
                'tracks': [{'id': 'foot', 'title': 'Foot care', 'status': 'active',
                            'current_stage': 'recovery', 'activities': [care]}]}
        original_fact = deepcopy(fact)

        add_care_steps(view)

        display = care['patient_display']
        copies = [display['patient_text'], display['fact_copy']['healing'],
                  view['tracks'][0]['journey'][0]['highlights'][0]['text']]
        for text in copies:
            self.assertIn('fully covered with new skin', text)
            self.assertIn('no drainage', text)
            self.assertNotIn('epithelialized', text)
        self.assertIn('healing', display['fact_language'])
        self.assertIn('language_status', view['patient_summary']['home'])
        self.assertEqual(fact, original_fact)

    def test_preparation_deduplicates_sentence_with_only_trailing_punctuation_difference(self):
        rows = _compact_preparation([
            "Arrive ten minutes before each appointment with identification, the medication list and meter",
            "Arrive ten minutes before each appointment with identification, the medication list and meter.",
            "No fasting was requested for these ordered tests.",
        ])

        self.assertEqual(rows.count("Arrive ten minutes before each appointment with identification, the medication list and meter"), 1)
        self.assertIn("No fasting was requested for these ordered tests.", rows)

    def test_preparation_keeps_distinct_time_from_long_booking_when_short_lines_repeat(self):
        rows = _practical_preparation([
            "The annual diabetes physician review was booked for 5 March 2026 at 09:00 at Specialist Outpatient Centre, entrance B, level 2, Diabetes Clinic reception 3, with blood and spot-urine collection at 07:30 at Specialist Outpatient Centre, entrance B, ground-floor sampling reception. Arrive ten minutes before each appointment with identification, the medication list and meter; no fasting was requested for these ordered tests.",
            "Arrive ten minutes before each appointment with identification, the medication list and meter",
            "No fasting was requested for these ordered tests.",
        ], {}, None)

        self.assertEqual(rows, [
            "No fasting was requested for these ordered tests.",
            "Arrive ten minutes before each appointment with identification, the medication list and meter",
            "The annual diabetes physician review was booked for 5 March 2026 at 09:00 at Specialist Outpatient Centre, entrance B, level 2, Diabetes Clinic reception 3, with blood and spot-urine collection at 07:30 at Specialist Outpatient Centre, entrance B, ground-floor sampling reception.",
        ])

    def test_care_note_result_is_not_presented_as_a_new_test_report(self):
        activity_row = make_test_activity(
            'foot-screen-history', 'Recorded foot-screen finding', 'final', 'result', 'final',
            '2025-03-04T09:00:00+02:00', track='diabetes')
        result = {
            'activity_ids': ['foot-screen-history'], 'source_kind': 'care_record',
            'clinical_time': '2025-03-04T09:00:00+02:00',
            'patient_title': 'Result in your care record',
        }

        self.assertEqual(_recent_completed([activity_row], [result]), [])

    def test_completed_sample_booking_is_not_a_second_recent_completion(self):
        booking = {
            'id': 'sample-booking', 'title': 'Nasopharyngeal respiratory virus PCR panel collection',
            'track_id': 'respiratory', 'activity_type': 'test', 'status': 'completed',
            'clinical_time': '2026-02-04T09:47:00+02:00', 'source_keys': ['arr-flu-sample-fulfilled'],
            'facts': [{'fact_id': 'booking', 'fact_type': 'appointment', 'status': 'completed',
                       'source_key': 'arr-flu-sample-fulfilled', 'text': 'The sample collection was fulfilled.',
                       'details': [{'name': 'completionSourceId', 'value': 'doc-flu-003-specimen-collection'}]}],
        }
        sample = {
            'id': 'sample-collected', 'title': 'Nasopharyngeal specimen collection',
            'track_id': 'respiratory', 'activity_type': 'procedure', 'status': 'completed',
            'clinical_time': '2026-02-04T09:47:00+02:00', 'source_keys': ['doc-flu-003-specimen-collection'],
            'facts': [{'fact_id': 'sample', 'fact_type': 'procedure', 'status': 'completed',
                       'source_key': 'doc-flu-003-specimen-collection', 'text': 'A nose sample was collected.'}],
        }

        recent = _recent_completed([booking, sample], [])

        self.assertEqual([item['patient_title'] for item in recent], ['Sample collected'])

    def test_sample_collection_booking_stays_visible_without_matching_completion_source(self):
        booking = {
            'id': 'sample-booking', 'title': 'Nasopharyngeal respiratory virus PCR panel collection',
            'track_id': 'respiratory', 'activity_type': 'test', 'status': 'completed',
            'clinical_time': '2026-02-04T09:47:00+02:00', 'source_keys': ['arr-flu-sample-fulfilled'],
            'facts': [{'fact_id': 'booking', 'fact_type': 'appointment', 'status': 'completed',
                       'source_key': 'arr-flu-sample-fulfilled', 'text': 'The sample collection was fulfilled.',
                       'details': [{'name': 'completionSourceId', 'value': 'doc-flu-003-specimen-collection'}]}],
        }
        unrelated_sample = {
            'id': 'sample-collected', 'title': 'Nasopharyngeal specimen collection',
            'track_id': 'respiratory', 'activity_type': 'procedure', 'status': 'completed',
            'clinical_time': '2026-02-04T09:47:00+02:00', 'source_keys': ['different-collection-record'],
            'facts': [{'fact_id': 'sample', 'fact_type': 'procedure', 'status': 'completed',
                       'source_key': 'different-collection-record', 'text': 'A nose sample was collected.'}],
        }

        recent = _recent_completed([booking, unrelated_sample], [])

        self.assertEqual(len(recent), 2)
        self.assertEqual({tuple(item['source_keys']) for item in recent},
                         {('arr-flu-sample-fulfilled',), ('different-collection-record',)})

    def test_updated_result_change_details_keep_before_and_after_text(self):
        changes = _revision_result_changes([{
            'id': 'report', 'type': 'updated',
            'previous': {'title': 'Respiratory virus report', 'text': 'Influenza A was detected in your sample.',
                         'source_keys': ['report-original']},
            'current': {'title': 'Respiratory virus report', 'text': 'Influenza A was not detected in your sample.',
                        'source_keys': ['report-corrected']},
        }], {'report'})
        self.assertEqual(changes, [{
            'previous_text': 'Influenza A was detected in your sample.',
            'current_text': 'Influenza A was not detected in your sample.',
            'previous_source_key': 'report-original',
            'source_key': 'report-corrected',
        }])

    def test_result_change_evidence_ignores_sentence_grammar_for_unchanged_negative_result(self):
        activity = {
            'id': 'report', 'activity_type': 'test', 'source_keys': ['corrected'],
            'facts': [{
                'fact_id': 'new', 'source_key': 'corrected', 'source_identity': 'sars',
                'fact_type': 'result', 'status': 'final', 'evidence_quotes': ['current'],
                'text': 'SARS-CoV-2 RNA was not detected in your sample.',
            }],
            'history': [{ 'activity': {'facts': [{
                'fact_id': 'old', 'source_key': 'original', 'source_identity': 'sars',
                'fact_type': 'result', 'status': 'final', 'evidence_quotes': ['earlier'],
                'text': 'SARS-CoV-2 RNA not detected.',
            }]}}],
        }
        self.assertEqual(_result_change_evidence(activity), [])

    def test_secure_message_copy_is_not_a_second_report_card(self):
        formal = {
            'id': 'formal-report', 'title': 'Final respiratory-virus PCR report',
            'track_id': 'respiratory', 'episode_ids': ['episode-1'], 'encounter_ids': ['sample-1'],
            'activity_type': 'test', 'status': 'final', 'clinical_time': '2026-02-04T11:58:00+02:00',
            'source_keys': ['doc-flu-004-pcr-report'], 'facts': [
                {'fact_id': 'a', 'source_key': 'doc-flu-004-pcr-report', 'fact_type': 'result', 'status': 'final',
                 'activity_name': 'Influenza A RNA', 'text': 'Influenza A RNA was detected.'},
                {'fact_id': 'b', 'source_key': 'doc-flu-004-pcr-report', 'fact_type': 'result', 'status': 'final',
                 'activity_name': 'Influenza B RNA', 'text': 'Influenza B RNA was not detected.'},
            ],
        }
        message = {
            'id': 'message-result', 'title': 'Secure patient portal message',
            'track_id': 'respiratory', 'episode_ids': ['episode-1'], 'encounter_ids': ['contact-1'],
            'activity_type': 'test', 'status': 'final', 'clinical_time': '2026-02-04T12:42:00+02:00',
            'source_keys': ['doc-flu-006-patient-message'], 'facts': [{
                'fact_id': 'message-a', 'source_key': 'doc-flu-006-patient-message', 'fact_type': 'result',
                'status': 'final', 'activity_name': 'Influenza A RNA',
                'source_links': [{'relation': 'about-report', 'recordKey': 'doc-flu-004-pcr-report'}],
                'text': 'The message says influenza A was detected in your sample.',
            }],
        }
        cards = _result_cards([formal, message])
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]['source_label'], 'Laboratory report')
        self.assertEqual(cards[0]['source_labels'], ['Laboratory report'])
        self.assertEqual(cards[0]['source_keys'], ['doc-flu-004-pcr-report'])
        self.assertEqual(cards[0]['fact_ids'], ['a', 'b'])
        self.assertEqual(cards[0]['related_messages'][0]['source_keys'], ['doc-flu-006-patient-message'])
        self.assertTrue(cards[0]['has_message_copy'])
        self.assertEqual(cards[0]['result_lines'], [
            'Influenza A RNA was detected.',
            'Influenza B RNA was not detected.',
        ])
        self.assertEqual(cards[0]['patient_detail_lines'], [
            'Influenza A virus was detected.',
            'Influenza B virus was not detected.',
        ])
        self.assertNotIn('message says', ' '.join(cards[0]['result_lines']).lower())

    def test_patient_result_details_use_plain_negative_words_and_drop_status_row(self):
        report = {
            'id': 'virus-report', 'title': 'Final respiratory-virus PCR report',
            'track_id': 'respiratory', 'activity_type': 'test', 'status': 'final',
            'clinical_time': '2026-02-04T11:58:00+02:00',
            'source_keys': ['lab-report'], 'facts': [
                {'fact_id': 'a', 'source_key': 'lab-report', 'fact_type': 'result',
                 'status': 'final', 'activity_name': 'Influenza A RNA',
                 'text': 'Influenza A RNA: Detected.'},
                {'fact_id': 'covid', 'source_key': 'lab-report', 'fact_type': 'result',
                 'status': 'final', 'activity_name': 'SARS-CoV-2 RNA',
                 'text': 'SARS-CoV-2 RNA: Not detected.'},
                {'fact_id': 'status', 'source_key': 'lab-report', 'fact_type': 'result',
                 'status': 'final', 'activity_name': 'Report status',
                 'text': 'Final respiratory-virus PCR report.'},
            ],
        }
        card = _result_cards([report])[0]
        self.assertEqual(card['patient_detail_lines'], [
            'Influenza A virus was detected.', 'COVID-19 virus was not detected.',
        ])

    def test_cached_patient_wording_gets_the_same_plain_language_rules(self):
        fact = {
            'text': 'Wear the off-loading shoe whenever standing or walking, limit walking to essential short distances, use heel weight-bearing as demonstrated, and do not walk barefoot.',
            'patient_text': 'Use the shoe whenever standing or walking. Limit walking to essential short distances, use heel weight-bearing as demonstrated, and do not walk barefoot.',
        }

        result = _fact_patient_text(fact)

        self.assertIn('put weight on your heel, as you were shown', result)
        self.assertNotIn('weight-bearing', result)
        self.assertEqual(fact['text'], 'Wear the off-loading shoe whenever standing or walking, limit walking to essential short distances, use heel weight-bearing as demonstrated, and do not walk barefoot.')

    def test_recent_booked_foot_visit_keeps_focus_on_foot_care_when_tracks_tie(self):
        diabetes = {'id': 'diabetes-activity', 'track_id': 'diabetes', 'activity_type': 'care',
                    'phase': 'ongoing', 'status': 'active', 'clinical_time': '2025-10-08T12:50:00+03:00',
                    'facts': []}
        foot = {'id': 'foot-activity', 'track_id': 'foot', 'activity_type': 'care',
                'phase': 'recovery', 'status': 'active', 'clinical_time': '2025-10-08T12:50:00+03:00',
                'facts': []}
        summary = build_patient_summary({'as_of': '2025-10-08T13:05:00+03:00', 'tracks': [
            {'id': 'diabetes', 'title': 'Diabetes care', 'status': 'active', 'current_stage': 'ongoing', 'activities': [diabetes]},
            {'id': 'foot', 'title': 'Foot care', 'status': 'active', 'current_stage': 'recovery', 'activities': [foot]},
        ], 'next_actions': [{'activity_id': 'foot-visit', 'track_id': 'foot', 'status': 'booked',
                             'scheduled_start': '2025-10-09T08:00:00+03:00', 'text': 'A nurse will visit.'}]})
        self.assertEqual(summary['current_stage']['track_id'], 'foot')

    def test_related_prescription_instructions_keep_all_safety_lines(self):
        def med_activity(identifier, text, details=None):
            return {'id': identifier, 'track_id': 'foot', 'activity_type': 'medication', 'phase': 'treatment',
                    'status': 'ordered', 'facts': [{'fact_id': identifier + '-fact', 'fact_type': 'instruction',
                        'source_key': 'prescription', 'text': text, 'details': details or []}]}
        details = [{'name': 'Medication', 'value': 'Flucloxacillin Orion'},
                   {'name': 'Strength and formulation', 'value': '750 mg tablets'},
                   {'name': 'Dose, route and frequency', 'value': 'One tablet by mouth three times daily'}]
        activities = {
            'prescription': med_activity('prescription', 'Flucloxacillin Orion 750 mg tablets prescribed: take one tablet orally three times daily from 8 October through the last doses on 18 October 2025.', details),
            'first': med_activity('first', 'Take the first oral dose on 8 October 2025 at 15:00, followed by a dose at 23:00.'),
            'regular': med_activity('regular', 'From 9 through 18 October 2025, take doses at 07:00, 15:00 and 23:00.'),
            'water': med_activity('water', 'Take each tablet with a full glass of water (250 mL).'),
        }
        def item(identifier, title, text):
            return {'activity_id': identifier, 'track_id': 'foot', 'activity_type': 'medication',
                    'title': title, 'patient_text': text, 'texts': [text], 'source_keys': ['prescription'],
                    'fact_ids': [identifier + '-fact']}
        grouped = _group_medicine_instructions([item('prescription', 'Flucloxacillin prescription', activities['prescription']['facts'][0]['text'])], activities,
                                               [item('first', 'Flucloxacillin first-day dosing', activities['first']['facts'][0]['text']),
                                                item('regular', 'Flucloxacillin subsequent dosing', activities['regular']['facts'][0]['text']),
                                                item('water', 'Flucloxacillin water instruction', activities['water']['facts'][0]['text'])])
        self.assertEqual(len(grouped), 1)
        self.assertEqual(grouped[0]['activity_ids'], ['prescription', 'first', 'regular', 'water'])
        self.assertEqual(grouped[0]['medicine_summary']['precautions'], ['Take each tablet with a full glass of water (250 mL).'])

    def test_repeated_protective_shoe_cards_become_one_concrete_action(self):
        items = [
            {'activity_id': 'summary', 'patient_title': 'Walking with your protective shoe',
             'texts': ['Instructions for device use and weight-bearing are recorded in the attached discharge plan.'],
             'fact_ids': ['summary-fact'], 'source_keys': ['summary-source']},
            {'activity_id': 'discharge', 'patient_title': 'Walking with your protective shoe',
             'texts': ['Wear the protective shoe whenever standing or walking, and do not walk barefoot.'],
             'fact_ids': ['discharge-fact'], 'source_keys': ['discharge-source']},
        ]
        merged = _merge_protective_shoe_instructions(items, {})
        self.assertEqual(len(merged), 1)
        self.assertIn('Wear the protective shoe whenever standing or walking, and do not walk barefoot.', merged[0]['texts'])
        self.assertIn('summary-fact', merged[0]['fact_ids'])

    def test_current_dressing_card_uses_recorded_service_without_inventing_home_visits(self):
        nurse = {
            'id': 'nurse-handover', 'track_id': 'foot', 'status': 'active',
            'clinical_time': '2025-10-08T12:50:00+03:00', 'source_keys': ['handover'],
            'facts': [{
                'fact_id': 'nurse-plan', 'fact_type': 'instruction', 'patient_action': False,
                'authored_at': '2025-10-08T12:50:00+03:00',
                'text': 'Dressing plan: Until the 10 October wound-clinic review, the wound-care service is to change the dressing daily: remove the old dressing, cleanse gently with sterile saline, apply the prescribed non-adherent contact layer and absorbent cover, and replace it earlier if wet or soiled. Do not soak the wound. The record does not assign separate appointment times for each dressing change.',
                'source_key': 'handover',
            }, {
                'fact_id': 'protect', 'fact_type': 'instruction', 'patient_action': True,
                'text': 'Do not soak the wound.', 'source_key': 'handover',
            }, {
                'fact_id': 'nurse-plan-summary', 'fact_type': 'instruction', 'patient_action': False,
                'authored_at': '2025-10-08T12:50:00+03:00',
                'text': 'Until the 10 October wound-clinic review, the wound-care service is to change the dressing daily, removing the old dressing, gently cleansing with sterile saline, and applying the prescribed non-adherent contact layer and absorbent cover. Replace earlier if wet or soiled.',
                'source_key': 'handover',
            }],
        }
        continued = {
            'id': 'review-plan', 'track_id': 'foot', 'status': 'active',
            'clinical_time': '2025-10-10T10:00:00+03:00', 'source_keys': ['review'],
            'facts': [{
                'fact_id': 'continued-plan', 'fact_type': 'instruction',
                'text': "Dressing order and coordination: After reviewing the nurse findings, the wound physician continued one dressing change daily through 19 October. A wound-clinic dressing change counts as that day's change, so a second nursing change is not needed on clinic days.",
                'source_key': 'review',
            }],
        }
        review = {
            'id': 'review', 'track_id': 'foot', 'status': 'performed',
            'clinical_time': '2025-10-10T10:00:00+03:00',
            'facts': [{'fact_id': 'dressing-done', 'fact_type': 'procedure', 'status': 'performed',
                       'text': 'The wound dressing was changed.', 'clinical_time': '2025-10-10T10:00:00+03:00'}],
        }
        item = {'activity_id': 'nurse-handover', 'track_id': 'foot', 'patient_title': 'Wound dressing care',
                'patient_text': nurse['facts'][0]['text'], 'texts': [nurse['facts'][0]['text']],
                'preparation': [nurse['facts'][0]['text']], 'source_keys': ['handover'], 'fact_ids': ['nurse-plan', 'protect'],
                'scheduled_start': '2025-10-09T08:00:00+03:00', 'scheduled_end': '2025-10-09T10:00:00+03:00', 'arrival_time': None}
        related = [{'activity_id': 'review-plan', 'source_keys': ['review']}]
        items = _patient_dressing_instructions([item], {a['id']: a for a in (nurse, continued, review)}, related)
        current = items[0]
        self.assertIsNone(current['scheduled_start'])
        self.assertEqual(current['preparation'], ['Do not soak the wound.'])
        current_nurse_text = ' '.join(current['care_team_instruction_lines'])
        self.assertNotIn('10 October', current_nurse_text)
        self.assertNotIn('9 October', current_nurse_text)
        self.assertIn('wound-care service changes the dressing daily through 19 October', ' '.join(current['instruction_lines']))
        self.assertNotIn('home visit', ' '.join(current['instruction_lines']).lower())
        self.assertNotIn('district nurse', ' '.join(current['instruction_lines']).lower())
        self.assertEqual(len(current['care_team_instruction_lines']), 1)
        self.assertIn('cleanse gently with sterile saline', ' '.join(current['care_team_instruction_lines']))

    def test_unconfirmed_symptom_relief_is_information_not_a_medicine_task(self):
        medicine = {
            'id': 'symptom-relief', 'title': 'Symptom-relief medication instructions',
            'track_id': 'respiratory', 'activity_type': 'medication', 'phase': 'treatment',
            'status': 'active', 'clinical_time': '2026-05-02T10:00:00+03:00',
            'source_keys': ['doctor-note'], 'facts': [{
                'fact_id': 'medicine-fact', 'fact_type': 'instruction', 'status': 'active',
                'text': 'Use symptom-relief medicine only as discussed with the clinician and according to product instructions. No specific product or dose is recorded.',
                'source_key': 'doctor-note', 'patient_action': True,
            }],
        }
        summary = build_patient_summary({'as_of': '2026-05-02T10:00:00+03:00',
            'tracks': [{'id': 'respiratory', 'title': 'Respiratory care', 'status': 'active',
                'current_stage': 'treatment', 'activities': [medicine]}],
            'next_actions': [{'activity_id': 'symptom-relief', 'track_id': 'respiratory',
                'fact_id': 'medicine-fact', 'status': 'active', 'text': medicine['facts'][0]['text']}],
        })
        self.assertEqual(summary['today'], [])
        self.assertEqual(len(summary['sections']['information']), 1)
        item = summary['sections']['information'][0]
        self.assertEqual(item['patient_title'], 'Symptom relief')
        self.assertIsNone(item['responsibility_label'])
        self.assertIn('does not name a medicine or dose', item['patient_text'])

    def test_phone_booking_without_end_time_does_not_look_like_a_time_window(self):
        call = {
            'id': 'follow-up', 'title': 'Care follow-up', 'track_id': 'respiratory',
            'activity_type': 'contact', 'phase': 'recovery', 'status': 'booked',
            'clinical_time': '2026-05-02T10:00:00+03:00',
            'planned_start': '2026-05-10T10:00:00+03:00', 'planned_end': None,
            'source_keys': ['booking'],
            'facts': [{'fact_id': 'booking-fact', 'fact_type': 'appointment', 'status': 'booked',
                'source_key': 'booking', 'text': 'A nurse follow-up telephone call is booked for 10 May at 10:00.',
                'details': [{'name': 'location', 'value': 'Telephone'}]}],
        }
        display = patient_display(call, [call])
        self.assertEqual(display['patient_title'], 'Nurse follow-up call')
        self.assertEqual(display['contact']['period_label'], 'Start time')
        self.assertIsNone(display['scheduled_end'])

    def test_rescheduled_nurse_booking_keeps_the_care_subject_instead_of_change_label(self):
        call = {
            'id': 'follow-up', 'title': 'Care follow-up', 'track_id': 'respiratory',
            'activity_type': 'contact', 'phase': 'assessment', 'status': 'booked',
            'clinical_time': '2026-02-04T12:28:00+02:00',
            'planned_start': '2026-02-11T10:00:00+02:00', 'planned_end': None,
            'source_keys': ['old-booking', 'reschedule'],
            'facts': [
                {'fact_id': 'old', 'fact_type': 'appointment', 'status': 'booked',
                 'source_key': 'old-booking', 'activity_name': 'Nurse follow-up telephone call',
                 'patient_title': 'Booked nurse call',
                 'text': 'The nurse follow-up telephone call was booked for 10 February.'},
                {'fact_id': 'moved', 'fact_type': 'appointment', 'status': 'booked',
                 'source_key': 'reschedule', 'activity_name': 'Care follow-up',
                 'patient_title': 'Appointment moved',
                 'text': 'The appointment was moved to 11 February.'},
            ],
        }
        display = patient_display(call, [call])
        self.assertEqual(display['patient_title'], 'Nurse follow-up call')
        view = {'tracks': [{'id': 'respiratory', 'title': 'Respiratory care', 'status': 'active',
                            'current_stage': 'assessment', 'activities': [call]}],
                'next_actions': [{'activity_id': 'follow-up', 'fact_id': 'moved', 'status': 'booked',
                                  'scheduled_start': call['planned_start'], 'source_keys': ['reschedule']}],
                'last_update': {'source_keys': ['reschedule'], 'documents': [{'key': 'reschedule', 'operation': 'reschedule'}],
                                'change_details': [{'id': 'follow-up', 'type': 'updated',
                                                    'previous': {'planned_start': '2026-02-10T10:00:00+02:00'}}]}}
        summary = build_patient_summary(view)
        self.assertEqual(summary['next_arrangement']['patient_title'], 'Nurse follow-up call')
        self.assertEqual(summary['updates'][0]['patient_title'], 'Appointment moved')

    def test_flu_visit_preparation_is_split_into_short_patient_actions(self):
        visit = {
            'id': 'visit', 'title': 'Physician assessment', 'track_id': 'respiratory',
            'activity_type': 'contact', 'phase': 'assessment', 'status': 'booked',
            'clinical_time': '2026-05-02T08:00:00+03:00',
            'planned_start': '2026-05-02T09:00:00+03:00',
            'location': 'North Health Centre, respiratory desk', 'source_keys': ['triage'],
            'facts': [
                {'fact_id': 'bring', 'fact_type': 'instruction', 'status': 'planned', 'source_key': 'triage',
                 'text': 'The nurse asked the patient to bring identification and a list of medicines, use the respiratory entrance signs, and tell reception about fever and cough on arrival.'},
                {'fact_id': 'fasting', 'fact_type': 'instruction', 'status': 'planned', 'source_key': 'triage',
                 'text': 'No fasting was requested.'},
            ],
        }
        display = patient_display(visit, [visit])
        self.assertEqual(set(display['preparation']), {
            'Bring identification and your medicine list.',
            'Follow the respiratory entrance signs.',
            'Tell reception you have fever and cough when you arrive.',
            'No fasting was requested.',
        })

    def test_repeated_symptom_relief_is_shown_once_with_the_missing_detail(self):
        today_item = {
            'activity_id': 'portal-message', 'track_id': 'respiratory',
            'patient_title': 'Care instructions',
            'patient_text': 'Use symptom relief as discussed with the clinician.',
            'texts': ['Use symptom relief as discussed with the clinician.'],
            'responsibility_label': 'You',
            'responsibility_text': 'Use symptom relief as discussed with the clinician.',
            'fact_ids': ['message-fact'], 'source_keys': ['portal-message'],
        }
        information_item = {
            'activity_id': 'doctor-note', 'track_id': 'respiratory',
            'patient_title': 'Symptom relief',
            'patient_text': 'No specific medicine or dose is listed in this care record.',
            'texts': ['No specific medicine or dose is recorded.'],
            'fact_ids': ['doctor-fact'], 'source_keys': ['doctor-note'],
        }
        from pathway_generator.presentation import _merge_repeated_symptom_relief
        remaining = _merge_repeated_symptom_relief([today_item], [information_item])
        # The missing medicine name/dose is information the patient still
        # needs to see; it must not disappear merely because the same topic
        # appeared in today's care card.
        self.assertEqual(len(remaining), 1)
        self.assertEqual(remaining[0]['activity_id'], 'doctor-note')
        self.assertEqual(today_item['patient_title'], 'Care instructions')
        self.assertEqual(today_item['responsibility_label'], 'You')
        self.assertEqual(today_item['responsibility_text'], 'Use symptom relief as discussed with the clinician.')
        self.assertNotIn('doctor-fact', today_item['fact_ids'])
        self.assertNotIn('doctor-note', today_item['source_keys'])

    def test_unspecified_symptom_relief_is_not_marked_as_a_patient_task(self):
        instruction = {
            'id': 'symptom-relief', 'title': 'Recorded care instructions',
            'track_id': 'respiratory', 'activity_type': 'communication',
            'display_kind': 'instructions', 'phase': 'treatment', 'status': 'active',
            'clinical_time': '2026-05-02T10:00:00+03:00', 'source_keys': ['doctor-note'],
            'facts': [{'fact_id': 'symptom-fact', 'fact_type': 'instruction', 'status': 'active',
                'text': 'Use symptom-relief medicine only as discussed with the clinician and according to product instructions. No specific product or dose is recorded.',
                'source_key': 'doctor-note', 'patient_action': True}],
        }
        summary = build_patient_summary({'as_of': '2026-05-02T10:00:00+03:00',
            'tracks': [{'id': 'respiratory', 'title': 'Respiratory care', 'status': 'active',
                'current_stage': 'treatment', 'activities': [instruction]}],
            'next_actions': [{'activity_id': 'symptom-relief', 'track_id': 'respiratory',
                'fact_id': 'symptom-fact', 'status': 'active', 'text': instruction['facts'][0]['text']}],
        })
        self.assertEqual(len(summary['today']), 1)
        item = summary['today'][0]
        self.assertEqual(item['patient_title'], 'Symptom relief')
        self.assertIsNone(item['responsibility_label'])
        self.assertIsNone(item['responsibility_text'])
        self.assertIn('does not name a medicine or dose', item['patient_text'])

    def test_earlier_suspicion_names_later_recorded_confirmation(self):
        suspected = make_test_activity('suspected', 'Suspected influenza A', 'suspected', 'diagnosis', 'suspected',
                                       '2026-05-02T09:00:00+03:00', track='respiratory')
        suspected.update(activity_type='diagnosis', source_keys=['assessment'])
        suspected['facts'][0].update({'source_key': 'assessment', 'text': 'Influenza A is suspected and not yet confirmed.'})
        confirmed = make_test_activity('confirmed', 'Influenza A diagnosis', 'confirmed', 'diagnosis', 'confirmed',
                                       '2026-05-02T12:00:00+03:00', track='respiratory')
        confirmed.update(activity_type='diagnosis', source_keys=['result-review'])
        confirmed['facts'][0].update({'source_key': 'result-review', 'text': 'Influenza A is confirmed for this episode.'})
        view = {'patient_id': 'p', 'summary': {'current_diagnoses': [
                    {'activity_id': 'confirmed', 'status': 'confirmed', 'text': 'Influenza A is confirmed.'}]},
                'tracks': [{'id': 'respiratory', 'activities': [suspected, confirmed]}]}
        add_care_steps(view)
        earlier = next(card for card in view['tracks'][0]['journey'] if 'suspected' in card['activity_ids'])
        self.assertIn('At this visit, your doctor suspected influenza A.', earlier['status_note'])
        self.assertIn('later assessment confirmed it', earlier['status_note'])
        self.assertEqual(earlier['source_keys'], ['assessment'])
        self.assertEqual(earlier['activity_ids'], ['suspected'])
        later = earlier['related_records'][0]
        self.assertEqual(later['source_keys'], ['result-review'])
        self.assertEqual(later['activity_id'], 'confirmed')
        self.assertEqual(later['clinical_time'], '2026-05-02T12:00:00+03:00')
        self.assertNotIn(confirmed['facts'][0]['fact_id'], earlier['fact_ids'])

    def test_earlier_suspicion_is_connected_to_positive_report_without_calling_it_a_diagnosis(self):
        suspected = make_test_activity('suspected', 'Suspected influenza A', 'suspected', 'diagnosis', 'suspected',
                                       '2026-05-02T09:00:00+03:00', track='respiratory')
        suspected.update(activity_type='diagnosis', source_keys=['assessment'])
        suspected['facts'][0].update({'source_key': 'assessment', 'text': 'Influenza A is suspected and not yet confirmed.'})
        report = make_test_activity('report', 'Influenza A RNA PCR', 'final', 'result', 'final',
                                    '2026-05-02T11:00:00+03:00', track='respiratory')
        report.update(source_keys=['report'])
        report['facts'][0].update({'source_key': 'report', 'text': 'Influenza A RNA was detected in your sample.'})
        view = {'patient_id': 'p', 'summary': {}, 'tracks': [{'id': 'respiratory', 'title': 'Respiratory care',
                'status': 'active', 'current_stage': 'investigation', 'activities': [suspected, report]}]}
        add_care_steps(view)
        earlier = next(card for card in view['tracks'][0]['journey'] if 'suspected' in card['activity_ids'])
        self.assertIn('A later test detected influenza A in your sample.', earlier['status_note'])
        self.assertNotIn('confirmed', earlier['status_note'].lower())
        self.assertEqual(earlier['source_keys'], ['assessment'])
        later = earlier['related_records'][0]
        self.assertEqual(later['source_keys'], ['report'])
        self.assertEqual(later['activity_id'], 'report')
        self.assertEqual(later['clinical_time'], '2026-05-02T11:00:00+03:00')
        self.assertNotIn(report['facts'][0]['fact_id'], earlier['fact_ids'])
        # Full historical facts remain available even when the patient story
        # uses the relationship note as its visible summary.
        self.assertEqual(suspected['facts'][0]['status'], 'suspected')
        self.assertIn('not yet confirmed', suspected['facts'][0]['text'])

    def test_message_does_not_repeat_results_already_shown_in_a_report(self):
        message = {'id': 'message', 'title': 'Message about your test results', 'track_id': 'respiratory',
            'activity_type': 'communication', 'status': 'completed', 'source_keys': ['message'],
            'facts': [
                {'fact_id': 'message-fact', 'fact_type': 'communication', 'status': 'completed', 'source_key': 'message', 'text': 'A secure message was sent to the patient.'},
                {'fact_id': 'message-result', 'fact_type': 'result', 'status': 'final', 'source_key': 'message', 'text': 'The message reports that influenza A RNA was detected in the sample.'},
            ]}
        report = {'id': 'report', 'title': 'Influenza A RNA PCR', 'track_id': 'respiratory',
            'activity_type': 'test', 'status': 'final', 'source_keys': ['report'],
            'facts': [{'fact_id': 'report-result', 'fact_type': 'result', 'status': 'final', 'source_key': 'report', 'text': 'Influenza A RNA was detected.'}]}
        highlights = _journey_highlights([{'activity': message, 'facts': message['facts']}], [message, report], 'message')
        self.assertEqual(len(highlights), 1)
        self.assertEqual(highlights[0]['kind'], 'communication')
        self.assertIn('secure message', highlights[0]['text'])

    def test_later_visit_completion_does_not_rewrite_the_earlier_contact_plan(self):
        plan = {'id': 'triage-plan', 'title': 'Same-day visit arranged', 'track_id': 'respiratory',
            'activity_type': 'care', 'status': 'planned', 'source_keys': ['triage'],
            'facts': [{'fact_id': 'plan-fact', 'fact_type': 'care_transition', 'status': 'planned', 'source_key': 'triage',
                       'text': 'The nurse arranges a same-day face-to-face health centre assessment.'}]}
        completed = {'id': 'visit', 'title': 'Doctor assessment', 'track_id': 'respiratory',
            'activity_type': 'contact', 'status': 'completed', 'source_keys': ['booking'],
            'facts': [{'fact_id': 'booking-fact', 'fact_type': 'appointment', 'status': 'completed', 'source_key': 'booking',
                       'source_links': [{'relation': 'corroborates-same-arrangement', 'recordKey': 'triage'}], 'text': 'The assessment was completed.'}]}
        highlights = _journey_highlights([{'activity': plan, 'facts': plan['facts']}], [plan, completed], 'assessment')
        self.assertEqual(highlights[0]['status_label'], 'Plan recorded at this contact')
        self.assertIn('arranges a same-day', highlights[0]['text'])
        self.assertNotIn('was completed', highlights[0]['text'])
        self.assertEqual(highlights[0]['source_keys'], ['triage'])

    def test_missed_result_call_instruction_is_shortened_without_losing_deadline(self):
        text = ('The physician will call between 12:00 and 14:00. If no call arrived by 14:00, '
                'the patient was to request a nurse callback through this care record.')
        activity = {'id': 'call', 'title': 'Physician results call', 'track_id': 'respiratory',
            'activity_type': 'contact', 'status': 'planned', 'planned_start': '2026-02-04T12:00:00+02:00',
            'planned_end': '2026-02-04T14:00:00+02:00', 'facts': [
                {'fact_id': 'call-fact', 'fact_type': 'appointment', 'status': 'planned', 'text': text,
                 'source_key': 'call', 'details': [{'name': 'location', 'value': 'Telephone'}]}]}
        item = _summary_action({'activity_id': 'call', 'track_id': 'respiratory', 'status': 'planned', 'text': text}, activity, 'scheduled')
        self.assertEqual(item['patient_missed_call_text'], 'If you have not received the call by 14:00, ask for a nurse to call you back.')

    def test_completed_sample_card_summarizes_collection_without_stale_instructions(self):
        encounter = 'sample-visit'
        activity = {
            'id': 'sample-activity', 'title': 'Nasopharyngeal sample collection',
            'track_id': 'respiratory', 'activity_type': 'procedure', 'phase': 'investigation',
            'status': 'completed', 'clinical_time': '2026-05-02T09:47:00+03:00',
            'source_keys': ['assessment', 'specimen'],
            'facts': [
                {'fact_id': 'sample-order', 'fact_type': 'order', 'status': 'ordered', 'source_key': 'assessment',
                 'encounter_id': encounter, 'text': 'A PCR test was requested.'},
                {'fact_id': 'sample-collected', 'fact_type': 'procedure', 'status': 'completed', 'source_key': 'specimen',
                 'encounter_id': encounter, 'text': 'A nose sample was collected.'},
                {'fact_id': 'sample-sent', 'fact_type': 'procedure', 'status': 'completed', 'source_key': 'specimen',
                 'encounter_id': encounter, 'text': 'The specimen was sent to the clinical microbiology laboratory for analysis.'},
                {'fact_id': 'old-instruction', 'fact_type': 'instruction', 'status': 'planned', 'source_key': 'assessment',
                 'encounter_id': encounter, 'text': 'Proceed to the sampling reception after assessment.'},
            ],
        }
        for fact in activity['facts']:
            if fact['source_key'] == 'specimen':
                fact['details'] = [{'name': 'documentType', 'value': 'Specimen collection record'}]
        view = {'patient_id': 'p', 'summary': {}, 'tracks': [{'id': 'respiratory', 'title': 'Respiratory care',
            'status': 'active', 'current_stage': 'investigation', 'activities': [activity]}]}
        add_care_steps(view)
        card = view['tracks'][0]['journey'][0]
        self.assertEqual(card['title'], 'Sample collected')
        self.assertEqual(card['status_label'], 'Completed')
        self.assertIn('collected and sent to the laboratory', card['highlights'][0]['text'])
        self.assertNotIn('Proceed to the sampling reception', card['highlights'][0]['text'])
        self.assertIn('old-instruction', card['fact_ids'])

    def test_rescheduled_journey_uses_new_booking_instead_of_old_booking_text(self):
        appointment = {
            'id': 'follow-up', 'title': 'Care follow-up', 'track_id': 'respiratory',
            'activity_type': 'contact', 'phase': 'recovery', 'status': 'booked',
            'clinical_time': '2026-05-02T10:00:00+03:00', 'planned_start': '2026-05-10T10:00:00+03:00',
            'source_keys': ['old-booking', 'new-booking'],
            'source_operations': {'old-booking': 'create', 'new-booking': 'reschedule'},
            'facts': [
                {'fact_id': 'old', 'fact_type': 'appointment', 'status': 'booked', 'source_key': 'old-booking',
                 'text': 'A nurse follow-up call was booked for 9 May.'},
                {'fact_id': 'new', 'fact_type': 'appointment', 'status': 'booked', 'source_key': 'new-booking',
                 'text': 'A nurse follow-up call was moved to 10 May.'},
            ],
        }
        view = {'patient_id': 'p', 'summary': {}, 'tracks': [{'id': 'respiratory', 'activities': [appointment]}]}
        add_care_steps(view)
        card = view['tracks'][0]['journey'][0]
        self.assertEqual(card['title'], 'Nurse follow-up call')
        self.assertEqual(card['scheduled_start'], '2026-05-10T10:00:00+03:00')
        self.assertIsNone(card['scheduled_end'])
        self.assertIn('earlier time is no longer active', card['highlights'][0]['text'])
        self.assertNotIn('9 May', card['highlights'][0]['text'])
        self.assertEqual(card['highlights'][0]['source_keys'], ['new-booking'])

    def test_split_rescheduling_fact_gets_patient_safe_copy_for_details(self):
        timestamp = '2026-02-11T10:00:00+02:00'
        activity = {
            'id': 'follow-up', 'title': 'Care follow-up', 'track_id': 'respiratory',
            'activity_type': 'contact', 'phase': 'recovery', 'status': 'booked',
            'planned_start': timestamp, 'source_keys': ['reschedule'],
            'facts': [{
                'fact_id': 'moved-part', 'fact_type': 'appointment', 'status': 'booked',
                'source_key': 'reschedule',
                'text': 'Rescheduling notice: The service and patient agreed to move the appointment to ' + timestamp + '. ',
                'scheduled_start': timestamp,
            }, {
                'fact_id': 'moved-rest', 'fact_type': 'appointment', 'status': 'booked',
                'source_key': 'reschedule', 'text': 'The old slot is replaced.',
            }],
        }
        view = {'patient_id': 'p', 'summary': {}, 'tracks': [{'id': 'respiratory', 'title': 'Respiratory care', 'status': 'active',
                            'current_stage': 'recovery', 'activities': [activity]}], 'next_actions': []}

        add_care_steps(view)

        copies = view['tracks'][0]['activities'][0]['patient_display']['fact_copy']
        self.assertIn('Wednesday 11 February 2026 at 10:00', copies['moved-part'])
        self.assertNotIn(timestamp, copies['moved-part'])
        self.assertIn('The old slot is replaced.', copies['moved-rest'])
        self.assertEqual(activity['facts'][0]['scheduled_start'], timestamp)
        self.assertIn(timestamp, activity['facts'][0]['text'])

    def test_display_fallbacks_format_times_without_rewriting_underlying_time_fields(self):
        text = 'Contact the nurse by 2026-02-11T10:00:00Z.'
        fields = ('patient_text', 'previous_text', 'current_text', 'responsibility_text',
                  'historical_contact_text', 'patient_missed_call_text', 'review_summary_text')
        item = {name: text for name in fields}
        item.update(historical_preparation=[text], care_team_instruction_lines=[text],
                    contact={'who_contacts_whom': text}, scheduled_start='2026-02-11T10:00:00Z')

        _copy_patient_item(item, {})

        expected = 'Contact the nurse by Wednesday 11 February 2026 at 12:00.'
        for name in fields:
            self.assertEqual(item[name], expected)
        self.assertEqual(item['historical_preparation'], [expected])
        self.assertEqual(item['care_team_instruction_lines'], [expected])
        self.assertEqual(item['contact']['who_contacts_whom'], expected)
        self.assertEqual(item['scheduled_start'], '2026-02-11T10:00:00Z')

    def test_report_display_times_do_not_rewrite_nested_source_or_event_evidence(self):
        timestamp = '2026-02-11T10:00:00Z'
        raw = 'The sample was processed at ' + timestamp + '.'
        expected = 'The sample was processed on Wednesday 11 February 2026 at 12:00.'
        source_payload = {'content': raw, 'patient_text': raw,
                          'nested': {'scheduled_start': timestamp}}
        evidence = {
            'text': raw, 'evidence_quote': raw, 'evidence_quotes': [raw],
            'source_payload': source_payload,
            'source_metadata': {'authored_at': timestamp, 'patient_text': raw},
            'source_links': [{'relation': 'about-report', 'recordKey': 'report-source'}],
            'scheduled_start': timestamp, 'scheduled_end': timestamp,
            'sent_at': timestamp, 'occurred_at': timestamp,
            'clinical_time': timestamp, 'report_time': timestamp, 'authored_at': timestamp,
        }
        message = {**deepcopy(evidence), 'patient_title': 'Message sent at ' + timestamp,
                   'patient_text': raw}
        fallback_message = deepcopy(message)
        fallback_message.pop('patient_text')
        reference = {**deepcopy(evidence), 'patient_text': raw}
        item = {
            'patient_detail_lines': [raw],
            'related_messages': [message, fallback_message],
            'references': [reference], 'report_events': [reference],
            'source_payload': source_payload, 'evidence_quotes': [raw],
            'scheduled_start': timestamp,
        }
        before = deepcopy(item)

        _copy_patient_item(item, {})

        self.assertEqual(item['patient_detail_lines'], [expected])
        for linked in item['related_messages']:
            self.assertEqual(linked['patient_text'], expected)
            self.assertEqual(linked['patient_title'],
                             'Message sent on Wednesday 11 February 2026 at 12:00')
            for key in evidence:
                self.assertEqual(linked[key], evidence[key], key)
        self.assertEqual(item['references'][0]['patient_text'], expected)
        for key in evidence:
            self.assertEqual(item['references'][0][key], evidence[key], key)
        # 关联说明与事件证据原来共用一个对象时，证据仍保留原文。
        self.assertEqual(item['report_events'], before['report_events'])
        self.assertEqual(message, before['related_messages'][0])
        self.assertEqual(fallback_message, before['related_messages'][1])
        self.assertEqual(reference, before['references'][0])
        for key in ('source_payload', 'evidence_quotes', 'scheduled_start'):
            self.assertEqual(item[key], before[key], key)

    def test_generated_report_details_use_finnish_time_and_keep_original_fact(self):
        timestamp = '2026-02-11T10:00:00Z'
        raw = 'The laboratory sample was processed at ' + timestamp + '.'
        fact = {
            'fact_id': 'sample-result', 'source_key': 'lab-report',
            'fact_type': 'result', 'status': 'final',
            'activity_name': 'Laboratory sample processing',
            'text': raw, 'evidence_quotes': [raw], 'authored_at': timestamp,
        }
        report = {
            'id': 'sample-report', 'title': 'Final laboratory sample-processing report',
            'track_id': 'respiratory', 'activity_type': 'test',
            'phase': 'investigation', 'status': 'final',
            'clinical_time': timestamp, 'source_keys': ['lab-report'], 'facts': [fact],
        }
        view = {
            'patient_id': 'p', 'summary': {}, 'next_actions': [],
            'tracks': [{'id': 'respiratory', 'title': 'Respiratory care',
                        'status': 'active', 'current_stage': 'investigation',
                        'activities': [report]}],
        }

        add_care_steps(view)

        card = view['patient_summary']['results'][0]
        self.assertEqual(card['patient_detail_lines'], [
            'The laboratory sample was processed on Wednesday 11 February 2026 at 12:00.',
        ])
        self.assertEqual(card['clinical_time'], timestamp)
        self.assertEqual(card['report_time'], timestamp)
        self.assertEqual(fact['text'], raw)
        self.assertEqual(fact['evidence_quotes'], [raw])
        self.assertEqual(fact['authored_at'], timestamp)

    def test_corrected_journey_uses_current_booking_instead_of_old_note_time(self):
        appointment = {
            'id': 'follow-up', 'title': 'Care follow-up', 'track_id': 'respiratory',
            'activity_type': 'contact', 'phase': 'recovery', 'status': 'booked',
            'clinical_time': '2026-02-04T12:28:00+02:00', 'planned_start': '2026-02-10T09:30:00+02:00',
            'source_keys': ['result-note', 'booking-correction'],
            'source_operations': {'result-note': 'create', 'booking-correction': 'correct'},
            'facts': [
                {'fact_id': 'old', 'fact_type': 'appointment', 'status': 'booked', 'source_key': 'result-note',
                 'text': 'The nurse follow-up call was booked for 10 February between 10:00 and 11:00.'},
                {'fact_id': 'current', 'fact_type': 'appointment', 'status': 'booked', 'source_key': 'booking-correction',
                 'scheduled_start': '2026-02-10T09:30:00+02:00',
                 'text': 'The appointment record was corrected. The agreed appointment is 09:30 on 10 February.'},
            ],
        }
        view = {'patient_id': 'p', 'summary': {}, 'tracks': [{'id': 'respiratory', 'activities': [appointment]}]}
        add_care_steps(view)
        card = view['tracks'][0]['journey'][0]
        self.assertEqual(card['scheduled_start'], '2026-02-10T09:30:00+02:00')
        self.assertIn('updated details', card['highlights'][0]['text'])
        self.assertNotIn('10:00 and 11:00', card['highlights'][0]['text'])
        self.assertEqual(card['highlights'][0]['source_keys'], ['booking-correction'])

    def test_explicit_booking_fulfilment_is_a_completion_rather_than_a_content_correction(self):
        call = {'id': 'call', 'title': 'Results call', 'track_id': 'respiratory',
            'activity_type': 'contact', 'phase': 'assessment', 'status': 'completed',
            'clinical_time': '2026-05-02T10:00:00+03:00', 'source_keys': ['fulfilled-call'],
            'source_operations': {'fulfilled-call': 'correct'}, 'facts': [{
                'fact_id': 'completed-call', 'fact_type': 'appointment', 'status': 'completed',
                'source_key': 'fulfilled-call', 'text': 'The result call was completed.', 'details': [
                    {'name': 'status', 'value': 'fulfilled'},
                    {'name': 'completionSourceId', 'value': 'doctor-call-note'},
                    {'name': 'completionEvidenceClinicalTime', 'value': '2026-05-02T10:00:00+03:00'},
                ]}]}
        view = {'tracks': [{'id': 'respiratory', 'status': 'active', 'current_stage': 'treatment',
                            'activities': [call]}], 'next_actions': [],
                'last_update': {'source_keys': ['fulfilled-call'],
                    'documents': [{'key': 'fulfilled-call', 'operation': 'correct'}],
                    'change_details': [{'id': 'call', 'type': 'updated', 'previous': {'status': 'booked'}}]}}
        summary = build_patient_summary(deepcopy(view))
        self.assertEqual(summary['updates'][0]['kind'], 'completed')
        self.assertIn('call', [item['activity_id'] for item in summary['recent_completed']])
        missing_evidence = deepcopy(view)
        missing_evidence['tracks'][0]['activities'][0]['facts'][0]['details'] = []
        self.assertEqual(build_patient_summary(missing_evidence)['updates'][0]['kind'], 'completed')
        already_completed = deepcopy(view)
        already_completed['last_update']['change_details'][0]['previous']['status'] = 'completed'
        self.assertEqual(build_patient_summary(already_completed)['updates'][0]['kind'], 'completed')

    def test_an_old_correction_is_not_announced_again_as_a_new_update(self):
        report = make_test_activity('report', 'Foot MRI', 'final', 'result', 'final',
                                    '2026-05-01T09:00:00+03:00', track='foot')
        report.update(source_keys=['old-correction', 'new-review'],
                      source_operations={'old-correction': 'correct', 'new-review': 'create'})
        report['facts'][0]['text'] = 'The MRI report is recorded.'
        report['facts'][0]['source_key'] = 'old-correction'
        view = {'tracks': [{'id': 'foot', 'status': 'active', 'current_stage': 'recovery',
                            'activities': [report]}], 'next_actions': [],
                'last_update': {'source_keys': ['new-review'],
                    'documents': [{'key': 'new-review', 'operation': 'create'}],
                    'change_details': [{'id': 'report', 'type': 'updated', 'previous': {}}]}}
        self.assertEqual(build_patient_summary(deepcopy(view))['updates'], [])
        view['last_update']['source_keys'] = ['old-correction']
        view['last_update']['documents'] = [{'key': 'old-correction', 'operation': 'correct'}]
        self.assertEqual(build_patient_summary(view)['updates'][0]['kind'], 'corrected')

    def test_initial_history_import_does_not_announce_old_amendments_as_new_corrections(self):
        care = {'id': 'care', 'title': 'Home-care visits', 'track_id': 'general',
                'activity_type': 'care', 'phase': 'recovery', 'status': 'completed',
                'clinical_time': '2026-05-01T09:00:00+03:00', 'source_keys': ['implementation'],
                'source_operations': {'implementation': 'amend'}, 'text': 'The visits were completed.',
                'facts': [{'fact_id': 'done', 'source_key': 'implementation', 'fact_type': 'order',
                           'status': 'completed', 'text': 'The visits were completed.'}]}
        view = {'patient_id': 'p', 'summary': {}, 'tracks': [{'id': 'general', 'status': 'active',
                'current_stage': 'recovery', 'activities': [care]}], 'next_actions': [],
                'last_update': {'mode': 'historical_import', 'source_keys': ['implementation'],
                    'documents': [{'key': 'implementation', 'operation': 'amend'}],
                    'change_details': [{'id': 'care', 'type': 'added'}]}}
        add_care_steps(view)
        self.assertEqual(view['patient_summary']['updates'], [])
        self.assertIsNone(view['patient_summary']['home']['recent_change'])
        self.assertEqual(view['tracks'][0]['activities'][0]['facts'][0]['text'], 'The visits were completed.')

    def test_explicit_care_implementation_is_progress_rather_than_an_error_correction(self):
        care = {'id': 'care', 'title': 'Home-care visits', 'track_id': 'general',
                'activity_type': 'care', 'phase': 'recovery', 'status': 'completed',
                'clinical_time': '2026-05-01T09:00:00+03:00', 'source_keys': ['implementation'],
                'source_operations': {'implementation': 'amend'}, 'text': 'The visits were completed.',
                'facts': [{'fact_id': 'done', 'source_key': 'implementation', 'fact_type': 'order',
                           'status': 'completed', 'text': 'The visits were completed.', 'details': [
                               {'name': 'implementationEvidenceSourceId', 'value': 'nursing-summary'},
                               {'name': 'status', 'value': 'completed'}]}]}
        view = {'patient_id': 'p', 'summary': {}, 'tracks': [{'id': 'general', 'status': 'active', 'current_stage': 'recovery',
                            'activities': [care]}], 'next_actions': [],
                'last_update': {'source_keys': ['implementation'],
                    'documents': [{'key': 'implementation', 'operation': 'amend'}],
                    'change_details': [{'id': 'care', 'type': 'updated', 'previous': {'status': 'ordered'}}]}}
        add_care_steps(view)
        self.assertEqual(view['patient_summary']['updates'][0]['kind'], 'recorded')
        self.assertEqual(view['patient_summary']['home']['recent_change']['kind'], 'recorded')
        view['last_update']['documents'][0]['operation'] = 'correct'
        add_care_steps(view)
        self.assertEqual(view['patient_summary']['updates'][0]['kind'], 'recorded')
        self.assertEqual(view['patient_summary']['home']['recent_change']['kind'], 'recorded')

    def test_care_correction_explains_the_source_backed_before_and_after_without_cancelling_care(self):
        old_text = 'The nurse will change the dressing every day.'
        new_text = 'The nurse will change the dressing on Mondays, Wednesdays and Fridays.'
        care = {'id': 'care', 'title': 'Home-care visits', 'track_id': 'general',
                'activity_type': 'care', 'phase': 'recovery', 'status': 'active',
                'clinical_time': '2026-05-01T09:00:00+03:00', 'source_keys': ['corrected-order'],
                'source_operations': {'corrected-order': 'correct'}, 'text': new_text,
                'facts': [{'fact_id': 'corrected', 'source_key': 'corrected-order', 'fact_type': 'order',
                           'status': 'active', 'text': new_text}]}
        view = {'patient_id': 'p', 'summary': {}, 'tracks': [{'id': 'general', 'status': 'active', 'current_stage': 'recovery',
                            'activities': [care]}], 'next_actions': [],
                'last_update': {'source_keys': ['corrected-order'],
                    'documents': [{'key': 'corrected-order', 'operation': 'correct'}],
                    'change_details': [{'id': 'care', 'type': 'updated',
                        'previous': {'text': old_text, 'status': 'active', 'source_keys': ['original-order']},
                        'current': {'text': new_text, 'status': 'active', 'source_keys': ['corrected-order']}}]}}
        add_care_steps(view)
        notice = view['patient_summary']['updates'][0]
        self.assertEqual(notice['previous_text'], old_text)
        self.assertEqual(notice['current_text'], new_text)
        self.assertEqual(notice['previous_source_keys'], ['original-order'])
        self.assertEqual(notice['current_source_keys'], ['corrected-order'])
        self.assertIn(old_text, notice['patient_text'])
        self.assertIn(new_text, notice['patient_text'])
        self.assertNotIn('cancel', notice['patient_text'].lower())
        self.assertNotIn('shown below', notice['patient_text'])
        self.assertEqual(view['patient_summary']['home']['recent_change'], notice)

    def test_old_result_call_does_not_explain_a_later_correction_with_original_clinical_time(self):
        report = {
            'id': 'report', 'title': 'Influenza A RNA PCR', 'track_id': 'respiratory',
            'activity_type': 'test', 'phase': 'investigation', 'status': 'final',
            'clinical_time': '2026-05-02T09:00:00+03:00', 'source_keys': ['correction'],
            'source_operations': {'correction': 'correct'}, 'facts': [{
                'fact_id': 'corrected', 'fact_type': 'result', 'status': 'final',
                'activity_name': 'Influenza A RNA PCR', 'text': 'Influenza A RNA was not detected.',
                'source_key': 'correction', 'authored_at': '2026-05-02T11:00:00+03:00',
                # Bound facts preserve the source's original clinical time
                # separately from the later correction's authoring time.
                'clinical_time': '2026-05-02T09:00:00+03:00',
                'is_negated': True,
            }],
        }
        call = {
            'id': 'old-call', 'title': 'Results call', 'track_id': 'respiratory',
            'activity_type': 'contact', 'phase': 'assessment', 'status': 'completed',
            'clinical_time': '2026-05-02T10:00:00+03:00', 'source_keys': ['old-call'],
            'facts': [{'fact_id': 'discussion', 'fact_type': 'communication', 'status': 'completed',
                       'text': 'Results were explained to the patient.'}],
        }
        view = {'tracks': [{'id': 'respiratory', 'status': 'active', 'current_stage': 'investigation',
                            'activities': [report, call]}], 'next_actions': []}
        summary = build_patient_summary(deepcopy(view))
        result = summary['results'][0]
        self.assertEqual(result['clinical_time'], report['clinical_time'])
        self.assertEqual(result['corrected_at'], report['facts'][0]['authored_at'])
        self.assertNotEqual(result['review_status'], 'discussed')
        self.assertIsNone(result['review_activity_id'])
        later_call = deepcopy(call)
        later_call.update(id='new-call', source_keys=['new-call'], clinical_time='2026-05-02T12:00:00+03:00')
        later_call['facts'][0].update(source_key='new-call', clinical_time=later_call['clinical_time'])
        # A later generic phone call still has no report/version subject.
        view['tracks'][0]['activities'].append(later_call)
        self.assertNotEqual(build_patient_summary(view)['results'][0]['review_status'], 'discussed')
        report['facts'][0]['source_revision'] = 'r2'
        later_call['facts'][0]['source_links'] = [{'relation': 'explains-report', 'recordKey': 'correction', 'reportRevision': 'r2'}]
        updated = build_patient_summary(view)['results'][0]
        self.assertEqual(updated['review_status'], 'discussed')
        self.assertEqual(updated['review_activity_id'], 'new-call')

    def test_month_only_recall_remains_a_plan_without_inventing_a_day_or_time(self):
        recall = {
            'id': 'recall', 'title': 'Diabetes review', 'track_id': 'diabetes',
            'activity_type': 'contact', 'phase': 'ongoing', 'status': 'planned',
            'clinical_time': '2026-03-05T09:00:00+02:00', 'planned_start': '2026-09',
            'source_keys': ['recall-list'], 'facts': [{'fact_id': 'recall-fact',
                'fact_type': 'appointment', 'status': 'planned',
                'text': 'The patient is on the September 2026 nurse review recall list. A day and time have not yet been agreed.'}],
        }
        summary = build_patient_summary({'as_of': '2026-03-05T09:10:00+02:00',
            'tracks': [{'id': 'diabetes', 'title': 'Diabetes care', 'status': 'active',
                'current_stage': 'ongoing', 'activities': [recall]}],
            'next_actions': [{'activity_id': 'recall', 'track_id': 'diabetes',
                'fact_id': 'recall-fact', 'status': 'planned', 'text': recall['facts'][0]['text'],
                'scheduled_start': '2026-09', 'source_keys': ['recall-list']}]})
        self.assertEqual(summary['next_arrangement']['scheduled_start'], '2026-09')
        self.assertIsNone(summary['next_arrangement'].get('scheduled_end'))
        self.assertIn('planned', summary['home']['headline'].lower())
        self.assertNotIn('arranged', summary['home']['headline'].lower())

    def test_dated_preparation_is_not_an_appointment_and_only_its_own_surgery_ends_it(self):
        fasting = {
            'id': 'fasting', 'title': 'Preoperative solid-food fasting', 'track_id': 'general',
            'activity_type': 'care', 'display_kind': 'activity', 'phase': 'treatment',
            'status': 'ordered', 'clinical_time': '2025-10-06T08:15:00+03:00',
            'planned_start': '2025-10-06T00:00:00+03:00', 'source_keys': ['anaesthetic-plan'],
            'facts': [{'fact_id': 'fasting-fact', 'fact_type': 'instruction', 'status': 'ordered',
                       'text': 'No solid food from midnight.', 'encounter_id': 'planned-surgery',
                       'source_key': 'anaesthetic-plan', 'patient_action': True,
                       'responsible_party': 'patient'}],
        }
        surgery = {
            'id': 'surgery', 'title': 'Foot debridement', 'track_id': 'foot', 'activity_type': 'procedure',
            'phase': 'treatment', 'status': 'performed', 'clinical_time': '2025-10-06T10:30:00+03:00',
            'source_keys': ['operation'], 'facts': [{'fact_id': 'operation-fact', 'fact_type': 'procedure',
                'status': 'performed', 'text': 'Foot debridement was performed.', 'encounter_id': 'other-surgery'}],
        }
        view = {'as_of': '2025-10-08T12:00:00+03:00', 'tracks': [
            {'id': 'general', 'status': 'active', 'current_stage': 'treatment', 'activities': [fasting]},
            {'id': 'foot', 'status': 'active', 'current_stage': 'recovery', 'activities': [surgery]},
        ], 'next_actions': [{'activity_id': 'fasting', 'track_id': 'general', 'fact_id': 'fasting-fact',
            'text': 'No solid food from midnight.', 'status': 'ordered',
            'scheduled_start': fasting['planned_start'], 'source_keys': ['anaesthetic-plan']}]}
        unrelated = build_patient_summary(deepcopy(view))
        self.assertIsNone(unrelated['next_arrangement'])
        self.assertIn('fasting', [item['activity_id'] for item in unrelated['today']])
        related_view = deepcopy(view)
        related_view['tracks'][1]['activities'][0]['facts'][0]['encounter_id'] = 'planned-surgery'
        related = build_patient_summary(related_view)
        self.assertIsNone(related['next_arrangement'])
        self.assertNotIn('fasting', [item['activity_id'] for item in related['today']])
        self.assertEqual(related_view['tracks'][0]['activities'][0]['facts'][0]['status'], 'ordered')

    def test_patient_summary_chooses_one_current_stage_and_one_primary_step(self):
        booked = {
            'id': 'visit', 'title': 'Physician assessment', 'track_id': 'respiratory',
            'activity_type': 'contact', 'display_kind': 'activity', 'phase': 'assessment',
            'status': 'booked', 'clinical_time': '2026-02-04T08:15:00+02:00',
            'planned_start': '2026-02-04T09:20:00+02:00', 'arrival_time': '2026-02-04T09:10:00+02:00',
            'source_keys': ['booking', 'triage'], 'facts': [
                {'fact_id': 'prepare', 'fact_type': 'instruction', 'status': 'booked'},
                {'fact_id': 'appointment', 'fact_type': 'appointment', 'status': 'booked'},
            ],
        }
        view = {
            'tracks': [
                {'id': 'respiratory', 'title': 'Respiratory care', 'status': 'active', 'current_stage': 'assessment', 'activities': [booked]},
                {'id': 'general', 'title': 'Recorded care', 'status': 'reported', 'current_stage': 'other', 'activities': []},
            ],
            'next_actions': [
                {'activity_id': 'visit', 'fact_id': 'prepare', 'fact_type': 'instruction', 'status': 'booked', 'text': 'Bring identification.', 'scheduled_start': booked['planned_start'], 'arrival_time': booked['arrival_time'], 'source_keys': ['triage']},
                {'activity_id': 'visit', 'fact_id': 'appointment', 'fact_type': 'appointment', 'status': 'booked', 'text': 'Attend at the health centre.', 'scheduled_start': booked['planned_start'], 'arrival_time': booked['arrival_time'], 'source_keys': ['booking']},
            ],
        }
        summary = build_patient_summary(view)
        self.assertEqual(summary['current_stage']['track_id'], 'respiratory')
        self.assertEqual(summary['primary_next_action']['activity_id'], 'visit')
        self.assertEqual(summary['primary_next_action']['fact_ids'], ['appointment', 'prepare'])
        self.assertEqual(summary['primary_next_action']['source_keys'], ['booking', 'triage'])
        self.assertEqual(summary['sections']['scheduled'], [])

    def test_patient_summary_prefers_a_specific_care_track_to_general_record_context(self):
        timestamp = '2025-03-04T09:00:00+02:00'
        tracks = [
            {'id': 'general', 'title': 'Recorded care', 'status': 'active', 'current_stage': 'other', 'activities': [
                {'id': 'context', 'clinical_time': timestamp, 'facts': []},
            ]},
            {'id': 'diabetes', 'title': 'Diabetes care', 'status': 'active', 'current_stage': 'investigation', 'activities': [
                {'id': 'labs', 'clinical_time': timestamp, 'facts': []},
            ]},
            {'id': 'foot', 'title': 'Foot care', 'status': 'active', 'current_stage': 'assessment', 'activities': [
                {'id': 'screen', 'clinical_time': timestamp, 'facts': []},
            ]},
        ]
        summary = build_patient_summary({'tracks': tracks, 'next_actions': []})
        self.assertEqual(summary['current_stage']['track_id'], 'diabetes')

    def test_patient_summary_keeps_long_term_and_conditional_items_out_of_now(self):
        ongoing = {'id': 'pump', 'title': 'Pump plan', 'track_id': 'diabetes', 'activity_type': 'medication', 'phase': 'ongoing', 'status': 'active', 'facts': [{'fact_id': 'pump-fact', 'fact_type': 'instruction', 'status': 'active', 'patient_action': True, 'responsible_party': 'patient', 'text': 'Continue existing pump plan.', 'source_key': 'pump-source'}]}
        conditional = {'id': 'warning', 'title': 'Warning signs', 'track_id': 'diabetes', 'activity_type': 'communication', 'phase': 'recovery', 'status': 'conditional', 'instruction_applicability': {'warning-fact': {'state': 'conditional', 'reason': 'recorded_condition', 'responsible_party': 'patient'}}, 'facts': [{'fact_id': 'warning-fact', 'fact_type': 'instruction', 'activity_type': 'communication', 'status': 'conditional', 'patient_action': True, 'responsible_party': 'patient', 'text': 'Seek urgent help if the stated warning signs occur.', 'source_key': 'warning-source'}]}
        view = {
            'tracks': [{'id': 'diabetes', 'title': 'Diabetes care', 'status': 'active', 'current_stage': 'ongoing', 'activities': [ongoing, conditional]}],
            'next_actions': [
                {'activity_id': 'pump', 'fact_id': 'pump-fact', 'status': 'active', 'text': 'Continue existing pump plan.', 'source_keys': ['pump-source']},
                {'activity_id': 'warning', 'fact_id': 'warning-fact', 'status': 'conditional', 'conditional': True, 'text': 'Seek urgent help if the stated warning signs occur.', 'source_keys': ['warning-source']},
            ],
        }
        summary = build_patient_summary(view)
        self.assertIsNone(summary['primary_next_action'])
        self.assertEqual(len(summary['sections']['ongoing']), 1)
        self.assertEqual(len(summary['sections']['conditional']), 1)
        self.assertEqual(summary['sections']['now'], [])

    def test_completed_planned_test_is_not_listed_as_waiting(self):
        completed_test = {'id': 'report', 'title': 'Blood test', 'track_id': 'diabetes', 'activity_type': 'test', 'phase': 'investigation', 'status': 'completed', 'planned_start': '2026-05-01', 'facts': [{'fact_id': 'order', 'status': 'ordered'}, {'fact_id': 'result', 'status': 'completed'}]}
        waiting_test = {'id': 'pending', 'title': 'MRI report', 'track_id': 'foot', 'activity_type': 'test', 'phase': 'investigation', 'status': 'ordered', 'facts': [{'fact_id': 'mri-order', 'status': 'ordered'}]}
        summary = build_patient_summary({'tracks': [
            {'id': 'diabetes', 'title': 'Diabetes care', 'status': 'active', 'current_stage': 'ongoing', 'activities': [completed_test]},
            {'id': 'foot', 'title': 'Foot care', 'status': 'active', 'current_stage': 'investigation', 'activities': [waiting_test]},
        ], 'next_actions': []})
        self.assertEqual(summary['primary_next_action']['activity_id'], 'pending')
        self.assertEqual(summary['primary_next_action']['bucket'], 'waiting')

    def test_respiratory_pcr_waits_for_collection_before_showing_result_wait(self):
        order = make_test_activity('pcr-order', 'Nasopharyngeal respiratory virus PCR panel', 'ordered', 'order', 'ordered', '2026-02-04T09:20:00+02:00', track='respiratory')
        order['source_keys'] = ['assessment']
        sample_booking = {
            'id': 'sample-booking', 'title': 'Nasopharyngeal sample collection', 'track_id': 'respiratory',
            'activity_type': 'test', 'phase': 'investigation', 'status': 'booked',
            'planned_start': '2026-02-04T09:45:00+02:00', 'source_keys': ['assessment'],
            'facts': [{'fact_id': 'sample-appointment', 'fact_type': 'appointment', 'status': 'booked'}],
        }
        track = {'id': 'respiratory', 'title': 'Respiratory care', 'status': 'active', 'current_stage': 'investigation', 'activities': [order, sample_booking]}
        before = build_patient_summary({'tracks': [track], 'next_actions': [
            {'activity_id': 'sample-booking', 'fact_id': 'sample-appointment', 'fact_type': 'appointment', 'status': 'booked', 'text': 'Attend sample collection.', 'scheduled_start': sample_booking['planned_start'], 'source_keys': ['assessment']},
        ]})
        self.assertEqual(before['primary_next_action']['activity_id'], 'sample-booking')
        self.assertEqual(before['sections']['waiting'], [])

        collected_sample = {
            'id': 'sample-complete', 'title': 'Nasopharyngeal specimen collection', 'track_id': 'respiratory',
            'activity_type': 'procedure', 'phase': 'investigation', 'status': 'performed',
            'source_keys': ['specimen'],
            'facts': [{'fact_id': 'collected', 'fact_type': 'procedure', 'status': 'performed', 'activity_name': 'Nasopharyngeal specimen collection'}],
        }
        linked_order = {**order, 'source_keys': ['assessment', 'specimen']}
        result_call = {'id': 'result-call', 'title': 'Physician results call', 'track_id': 'respiratory', 'activity_type': 'contact', 'phase': 'investigation', 'status': 'planned', 'source_keys': ['result-call'], 'facts': [
            {'fact_id': 'call-plan', 'fact_type': 'appointment', 'status': 'planned',
             'text': 'The physician plans to call about the result.', 'source_key': 'result-call',
             'scheduled_start': '2026-02-04T12:00:00+02:00', 'patient_action': True,
             'responsible_party': 'patient'}]}
        after = build_patient_summary({'tracks': [{**track, 'activities': [linked_order, sample_booking, collected_sample, result_call]}], 'next_actions': [
            {'activity_id': 'result-call', 'fact_id': 'call-plan', 'fact_type': 'appointment', 'status': 'planned', 'text': 'The physician plans to call about the result.', 'scheduled_start': '2026-02-04T12:00:00+02:00', 'source_keys': ['result-call']},
        ]})
        self.assertEqual(len(after['sections']['waiting']), 1)
        waiting = after['sections']['waiting'][0]
        self.assertEqual(waiting['title'], 'PCR test result')
        self.assertEqual(waiting['status'], 'waiting')
        self.assertIn('sample was collected', waiting['text'].lower())
        self.assertEqual(set(waiting['source_keys']), {'assessment', 'specimen'})

    def test_later_matching_names_without_source_relations_do_not_clear_old_waiting_orders(self):
        order_hba1c = make_test_activity('hba-order', 'HbA1c monitoring', 'ordered', 'order', 'ordered', '2025-03-04T09:00:00+02:00')
        result_hba1c = make_test_activity('hba-result', 'HbA1c', 'final', 'result', 'final', '2025-03-04T09:50:00+02:00')
        order_kidney = make_test_activity('kidney-order', 'Kidney function monitoring', 'ordered', 'order', 'ordered', '2025-03-04T09:00:00+02:00')
        result_egfr = make_test_activity('egfr-result', 'Estimated glomerular filtration rate', 'final', 'result', 'final', '2025-03-04T09:50:00+02:00')
        view = {'tracks': [{'id': 'diabetes', 'title': 'Diabetes care', 'status': 'active', 'current_stage': 'ongoing',
                'activities': [order_hba1c, result_hba1c, order_kidney, result_egfr]}], 'next_actions': []}
        summary = build_patient_summary(view)
        pending = [*summary['sections']['waiting'], summary.get('primary_next_action') or {}]
        self.assertEqual({row.get('activity_id') for row in pending if row.get('bucket') == 'waiting'},
                         {'hba-order', 'kidney-order'})

    def test_negative_final_lab_result_clears_old_waiting_order(self):
        order = make_test_activity('pcr-order', 'Respiratory virus PCR', 'ordered', 'order', 'ordered', '2026-05-02T09:00:00+03:00', track='respiratory')
        order['source_keys'] = ['pcr-order-source', 'specimen-source']
        sample = {
            'id': 'sample', 'title': 'Nasopharyngeal specimen collection', 'track_id': 'respiratory',
            'activity_type': 'procedure', 'phase': 'investigation', 'status': 'performed',
            'clinical_time': '2026-05-02T09:20:00+03:00', 'source_keys': ['specimen-source'],
            'facts': [{'fact_id': 'sample-fact', 'fact_type': 'procedure', 'status': 'performed',
                'activity_name': 'Nasopharyngeal specimen collection', 'text': 'The sample was collected.'}],
        }
        negative_result = make_test_activity('pcr-result', 'Influenza A RNA PCR', 'final', 'result', 'final', '2026-05-02T09:30:00+03:00', track='respiratory')
        negative_result['facts'][0]['is_negated'] = True
        view = {'tracks': [{'id': 'respiratory', 'title': 'Respiratory care', 'status': 'active', 'current_stage': 'investigation',
                'activities': [order, sample, negative_result]}], 'next_actions': []}
        summary = build_patient_summary(view)
        self.assertEqual(summary['sections']['waiting'], [])

    def test_corrected_report_alert_keeps_source_trace(self):
        diagnosis = {
            'id': 'diagnosis', 'title': 'Influenza A diagnosis', 'track_id': 'respiratory',
            'activity_type': 'diagnosis', 'phase': 'assessment', 'status': 'confirmed',
            'clinical_time': '2026-05-02T09:00:00+03:00', 'source_keys': ['doctor-note'],
            'source_operations': {'doctor-note': 'create'}, 'facts': [{
                'fact_id': 'diagnosis-fact', 'fact_type': 'diagnosis', 'status': 'confirmed',
                'activity_name': 'Influenza A', 'text': 'The physician records confirmed influenza A.',
                'is_negated': False,
            }],
        }
        corrected = {
            'id': 'corrected-report', 'title': 'Influenza A RNA PCR', 'track_id': 'respiratory',
            'activity_type': 'test', 'phase': 'investigation', 'status': 'final',
            'clinical_time': '2026-05-02T10:00:00+03:00', 'source_keys': ['corrected-report-source'],
            'source_operations': {'corrected-report-source': 'correct'}, 'facts': [{
                'fact_id': 'corrected-result-fact', 'fact_type': 'result', 'status': 'final',
                'activity_name': 'Influenza A RNA PCR', 'text': 'Influenza A RNA was not detected.',
                'is_negated': True,
            }],
        }
        summary = build_patient_summary({'summary': {'current_diagnoses': [
            {'activity_id': 'diagnosis', 'text': diagnosis['facts'][0]['text'], 'status': 'confirmed', 'source_keys': ['doctor-note']}
        ]}, 'tracks': [{'id': 'respiratory', 'title': 'Respiratory care', 'status': 'active', 'current_stage': 'investigation',
            'activities': [diagnosis, corrected]}], 'next_actions': []})
        self.assertEqual(len(summary['assessment_alerts']), 1)
        self.assertEqual(summary['home']['stage_label'], "Waiting for your doctor's review")
        alert = summary['assessment_alerts'][0]
        self.assertEqual(alert['kind'], 'corrected_report_pending_clinician_assessment')
        self.assertEqual(alert['stage_label'], "Waiting for your doctor's review")
        self.assertEqual(alert['source_keys'], ['corrected-report-source'])
        self.assertEqual(alert['fact_ids'], ['corrected-result-fact'])
        self.assertEqual(alert['activity_id'], 'corrected-report')

    def test_amended_followup_repeating_results_does_not_create_report_correction_alert(self):
        diagnosis = make_test_activity('diagnosis', 'Influenza A assessment', 'confirmed',
                                       'diagnosis', 'confirmed', '2026-02-04', track='respiratory')
        diagnosis['activity_type'] = 'diagnosis'
        diagnosis['facts'][0].update(text='The doctor confirmed influenza A.')
        recap = make_test_activity('followup', 'Nurse follow-up call', 'completed',
                                   'result', 'final', '2026-02-10T10:15:00+02:00', track='respiratory')
        recap.update(source_keys=['followup-amended'], source_operations={'followup-amended': 'amend'})
        recap['facts'][0].update(
            activity_name='Influenza B RNA PCR result', text='Influenza B RNA was not detected.',
            source_key='followup-amended', source_revision='clarification',
            source_identity=['clinic-system', 'patient', 'followup'],
            clinical_time='2026-02-10T10:15:00+02:00')
        view = {
            'summary': {'current_diagnoses': [
                {'activity_id': 'diagnosis', 'text': 'Influenza A confirmed.', 'status': 'confirmed'}]},
            'source_documents': {'followup-amended': {'documentType': 'Nurse follow-up telephone note',
                'source_revision': 'clarification', 'operation': 'amend'}},
            'tracks': [{'id': 'respiratory', 'title': 'Respiratory care', 'status': 'completed',
                        'current_stage': 'recovery', 'activities': [diagnosis, recap]}],
            'next_actions': [],
        }
        before = deepcopy(view)
        summary = build_patient_summary(view)
        self.assertEqual(summary['assessment_alerts'], [])
        self.assertNotEqual(summary['home']['stage_label'], "Waiting for your doctor's review")
        self.assertEqual(view['tracks'][0]['status'], before['tracks'][0]['status'])
        self.assertEqual([a['facts'] for a in view['tracks'][0]['activities']],
                         [a['facts'] for a in before['tracks'][0]['activities']])

    def test_later_clinician_assessment_clears_alert_even_if_influenza_remains_suspected(self):
        before = make_test_activity('diagnosis', 'Influenza A assessment', 'suspected', 'diagnosis', 'suspected', '2026-05-02T09:00:00+03:00', track='respiratory')
        before['activity_type'] = 'diagnosis'
        before['facts'][0].update({'author_role': 'General practitioner', 'authored_at': '2026-05-02T09:00:00+03:00'})
        current = {**before, 'facts': [*before['facts'], {
            'fact_id': 'updated-diagnosis-fact', 'fact_type': 'diagnosis', 'status': 'suspected',
            'activity_name': 'Influenza A assessment', 'text': 'The clinician still considers influenza A possible.',
            'author_role': 'General practitioner', 'authored_at': '2026-05-02T11:00:00+03:00', 'is_negated': False,
        }]}
        corrected = {
            'id': 'corrected-report', 'title': 'Influenza A RNA PCR', 'track_id': 'respiratory',
            'activity_type': 'test', 'phase': 'investigation', 'status': 'final',
            'clinical_time': '2026-05-02T10:00:00+03:00', 'source_keys': ['corrected-report-source'],
            'source_operations': {'corrected-report-source': 'correct'}, 'facts': [{
                'fact_id': 'corrected-result-fact', 'fact_type': 'result', 'status': 'final',
                'activity_name': 'Influenza A RNA PCR', 'text': 'Influenza A RNA was not detected.',
                'authored_at': '2026-05-02T10:00:00+03:00', 'is_negated': True,
            }],
        }
        summary = build_patient_summary({'summary': {'current_diagnoses': [
            {'activity_id': 'diagnosis', 'text': 'Influenza A remains suspected.', 'status': 'suspected', 'source_keys': ['doctor-review']}
        ]}, 'tracks': [{'id': 'respiratory', 'title': 'Respiratory care', 'status': 'active', 'current_stage': 'assessment',
            'activities': [current, corrected]}], 'next_actions': []})
        self.assertEqual(summary['assessment_alerts'], [])

    def test_earlier_or_other_track_result_does_not_clear_waiting_order(self):
        order = make_test_activity('order', 'HbA1c monitoring', 'ordered', 'order', 'ordered', '2026-05-02T09:00:00+03:00')
        earlier_result = make_test_activity('earlier', 'HbA1c', 'final', 'result', 'final', '2026-05-02T08:00:00+03:00')
        other_track_result = make_test_activity('other-track', 'HbA1c', 'final', 'result', 'final', '2026-05-02T10:00:00+03:00', track='foot')
        view = {'tracks': [
            {'id': 'diabetes', 'title': 'Diabetes care', 'status': 'active', 'current_stage': 'ongoing', 'activities': [order, earlier_result]},
            {'id': 'foot', 'title': 'Foot care', 'status': 'active', 'current_stage': 'investigation', 'activities': [other_track_result]},
        ], 'next_actions': []}
        summary = build_patient_summary(view)
        self.assertEqual(summary['primary_next_action']['activity_id'], 'order')

    def test_ended_instruction_is_separate_from_instruction_with_unknown_timing(self):
        shoe = {
            'id': 'shoe-instruction', 'title': 'Walking with a protective shoe', 'track_id': 'foot',
            'activity_type': 'care', 'phase': 'recovery', 'status': 'active',
            'clinical_time': '2025-10-08T12:50:00+03:00', 'source_keys': ['discharge-plan'],
            'facts': [{'fact_id': 'fact-shoe', 'source_key': 'discharge-plan', 'fact_type': 'instruction',
                'activity_type': 'care', 'activity_name': 'Use the off-loading shoe', 'status': 'active',
                'text': 'Wear the off-loading shoe whenever standing or walking.', 'patient_action': True,
                'responsible_party': 'patient', 'clinical_time': '2025-10-08T12:50:00+03:00'}],
            'instruction_applicability': {'fact-shoe': {'state': 'ended', 'reason': 'recorded_instruction_ended',
                'resolved_at': '2025-11-14T09:00:00+02:00', 'source_keys': ['wound-healed']}},
            'record_roles': {'fact-shoe': {'responsible_party': 'patient'}},
        }
        soak = {
            'id': 'soak-instruction', 'title': 'Wound care', 'track_id': 'foot',
            'activity_type': 'care', 'phase': 'recovery', 'status': 'active',
            'clinical_time': '2025-10-08T12:50:00+03:00', 'source_keys': ['discharge-plan'],
            'facts': [{'fact_id': 'fact-soak', 'source_key': 'discharge-plan', 'fact_type': 'instruction',
                'activity_type': 'care', 'activity_name': 'Keep the wound dry', 'status': 'active',
                'text': 'Do not soak the wound.', 'patient_action': True, 'responsible_party': 'patient',
                'clinical_time': '2025-10-08T12:50:00+03:00',
                'instruction_scope': {'kind': 'unknown', 'text': 'Do not soak the wound.'}}],
            'instruction_applicability': {'fact-soak': {'state': 'unknown', 'reason': 'recorded_scope_uncertain'}},
            'record_roles': {'fact-soak': {'responsible_party': 'patient'}},
        }

        summary = build_patient_summary({'as_of': '2026-03-05T10:00:00+02:00', 'tracks': [
            {'id': 'foot', 'title': 'Foot care', 'status': 'completed', 'current_stage': 'completed',
             'activities': [shoe, soak]},
        ], 'next_actions': []})

        self.assertEqual([item['fact_id'] for item in summary['ended_instructions']], ['fact-shoe'])
        self.assertEqual(summary['ended_instructions'][0]['applicability']['resolved_at'], '2025-11-14T09:00:00+02:00')
        self.assertNotIn('fact-soak', [item['fact_id'] for item in summary['ended_instructions']])

    def test_glucose_monitoring_result_must_belong_to_the_same_encounter(self):
        order = make_test_activity('order', 'Perioperative capillary glucose monitoring', 'ordered', 'order', 'ordered', '2026-05-02T09:00:00+03:00', encounter='surgery')
        unrelated = make_test_activity('result', 'Capillary glucose measurement', 'performed', 'measurement', 'performed', '2026-05-02T10:00:00+03:00', encounter='clinic')
        view = {'tracks': [{'id': 'diabetes', 'title': 'Diabetes care', 'status': 'active', 'current_stage': 'ongoing', 'activities': [order, unrelated]}], 'next_actions': []}
        summary = build_patient_summary(view)
        self.assertEqual(summary['primary_next_action']['activity_id'], 'order')

    def test_two_tests_in_one_visit_remain_independent_activities(self):
        items=[activity('a','2026-05-01T10:00:00+03:00','visit'),activity('b','2026-05-01T11:00:00+03:00','visit')]
        view={'patient_id':'p','summary':{},'tracks':[{'id':'foot','activities':deepcopy(items)}]}
        add_care_steps(view)
        # Presentation metadata may be added; the independent clinical cards
        # and their original fields must survive unchanged.
        display_fields = {'patient_display', 'explanation_ids', 'explanation_ids_by_audience', 'instruction_applicability',
                          'schedule_role', 'schedule_role_basis', 'relative_fact_copy', 'record_roles', 'source_positions',
                          'episode_care', 'track_id'}
        original_fields = [{key: value for key, value in item.items() if key not in display_fields}
                           for item in view['tracks'][0]['activities']]
        self.assertEqual(original_fields,items)
        self.assertEqual([row['facts'] for row in view['tracks'][0]['activities']], [row['facts'] for row in items])
        self.assertEqual([row['clinical_time'] for row in view['tracks'][0]['activities']], [row['clinical_time'] for row in items])
        self.assertEqual([item['patient_display']['activity_id'] for item in view['tracks'][0]['activities']], ['a', 'b'])
        self.assertEqual(view['tracks'][0]['steps'][0]['activity_ids'],['a','b'])

    def test_different_visits_on_same_day_keep_separate_groups(self):
        view={'patient_id':'p','summary':{},'tracks':[{'id':'foot','activities':[activity('a','2026-05-01','v1'),activity('b','2026-05-01','v2')]}]}
        add_care_steps(view)
        self.assertEqual(len(view['tracks'][0]['steps']),2)
        self.assertEqual({s['encounter_id'] for s in view['tracks'][0]['steps']},{'v1','v2'})

    def test_no_encounter_is_explicitly_a_date_group_and_no_day_is_invented(self):
        view={'patient_id':'p','summary':{},'tracks':[{'id':'diabetes','activities':[activity('recall','2026-09')]}]}
        add_care_steps(view);step=view['tracks'][0]['steps'][0]
        self.assertEqual(step['clinical_date'],'2026-09')
        self.assertEqual(step['grouping'],'same_recorded_date');self.assertIsNone(step['encounter_id'])

    def test_every_activity_appears_exactly_once_and_ids_are_stable(self):
        view={'patient_id':'p','summary':{},'tracks':[{'id':'foot','activities':[activity('a','2026-05-01','v'),activity('b','2026-05-02')]}]}
        first=add_care_steps(deepcopy(view));second=add_care_steps(deepcopy(view))
        self.assertEqual(first,second)
        ids=[i for step in first['tracks'][0]['steps'] for i in step['activity_ids']]
        self.assertEqual(sorted(ids),['a','b'])

    def test_utc_late_evening_is_grouped_on_finnish_local_date(self):
        self.assertEqual(recorded_date('2026-05-01T22:30:00Z'),'2026-05-02')
        self.assertEqual(recorded_date('2026-01-01T22:30:00Z'),'2026-01-02')
        self.assertEqual(recorded_date('2026-09'),'2026-09')

if __name__=='__main__':unittest.main()
