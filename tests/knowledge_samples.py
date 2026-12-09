"""测试专用的知识样本。

真实知识库只保留流感内容；但“只给照护者看”“需要先有既往病情才显示”
“带可选视频”这些功能仍在代码里，需要样本来检查。这些样本只在测试中使用，
不会进入真实知识库，也不会读取正在运行服务的数据库。
"""
from copy import deepcopy
import json
from pathlib import Path

from pathway_generator.patient_explanations import _validated_catalog, load_patient_explanations

ROOT = Path(__file__).resolve().parents[1]
EXPLANATIONS_PATH = ROOT / "data" / "knowledge" / "patient-explanations-v1.json"
LINKS_PATH = ROOT / "data" / "knowledge" / "catalog-v0.2.json"

SAMPLE_SOURCES = [{'sourceId': 'source-hv-foot-en',
  'title': 'Foot problems in diabetes',
  'publisherDisplay': 'Health Village / Finnish university hospitals',
  'url': 'https://www.terveyskyla.fi/en/diabeteshub/diabetes-complications/diabetes-and-feet/foot-problems-in-diabetes',
  'sourceLanguage': 'en',
  'jurisdiction': 'FI',
  'audience': 'patient',
  'retrievedAt': '2026-11-10',
  'publisherRevisionDate': '2025-01-14',
  'revisionStatus': 'date_confirmed_on_source',
  'httpStatusAtReview': 200,
  'articleTextSha256': '25e509d4acce059c2f032d420de3aa9a492e188dde5f80d883ffd4b8b8766621',
  'digestMethod': 'SHA-256 of UTF-8 text: first article, else main, else document; remove '
                  'script/style/nav/footer/header, collapse whitespace. A source revision requires a new '
                  'local review.',
  'evidenceExcerpts': ['The loss of protective sensation in the feet makes a person more susceptible to '
                       'ulcers.',
                       'Damage to the feet is caused by the nerve, blood vessel and connective tissue '
                       'changes related to chronically high blood sugar.',
                       'Ulcers take longer to heal due to high blood sugar.'],
  'reviewType': 'AI-assisted source and explanation comparison; no qualified clinical review or clinical '
                'validation.'},
 {'sourceId': 'source-hv-mri-en',
  'title': 'Magnetic resonance imaging (MRI) examination',
  'publisherDisplay': 'Health Village / Finnish university hospitals',
  'url': 'https://www.terveyskyla.fi/en/examinationhub/imaging-examinations/magnetic-resonance-imaging-mri-examination',
  'sourceLanguage': 'en',
  'jurisdiction': 'FI',
  'audience': 'patient',
  'retrievedAt': '2026-11-10',
  'publisherRevisionDate': '2026-10-28',
  'revisionStatus': 'date_confirmed_on_source',
  'httpStatusAtReview': 200,
  'articleTextSha256': '0d3673c8d04d90ff5be5d47859b22c8654e06448c2a37995e7b377ff353cc528',
  'digestMethod': 'SHA-256 of UTF-8 text: first article, else main, else document; remove '
                  'script/style/nav/footer/header, collapse whitespace. A source revision requires a new '
                  'local review.',
  'evidenceExcerpts': ['MRI examination provides detailed images of the body without the use of radiation.',
                       'The examination utilizes a strong magnetic field and radio waves'],
  'reviewType': 'AI-assisted source and explanation comparison; no qualified clinical review or clinical '
                'validation.'},
 {'sourceId': 'source-nice-foot-ulcer-en',
  'title': 'Diabetic foot ulcer',
  'publisherDisplay': 'NICE',
  'url': 'https://www.nice.org.uk/guidance/ng19/ifp/chapter/Diabetic-foot-ulcer',
  'sourceLanguage': 'en',
  'jurisdiction': 'GB',
  'audience': 'patient',
  'retrievedAt': '2026-11-10',
  'publisherRevisionDate': '2022-01-18',
  'revisionStatus': 'date_confirmed_on_source',
  'httpStatusAtReview': 200,
  'articleTextSha256': '5c8bf6bf251b9dcf06310b203039c3c335a0a2416f1f7f138b96366a8646655b',
  'digestMethod': 'SHA-256 of UTF-8 text: first article, else main, else document; remove '
                  'script/style/nav/footer/header, collapse whitespace. A source revision requires a new '
                  'local review.',
  'evidenceExcerpts': ['offloading, in which a plaster cast is used to take pressure off the ulcer and help '
                       'with healing',
                       'clearing away the dead, damaged and infected skin from the ulcer (the medical name '
                       'for this is debridement)',
                       'using dressings while the ulcer heals.'],
  'reviewType': 'AI-assisted source and explanation comparison; no qualified clinical review or clinical '
                'validation.'},
 {'sourceId': 'source-video-bristol-mri-en',
  'title': 'What to expect during your MRI scan',
  'publisherDisplay': 'Bristol NHS Foundation Trust',
  'url': 'https://www.youtube.com/watch?v=V53X55On_Bg',
  'sourceLanguage': 'en',
  'jurisdiction': 'GB',
  'audience': 'patient',
  'retrievedAt': '2026-11-11',
  'httpStatusAtReview': 200,
  'articleTextSha256': '7b002b696b29adb6ecb12e36e54a74dee6b814dca76a60a8b44ce4b1f70fc52f',
  'digestMethod': 'SHA-256 of the checked YouTube oEmbed metadata string: endpoint label, title, publisher '
                  'and video ID separated by vertical bars. This records identity metadata, not the '
                  'audiovisual content.',
  'evidenceExcerpts': ['What to expect during your MRI scan', 'Bristol NHS Foundation Trust'],
  'reviewType': 'YouTube oEmbed title, publisher and thumbnail checked. Optional video context; not '
                'patient-specific instructions.'},
 {'sourceId': 'source-video-mayo-diabetic-foot-en',
  'title': 'Mayo Clinic Minute: 5 steps to diabetic foot care',
  'publisherDisplay': 'Mayo Clinic',
  'url': 'https://www.youtube.com/watch?v=SulNOSMMNLY',
  'sourceLanguage': 'en',
  'jurisdiction': 'US',
  'audience': 'patient',
  'retrievedAt': '2026-11-11',
  'httpStatusAtReview': 200,
  'articleTextSha256': '9b670697e40bf7146725975a5425b4e95f9137be60d23ee272e893280639cf20',
  'digestMethod': 'SHA-256 of the checked YouTube oEmbed metadata string: endpoint label, title, publisher '
                  'and video ID separated by vertical bars. This records identity metadata, not the '
                  'audiovisual content.',
  'evidenceExcerpts': ['Mayo Clinic Minute: 5 steps to diabetic foot care', 'Mayo Clinic'],
  'reviewType': 'YouTube oEmbed title, publisher and thumbnail checked. General education only; the '
                "patient's documented wound-care plan remains authoritative."}]

SAMPLE_ALIASES = {'type1_diabetes': ['\\btype\\s*1\\s+diabetes\\b', '\\binsulin.deficiency\\s+diabetes\\b'],
 'diabetes': ['\\bdiabetes\\b'],
 'diabetic_foot': ['\\bdiabetic\\s+foot\\b', '\\bdiabetes.related\\s+foot\\b'],
 'mri': ['\\bmri\\b', 'magnetic resonance'],
 'wound_dressing': ['wound.*dress', 'dress.*wound', 'wound protection', 'hospital dressing']}

SAMPLE_ENTRIES = [{'explanationId': 'sample-foot-wound',
  'version': '1.1.0',
  'title': 'Why do feet need extra care with diabetes?',
  'body': 'Diabetes can reduce feeling and blood flow in the feet. Wounds may take longer to heal.',
  'sourceIds': ['source-hv-foot-en', 'source-video-mayo-diabetic-foot-en'],
  'topicTags': ['diabetic_foot', 'foot_wound', 'condition'],
  'evidence': [{'sourceId': 'source-hv-foot-en',
                'quote': 'The loss of protective sensation in the feet makes a person more susceptible to '
                         'ulcers.',
                'claimSupport': 'Supports reduced protective feeling as a possible diabetes-related foot '
                                'problem.'},
               {'sourceId': 'source-hv-foot-en',
                'quote': 'Damage to the feet is caused by the nerve, blood vessel and connective tissue '
                         'changes related to chronically high blood sugar.',
                'claimSupport': 'Links blood vessel changes to chronically high blood sugar in the '
                                "foot-problem context; 'can' does not assert this patient has arterial "
                                'disease.'},
               {'sourceId': 'source-hv-foot-en',
                'quote': 'Ulcers take longer to heal due to high blood sugar.',
                'claimSupport': 'Supports slower healing as a possibility, not a prediction about this '
                                "person's recovery."}],
  'contentMode': 'fixed_editorial_explanation',
  'reviewState': 'source_and_meaning_compared_by_AI',
  'patientSpecificAdvice': False,
  'status': 'active',
  'audiences': ['patient', 'caregiver', 'professional'],
  'conceptKeys': ['diabetic_foot', 'foot_wound'],
  'supportedEventTypes': ['condition', 'wound_care', 'caregiver'],
  'contentBlocks': [{'blockId': 'sample-foot-wound-text',
                     'type': 'text',
                     'text': 'Diabetes can reduce feeling and blood flow in the feet. Wounds may take longer '
                             'to heal.',
                     'displayOrder': 1,
                     'audiences': ['patient', 'caregiver'],
                     'sourceIds': ['source-hv-foot-en']},
                    {'blockId': 'sample-foot-wound-source',
                     'type': 'document',
                     'title': 'Read about diabetes and feet',
                     'url': 'https://www.terveyskyla.fi/en/diabeteshub/diabetes-complications/diabetes-and-feet/foot-problems-in-diabetes',
                     'altText': 'Open the Health Village foot problems information page',
                     'displayOrder': 2,
                     'audiences': ['patient', 'caregiver', 'professional'],
                     'sourceIds': ['source-hv-foot-en']},
                    {'blockId': 'sample-foot-wound-video',
                     'type': 'video',
                     'title': 'Mayo Clinic Minute: 5 steps to diabetic foot care',
                     'publisherDisplay': 'Mayo Clinic',
                     'language': 'en',
                     'url': 'https://www.youtube.com/watch?v=SulNOSMMNLY',
                     'embedUrl': 'https://www.youtube-nocookie.com/embed/SulNOSMMNLY',
                     'poster': 'https://i.ytimg.com/vi/SulNOSMMNLY/hqdefault.jpg',
                     'altText': 'Mayo Clinic video introducing diabetic foot care',
                     'caption': 'General education about caring for feet with diabetes.',
                     'summary': 'A short Mayo Clinic introduction to diabetic foot care. The wound-care '
                                'instructions and appointments in your care record remain your personal '
                                'plan.',
                     'displayOrder': 3,
                     'optional': True,
                     'audiences': ['patient', 'caregiver'],
                     'sourceIds': ['source-video-mayo-diabetic-foot-en']}],
  'matching': {'priority': 30,
               'placement': 'first',
               'activityTypes': ['diagnosis'],
               'factTypes': ['diagnosis'],
               'conceptsAny': ['diabetic_foot'],
               'namePatternsAll': ['foot|plantar', 'infection|ulcer|abscess'],
               'contextConceptsAny': ['diabetes', 'type1_diabetes', 'type2_diabetes'],
               'excludeNegated': True,
               'excludeHistorical': True,
               'excludeStatuses': ['refuted', 'cancelled', 'stopped']}},
 {'explanationId': 'sample-mri',
  'version': '1.1.0',
  'title': 'What is an MRI scan?',
  'body': 'An MRI scan uses a strong magnet and radio waves to make detailed pictures inside the body.',
  'sourceIds': ['source-hv-mri-en', 'source-video-bristol-mri-en'],
  'topicTags': ['mri', 'imaging', 'test'],
  'evidence': [{'sourceId': 'source-hv-mri-en',
                'quote': 'MRI examination provides detailed images of the body without the use of radiation.',
                'claimSupport': 'Supports detailed images of the body.'},
               {'sourceId': 'source-hv-mri-en',
                'quote': 'The examination utilizes a strong magnetic field and radio waves',
                'claimSupport': 'Supports the magnetic field and radio waves; no fasting, device, contrast '
                                'or preparation instruction is added.'}],
  'contentMode': 'fixed_editorial_explanation',
  'reviewState': 'source_and_meaning_compared_by_AI',
  'patientSpecificAdvice': False,
  'status': 'active',
  'audiences': ['patient', 'caregiver'],
  'conceptKeys': ['mri', 'imaging'],
  'supportedEventTypes': ['test'],
  'contentBlocks': [{'blockId': 'sample-mri-text',
                     'type': 'text',
                     'text': 'An MRI scan uses a strong magnet and radio waves to make detailed pictures '
                             'inside the body.',
                     'displayOrder': 1,
                     'audiences': ['patient', 'caregiver'],
                     'sourceIds': ['source-hv-mri-en']},
                    {'blockId': 'sample-mri-source',
                     'type': 'document',
                     'title': 'Read about MRI examinations',
                     'url': 'https://www.terveyskyla.fi/en/examinationhub/imaging-examinations/magnetic-resonance-imaging-mri-examination',
                     'altText': 'Open the Health Village MRI information page',
                     'displayOrder': 2,
                     'audiences': ['patient', 'caregiver'],
                     'sourceIds': ['source-hv-mri-en']},
                    {'blockId': 'sample-mri-video',
                     'type': 'video',
                     'title': 'What to expect during your MRI scan',
                     'publisherDisplay': 'Bristol NHS Foundation Trust',
                     'language': 'en',
                     'url': 'https://www.youtube.com/watch?v=V53X55On_Bg',
                     'embedUrl': 'https://www.youtube-nocookie.com/embed/V53X55On_Bg',
                     'poster': 'https://i.ytimg.com/vi/V53X55On_Bg/hqdefault.jpg',
                     'altText': 'Bristol NHS video about what to expect during an MRI scan',
                     'caption': 'An overview of having an MRI scan from an NHS hospital.',
                     'summary': 'This NHS hospital video introduces what an MRI scan is like. Your own '
                                'appointment and preparation details are shown in your care record.',
                     'displayOrder': 3,
                     'optional': True,
                     'audiences': ['patient', 'caregiver'],
                     'sourceIds': ['source-video-bristol-mri-en']}],
  'matching': {'priority': 10, 'placement': 'activity', 'activityTypes': ['test'], 'conceptsAny': ['mri']}},
 {'explanationId': 'sample-caregiver-wound-dressing',
  'version': '1.0.0',
  'title': 'What should a caregiver know about a wound dressing?',
  'body': 'A dressing is a covering used over a wound while it heals. The care record explains who changes '
          'it and when.',
  'sourceIds': ['source-nice-foot-ulcer-en'],
  'topicTags': ['wound_dressing', 'wound_care', 'caregiver'],
  'evidence': [{'sourceId': 'source-nice-foot-ulcer-en',
                'quote': 'using dressings while the ulcer heals.',
                'claimSupport': 'Defines a dressing and keeps patient-specific change instructions in the '
                                'care record.'}],
  'contentMode': 'fixed_editorial_explanation',
  'reviewState': 'source_and_meaning_compared_by_AI',
  'patientSpecificAdvice': False,
  'status': 'active',
  'audiences': ['caregiver', 'professional'],
  'conceptKeys': ['wound_dressing', 'caregiver'],
  'supportedEventTypes': ['wound_care', 'caregiver'],
  'contentBlocks': [{'blockId': 'sample-caregiver-wound-dressing-text',
                     'type': 'text',
                     'text': 'A dressing is a covering used over a wound while it heals. The care record '
                             'explains who changes it and when.',
                     'displayOrder': 1,
                     'audiences': ['caregiver', 'professional'],
                     'sourceIds': ['source-nice-foot-ulcer-en']},
                    {'blockId': 'sample-caregiver-wound-dressing-source',
                     'type': 'document',
                     'title': 'Read about diabetic foot ulcer care',
                     'url': 'https://www.nice.org.uk/guidance/ng19/ifp/chapter/Diabetic-foot-ulcer',
                     'altText': 'Open the NICE diabetic foot ulcer information page',
                     'displayOrder': 2,
                     'audiences': ['caregiver', 'professional'],
                     'sourceIds': ['source-nice-foot-ulcer-en']}],
  'matching': {'priority': 40, 'placement': 'activity', 'conceptsAny': ['wound_dressing']}}]


def library_with_samples() -> dict:
    """仓库里的流感条目加上测试样本，并按正式规则校验一遍。"""
    library = load_patient_explanations(EXPLANATIONS_PATH)
    library["sources"] = library["sources"] + deepcopy(SAMPLE_SOURCES)
    library["conceptAliases"] = {**library.get("conceptAliases", {}), **deepcopy(SAMPLE_ALIASES)}
    library["entries"] = library["entries"] + deepcopy(SAMPLE_ENTRIES)
    return _validated_catalog(json.dumps(library, ensure_ascii=False).encode("utf-8"))


def sample_snapshot() -> dict:
    """生成路径时使用的知识快照，不读服务数据库。"""
    return {"snapshot_id": "test-knowledge-samples", "explanations": library_with_samples(),
            "links": json.loads(LINKS_PATH.read_text(encoding="utf-8"))}
