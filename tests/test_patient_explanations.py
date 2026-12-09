from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from pathway_generator.app import create_app
from pathway_generator.config import Settings
from pathway_generator.patient_explanations import load_patient_explanations
from pathway_generator.service import GeneratorService
from pathway_generator.store import Store
from test_generator_runtime import FakeExtractor


def catalog():
    return {'catalogId': 'patient-explanations', 'version': '1.0.0', 'language': 'en',
        'reviewedAt': '2026-11-10', 'policy': {'purpose': 'Fixed patient information'},
        'sources': [{'sourceId': 'official-page', 'title': 'Patient information',
            'publisherDisplay': 'Official service', 'url': 'https://example.org/patient-information',
            'sourceLanguage': 'en', 'jurisdiction': 'Finland', 'retrievedAt': '2026-11-10',
            'httpStatusAtReview': 200, 'articleTextSha256': 'a' * 64,
            'evidenceExcerpts': ['A sample is used for a laboratory test.']}],
        'entries': [{'explanationId': 'explanation-sample', 'version': '1.0.0',
            'title': 'A sample', 'body': 'A sample is used for a laboratory test.',
            'sourceIds': ['official-page'], 'topicTags': ['sample'],
            'evidence': [{'sourceId': 'official-page', 'quote': 'A sample is used for a laboratory test.',
                          'claimSupport': 'Purpose of the sample'}]}]}


class PatientExplanationsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / 'catalog.json'

    def tearDown(self):
        self.temp.cleanup()

    def write(self, value):
        self.path.write_text(json.dumps(value), encoding='utf-8')

    def test_missing_library_is_empty_without_a_generated_replacement(self):
        value = load_patient_explanations(self.path)
        self.assertIsNone(value['version'])
        self.assertEqual(value['entries'], [])
        self.assertEqual(value['sources'], [])

    def test_file_update_changes_version_and_callers_cannot_mutate_shared_content(self):
        value = catalog();self.write(value)
        first = load_patient_explanations(self.path)
        first['entries'][0]['body'] = 'Changed by a caller'
        self.assertEqual(load_patient_explanations(self.path), value)
        value['version'] = '1.0.1';value['entries'][0]['body'] = 'Updated fixed content.'
        self.write(value)
        self.assertEqual(load_patient_explanations(self.path), value)

    def test_duplicate_ids_unknown_sources_and_unsafe_urls_are_rejected(self):
        duplicate = catalog();duplicate['entries'].append(deepcopy(duplicate['entries'][0]))
        unknown = catalog();unknown['entries'][0]['sourceIds'] = ['missing']
        undeclared = catalog();undeclared['entries'][0]['evidence'][0]['sourceId'] = 'missing'
        unsafe = catalog();unsafe['sources'][0]['url'] = 'javascript:alert(1)'
        for value in [duplicate, unknown, undeclared, unsafe]:
            with self.subTest(value=value):
                self.write(value)
                with self.assertRaises(ValueError):load_patient_explanations(self.path)

    def test_media_blocks_require_accessible_alternative_and_declared_sources(self):
        missing_alt = catalog()
        missing_alt['entries'][0]['contentBlocks'] = [{
            'blockId': 'sample-image', 'type': 'image', 'url': 'https://example.org/sample.png'
        }]
        unknown_source = catalog()
        unknown_source['entries'][0]['contentBlocks'] = [{
            'blockId': 'sample-document', 'type': 'document', 'url': 'https://example.org/sample',
            'title': 'Sample', 'sourceIds': ['missing']
        }]
        unknown_type = catalog()
        unknown_type['entries'][0]['contentBlocks'] = [{
            'blockId': 'sample-unknown', 'type': 'carousel', 'text': 'Not supported'
        }]
        unsafe_embed = catalog()
        unsafe_embed['entries'][0]['contentBlocks'] = [{
            'blockId': 'sample-video', 'type': 'video', 'url': 'https://www.youtube.com/watch?v=V53X55On_Bg',
            'embedUrl': 'https://www.youtube.com/embed/V53X55On_Bg?autoplay=1', 'summary': 'An overview.'
        }]
        unsafe_url = catalog()
        unsafe_url['entries'][0]['contentBlocks'] = [{
            'blockId': 'sample-video', 'type': 'video', 'url': 'javascript:alert(1)', 'summary': 'An overview.'
        }]
        for value in [missing_alt, unknown_source, unknown_type, unsafe_embed, unsafe_url]:
            with self.subTest(value=value):
                self.write(value)
                with self.assertRaises(ValueError):
                    load_patient_explanations(self.path)

    def test_text_and_media_blocks_are_read_only_and_keep_the_entry_body_compatible(self):
        value = catalog()
        value['entries'][0]['audiences'] = ['patient', 'caregiver']
        value['entries'][0]['conceptKeys'] = ['sample']
        value['entries'][0]['supportedEventTypes'] = ['test']
        value['entries'][0]['contentBlocks'] = [
            {'blockId': 'sample-text', 'type': 'text', 'text': value['entries'][0]['body'], 'displayOrder': 1},
            {'blockId': 'sample-video', 'type': 'video', 'url': 'https://example.org/sample-video',
             'summary': 'A short explanation of the sample process.', 'displayOrder': 2},
        ]
        self.write(value)
        loaded = load_patient_explanations(self.path)
        self.assertEqual(loaded['entries'][0]['body'], value['entries'][0]['body'])
        self.assertEqual([b['type'] for b in loaded['entries'][0]['contentBlocks']], ['text', 'video'])
        loaded['entries'][0]['contentBlocks'][0]['text'] = 'Caller mutation'
        self.assertEqual(load_patient_explanations(self.path)['entries'][0]['contentBlocks'][0]['text'], value['entries'][0]['contentBlocks'][0]['text'])

    def test_demo_videos_keep_fixed_text_and_identify_their_publishers(self):
        # 真实知识库目前没有视频；用测试样本检查视频条目的规则。
        from knowledge_samples import library_with_samples
        library = library_with_samples()
        videos = [block for entry in library['entries'] for block in entry.get('contentBlocks', []) if block['type'] == 'video']
        self.assertEqual(len(videos), 2)
        sources = {source['sourceId']: source for source in library['sources']}
        for entry in library['entries']:
            if not any(block['type'] == 'video' for block in entry.get('contentBlocks', [])):
                continue
            self.assertTrue(entry['body'])
            self.assertTrue(any(block['type'] == 'text' and block.get('text') for block in entry['contentBlocks']))
        for video in videos:
            self.assertTrue(video['summary'])
            self.assertTrue(video['publisherDisplay'])
            self.assertEqual(video['language'], 'en')
            self.assertTrue(video['optional'])
            self.assertNotIn('autoplay', video['embedUrl'])
            self.assertTrue(all(source_id in sources for source_id in video['sourceIds']))

    def test_read_only_api_exposes_one_catalog_and_polls_version_without_changing_care(self):
        self.write(catalog())
        settings = Settings('https://example.invalid/v1', '', 'gpt-6.1-sol', Path(':memory:'))
        service = GeneratorService(settings, Store(':memory:'), FakeExtractor())
        with patch('pathway_generator.patient_explanations.CATALOG_PATH', self.path), \
                TestClient(create_app(settings, service)) as client:
            library = client.get('/api/patient-explanations')
            self.assertEqual(library.status_code, 200)
            self.assertEqual(library.json(), catalog())
            status = client.get('/api/patients/missing/pathway-status').json()
            self.assertEqual(status['patient_explanations_version'], '1.0.0')
            self.assertEqual(status['status'], 'empty')
            self.assertEqual(service.store.list_patients(), [])
            self.assertEqual(service.store.get_calls(), [])
            self.write({'broken': 'catalog'})
            self.assertEqual(client.get('/api/patient-explanations').status_code, 503)
            status = client.get('/api/patients/missing/pathway-status')
            self.assertEqual(status.status_code, 200)
            self.assertIsNone(status.json()['patient_explanations_version'])


if __name__ == '__main__':
    unittest.main()
