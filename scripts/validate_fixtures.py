#!/usr/bin/env python3
"""Validate synthetic case-fixture structure and internal references."""

from __future__ import annotations

import hashlib
import json
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
REQUIRED_SECTIONS = (
    "fixtureFormatVersion",
    "internalMetadata",
    "dataset",
    "patient",
    "scenario",
    "conditionEpisode",
    "condition",
    "encounters",
    "sourceRecords",
    "inputEvents",
    "demoReviewedClinicalProjections",
    "pathwayTemplate",
    "expectedPathway",
    "expectedDemoReviewOutcomes",
    "demoReviewOutcomesAreNotClinicalValidation",
    "workflowReviewTrail",
    "knownDataQualityIssues",
    "replayTests",
    "clinicalSources",
    "reviewChecklist",
)


def non_empty_string(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def as_reference_id(value: Any) -> str | None:
    if isinstance(value, str):
        return value.split("/", 1)[1] if "/" in value else None
    if isinstance(value, dict):
        reference = value.get("reference")
        if isinstance(reference, str) and "/" in reference:
            return reference.split("/", 1)[1]
    return None


def parse_time(value: Any, where: str, errors: list[str]) -> datetime | date | None:
    if not isinstance(value, str):
        errors.append(f"{where}: expected an ISO date or date-time string")
        return None
    try:
        if "plannedPeriod" in where and len(value) in {4, 7}:
            # A month-only arrangement is not a booking for its first day.
            # Validate the supplied precision and skip exact-day comparisons.
            date.fromisoformat(value + ("-01-01" if len(value) == 4 else "-01"))
            return None
        if "T" not in value:
            return date.fromisoformat(value)
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            errors.append(f"{where}: date-time is missing its UTC offset")
        return parsed
    except ValueError:
        errors.append(f"{where}: invalid ISO date/time {value!r}")
        return None


def validate_fixture(data: Any, label: str) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []

    def error(message: str) -> None:
        errors.append(message)

    if not isinstance(data, dict):
        return [f"{label}: root must be a JSON object"], warnings

    for section in REQUIRED_SECTIONS:
        if section not in data:
            error(f"missing top-level section {section!r}")

    object_sections = (
        "internalMetadata",
        "dataset",
        "patient",
        "scenario",
        "conditionEpisode",
        "condition",
        "pathwayTemplate",
        "expectedPathway",
        "reviewChecklist",
    )
    array_sections = (
        "encounters",
        "sourceRecords",
        "inputEvents",
        "demoReviewedClinicalProjections",
        "expectedDemoReviewOutcomes",
        "workflowReviewTrail",
        "knownDataQualityIssues",
        "clinicalSources",
    )
    for section in object_sections:
        if section in data and not isinstance(data[section], dict):
            error(f"{section} must be an object")
    for section in array_sections:
        if section in data and not isinstance(data[section], list):
            error(f"{section} must be an array")
    if errors:
        return errors, warnings

    dataset = data["dataset"]
    patient = data["patient"]
    episode = data["conditionEpisode"]
    condition = data["condition"]
    sources = data["sourceRecords"]
    events = data["inputEvents"]
    projections = data["demoReviewedClinicalProjections"]
    template = data["pathwayTemplate"]
    pathway = data["expectedPathway"]
    encounters = data["encounters"]
    clinical_sources = data["clinicalSources"]

    fixture_version = data.get("fixtureFormatVersion")
    if fixture_version not in {"0.1", "0.2", "0.3"}:
        error("fixtureFormatVersion must be '0.1', '0.2' or '0.3'")
    if data.get("demoReviewOutcomesAreNotClinicalValidation") is not True:
        error("demoReviewOutcomesAreNotClinicalValidation must be true")
    if not isinstance(data["internalMetadata"], dict):
        error("internalMetadata must be an object")
    elif fixture_version in {"0.2", "0.3"} and not non_empty_string(data["internalMetadata"].get("coverageLedgerPath")):
        error("fixtureFormatVersion 0.2/0.3 requires internalMetadata.coverageLedgerPath")
    if dataset.get("dataOrigin") != "synthetic":
        error("dataset.dataOrigin must be 'synthetic'")
    if dataset.get("locale") != "en-FI":
        error("dataset.locale must identify English-language data in the Finnish setting as 'en-FI'")
    if not non_empty_string(dataset.get("scenarioId")):
        error("dataset.scenarioId must be a non-empty string")
    if not non_empty_string(dataset.get("version")):
        error("dataset.version must be a non-empty string")
    if not non_empty_string(patient.get("id")):
        error("patient.id must be a non-empty string")
    if patient.get("dataOrigin") != "synthetic":
        error("patient.dataOrigin must be 'synthetic'")
    if dataset.get("patientId") != patient.get("id"):
        error("dataset.patientId must match patient.id")
    if episode.get("dataOrigin") != "synthetic":
        error("conditionEpisode.dataOrigin must be 'synthetic'")
    if episode.get("patientId") != patient.get("id"):
        error("conditionEpisode.patientId must match patient.id")
    if condition.get("dataOrigin") != "synthetic":
        error("condition.dataOrigin must be 'synthetic'")
    if condition.get("id") != episode.get("conditionId"):
        error("conditionEpisode.conditionId must reference condition.id")
    related_episodes = data.get("relatedConditionEpisodes", [])
    if not isinstance(related_episodes, list):
        error("relatedConditionEpisodes must be an array when present")
        related_episodes = []
    valid_episode_ids = {episode.get("id")}
    for index, related_episode in enumerate(related_episodes):
        if not isinstance(related_episode, dict):
            error(f"relatedConditionEpisodes[{index}] must be an object")
            continue
        related_id = related_episode.get("id")
        related_condition_id = related_episode.get("conditionId")
        if not non_empty_string(related_id):
            error(f"relatedConditionEpisodes[{index}].id must be a non-empty string")
        else:
            valid_episode_ids.add(related_id)
        if related_episode.get("dataOrigin") != "synthetic":
            error(f"relatedConditionEpisodes[{index}].dataOrigin must be 'synthetic'")
        if related_episode.get("patientId") != patient.get("id"):
            error(f"relatedConditionEpisodes[{index}].patientId must match patient.id")
        related_condition = related_episode.get("condition")
        if not isinstance(related_condition, dict) or related_condition.get("id") != related_condition_id:
            error(f"relatedConditionEpisodes[{index}].condition must match conditionId")
        elif related_condition.get("dataOrigin") != "synthetic":
            error(f"relatedConditionEpisodes[{index}].condition.dataOrigin must be 'synthetic'")

    def unique_index(items: Any, key: str, where: str) -> dict[str, dict[str, Any]]:
        if not isinstance(items, list):
            error(f"{where} must be an array")
            return {}
        result: dict[str, dict[str, Any]] = {}
        for index, item in enumerate(items):
            if not isinstance(item, dict):
                error(f"{where}[{index}] must be an object")
                continue
            identifier = item.get(key)
            if not non_empty_string(identifier):
                error(f"{where}[{index}].{key} must be a non-empty string")
                continue
            if identifier in result:
                error(f"{where}: duplicate {key} {identifier!r}")
            else:
                result[identifier] = item
        return result

    def list_field(owner: dict[str, Any], key: str, where: str, *, required: bool = False) -> list[Any]:
        if key not in owner:
            if required:
                error(f"{where} is required")
            return []
        value = owner[key]
        if not isinstance(value, list):
            error(f"{where} must be an array")
            return []
        return value

    source_by_id = unique_index(sources, "id", "sourceRecords")
    source_by_record_id = unique_index(sources, "sourceRecordId", "sourceRecords")
    encounter_by_id = unique_index(encounters, "id", "encounters")
    event_by_id = unique_index(events, "eventId", "inputEvents")
    clinical_source_by_id = unique_index(clinical_sources, "sourceId", "clinicalSources")
    for source_id, source in clinical_source_by_id.items():
        if source.get("displayLanguage") != "en":
            error(f"clinicalSources[{source_id}].displayLanguage must be 'en'")
        if not non_empty_string(source.get("publisherDisplay")):
            error(f"clinicalSources[{source_id}].publisherDisplay must be a non-empty English display label")
    review_by_id = unique_index(data["workflowReviewTrail"], "reviewId", "workflowReviewTrail")
    projection_ids: dict[tuple[str, str], dict[str, Any]] = {}
    assertion_ids: set[str] = set()

    if not source_by_id:
        error("sourceRecords must contain at least one source")
    for source_id, source in source_by_id.items():
        if source.get("dataOrigin") != "synthetic":
            error(f"sourceRecords[{source_id}].dataOrigin must be 'synthetic'")
        if source.get("language") != "en":
            error(f"sourceRecords[{source_id}].language must be 'en'")
        content = source.get("content")
        if not isinstance(content, str):
            error(f"sourceRecords[{source_id}].content must be a string")
        else:
            actual_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
            if source.get("contentHash") != actual_hash:
                error(f"sourceRecords[{source_id}].contentHash does not match its UTF-8 content")
        if source.get("patientId") != patient.get("id"):
            error(f"sourceRecords[{source_id}].patientId does not match patient.id")
        authored = source.get("authoredAt")
        received = source.get("receivedAt")
        if authored is not None and received is not None:
            authored_time = parse_time(authored, f"sourceRecords[{source_id}].authoredAt", errors)
            received_time = parse_time(received, f"sourceRecords[{source_id}].receivedAt", errors)
            comparable = (
                isinstance(authored_time, datetime)
                and isinstance(received_time, datetime)
                and authored_time.utcoffset() is not None
                and received_time.utcoffset() is not None
            )
            if comparable and received_time < authored_time:
                error(f"sourceRecords[{source_id}].receivedAt is earlier than authoredAt")

    for index, encounter in enumerate(encounters if isinstance(encounters, list) else []):
        if not isinstance(encounter, dict):
            continue
        encounter_id = encounter.get("id", f"#{index}")
        if encounter.get("dataOrigin") != "synthetic":
            error(f"encounters[{encounter_id}].dataOrigin must be 'synthetic'")
        if encounter.get("patientId") != patient.get("id"):
            error(f"encounters[{encounter_id}].patientId does not match patient.id")
        encounter_episode_ids = {encounter.get("conditionEpisodeId")} if encounter.get("conditionEpisodeId") else set()
        related_ids = encounter.get("relatedConditionEpisodeIds", [])
        if not isinstance(related_ids, list):
            error(f"encounters[{encounter_id}].relatedConditionEpisodeIds must be an array")
            related_ids = []
        encounter_episode_ids.update(value for value in related_ids if isinstance(value, str))
        if encounter_episode_ids - valid_episode_ids:
            error(f"encounters[{encounter_id}] references an unknown condition episode")

    for index, event in enumerate(events if isinstance(events, list) else []):
        if not isinstance(event, dict):
            continue
        event_id = event.get("eventId", f"#{index}")
        if event.get("dataOrigin") != "synthetic":
            error(f"inputEvents[{event_id}].dataOrigin must be 'synthetic'")
        if event.get("patientId") != patient.get("id"):
            error(f"inputEvents[{event_id}].patientId does not match patient.id")
        received_at = event.get("receivedAt")
        parsed_received_at = None
        if received_at is None:
            error(f"inputEvents[{event_id}].receivedAt is required")
        else:
            parsed_received_at = parse_time(received_at, f"inputEvents[{event_id}].receivedAt", errors)
            if not isinstance(parsed_received_at, datetime) or parsed_received_at.utcoffset() is None:
                error(f"inputEvents[{event_id}].receivedAt must be a date-time with a UTC offset")
        event_source_ids: set[str] = set()
        for source_id in list_field(event, "sourceRecordIds", f"inputEvents[{event_id}].sourceRecordIds"):
            if not isinstance(source_id, str):
                error(f"inputEvents[{event_id}].sourceRecordIds contains a non-string ID")
                continue
            event_source_ids.add(source_id)
            source = source_by_id.get(source_id)
            if source is None:
                error(f"inputEvents[{event_id}] references missing source {source_id!r}")
            elif isinstance(parsed_received_at, datetime) and source.get("receivedAt") is not None:
                source_received_at = parse_time(
                    source["receivedAt"],
                    f"sourceRecords[{source_id}].receivedAt",
                    errors,
                )
                if isinstance(source_received_at, datetime) and parsed_received_at < source_received_at:
                    error(f"inputEvents[{event_id}].receivedAt is earlier than source {source_id!r} receivedAt")
        if "expectedPathwayDelta" in event:
            error(f"inputEvents[{event_id}] must not contain expectedPathwayDelta; keep expected results outside generator inputs")
        assertions = event.get("candidateAssertions", [])
        if not isinstance(assertions, list):
            error(f"inputEvents[{event_id}].candidateAssertions must be an array")
            continue
        for assertion in assertions:
            if not isinstance(assertion, dict):
                error(f"inputEvents[{event_id}] contains a non-object candidate assertion")
                continue
            assertion_id = assertion.get("assertionId", "<missing id>")
            if not non_empty_string(assertion.get("assertionId")):
                error(f"inputEvents[{event_id}] contains a candidate assertion without assertionId")
            elif assertion_id in assertion_ids:
                error(f"candidate assertion ID {assertion_id!r} is duplicated")
            if non_empty_string(assertion_id):
                assertion_ids.add(assertion_id)
            for field in (
                "candidateResourceType",
                "assertionType",
                "candidateValue",
                "clinicalVerification",
                "sourceStatementStatus",
                "reviewOutcome",
                "sourceSpans",
            ):
                if field not in assertion:
                    error(f"candidate assertion {assertion_id} is missing {field}")
            if assertion.get("extractionConfidence") is not None:
                error(f"candidate assertion {assertion_id} must not invent an extraction confidence")
            if not non_empty_string(assertion.get("extractionConfidenceReason")):
                error(f"candidate assertion {assertion_id} needs a reason for unavailable extraction confidence")
            assertion_sources = list_field(assertion, "sourceDocumentIds", f"candidate assertion {assertion_id}.sourceDocumentIds", required=True)
            assertion_source_ids: set[str] = set()
            if not assertion_sources:
                error(f"candidate assertion {assertion_id} must reference at least one source document")
            for source_document_id in assertion_sources:
                if not isinstance(source_document_id, str):
                    error(f"candidate assertion {assertion_id}.sourceDocumentIds contains a non-string ID")
                    continue
                assertion_source_ids.add(source_document_id)
                if source_document_id not in source_by_id:
                    error(f"candidate assertion {assertion_id} references missing source {source_document_id!r}")
                if source_document_id not in event_source_ids:
                    error(f"candidate assertion {assertion_id} source {source_document_id!r} is not listed by inputEvents[{event_id}]")
            spans = assertion.get("sourceSpans", [])
            if not isinstance(spans, list):
                error(f"candidate assertion {assertion_id}.sourceSpans must be an array")
                continue
            if not spans:
                error(f"candidate assertion {assertion_id} must include at least one source span")
            for span in spans:
                if not isinstance(span, dict):
                    error(f"candidate assertion {assertion_id} contains an invalid source span")
                    continue
                source_id = span.get("sourceDocumentId")
                source = source_by_id.get(source_id) if isinstance(source_id, str) else None
                if source is None:
                    error(f"candidate assertion {assertion_id} references missing source {source_id!r}")
                elif source_id not in assertion_source_ids:
                    error(f"candidate assertion {assertion_id} source span {source_id!r} is not listed in sourceDocumentIds")
                elif not isinstance(source.get("content"), str):
                    continue
                elif not non_empty_string(span.get("quote")) or span["quote"] not in source["content"]:
                    error(f"candidate assertion {assertion_id} quote must be non-empty and present in {source_id}")

    if not isinstance(projections, list):
        error("demoReviewedClinicalProjections must be an array")
        projections = []
    for index, record in enumerate(projections):
        if not isinstance(record, dict):
            error(f"demoReviewedClinicalProjections[{index}] must be an object")
            continue
        resource_type, resource_id = record.get("resourceType"), record.get("id")
        if not non_empty_string(resource_type) or not non_empty_string(resource_id):
            error(f"demoReviewedClinicalProjections[{index}] needs resourceType and id")
        else:
            key = (resource_type, resource_id)
            if key in projection_ids:
                error(f"demoReviewedClinicalProjections has duplicate {resource_type}/{resource_id}")
            projection_ids[key] = record
        if record.get("dataOrigin") != "synthetic":
            error(f"demoReviewedClinicalProjections[{index}].dataOrigin must be 'synthetic'")

    if not isinstance(template, dict):
        error("pathwayTemplate must be an object")
        template = {}
    template_steps = unique_index(template.get("stepDefinitions"), "templateStepId", "pathwayTemplate.stepDefinitions")
    if template.get("dataOrigin") != "synthetic":
        error("pathwayTemplate.dataOrigin must be 'synthetic'")
    if template.get("language") != "en":
        error("pathwayTemplate.language must be 'en'")

    if not isinstance(pathway, dict):
        error("expectedPathway must be an object")
        pathway = {}
    if pathway.get("dataOrigin") != "synthetic":
        error("expectedPathway.dataOrigin must be 'synthetic'")
    if pathway.get("patientFacingTextLanguage") != "en":
        error("expectedPathway.patientFacingTextLanguage must be 'en'")
    if pathway.get("patientId") != patient.get("id"):
        error("expectedPathway.patientId must match patient.id")
    if pathway.get("templateId") != template.get("templateId"):
        error("expectedPathway.templateId must match pathwayTemplate.templateId")

    nodes = unique_index(pathway.get("nodes"), "nodeId", "expectedPathway.nodes")
    relations = unique_index(pathway.get("evidenceRelations"), "relationId", "expectedPathway.evidenceRelations")
    relationships = unique_index(pathway.get("relationships"), "relationshipId", "expectedPathway.relationships")
    node_ids = list_field(pathway, "nodeIds", "expectedPathway.nodeIds", required=True)
    if any(not isinstance(value, str) for value in node_ids):
        error("expectedPathway.nodeIds must contain only strings")
    elif set(node_ids) != set(nodes) or len(node_ids) != len(set(node_ids)):
        error("expectedPathway.nodeIds must list each pathway node exactly once")
    relationship_ids = list_field(pathway, "relationshipIds", "expectedPathway.relationshipIds", required=True)
    if any(not isinstance(value, str) for value in relationship_ids):
        error("expectedPathway.relationshipIds must contain only strings")
    elif set(relationship_ids) != set(relationships) or len(relationship_ids) != len(set(relationship_ids)):
        error("expectedPathway.relationshipIds must list each pathway relationship exactly once")

    patient_id = patient.get("id")
    record_ids: dict[str, set[str]] = {"Patient": {patient_id} if non_empty_string(patient_id) else set()}
    if non_empty_string(condition.get("id")):
        record_ids.setdefault("Condition", set()).add(condition["id"])
    record_ids["Encounter"] = set(encounter_by_id)
    record_ids["ConditionEpisode"] = {episode.get("id")} if non_empty_string(episode.get("id")) else set()
    for related_episode in related_episodes:
        if not isinstance(related_episode, dict):
            continue
        if non_empty_string(related_episode.get("id")):
            record_ids["ConditionEpisode"].add(related_episode["id"])
        if non_empty_string(related_episode.get("conditionId")):
            record_ids.setdefault("Condition", set()).add(related_episode["conditionId"])
    for resource_type, resource_id in projection_ids:
        record_ids.setdefault(resource_type, set()).add(resource_id)

    for node_id, node in nodes.items():
        if node.get("dataOrigin", "synthetic") != "synthetic":
            error(f"expectedPathway.nodes[{node_id}].dataOrigin must be 'synthetic'")
        if node.get("pathwayId") != pathway.get("pathwayId"):
            error(f"expectedPathway.nodes[{node_id}].pathwayId does not match pathwayId")
        step_id = node.get("templateStepId")
        if not isinstance(step_id, str) or step_id not in template_steps:
            error(f"expectedPathway.nodes[{node_id}] references missing template step {step_id!r}")
        for source_id in list_field(node, "sourceReferences", f"expectedPathway.nodes[{node_id}].sourceReferences"):
            if not isinstance(source_id, str):
                error(f"expectedPathway.nodes[{node_id}].sourceReferences contains a non-string ID")
                continue
            if source_id not in source_by_id:
                error(f"expectedPathway.nodes[{node_id}] references missing source {source_id!r}")
        for typed_reference in list_field(node, "referenceRefs", f"expectedPathway.nodes[{node_id}].referenceRefs"):
            if not isinstance(typed_reference, str) or "/" not in typed_reference:
                error(f"expectedPathway.nodes[{node_id}] has invalid typed reference {typed_reference!r}")
                continue
            resource_type, resource_id = typed_reference.split("/", 1)
            if resource_id not in record_ids.get(resource_type, set()):
                error(f"expectedPathway.nodes[{node_id}] references missing {typed_reference}")
        for relation_id in list_field(node, "evidenceRelationRefs", f"expectedPathway.nodes[{node_id}].evidenceRelationRefs"):
            if not isinstance(relation_id, str):
                error(f"expectedPathway.nodes[{node_id}].evidenceRelationRefs contains a non-string ID")
                continue
            relation = relations.get(relation_id)
            if relation is None or relation.get("subjectNodeId") != node_id:
                error(f"expectedPathway.nodes[{node_id}] has invalid evidence relation {relation_id!r}")
        planned = node.get("plannedPeriod")
        actual = node.get("actualPeriod")
        if planned is not None and not isinstance(planned, dict):
            error(f"expectedPathway.nodes[{node_id}].plannedPeriod must be an object or null")
        if actual is not None and not isinstance(actual, dict):
            error(f"expectedPathway.nodes[{node_id}].actualPeriod must be an object or null")
        if isinstance(planned, dict) and "start" not in planned and "end" in planned:
            if not non_empty_string(node.get("plannedStartStatus")):
                error(f"expectedPathway.nodes[{node_id}] has an end without a documented missing planned start")
        if node.get("actualPeriod") is None and node.get("workflowStatus") == "completed":
            if not non_empty_string(node.get("actualPeriodStatus")):
                error(f"expectedPathway.nodes[{node_id}] is completed without an actual period or explanation")
        if node.get("workflowStatus") == "completed" and isinstance(actual, dict):
            actual_boundary = actual.get("end") or actual.get("start")
            if isinstance(actual_boundary, str):
                parsed_boundary = parse_time(
                    actual_boundary,
                    f"expectedPathway.nodes[{node_id}].actualPeriod boundary",
                    errors,
                )
                for history in list_field(node, "statusHistory", f"expectedPathway.nodes[{node_id}].statusHistory"):
                    if not isinstance(history, dict) or history.get("status") != "completed":
                        continue
                    event_id = history.get("eventId")
                    event = event_by_id.get(event_id) if isinstance(event_id, str) else None
                    if event is None or not isinstance(parsed_boundary, (date, datetime)):
                        continue
                    event_time = parse_time(
                        event.get("receivedAt"),
                        f"inputEvents[{event_id}].receivedAt",
                        errors,
                    )
                    if isinstance(event_time, datetime):
                        is_early = (
                            event_time.date() < parsed_boundary
                            if isinstance(parsed_boundary, date) and not isinstance(parsed_boundary, datetime)
                            else event_time < parsed_boundary
                        )
                        if is_early:
                            error(f"expectedPathway.nodes[{node_id}] is marked completed before its actual period ends")

    for relation_id, relation in relations.items():
        subject_node_id = relation.get("subjectNodeId")
        if not isinstance(subject_node_id, str) or subject_node_id not in nodes:
            error(f"expectedPathway.evidenceRelations[{relation_id}] references a missing node")
        source_references = list_field(relation, "sourceReferences", f"expectedPathway.evidenceRelations[{relation_id}].sourceReferences")
        if not source_references:
            error(f"expectedPathway.evidenceRelations[{relation_id}] must identify source records")
        for source_id in source_references:
            if not isinstance(source_id, str):
                error(f"expectedPathway.evidenceRelations[{relation_id}].sourceReferences contains a non-string ID")
                continue
            if source_id not in source_by_id:
                error(f"expectedPathway.evidenceRelations[{relation_id}] references missing source {source_id!r}")

    for relationship_id, relationship in relationships.items():
        step_refs = []
        for field in ("fromTemplateStepId", "toTemplateStepId"):
            if field in relationship:
                step_refs.append(relationship[field])
        for field in ("fromTemplateStepIds", "toTemplateStepIds"):
            step_refs.extend(list_field(relationship, field, f"expectedPathway.relationships[{relationship_id}].{field}"))
        for step_id in step_refs:
            if not isinstance(step_id, str) or step_id not in template_steps:
                error(f"expectedPathway.relationships[{relationship_id}] references missing template step {step_id!r}")

    for source_id in list_field(pathway, "sourceReferences", "expectedPathway.sourceReferences"):
        if not isinstance(source_id, str):
            error("expectedPathway.sourceReferences contains a non-string ID")
            continue
        if source_id not in source_by_id:
            error(f"expectedPathway references missing source {source_id!r}")

    for index, reference in enumerate(list_field(pathway, "knowledgeReferences", "expectedPathway.knowledgeReferences")):
        if not isinstance(reference, dict):
            error(f"expectedPathway.knowledgeReferences[{index}] must be an object")
            continue
        if reference.get("language") != "en":
            error(f"expectedPathway.knowledgeReferences[{index}].language must be 'en'")
        source_id = reference.get("sourceId")
        node_id = reference.get("nodeId")
        if not isinstance(source_id, str) or source_id not in clinical_source_by_id:
            error(f"expectedPathway knowledge reference has unknown source {reference.get('sourceId')!r}")
        else:
            clinical_source = clinical_source_by_id[source_id]
            if reference.get("sourceLanguage") != clinical_source.get("language"):
                error(f"expectedPathway.knowledgeReferences[{index}].sourceLanguage must match its clinical source")
        if reference.get("displayLanguage") != "en":
            error(f"expectedPathway.knowledgeReferences[{index}].displayLanguage must be 'en'")
        if not isinstance(node_id, str) or node_id not in nodes:
            error(f"expectedPathway knowledge reference has unknown node {reference.get('nodeId')!r}")

    for index, text_entry in enumerate(list_field(pathway, "patientFacingTexts", "expectedPathway.patientFacingTexts")):
        if not isinstance(text_entry, dict):
            error(f"expectedPathway.patientFacingTexts[{index}] must be an object")
            continue
        text_node_id = text_entry.get("nodeId")
        if not isinstance(text_node_id, str) or text_node_id not in nodes:
            error(f"expectedPathway patient-facing text references unknown node {text_entry.get('nodeId')!r}")
        if text_entry.get("language") != "en":
            error(f"expectedPathway.patientFacingTexts[{index}].language must be 'en'")

    saved_versions = unique_index(pathway.get("savedVersions"), "versionId", "expectedPathway.savedVersions")
    for index, trail_entry in enumerate(list_field(data, "workflowReviewTrail", "workflowReviewTrail", required=True)):
        if not isinstance(trail_entry, dict):
            error(f"workflowReviewTrail[{index}] must be an object")
            continue
        event_id = trail_entry.get("eventId")
        if not isinstance(event_id, str) or event_id not in event_by_id:
            error(f"workflowReviewTrail references unknown input event {event_id!r}")
        if trail_entry.get("reviewActorType") != "simulated_demo_workflow":
            error(f"workflowReviewTrail[{trail_entry.get('reviewId')}] must identify the simulated review actor")
        version_id = trail_entry.get("resultingPathwayVersionId")
        if version_id is not None and (not isinstance(version_id, str) or not non_empty_string(version_id)):
            error(f"workflowReviewTrail[{trail_entry.get('reviewId')}].resultingPathwayVersionId must be a non-empty string when provided")
        elif version_id is not None and version_id not in saved_versions:
            error(f"workflowReviewTrail references unknown pathway version {version_id!r}")

    reviewed_by = pathway.get("reviewedBy", {})
    if not isinstance(reviewed_by, dict):
        error("expectedPathway.reviewedBy must be an object")
        reviewed_by = {}
    reviewed_id = reviewed_by.get("reviewId")
    if not isinstance(reviewed_id, str) or reviewed_id not in review_by_id:
        error("expectedPathway.reviewedBy references an unknown review")
    if reviewed_by.get("reviewActorType") != "simulated_demo_workflow":
        error("expectedPathway.reviewedBy must identify the simulated review actor")

    def verify_source_evidence(value: Any, path: str) -> None:
        if isinstance(value, dict):
            document_id = value.get("sourceDocumentId")
            record_id = value.get("sourceRecordId")
            source = None
            if document_id is not None:
                source = source_by_id.get(document_id) if isinstance(document_id, str) else None
                if source is None:
                    error(f"{path} references missing source document {document_id!r}")
            if record_id is not None:
                record_source = None
                if isinstance(record_id, str):
                    record_source = source_by_record_id.get(record_id) or source_by_id.get(record_id)
                if record_source is None:
                    error(f"{path} references missing source record {record_id!r}")
                elif source is not None and record_source.get("id") != source.get("id"):
                    error(f"{path} sourceDocumentId and sourceRecordId refer to different records")
                elif source is None:
                    source = record_source
            quote = value.get("quote")
            if quote is not None and source is not None:
                content = source.get("content")
                if isinstance(content, str) and (not isinstance(quote, str) or quote not in content):
                    error(f"{path} quote is not present in {source.get('id')}")
            for key, child in value.items():
                verify_source_evidence(child, f"{path}.{key}")
        elif isinstance(value, list):
            for index, child in enumerate(value):
                verify_source_evidence(child, f"{path}[{index}]")

    verify_source_evidence(projections, "demoReviewedClinicalProjections")
    verify_source_evidence(data, "fixture")

    for source_id in list_field(template, "sourceEvidence", "pathwayTemplate.sourceEvidence"):
        if not isinstance(source_id, str):
            error("pathwayTemplate.sourceEvidence contains a non-string ID")
            continue
        if source_id not in clinical_source_by_id:
            error(f"pathwayTemplate references unknown clinical source {source_id!r}")
    template_knowledge_ids = set()
    for index, reference in enumerate(list_field(template, "knowledgeReferences", "pathwayTemplate.knowledgeReferences")):
        if not isinstance(reference, dict):
            error(f"pathwayTemplate.knowledgeReferences[{index}] must be an object")
            continue
        template_step_id = reference.get("templateStepId")
        if not isinstance(template_step_id, str) or template_step_id not in template_steps:
            error(f"pathwayTemplate knowledge reference has unknown template step {reference.get('templateStepId')!r}")
        if non_empty_string(reference.get("knowledgeId")):
            template_knowledge_ids.add(reference["knowledgeId"])
    for reference in list_field(pathway, "knowledgeReferences", "expectedPathway.knowledgeReferences"):
        if not isinstance(reference, dict):
            continue
        knowledge_id = reference.get("knowledgeId")
        if not isinstance(knowledge_id, str) or knowledge_id not in template_knowledge_ids:
            error(f"expectedPathway knowledge reference {reference.get('knowledgeId')!r} is not declared by pathwayTemplate")

    outcomes = list_field(data, "expectedDemoReviewOutcomes", "expectedDemoReviewOutcomes", required=True)
    outcome_by_event = unique_index(outcomes, "eventId", "expectedDemoReviewOutcomes")
    if set(outcome_by_event) != set(event_by_id):
        missing_outcomes = sorted(set(event_by_id) - set(outcome_by_event))
        extra_outcomes = sorted(set(outcome_by_event) - set(event_by_id))
        error(f"expectedDemoReviewOutcomes must have exactly one outcome per input event (missing={missing_outcomes}, extra={extra_outcomes})")
    for index, outcome in enumerate(outcomes):
        if not isinstance(outcome, dict):
            error(f"expectedDemoReviewOutcomes[{index}] must be an object")
            continue
        outcome_event_id = outcome.get("eventId")
        if not isinstance(outcome_event_id, str) or outcome_event_id not in event_by_id:
            error(f"expectedDemoReviewOutcomes references unknown input event {outcome.get('eventId')!r}")
        if not isinstance(outcome.get("expectedPathwayDelta"), dict):
            error(f"expectedDemoReviewOutcomes[{index}].expectedPathwayDelta must be an object")

    for index, issue in enumerate(list_field(data, "knownDataQualityIssues", "knownDataQualityIssues", required=True)):
        if not isinstance(issue, dict):
            error(f"knownDataQualityIssues[{index}] must be an object")
            continue
        issue_status = issue.get("status")
        if not non_empty_string(issue_status):
            error(f"knownDataQualityIssues[{index}].status must be a non-empty string")
        elif issue_status not in {"resolved", "documented_not_error"}:
            warnings.append(f"{issue.get('issueId', 'data-quality issue')}: {issue.get('reason') or issue.get('resolutionRequired') or issue.get('status')}")

    def visit_times(value: Any, path: str) -> None:
        if isinstance(value, dict):
            if "start" in value and "end" in value and isinstance(value["start"], str) and isinstance(value["end"], str):
                start_value = parse_time(value["start"], f"{path}.start", errors)
                end_value = parse_time(value["end"], f"{path}.end", errors)
                if start_value is not None and end_value is not None:
                    try:
                        if end_value < start_value:
                            error(f"{path}.end is earlier than start")
                    except TypeError:
                        start_date = start_value.date() if isinstance(start_value, datetime) else start_value
                        end_date = end_value.date() if isinstance(end_value, datetime) else end_value
                        if end_date < start_date:
                            error(f"{path}.end is earlier than start")
            for key, child in value.items():
                child_path = f"{path}.{key}"
                if key in {"start", "end", "authoredAt", "receivedAt", "authoredOn", "recordedAt", "updatedAt", "effectiveDateTime", "lastReconciledAt", "reviewedAt", "proposedAt", "savedAt"} and child is not None:
                    parse_time(child, child_path, errors)
                elif key == "birthDate" and child is not None:
                    parse_time(child, child_path, errors)
                visit_times(child, child_path)
        elif isinstance(value, list):
            for index, child in enumerate(value):
                visit_times(child, f"{path}[{index}]")

    visit_times(data, label)

    event_times = []
    for event_id, event in event_by_id.items():
        received_at = event.get("receivedAt")
        if received_at is not None:
            parsed = parse_time(received_at, f"inputEvents[{event_id}].receivedAt", errors)
            if isinstance(parsed, datetime) and parsed.utcoffset() is not None:
                event_times.append((parsed, event_id))
    if event_times != sorted(event_times):
        error("inputEvents must be ordered by receivedAt")

    return errors, warnings


def validate_coverage_ledger(data: dict[str, Any], fixture_path: Path) -> list[str]:
    if data.get("fixtureFormatVersion") not in {"0.2", "0.3"}:
        return []

    errors: list[str] = []
    metadata = data.get("internalMetadata")
    relative_path = metadata.get("coverageLedgerPath") if isinstance(metadata, dict) else None
    if not non_empty_string(relative_path):
        return ["fixtureFormatVersion 0.2/0.3 requires internalMetadata.coverageLedgerPath"]

    ledger_path = (ROOT / relative_path).resolve()
    if not ledger_path.is_relative_to(ROOT):
        return ["coverageLedgerPath must stay inside the project root"]
    try:
        ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [f"coverage ledger cannot be read: {exc}"]
    if not isinstance(ledger, dict):
        return ["coverage ledger root must be an object"]
    related_episodes = data.get("relatedConditionEpisodes", [])
    episode = data.get("conditionEpisode", {})
    if ledger.get("ledgerVersion") != "1.0":
        errors.append("coverage ledger ledgerVersion must be '1.0'")
    if ledger.get("caseFixture") != fixture_path.name:
        errors.append("coverage ledger caseFixture must match the fixture filename")
    dataset = data.get("dataset") if isinstance(data.get("dataset"), dict) else {}
    if ledger.get("caseVersion") != dataset.get("version"):
        errors.append("coverage ledger caseVersion must match dataset.version")

    fixture_sources = data.get("sourceRecords")
    ledger_sources = ledger.get("sourceRecords")
    if not isinstance(fixture_sources, list) or not isinstance(ledger_sources, list):
        return errors + ["coverage ledger and fixture sourceRecords must be arrays"]

    sources_by_id = {
        source.get("sourceRecordId"): source
        for source in fixture_sources
        if isinstance(source, dict) and isinstance(source.get("sourceRecordId"), str)
    }
    assertions = {
        assertion.get("assertionId")
        for event in data.get("inputEvents", [])
        if isinstance(event, dict)
        for assertion in event.get("candidateAssertions", [])
        if isinstance(assertion, dict)
    }
    assertion_by_id = {
        assertion.get("assertionId"): assertion
        for event in data.get("inputEvents", []) if isinstance(event, dict)
        for assertion in event.get("candidateAssertions", []) if isinstance(assertion, dict)
    }
    projection_by_ref = {
        f"{projection.get('resourceType')}/{projection.get('id')}": projection
        for projection in data.get("demoReviewedClinicalProjections", [])
        if isinstance(projection, dict)
    }

    def linked_ids(value: Any, keys: set[str]) -> set[str]:
        found: set[str] = set()
        if isinstance(value, dict):
            for key, child in value.items():
                if key in keys:
                    if isinstance(child, str):
                        found.add(child)
                    elif isinstance(child, list):
                        found.update(item for item in child if isinstance(item, str))
                if key == "fieldSources" and isinstance(child, dict) and "sourceDocumentIds" in keys:
                    for items in child.values():
                        if isinstance(items, list):
                            found.update(item for item in items if isinstance(item, str))
                found.update(linked_ids(child, keys))
        elif isinstance(value, list):
            for child in value:
                found.update(linked_ids(child, keys))
        return found
    projections = {
        projection.get("id")
        for projection in data.get("demoReviewedClinicalProjections", [])
        if isinstance(projection, dict) and isinstance(projection.get("id"), str)
    }
    pathway = data.get("expectedPathway") if isinstance(data.get("expectedPathway"), dict) else {}
    nodes = {
        node.get("nodeId")
        for node in pathway.get("nodes", [])
        if isinstance(node, dict) and isinstance(node.get("nodeId"), str)
    }
    projections.add(data.get("patient", {}).get("id"))
    projections.add(data.get("condition", {}).get("id"))
    episode = data.get("conditionEpisode", {})
    if isinstance(episode, dict):
        projections.add(episode.get("id"))
    for related in related_episodes:
        if isinstance(related, dict):
            projections.update((related.get("id"), related.get("conditionId")))

    projection_refs = {
        f"{projection.get('resourceType')}/{projection.get('id')}"
        for projection in data.get("demoReviewedClinicalProjections", [])
        if isinstance(projection, dict)
        and non_empty_string(projection.get("resourceType"))
        and non_empty_string(projection.get("id"))
    }
    if non_empty_string(data.get("patient", {}).get("id")):
        projection_refs.add(f"Patient/{data['patient']['id']}")
    if non_empty_string(data.get("condition", {}).get("id")):
        projection_refs.add(f"Condition/{data['condition']['id']}")
    for encounter in data.get("encounters", []):
        if isinstance(encounter, dict) and non_empty_string(encounter.get("id")):
            projection_refs.add(f"Encounter/{encounter['id']}")
    if isinstance(episode, dict) and non_empty_string(episode.get("id")):
        projection_refs.add(f"ConditionEpisode/{episode['id']}")
    for related in related_episodes:
        if isinstance(related, dict):
            if non_empty_string(related.get("id")):
                projection_refs.add(f"ConditionEpisode/{related['id']}")
            if non_empty_string(related.get("conditionId")):
                projection_refs.add(f"Condition/{related['conditionId']}")

    ledger_ids: list[str] = []
    covered_assertions: set[str] = set()
    covered_projection_refs: set[str] = set()
    for source_index, ledger_source in enumerate(ledger_sources):
        where = f"coverage sourceRecords[{source_index}]"
        if not isinstance(ledger_source, dict):
            errors.append(f"{where} must be an object")
            continue
        source_id = ledger_source.get("sourceRecordId")
        if not non_empty_string(source_id):
            errors.append(f"{where}.sourceRecordId must be a non-empty string")
            continue
        ledger_ids.append(source_id)
        source = sources_by_id.get(source_id)
        if source is None:
            errors.append(f"{where} references unknown sourceRecordId {source_id!r}")
            continue
        if ledger_source.get("documentType") != source.get("documentType"):
            errors.append(f"{where}.documentType does not match the source record")
        if ledger_source.get("authorRole") != source.get("authorRole"):
            errors.append(f"{where}.authorRole does not match the source record")
        if ledger_source.get("encounterId") != source.get("encounterId"):
            errors.append(f"{where}.encounterId does not match the source record")
        for time_field in ("authoredAt", "clinicalTime", "receivedAt"):
            if ledger_source.get(time_field) != source.get(time_field):
                errors.append(f"{where}.{time_field} does not match the source record")
        if not non_empty_string(ledger_source.get("reviewStatus")):
            errors.append(f"{where}.reviewStatus must describe the review state")
        if not isinstance(ledger_source.get("unresolvedIssues"), list):
            errors.append(f"{where}.unresolvedIssues must be an array")
        facts = ledger_source.get("facts")
        if not isinstance(facts, list):
            errors.append(f"{where}.facts must be an array")
            continue
        if not facts and not non_empty_string(ledger_source.get("emptySourceReason")):
            errors.append(f"{where} has no facts and needs emptySourceReason")
        for fact_index, fact in enumerate(facts):
            fact_where = f"{where}.facts[{fact_index}]"
            if not isinstance(fact, dict):
                errors.append(f"{fact_where} must be an object")
                continue
            quote = fact.get("exactQuote")
            if not non_empty_string(quote) or quote not in source.get("content", ""):
                errors.append(f"{fact_where}.exactQuote must occur exactly in its source content")
            disposition = fact.get("disposition")
            if disposition not in {"projected", "not_projected"}:
                errors.append(f"{fact_where}.disposition must be projected or not_projected")
            if disposition == "not_projected" and not non_empty_string(fact.get("reason")):
                errors.append(f"{fact_where} needs a reason when it is not projected")
            fact_assertion_ids = fact.get("assertionIds") if isinstance(fact.get("assertionIds"), list) else []
            covered_assertions.update(value for value in fact_assertion_ids if isinstance(value, str))
            fact_projection_ids = fact.get("projectionIds") if isinstance(fact.get("projectionIds"), list) else []
            covered_projection_refs.update(value for value in fact_projection_ids if isinstance(value, str))
            if data.get("fixtureFormatVersion") == "0.3":
                aliases = {source_id, source["id"]}
                for assertion_id in fact_assertion_ids:
                    assertion = assertion_by_id.get(assertion_id)
                    if assertion and not aliases.intersection(linked_ids(assertion, {"sourceDocumentId", "sourceDocumentIds", "sourceRecordId", "sourceRecordIds"})):
                        errors.append(f"{fact_where}: assertion {assertion_id} has no evidence from this source")
                for projection_ref in fact_projection_ids:
                    projection = projection_by_ref.get(projection_ref)
                    if projection is None:
                        continue  # Identity/episode records are checked by the ordinary reference checks.
                    if not aliases.intersection(linked_ids(projection, {"sourceDocumentId", "sourceDocumentIds", "sourceRecordId", "sourceRecordIds"})):
                        errors.append(f"{fact_where}: projection {projection_ref} has no evidence from this source")
                    if fact_assertion_ids and not set(fact_assertion_ids).intersection(linked_ids(projection, {"assertionId", "assertionIds", "reviewedAssertionIds"})):
                        errors.append(f"{fact_where}: projection {projection_ref} is not linked to this fact's assertions")
            for field, known_ids in (
                ("assertionIds", assertions),
                ("projectionIds", projection_refs),
                ("pathwayNodeIds", nodes),
            ):
                ids = fact.get(field)
                if not isinstance(ids, list):
                    errors.append(f"{fact_where}.{field} must be an array")
                    continue
                for reference in ids:
                    if reference not in known_ids and not (field == "projectionIds" and reference in projections):
                        errors.append(f"{fact_where}.{field} references unknown id {reference!r}")
            if disposition == "projected" and not fact.get("projectionIds") and not fact.get("pathwayNodeIds"):
                errors.append(f"{fact_where} is projected but has no projection or pathway node")

    if len(ledger_ids) != len(set(ledger_ids)):
        errors.append("coverage ledger has duplicate sourceRecordId entries")
    missing_sources = sorted(set(sources_by_id) - set(ledger_ids))
    if missing_sources:
        errors.append(f"coverage ledger omits source records: {', '.join(missing_sources)}")
    extra_sources = sorted(set(ledger_ids) - set(sources_by_id))
    if extra_sources:
        errors.append(f"coverage ledger has unknown source records: {', '.join(extra_sources)}")
    omitted_assertions = sorted(assertions - covered_assertions)
    if omitted_assertions:
        errors.append(f"coverage ledger omits candidate assertions: {', '.join(omitted_assertions)}")
    if data.get("fixtureFormatVersion") == "0.3":
        omitted_projections = sorted(set(projection_by_ref) - covered_projection_refs)
        if omitted_projections:
            errors.append(f"coverage ledger omits clinical projections: {', '.join(omitted_projections)}")
    return errors


def main(argv: list[str]) -> int:
    paths = [Path(arg).resolve() for arg in argv]
    if not paths:
        paths = sorted((ROOT / "data" / "synthetic").glob("case-*.json"))
    if not paths:
        print("ERROR: no case-*.json fixtures found under data/synthetic")
        return 1

    any_errors = False
    for path in paths:
        label = str(path)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"STRUCTURE FAIL {path}: {exc}")
            any_errors = True
            continue

        errors, warnings = validate_fixture(data, label)
        if isinstance(data, dict):
            errors.extend(validate_coverage_ledger(data, path))
        if errors:
            any_errors = True
            print(f"STRUCTURE FAIL {path} ({len(errors)} errors)")
            for message in errors:
                print(f"  ERROR {message}")
        else:
            print(f"STRUCTURE PASS {path}")
        for message in warnings:
            print(f"  BLOCKER {message}")
        issues = data.get("knownDataQualityIssues", []) if isinstance(data, dict) else []
        for issue in issues if isinstance(issues, list) else []:
            if isinstance(issue, dict) and issue.get("status") == "documented_not_error":
                explanation = issue.get("reason") or issue.get("resolutionRequired") or issue.get("type")
                print(f"  NOTE {issue.get('issueId', 'data-quality issue')}: {explanation}")
        if errors or warnings:
            print("  CASE ACCEPTANCE: BLOCKED; AI-reviewed draft. Structure checks do not establish completeness, realism or clinical validation.")
        else:
            print("  CASE ACCEPTANCE: NOT ESTABLISHED; structure checks alone do not establish case acceptance or qualified clinical review.")

    print("Exit code reports structural/reference errors only; it does not report clinical acceptance.")
    return 1 if any_errors else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
