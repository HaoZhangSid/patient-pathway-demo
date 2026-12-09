"""Read the maintained patient explanations without creating clinical advice."""
from __future__ import annotations

from copy import deepcopy
from functools import lru_cache
import json
from pathlib import Path
import re
from urllib.parse import urlparse

CATALOG_PATH = Path(__file__).resolve().parents[1] / 'data' / 'knowledge' / 'patient-explanations-v1.json'
_BLOCK_TYPES = {'text', 'image', 'video', 'audio', 'document'}
_AUDIENCES = {'patient', 'caregiver', 'professional'}
_EVENT_TYPES = {
    'condition', 'test', 'test_result', 'procedure', 'medication_general',
    'care', 'wound_care', 'rehabilitation', 'caregiver', 'when_to_contact_service',
}


def _text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'Patient explanations require {name}')
    return value


def _strings(value, name, *, nonempty=False):
    if not isinstance(value, list) or (nonempty and not value):
        raise ValueError(f'Patient explanations require a list for {name}')
    for item in value:
        _text(item, name)
    if len(set(value)) != len(value):
        raise ValueError(f'Patient explanations contain duplicate {name}')
    return value


@lru_cache(maxsize=2)
def _validated_catalog(raw: bytes) -> dict:
    catalog = json.loads(raw)
    if not isinstance(catalog, dict) or catalog.get('catalogId') != 'patient-explanations':
        raise ValueError('Unknown patient explanations catalog')
    for name in ('version', 'language', 'reviewedAt'):
        _text(catalog.get(name), name)
    if not isinstance(catalog.get('policy'), dict):
        raise ValueError('Patient explanations require a policy object')
    sources, entries = catalog.get('sources'), catalog.get('entries')
    if not isinstance(sources, list) or not isinstance(entries, list):
        raise ValueError('Patient explanations require sources and entries')
    source_ids = set()
    for source in sources:
        if not isinstance(source, dict):
            raise ValueError('Invalid patient explanation source')
        identifier = _text(source.get('sourceId'), 'sourceId')
        if identifier in source_ids:
            raise ValueError('Duplicate patient explanation sourceId')
        source_ids.add(identifier)
        for name in ('title', 'publisherDisplay', 'url', 'sourceLanguage', 'jurisdiction', 'retrievedAt'):
            _text(source.get(name), name)
        url = urlparse(source['url'])
        if url.scheme not in {'https', 'http'} or not url.netloc:
            raise ValueError('Invalid patient explanation source URL')
        if not isinstance(source.get('httpStatusAtReview'), int) or isinstance(source['httpStatusAtReview'], bool):
            raise ValueError('Patient explanation source requires the reviewed HTTP status')
        if not re.fullmatch(r'[0-9a-fA-F]{64}', source.get('articleTextSha256', '')):
            raise ValueError('Patient explanation source requires an article hash')
        _strings(source.get('evidenceExcerpts'), 'evidenceExcerpts', nonempty=True)
    explanation_ids = set()
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError('Invalid patient explanation entry')
        identifier = _text(entry.get('explanationId'), 'explanationId')
        if identifier in explanation_ids:
            raise ValueError('Duplicate patient explanation explanationId')
        explanation_ids.add(identifier)
        for name in ('version', 'title', 'body'):
            _text(entry.get(name), name)
        referenced = _strings(entry.get('sourceIds'), 'sourceIds', nonempty=True)
        if not set(referenced).issubset(source_ids):
            raise ValueError('Patient explanation references an unknown source')
        _strings(entry.get('topicTags'), 'topicTags')
        if 'audiences' in entry:
            audiences = _strings(entry.get('audiences'), 'audiences', nonempty=True)
            if not set(audiences).issubset(_AUDIENCES):
                raise ValueError('Patient explanation uses an unknown audience')
        if 'conceptKeys' in entry:
            _strings(entry.get('conceptKeys'), 'conceptKeys')
        if 'supportedEventTypes' in entry:
            event_types = _strings(entry.get('supportedEventTypes'), 'supportedEventTypes')
            if not set(event_types).issubset(_EVENT_TYPES):
                raise ValueError('Patient explanation uses an unknown event type')
        if entry.get('patientSpecificAdvice', False) is not False:
            raise ValueError('Patient explanations cannot contain patient-specific advice')
        if 'status' in entry and entry.get('status') not in {'active', 'retired'}:
            raise ValueError('Patient explanation has an invalid status')
        if 'contentBlocks' in entry:
            blocks = entry.get('contentBlocks')
            if not isinstance(blocks, list) or not blocks:
                raise ValueError('Patient explanation contentBlocks must be a non-empty list')
            block_ids = set()
            for block in blocks:
                if not isinstance(block, dict):
                    raise ValueError('Invalid patient explanation content block')
                block_id = _text(block.get('blockId'), 'content block ID')
                if block_id in block_ids:
                    raise ValueError('Duplicate patient explanation content block ID')
                block_ids.add(block_id)
                block_type = _text(block.get('type'), 'content block type')
                if block_type not in _BLOCK_TYPES:
                    raise ValueError('Patient explanation uses an unknown content block type')
                if block_type == 'text':
                    _text(block.get('text'), 'content block text')
                else:
                    if not isinstance(block.get('url') or block.get('path'), str) or not (block.get('url') or block.get('path')).strip():
                        raise ValueError('Media content blocks require a URL or path')
                    media_url = block.get('url') or block.get('path')
                    parsed_media = urlparse(media_url)
                    local_media = media_url.startswith('/knowledge-media/') and '..' not in media_url.split('/')
                    if not local_media and (parsed_media.scheme != 'https' or not parsed_media.netloc):
                        raise ValueError('Media content blocks require a safe HTTPS or local media URL')
                    if block_type in {'image', 'video', 'audio'}:
                        _text(block.get('altText') or block.get('transcript') or block.get('summary'), 'media alternative text')
                    if block_type == 'video' and block.get('embedUrl'):
                        embed = urlparse(block['embedUrl'])
                        if (embed.scheme != 'https' or embed.hostname not in {'www.youtube.com', 'www.youtube-nocookie.com'}
                                or not re.fullmatch(r'/embed/[A-Za-z0-9_-]{11}', embed.path)
                                or embed.query or embed.fragment):
                            raise ValueError('Video embed URL must be a fixed YouTube embed without autoplay options')
                block_audiences = block.get('audiences', entry.get('audiences', ['patient']))
                if not isinstance(block_audiences, list) or not set(block_audiences).issubset(_AUDIENCES):
                    raise ValueError('Content block has an unknown audience')
                block_sources = block.get('sourceIds', referenced)
                if not isinstance(block_sources, list) or not set(block_sources).issubset(set(referenced)):
                    raise ValueError('Content block references an undeclared source')
        evidence = entry.get('evidence')
        if not isinstance(evidence, list) or not evidence:
            raise ValueError('Patient explanation requires source evidence')
        for item in evidence:
            if not isinstance(item, dict) or item.get('sourceId') not in referenced:
                raise ValueError('Patient explanation evidence references an undeclared source')
            _text(item.get('quote'), 'evidence quote')
            _text(item.get('claimSupport'), 'evidence claimSupport')
    return catalog


def load_patient_explanations(path: Path | None = None, *, snapshot_store=None, snapshot_id: str | None = None) -> dict:
    """Return the same versioned library for every patient; missing is empty."""
    if path is None:
        if CATALOG_PATH != Path(__file__).resolve().parents[1] / 'data' / 'knowledge' / 'patient-explanations-v1.json':
            path = CATALOG_PATH
        else:
            from .knowledge_publication import load_published_knowledge_snapshot
            snapshot = snapshot_store.by_id(snapshot_id) if snapshot_id and snapshot_store else None
            if snapshot_id and snapshot is None:
                raise KeyError(snapshot_id)
            snapshot = snapshot or load_published_knowledge_snapshot(snapshot_store)
            catalog = deepcopy(snapshot["explanations"])
            catalog["snapshotId"] = snapshot["snapshot_id"]
            validated = _validated_catalog(json.dumps(catalog, ensure_ascii=False).encode("utf-8"))
            validated["entries"] = [entry for entry in validated.get("entries", []) if entry.get("status", "active") != "retired"]
            return deepcopy(validated)
    if not path.exists():
        return {'catalogId': 'patient-explanations', 'version': None, 'language': 'en',
                'reviewedAt': None, 'policy': {}, 'sources': [], 'entries': []}
    return deepcopy(_validated_catalog(path.read_bytes()))


def patient_explanations_version(snapshot_store=None) -> str | None:
    try:
        catalog = load_patient_explanations(snapshot_store=snapshot_store)
        return catalog.get('snapshotId') or catalog['version']
    except (OSError, ValueError, TypeError):
        # A knowledge-file problem must not make a patient's care unreadable.
        return None
