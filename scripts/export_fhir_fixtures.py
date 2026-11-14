#!/usr/bin/env python3
"""Export event-scoped synthetic hospital inputs as FHIR R4 Bundles.

The project fixture remains the evaluation source of truth. This exporter emits
only the current event's source documents and evidenced clinical resources; it
never exports candidate assertions or expected pathway/review answers.
"""

from __future__ import annotations

import argparse
import base64
import copy
import hashlib
import json
import re
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
FIXTURE_DIR = ROOT / "data" / "synthetic"
OUTPUT_DIR = ROOT / "data" / "fhir-r4"
DATA_ORIGIN_SYSTEM = "https://visual-pathway.example.org/codes/data-origin"

# In format 0.3, content that can change the patient's understanding must have
# field-level evidence when a projection combines multiple source documents.
# Identity, internal review metadata and source-link containers are excluded.
CLINICAL_CONTENT_FIELDS = {
    "status", "clinicalStatus", "verificationStatus", "code", "category", "severity",
    "onsetDateTime", "onsetPeriod", "onsetString", "abatementDateTime", "recordedDate",
    "stage", "evidence", "note", "description", "title", "period", "activity",
    "medicationCodeableConcept", "medication", "medicationText", "medicationDecision",
    "dosageInstruction", "dosage", "dose", "route", "dispenseRequest", "statusReason",
    "priority", "intent", "authoredOn", "occurrenceDateTime", "occurrencePeriod",
    "effectiveDateTime", "effectivePeriod", "issued", "dateAsserted", "valueQuantity",
    "valueString", "valueBoolean", "valueInteger", "valueCodeableConcept", "component",
    "bodySite", "referenceRange", "dataAbsentReason", "method", "interpretation",
    "conclusion", "conclusionCode", "presentedForm", "type", "collection", "processing",
    "container", "condition", "performedDateTime", "performedPeriod", "performedString",
    "usedReference", "usedCode", "payload", "sent", "received", "sender", "recipient",
    "informationSource", "reportOrigin", "requesterRole", "performer", "start", "end",
    "serviceType", "appointmentType", "reasonCode", "comment", "created", "reportedTiming",
    "effectiveTimePrecision", "statementStatus", "request", "basedOn", "reasonReference",
    "supportingInfo", "specimen", "result", "derivedFrom", "hasMember", "parent",
}

FHIR_STATUSES = {
    "Appointment": {
        "proposed", "pending", "booked", "arrived", "fulfilled", "cancelled",
        "noshow", "entered-in-error", "checked-in", "waitlist",
    },
    "CarePlan": {"draft", "active", "on-hold", "revoked", "completed", "entered-in-error", "unknown"},
    "Condition": {"active", "recurrence", "relapse", "inactive", "remission", "resolved"},
    "DiagnosticReport": {
        "registered", "partial", "preliminary", "modified", "final", "amended",
        "corrected", "appended", "cancelled", "entered-in-error", "unknown",
    },
    "Encounter": {"planned", "in-progress", "onleave", "finished", "cancelled", "entered-in-error", "unknown"},
    "MedicationAdministration": {
        "in-progress", "not-done", "on-hold", "completed", "entered-in-error", "stopped", "unknown",
    },
    "MedicationRequest": {
        "active", "on-hold", "cancelled", "completed", "entered-in-error", "stopped", "draft", "unknown",
    },
    "MedicationStatement": {
        "active", "completed", "entered-in-error", "intended", "stopped", "on-hold", "unknown", "not-taken",
    },
    "Observation": {"registered", "preliminary", "final", "amended", "corrected", "cancelled", "entered-in-error", "unknown"},
    "Procedure": {
        "preparation", "in-progress", "not-done", "on-hold", "stopped", "completed", "entered-in-error", "unknown",
    },
    "ServiceRequest": {"draft", "active", "on-hold", "revoked", "completed", "entered-in-error", "unknown"},
    "Specimen": {"available", "unavailable", "unsatisfactory", "entered-in-error"},
    "Communication": {"preparation", "in-progress", "not-done", "on-hold", "stopped", "completed", "entered-in-error", "unknown"},
}


def read_fixture(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{path}: fixture root must be an object")
    return value


def ref(reference: str | None, display: str | None = None) -> dict[str, str] | None:
    if not isinstance(reference, str) or not reference:
        return {"display": display} if display else None
    result = {"reference": reference}
    if display:
        result["display"] = display
    return result


def codeable(value: Any) -> dict[str, Any] | None:
    if isinstance(value, str):
        return {"text": value}
    if not isinstance(value, dict):
        return None
    result: dict[str, Any] = {}
    if isinstance(value.get("text"), str):
        result["text"] = value["text"]
    codings = value.get("coding")
    if isinstance(codings, list):
        normalized_codings = [
            {
                key: coding[key]
                for key in ("system", "version", "code", "display", "userSelected")
                if key in coding
            }
            for coding in codings
            if isinstance(coding, dict)
        ]
        if normalized_codings:
            result["coding"] = normalized_codings
    return result or None


def meta() -> dict[str, Any]:
    return {
        "tag": [
            {
                "system": DATA_ORIGIN_SYSTEM,
                "code": "synthetic",
                "display": "Synthetic test data",
            }
        ]
    }


def parse_instant(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed


def date_only(value: Any) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def is_future(value: Any, as_of: datetime) -> bool:
    instant = parse_instant(value)
    if instant is not None:
        return instant > as_of
    calendar_date = date_only(value)
    return calendar_date is not None and calendar_date > as_of.date()


def patient_resource(patient: dict[str, Any], event: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {
        "resourceType": "Patient",
        "id": patient["id"],
        "meta": meta(),
    }
    for key in ("identifier", "name", "gender", "birthDate", "communication"):
        if key in patient:
            result[key] = patient[key]
    event_sources = set(event.get("sourceRecordIds", []))
    for assertion in event.get("candidateAssertions", []):
        if not isinstance(assertion, dict) or assertion.get("candidateResourceType") != "Patient":
            continue
        candidate_value = assertion.get("candidateValue")
        assertion_sources = set(assertion.get("sourceDocumentIds", []))
        if (
            isinstance(candidate_value, dict)
            and isinstance(candidate_value.get("deceasedDateTime"), str)
            and candidate_value.get("deceasedDateTime") == patient.get("deceasedDateTime")
            and assertion_sources.intersection(event_sources)
        ):
            result["deceasedDateTime"] = candidate_value["deceasedDateTime"]
            break
    return result


def location_resource(location: str) -> dict[str, Any]:
    safe_id = re.sub(r"[^A-Za-z0-9.-]+", "-", location.lower()).strip("-") or "unspecified"
    return {
        "resourceType": "Location",
        "id": f"loc-{safe_id[:48]}",
        "meta": meta(),
        "name": location,
        "status": "active",
    }


def encounter_resource(
    encounter: dict[str, Any], patient_id: str, as_of: datetime
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    class_codes = {
        "ambulatory": "AMB",
        "ambulatory_diagnostic": "AMB",
        "outpatient": "AMB",
        "emergency": "EMER",
        "inpatient": "IMP",
        "virtual": "VR",
        "telephone": "VR",
        "laboratory": "AMB",
    }
    encounter_class = str(encounter.get("class", "")).lower()
    if encounter_class not in class_codes:
        raise ValueError(f"unsupported Encounter.class {encounter.get('class')!r}")

    period_value = encounter.get("period") or {}
    start = encounter.get("start", period_value.get("start"))
    end = encounter.get("end", period_value.get("end"))
    end_at = parse_instant(end)
    end_date = date_only(end)
    explicit_status = encounter.get("status")
    end_is_future = is_future(end, as_of)
    if is_future(start, as_of):
        status = "planned"
    elif explicit_status in FHIR_STATUSES["Encounter"] and not end_is_future:
        status = explicit_status
    else:
        end_is_past_or_current = (
            end_at is not None and end_at <= as_of
        ) or (end_date is not None and end_date <= as_of.date())
        status = "finished" if end_is_past_or_current else "in-progress"
    completed = status == "finished"
    period = {"start": start} if isinstance(start, str) else {}
    if completed and isinstance(end, str):
        period["end"] = end
    location = encounter.get("location")
    resource: dict[str, Any] = {
        "resourceType": "Encounter",
        "id": encounter["id"],
        "meta": meta(),
        "status": status,
        "class": {
            "system": "http://terminology.hl7.org/CodeSystem/v3-ActCode",
            "code": class_codes[encounter_class],
            "display": encounter_class.capitalize(),
        },
        "subject": {"reference": f"Patient/{patient_id}"},
        "type": (
            [normalized for value in encounter["type"] if (normalized := codeable(value))]
            if isinstance(encounter.get("type"), list)
            else [codeable(encounter.get("type", "Encounter"))]
        ),
    }
    if period:
        resource["period"] = period
    location_entry = None
    if isinstance(location, str) and location.strip():
        loc = location_resource(location)
        resource["location"] = [
            {
                "location": {"reference": f"Location/{loc['id']}", "display": location},
                "status": "completed" if completed else "active",
            }
        ]
        location_entry = loc
    return resource, location_entry


def document_reference(
    source: dict[str, Any], patient_id: str, known_encounter_ids: set[str]
) -> dict[str, Any]:
    attachment: dict[str, Any] = {
        "contentType": "text/plain",
        "language": "en",
        "data": base64.b64encode(source["content"].encode("utf-8")).decode("ascii"),
    }
    title = source.get("title") or source.get("documentType")
    if isinstance(title, str):
        attachment["title"] = title
    authored_at = source.get("authoredAt")
    if isinstance(authored_at, str):
        attachment["creation"] = authored_at

    resource: dict[str, Any] = {
        "resourceType": "DocumentReference",
        "id": source["id"],
        "meta": meta(),
        "identifier": [
            {
                "system": "https://visual-pathway.example.org/identifiers/source-record",
                "value": source["sourceRecordId"],
            }
        ],
        "status": "current",
        "type": {"text": source.get("documentType", "Clinical document")},
        "subject": {"reference": f"Patient/{patient_id}"},
        "date": authored_at,
        "description": source.get("organizationContext") or source.get("authorRole"),
        "content": [{"attachment": attachment}],
    }
    encounter_id = source.get("encounterId")
    if isinstance(encounter_id, str) and encounter_id in known_encounter_ids:
        resource["context"] = {"encounter": [{"reference": f"Encounter/{encounter_id}"}]}
    author_role = source.get("authorRole")
    if isinstance(author_role, str):
        resource["author"] = [{"display": author_role}]
    return {key: value for key, value in resource.items() if value is not None}


def evidence_ids(value: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(value, dict):
        for key in ("sourceRecordId", "sourceDocumentId"):
            item = value.get(key)
            if isinstance(item, str):
                found.add(item)
        for key in ("sourceRecordIds", "sourceDocumentIds"):
            items = value.get(key)
            if isinstance(items, list):
                found.update(item for item in items if isinstance(item, str))
        field_sources = value.get("fieldSources")
        if isinstance(field_sources, dict):
            for items in field_sources.values():
                if isinstance(items, list):
                    found.update(item for item in items if isinstance(item, str))
        for child in value.values():
            found.update(evidence_ids(child))
    elif isinstance(value, list):
        for child in value:
            found.update(evidence_ids(child))
    return found


def pointer_parts(pointer: str) -> list[str]:
    if not isinstance(pointer, str) or not pointer.startswith("/"):
        raise ValueError(f"field evidence pointer must start with '/': {pointer!r}")
    return [part.replace("~1", "/").replace("~0", "~") for part in pointer[1:].split("/")]


def pointer_value(value: Any, pointer: str) -> Any:
    current = value
    for part in pointer_parts(pointer):
        try:
            current = current[int(part)] if isinstance(current, list) else current[part]
        except (KeyError, IndexError, TypeError, ValueError):
            return None
    return current


def set_pointer(value: dict[str, Any], pointer: str, replacement: Any, *, remove: bool = False) -> None:
    parts = pointer_parts(pointer)
    current: Any = value
    for index, part in enumerate(parts[:-1]):
        if isinstance(current, list):
            if not part.isdigit():
                raise ValueError(f"field evidence pointer has an invalid list index: {pointer!r}")
            item_index = int(part)
            if item_index >= len(current):
                if remove:
                    return
                current.extend([None] * (item_index + 1 - len(current)))
            if current[item_index] is None:
                if remove:
                    return
                current[item_index] = [] if parts[index + 1].isdigit() else {}
            current = current[item_index]
        elif isinstance(current, dict):
            if part not in current or current[part] is None:
                if remove:
                    return
                current[part] = [] if parts[index + 1].isdigit() else {}
            current = current[part]
        else:
            if remove:
                return
            raise ValueError(f"field evidence pointer cannot traverse a scalar value: {pointer!r}")
    last = parts[-1]
    if isinstance(current, list):
        if not last.isdigit():
            raise ValueError(f"field evidence pointer has an invalid list index: {pointer!r}")
        item_index = int(last)
        if item_index >= len(current):
            if remove:
                return
            current.extend([None] * (item_index + 1 - len(current)))
        if remove:
            current[item_index] = None  # Pruned after all pointers are handled.
        else:
            current[item_index] = copy.deepcopy(replacement)
    elif isinstance(current, dict):
        if remove:
            current.pop(last, None)
        else:
            current[last] = copy.deepcopy(replacement)
    elif not remove:
        raise ValueError(f"field evidence pointer cannot replace a child of a scalar value: {pointer!r}")


def prune_empty(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: cleaned for key, child in value.items() if (cleaned := prune_empty(child)) not in (None, {}, [])}
    if isinstance(value, list):
        return [cleaned for child in value if (cleaned := prune_empty(child)) not in (None, {}, [])]
    return value


def projection_as_of(
    projection: dict[str, Any], as_of: datetime, available_source_ids: set[str],
    *, strict_field_sources: bool = False, source_aliases: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Use only changes whose clinical time and supporting source are available.

    A history is the fixture's explicit record of a change, not a rule inferred
    from the final state. Missing earlier state is an export error.
    """
    result = copy.deepcopy(projection)
    used_source_ids: set[str] = set()
    history_fields: set[str] = set()
    for history_field, field in (
        ("clinicalStatusHistory", "clinicalStatus"),
        ("verificationHistory", "verificationStatus"),
        ("codeHistory", "code"),
        ("statusHistory", "status"),
    ):
        history = projection.get(history_field)
        if not isinstance(history, list):
            continue
        history_fields.add(field)
        eligible = []
        for item in history:
            if not isinstance(item, dict):
                continue
            effective_at = parse_instant(item.get("effectiveAt"))
            sources = evidence_ids(item)
            if effective_at is not None and effective_at <= as_of and sources and sources <= available_source_ids:
                eligible.append(item)
        if not eligible:
            raise ValueError(f"{projection.get('id')}: {history_field} has no evidenced state available at {as_of.isoformat()}")
        latest = max(eligible, key=lambda item: parse_instant(item["effectiveAt"]))
        used_source_ids.update(evidence_ids(latest))
        result[field] = latest.get("code" if field == "code" else "status")
        if field == "verificationStatus" and result[field] == "confirmed_in_supplied_record":
            result[field] = "confirmed"
        result.pop(history_field, None)

    field_sources = projection.get("fieldSources", {})
    field_history = projection.get("fieldHistory", {})
    if not isinstance(field_sources, dict) or not isinstance(field_history, dict):
        raise ValueError(f"{projection.get('id')}: fieldSources and fieldHistory must be objects")
    all_sources = evidence_ids(projection)
    # A fixture can name a source by either alias. Callers include both aliases
    # in available_source_ids; count distinct base documents separately below.
    source_documents = {(source_aliases or {}).get(source_id, source_id) for source_id in all_sources}
    multiple_sources = len(source_documents) > 1
    if strict_field_sources and multiple_sources:
        for field in CLINICAL_CONTENT_FIELDS & projection.keys():
            if field in history_fields:
                continue
            root_pointer = f"/{field}"
            def leaf_pointers(value: Any, pointer: str) -> list[str]:
                if isinstance(value, dict) and value:
                    return [leaf for key, child in value.items() if not key.endswith("History") for leaf in leaf_pointers(child, pointer + "/" + key.replace("~", "~0").replace("/", "~1"))]
                if isinstance(value, list) and value:
                    return [leaf for index, child in enumerate(value) for leaf in leaf_pointers(child, pointer + f"/{index}")]
                return [pointer]
            for leaf in leaf_pointers(projection[field], root_pointer):
                mapped = any(leaf == pointer or leaf.startswith(pointer + "/") for pointer in (*field_sources, *field_history))
                if not mapped:
                    raise ValueError(f"{projection.get('id')}: multi-source clinical field {leaf} needs fieldSources or fieldHistory")

    # First remove fields whose evidence has not actually been delivered. Delay
    # source collection until all parent removals have also been applied.
    available_field_sources: dict[str, list[str]] = {}
    for pointer, source_ids in sorted(field_sources.items(), key=lambda item: item[0].count("/"), reverse=True):
        if not isinstance(source_ids, list) or not source_ids or not all(isinstance(item, str) for item in source_ids):
            raise ValueError(f"{projection.get('id')}: fieldSources[{pointer!r}] needs a non-empty source-id array")
        if set(source_ids) <= available_source_ids:
            available_field_sources[pointer] = source_ids
        else:
            set_pointer(result, pointer, None, remove=True)

    # Histories replace static final values even when no earlier value exists.
    # An optional field can disappear; a required field will fail conversion.
    for pointer, history in field_history.items():
        if not isinstance(history, list) or not history:
            raise ValueError(f"{projection.get('id')}: fieldHistory[{pointer!r}] needs a non-empty history array")
        eligible = []
        for item in history:
            if not isinstance(item, dict) or "value" not in item:
                raise ValueError(f"{projection.get('id')}: fieldHistory[{pointer!r}] entries need value and evidenced effectiveAt")
            effective_at = parse_instant(item.get("effectiveAt"))
            sources = evidence_ids(item)
            if effective_at is None or not sources:
                raise ValueError(f"{projection.get('id')}: fieldHistory[{pointer!r}] entries need valid effectiveAt and supporting source IDs")
            if effective_at <= as_of and sources <= available_source_ids:
                eligible.append(item)
        if eligible:
            latest = max(eligible, key=lambda item: parse_instant(item["effectiveAt"]))
            set_pointer(result, pointer, latest["value"])
            used_source_ids.update(evidence_ids(latest))
        else:
            set_pointer(result, pointer, None, remove=True)

    # A care plan's eventual end belongs to its completion record, not to the
    # initial plan. Future appointments and requested dates remain legitimate.
    if result.get("resourceType") == "CarePlan":
        period = result.get("period")
        if isinstance(period, dict) and is_future(period.get("end"), as_of):
            period.pop("end", None)
        for activity in result.get("activity", []):
            detail = activity.get("detail") if isinstance(activity, dict) else None
            if isinstance(detail, dict) and isinstance(detail.get("statusHistory"), list):
                snapshot = projection_as_of({"id": projection.get("id"), **detail}, as_of, available_source_ids)
                used_source_ids.update(snapshot.pop("_snapshotSourceIds", []))
                activity["detail"] = snapshot
                activity["detail"].pop("id", None)
    for pointer, source_ids in available_field_sources.items():
        overwritten = any(pointer == history_pointer or pointer.startswith(history_pointer + "/") for history_pointer in field_history)
        if not overwritten and pointer_value(result, pointer) is not None:
            used_source_ids.update(source_ids)
    # In legacy fixtures, field ownership was not recorded. Preserve compatible
    # behavior while excluding every not-yet-delivered source from provenance.
    if not strict_field_sources or not multiple_sources:
        used_source_ids.update(all_sources & available_source_ids)
    result.pop("fieldSources", None)
    result.pop("fieldHistory", None)
    result["_snapshotSourceIds"] = sorted(used_source_ids)
    return prune_empty(result)


def reference_value(value: Any) -> dict[str, Any] | None:
    if isinstance(value, str):
        return ref(value)
    if isinstance(value, dict):
        return {key: value[key] for key in ("reference", "type", "identifier", "display") if key in value} or None
    return None


def reference_list(value: Any) -> list[dict[str, Any]]:
    values = value if isinstance(value, list) else [value]
    return [normalized for item in values if (normalized := reference_value(item))]


def medication_codeable(projection: dict[str, Any], medication_requests: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    medication = projection.get("medicationCodeableConcept") or projection.get("medication")
    if medication:
        return codeable(medication)
    medication_text = projection.get("medicationText")
    if isinstance(medication_text, str):
        return {"text": medication_text}
    request_ref = projection.get("medicationRequest")
    if isinstance(request_ref, str):
        request = medication_requests.get(request_ref.split("/", 1)[-1])
        if request:
            return codeable(request.get("medicationCodeableConcept"))
    return None


def dosage(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    if any(key in value for key in ("text", "timing", "doseAndRate")):
        return {
            key: copy.deepcopy(value[key])
            for key in ("sequence", "text", "additionalInstruction", "patientInstruction", "timing", "asNeededBoolean", "asNeededCodeableConcept", "site", "route", "method", "doseAndRate", "maxDosePerPeriod", "maxDosePerAdministration", "maxDosePerLifetime")
            if key in value
        }
    result: dict[str, Any] = {}
    dose = value.get("dose")
    route = value.get("route")
    frequency = value.get("frequency")
    if isinstance(dose, dict) and "value" in dose:
        quantity = {key: dose[key] for key in ("value", "unit", "system", "code") if key in dose}
        result["doseAndRate"] = [{"doseQuantity": quantity}]
    if isinstance(route, str):
        result["route"] = {"text": route}
    if isinstance(frequency, str):
        result["timing"] = {"code": {"text": frequency}}
    readable = [
        " ".join(str(dose[key]) for key in ("value", "unit") if key in dose)
        if isinstance(dose, dict)
        else None,
        route,
        frequency,
    ]
    sentence = " ".join(part for part in readable if part)
    if sentence:
        result["text"] = sentence
    return result or None


def convert_projection(
    projection: dict[str, Any],
    patient_id: str,
    medication_requests: dict[str, dict[str, Any]],
    known_encounter_ids: set[str],
) -> dict[str, Any] | None:
    resource_type = projection.get("resourceType")
    resource_id = projection.get("id")
    if not isinstance(resource_type, str) or not isinstance(resource_id, str):
        return None

    result: dict[str, Any] = {"resourceType": resource_type, "id": resource_id, "meta": meta()}
    simple_fields = {
        "ServiceRequest": ("status", "intent", "authoredOn", "occurrenceDateTime", "priority", "requisition"),
        "Observation": ("status", "category", "effectiveDateTime", "effectivePeriod", "issued", "valueQuantity", "valueString", "valueBoolean", "valueInteger", "valueCodeableConcept", "interpretation", "note", "component", "bodySite", "referenceRange", "dataAbsentReason", "method"),
        "DiagnosticReport": ("status", "effectiveDateTime", "effectivePeriod", "issued", "conclusion", "conclusionCode", "presentedForm"),
        "MedicationRequest": ("status", "intent", "authoredOn", "priority", "doNotPerform", "reportedBoolean", "dispenseRequest", "substitution", "statusReason", "note"),
        "MedicationAdministration": ("status", "effectiveDateTime", "effectivePeriod", "request", "dosage", "note"),
        "MedicationStatement": ("status", "effectiveDateTime", "effectivePeriod", "dateAsserted", "dosage", "note"),
        "Procedure": ("status", "performedDateTime", "performedPeriod", "performedString", "usedReference", "usedCode"),
        "CarePlan": ("status", "intent", "title", "description", "period", "created", "activity", "basedOn", "addresses", "instantiatesCanonical", "instantiatesUri", "note"),
        "Condition": ("clinicalStatus", "verificationStatus", "category", "severity", "onsetDateTime", "onsetPeriod", "onsetString", "abatementDateTime", "recordedDate", "stage", "evidence", "note"),
        "Appointment": ("status", "serviceType", "appointmentType", "reasonCode", "priority", "description", "start", "end", "created", "comment", "participant"),
        "Specimen": ("identifier", "accessionIdentifier", "status", "type", "receivedTime", "collection", "processing", "container", "condition", "note"),
        "Communication": ("status", "statusReason", "category", "priority", "medium", "sent", "received", "payload", "note"),
        "AllergyIntolerance": ("identifier", "clinicalStatus", "verificationStatus", "type", "category", "criticality", "onsetDateTime", "recordedDate", "lastOccurrence", "reaction", "note"),
    }
    if resource_type not in simple_fields:
        raise ValueError(f"{resource_id}: unsupported clinical projection type {resource_type!r}; retain the source document and define an explicit FHIR mapping")

    for key in simple_fields[resource_type]:
        if key in projection:
            result[key] = projection[key]

    code_value = projection.get("code")
    if code_value:
        normalized = codeable(code_value)
        if normalized:
            if resource_type in {"Condition", "ServiceRequest", "Observation", "DiagnosticReport", "Procedure", "AllergyIntolerance"}:
                result["code"] = normalized
            elif resource_type in {"CarePlan", "Appointment"} and "description" not in result:
                result["description"] = normalized.get("text", "Recorded clinical information")
            elif normalized.get("text") and resource_type != "Appointment":
                # Some application projections use `code.text` for narrative
                # facts. R4 resources without a code field retain that text as
                # an annotation rather than an invalid extra field.
                result.setdefault("note", []).append({"text": normalized["text"]})

    if resource_type in {"MedicationRequest", "MedicationAdministration", "MedicationStatement"}:
        medication = medication_codeable(projection, medication_requests)
        if medication:
            result["medicationCodeableConcept"] = medication
        else:
            raise ValueError(f"{resource_id}: medication projection has no medication identity; cannot export it as {resource_type}")
        if "dosageInstruction" in projection:
            instructions = projection["dosageInstruction"]
            if isinstance(instructions, list):
                normalized_instructions = copy.deepcopy(instructions)
            else:
                normalized_dosage = dosage(instructions)
                normalized_instructions = [normalized_dosage] if normalized_dosage else []
            if normalized_instructions and resource_type == "MedicationRequest":
                result["dosageInstruction"] = normalized_instructions
            elif normalized_instructions and resource_type == "MedicationStatement":
                result["dosage"] = normalized_instructions
            elif normalized_instructions:
                if len(normalized_instructions) != 1:
                    raise ValueError(f"{resource_id}: an administration must identify its actual dose, not multiple prescription instructions")
                instruction = normalized_instructions[0]
                administration_dosage = {
                    key: instruction[key] for key in ("text", "site", "route", "method") if key in instruction
                }
                dose_and_rate = instruction.get("doseAndRate", [])
                if len(dose_and_rate) > 1:
                    raise ValueError(f"{resource_id}: an administration has more than one dose/rate instruction")
                if dose_and_rate:
                    for source_key, target_key in (("doseQuantity", "dose"), ("rateQuantity", "rateQuantity"), ("rateRatio", "rateRatio")):
                        if source_key in dose_and_rate[0]:
                            administration_dosage[target_key] = dose_and_rate[0][source_key]
                if administration_dosage:
                    result["dosage"] = administration_dosage
        if "medicationRequest" in projection and resource_type == "MedicationAdministration":
            result["request"] = ref(projection["medicationRequest"])

    for key in ("subject", "encounter", "context", "patient", "specimen", "informationSource", "reportOrigin", "sender"):
        value = projection.get(key)
        normalized = reference_value(value)
        if normalized:
            if key == "encounter" and normalized.get("reference", "").split("/", 1)[-1] not in known_encounter_ids:
                continue
            if resource_type == "Appointment" and key == "subject":
                continue  # The patient is an Appointment participant in R4.
            if resource_type == "Specimen" and key == "encounter":
                # R4 Specimen has no encounter. Its request points to the
                # ServiceRequest that carries this clinical context.
                continue
            if key == "encounter" and resource_type == "Appointment":
                result.setdefault("supportingInformation", []).append(normalized)
            else:
                target_key = "context" if key == "encounter" and resource_type in {"MedicationStatement", "MedicationAdministration"} else key
                result[target_key] = normalized
    list_reference_fields = {
        "Observation": ("basedOn", "derivedFrom", "hasMember"),
        "DiagnosticReport": ("basedOn", "result", "specimen"),
        "ServiceRequest": ("basedOn", "reasonReference", "supportingInfo", "specimen"),
        "Specimen": ("request", "parent"),
        "Communication": ("basedOn", "partOf", "recipient", "about", "reasonReference", "inResponseTo"),
        "CarePlan": ("basedOn", "addresses", "supportingInfo"),
        "Appointment": ("supportingInformation", "basedOn", "reasonReference"),
    }
    for key in list_reference_fields.get(resource_type, ()):
        if key in projection:
            result[key] = reference_list(projection[key])

    if resource_type == "Condition":
        if projection.get("patientId") and "subject" not in result:
            result["subject"] = ref(f"Patient/{projection['patientId']}")
        for field_name, system, valid_codes in (
            ("clinicalStatus", "http://terminology.hl7.org/CodeSystem/condition-clinical", FHIR_STATUSES["Condition"]),
            ("verificationStatus", "http://terminology.hl7.org/CodeSystem/condition-ver-status", {"unconfirmed", "provisional", "differential", "confirmed", "refuted", "entered-in-error"}),
        ):
            code_value = projection.get(field_name)
            if isinstance(code_value, str):
                if code_value not in valid_codes:
                    raise ValueError(f"{resource_id}: invalid {field_name} {code_value!r}")
                result[field_name] = {"coding": [{"system": system, "code": code_value}]}

    if resource_type == "Appointment":
        result.setdefault("participant", [
            {
                "actor": {"reference": f"Patient/{patient_id}"},
                "status": "accepted" if projection.get("status") in {"arrived", "fulfilled", "checked-in"} else "needs-action",
            }
        ])

    if resource_type == "ServiceRequest":
        role = projection.get("requesterRole")
        if isinstance(role, str):
            result["requester"] = {"display": role}
        performer = projection.get("performer")
        if isinstance(performer, str):
            result["performerType"] = {"text": performer}

    if resource_type == "MedicationRequest":
        role = projection.get("requesterRole")
        if isinstance(role, str):
            result["requester"] = {"display": role}

    if resource_type == "CarePlan" and isinstance(projection.get("medicationDecision"), dict):
        for name, decision in projection["medicationDecision"].items():
            if isinstance(decision, str):
                result.setdefault("note", []).append({"text": f"{name}: {decision}"})

    if resource_type == "MedicationAdministration":
        if "dose" in projection or "route" in projection:
            dose_value = projection.get("dose")
            route_value = projection.get("route")
            result.setdefault("dosage", {}).update({
                key: val
                for key, val in (
                    ("dose", dose_value),
                    ("route", {"text": route_value} if isinstance(route_value, str) else None),
                )
                if val is not None
            })

    if resource_type == "MedicationStatement":
        source = projection.get("informationSource")
        if isinstance(source, str):
            result["informationSource"] = ref(source if "/" in source else None, source)
        timing = projection.get("reportedTiming")
        if isinstance(timing, str):
            result.setdefault("note", []).append({"text": timing})
        precision = projection.get("effectiveTimePrecision")
        if isinstance(precision, str):
            result.setdefault("note", []).append({"text": precision})
        # R4 represents a patient-reported period of not taking medicine with this status.
        if projection.get("statementStatus") == "patient_reported_not_taking":
            result["status"] = "not-taken"

    if resource_type == "Observation" and projection.get("effectiveTimePrecision"):
        note = {"text": projection["effectiveTimePrecision"]}
        result.setdefault("note", []).append(note)

    if resource_type == "Observation":
        if "bodySite" in result:
            result["bodySite"] = codeable(result["bodySite"])
        for component in result.get("component", []):
            if isinstance(component, dict) and "code" in component:
                component["code"] = codeable(component["code"])

    if resource_type == "Procedure" and "performedPeriod" in projection:
        result["performedPeriod"] = projection["performedPeriod"]

    for key, required in (
        ("status", resource_type in FHIR_STATUSES and resource_type != "Condition"),
        ("clinicalStatus", resource_type == "Condition"),
        ("code", resource_type in {"ServiceRequest", "Observation", "DiagnosticReport"}),
        ("subject", resource_type in {"Condition", "Observation", "DiagnosticReport", "ServiceRequest", "MedicationRequest", "MedicationAdministration", "MedicationStatement", "Procedure", "CarePlan"}),
        ("intent", resource_type in {"CarePlan", "ServiceRequest", "MedicationRequest"}),
        ("patient", resource_type == "AllergyIntolerance"),
    ):
        if required and key not in result:
            raise ValueError(f"{resource_id}: missing FHIR R4 required field {key}")

    if resource_type == "MedicationAdministration" and not any(key in result for key in ("effectiveDateTime", "effectivePeriod")):
        raise ValueError(f"{resource_id}: missing FHIR R4 required field effectiveDateTime or effectivePeriod")

    if resource_type in FHIR_STATUSES:
        status_key = "clinicalStatus" if resource_type == "Condition" else "status"
        status_value = result.get(status_key)
        if resource_type == "Condition" and isinstance(status_value, dict):
            coding = status_value.get("coding", [])
            status_value = coding[0].get("code") if coding else None
        if status_value not in FHIR_STATUSES[resource_type]:
            raise ValueError(f"{resource_id}: invalid {resource_type}.{status_key} {status_value!r}")
    return result


def provenance_resource(
    target: dict[str, Any], source_document_ids: list[str], received_at: str, provenance_id: str
) -> dict[str, Any]:
    return {
        "resourceType": "Provenance",
        "id": provenance_id,
        "meta": meta(),
        "target": [{"reference": f"{target['resourceType']}/{target['id']}"}],
        "recorded": received_at,
        "agent": [
            {
                "who": {"display": "Hospital information system"},
                "type": {
                    "coding": [
                        {
                            "system": "http://terminology.hl7.org/CodeSystem/provenance-participant-type",
                            "code": "assembler",
                        }
                    ]
                },
            }
        ],
        "entity": [
            {
                "role": "source",
                "what": {"reference": f"DocumentReference/{source_id}"},
            }
            for source_id in source_document_ids
        ],
    }


def provenance_id(event_id: str, resource: dict[str, Any]) -> str:
    identity = f"{event_id}/{resource['resourceType']}/{resource['id']}"
    # R4 ids are limited to 64 characters. The event is part of the digest so
    # later updates cannot overwrite the evidence trail of an earlier event.
    return "provenance-" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:48]


def check_actual_times(resource: dict[str, Any], as_of: datetime) -> None:
    """Reject future completed care/results; planned orders may name future dates."""
    fields = {
        "Patient": ("deceasedDateTime",),
        "Condition": ("recordedDate", "abatementDateTime"),
        "Observation": ("effectiveDateTime", "effectivePeriod", "issued"),
        "DiagnosticReport": ("effectiveDateTime", "effectivePeriod", "issued"),
        "MedicationRequest": ("authoredOn",),
        "MedicationAdministration": ("effectiveDateTime", "effectivePeriod"),
        "MedicationStatement": ("effectiveDateTime", "effectivePeriod", "dateAsserted"),
        "Procedure": ("performedDateTime", "performedPeriod"),
        "Communication": ("sent", "received"),
        "Specimen": ("receivedTime",),
    }
    for field in fields.get(resource["resourceType"], ()):
        value = resource.get(field)
        values = value.values() if isinstance(value, dict) else [value]
        if any(is_future(item, as_of) for item in values):
            raise ValueError(f"{resource['id']}: {field} contains future actual clinical information")
    if resource["resourceType"] == "Specimen":
        for field in ("collectedDateTime", "collectedPeriod"):
            value = (resource.get("collection") or {}).get(field)
            values = value.values() if isinstance(value, dict) else [value]
            if any(is_future(item, as_of) for item in values):
                raise ValueError(f"{resource['id']}: collection.{field} contains future actual clinical information")


def resource_references(value: Any) -> list[str]:
    if isinstance(value, dict):
        own = [value["reference"]] if isinstance(value.get("reference"), str) else []
        return own + [reference for child in value.values() for reference in resource_references(child)]
    if isinstance(value, list):
        return [reference for child in value for reference in resource_references(child)]
    return []


def projection_anchor_ids(projection: dict[str, Any]) -> set[str]:
    """Field dependencies alone cannot establish that a clinical record exists.

    For example, an adherence statement may reuse an earlier prescription's
    medication name, but it does not exist before the adherence is reported.
    """
    return evidence_ids({key: value for key, value in projection.items() if key not in {"fieldSources", "fieldHistory"}})


def check_reference_targets(resources: list[dict[str, Any]], delivered_resource_ids: set[str], event_id: str) -> None:
    """A relative local reference must resolve in the actual delivered prefix."""
    current_ids = {f"{resource['resourceType']}/{resource['id']}" for resource in resources}
    available_ids = current_ids | delivered_resource_ids
    for resource in resources:
        contained_ids = {item["id"] for item in resource.get("contained", []) if isinstance(item, dict) and "id" in item}
        for reference in resource_references(resource):
            if reference.startswith(("https://", "http://", "urn:")):
                continue
            if reference.startswith("#") and reference[1:] in contained_ids:
                continue
            if reference not in available_ids:
                raise ValueError(f"{event_id}: {resource['resourceType']}/{resource['id']} has an unresolved or future local reference {reference!r}")


def build_event_bundle(
    fixture: dict[str, Any], event: dict[str, Any], *, _validate_delivery_references: bool = True,
) -> dict[str, Any]:
    patient = fixture["patient"]
    patient_id = patient["id"]
    received_at = parse_instant(event.get("receivedAt"))
    if received_at is None:
        raise ValueError(f"{event.get('eventId', '<unknown>')}: receivedAt must include a valid UTC offset")
    source_by_id = {source["id"]: source for source in fixture.get("sourceRecords", [])}
    linked_sources: list[dict[str, Any]] = []
    for source_id in event.get("sourceRecordIds", []):
        if source_id not in source_by_id:
            raise ValueError(f"{event['eventId']}: missing source record {source_id!r}")
        source = source_by_id[source_id]
        if is_future(source.get("receivedAt"), received_at) or is_future(source.get("authoredAt"), received_at):
            raise ValueError(f"{event['eventId']}: source {source_id!r} is not yet available")
        linked_sources.append(source)

    # Source timestamps describe the source system. They do not prove that this
    # generator has received a document. Only the delivered event prefix does.
    delivered_ids = set(event.get("sourceRecordIds", []))
    fixture_events = fixture.get("inputEvents", [])
    if fixture_events:
        event_indices = [index for index, item in enumerate(fixture_events) if isinstance(item, dict) and item.get("eventId") == event.get("eventId")]
        if len(event_indices) != 1:
            raise ValueError(f"{event.get('eventId')}: event must occur exactly once in the fixture delivery sequence")
        for prior in fixture_events[:event_indices[0]]:
            prior_received = parse_instant(prior.get("receivedAt"))
            if prior_received is None or prior_received > received_at:
                raise ValueError(f"{event['eventId']}: delivery sequence includes an invalid or later prior event")
            delivered_ids.update(prior.get("sourceRecordIds", []))
    available_source_ids: set[str] = set()
    available_sources: list[dict[str, Any]] = []
    source_alias_to_id = {alias: source["id"] for source in source_by_id.values() for alias in (source["id"], source["sourceRecordId"])}
    for source_id in sorted(delivered_ids):
        if source_id not in source_by_id:
            raise ValueError(f"{event['eventId']}: delivered source {source_id!r} does not exist")
        source = source_by_id[source_id]
        for field in ("receivedAt", "authoredAt"):
            if field in source and parse_instant(source[field]) is None:
                raise ValueError(f"{event['eventId']}: source {source_id!r} has invalid {field}")
            if is_future(source.get(field), received_at):
                raise ValueError(f"{event['eventId']}: delivered source {source_id!r} has future {field}")
        available_sources.append(source)
        available_source_ids.update((source["id"], source["sourceRecordId"]))

    event_source_ids: set[str] = set()
    for source in linked_sources:
        event_source_ids.add(source["id"])
        event_source_ids.add(source["sourceRecordId"])

    entries: list[dict[str, Any]] = [patient_resource(patient, event)]
    strict_field_sources = fixture.get("fixtureFormatVersion") == "0.3"
    encounter_by_id = {encounter["id"]: encounter for encounter in fixture.get("encounters", [])}
    event_encounter_ids = {
        source.get("encounterId") for source in linked_sources if isinstance(source.get("encounterId"), str)
    }

    known_encounter_ids: set[str] = {
        source["encounterId"]
        for source in available_sources
        if isinstance(source.get("encounterId"), str)
        and source["encounterId"] in encounter_by_id
        and not is_future(
            encounter_by_id[source["encounterId"]].get("start", (encounter_by_id[source["encounterId"]].get("period") or {}).get("start")), received_at
        )
    }
    for encounter_id in sorted(event_encounter_ids):
        encounter = encounter_by_id.get(encounter_id)
        if encounter is None:
            raise ValueError(f"{event['eventId']}: missing encounter {encounter_id!r}")
        if is_future(encounter.get("start", (encounter.get("period") or {}).get("start")), received_at):
            continue
        snapshot = projection_as_of(encounter, received_at, available_source_ids, strict_field_sources=strict_field_sources, source_aliases=source_alias_to_id)
        snapshot_document_ids = sorted({source_alias_to_id[alias] for alias in snapshot.pop("_snapshotSourceIds", []) if alias in source_alias_to_id})
        resource, location = encounter_resource(snapshot, patient_id, received_at)
        entries.append(resource)
        if snapshot_document_ids:
            entries.append(provenance_resource(resource, snapshot_document_ids, event["receivedAt"], provenance_id(event["eventId"], resource)))
        known_encounter_ids.add(encounter_id)
        if location:
            entries.append(location)

    document_ids: set[str] = set()
    for source in linked_sources:
        document_ids.add(source["id"])
        entries.append(document_reference(source, patient_id, known_encounter_ids))

    projections = fixture.get("demoReviewedClinicalProjections", [])
    medication_requests = {
        projection["id"]: projection_as_of(projection, received_at, available_source_ids, strict_field_sources=strict_field_sources, source_aliases=source_alias_to_id)
        for projection in projections
        if isinstance(projection, dict)
        and projection.get("resourceType") == "MedicationRequest"
        and isinstance(projection.get("id"), str)
        and evidence_ids(projection)
        and bool(projection_anchor_ids(projection) & available_source_ids)
        and not is_future(projection.get("authoredOn"), received_at)
    }
    for projection in projections:
        if not isinstance(projection, dict):
            continue
        matched_ids = evidence_ids(projection)
        for key in ("sourceRecordId", "sourceDocumentId"):
            value = projection.get(key)
            if isinstance(value, str):
                matched_ids.add(value)
        matched_documents = sorted(
            {
                source_alias_to_id[source_alias]
                for source_alias in matched_ids & event_source_ids
                if source_alias in source_alias_to_id
            }
            & document_ids
        )
        # A projection is included only when its evidence belongs to this event.
        if not matched_documents:
            continue
        if not projection_anchor_ids(projection) & available_source_ids:
            continue
        if projection.get("resourceType") == "Patient":
            # Patient identity/demographics are already in this bundle. Clinical
            # background that does not map to R4 Patient stays in its source.
            entries.append(provenance_resource(entries[0], matched_documents, event["receivedAt"], provenance_id(event["eventId"], entries[0])))
            continue
        snapshot = projection_as_of(projection, received_at, available_source_ids, strict_field_sources=strict_field_sources, source_aliases=source_alias_to_id)
        snapshot_document_ids = sorted({source_alias_to_id[alias] for alias in snapshot.pop("_snapshotSourceIds", []) if alias in source_alias_to_id})
        if not snapshot_document_ids:
            raise ValueError(f"{projection.get('id')}: snapshot has no delivered supporting source")
        if snapshot.get("resourceType") == "Encounter":
            resource, location = encounter_resource(snapshot, patient_id, received_at)
            if location:
                entries.append(location)
        else:
            resource = convert_projection(snapshot, patient_id, medication_requests, known_encounter_ids)
        if resource is None:
            raise ValueError(f"{projection.get('id')}: clinical projection could not be exported")
        entries.append(resource)
        entries.append(
            provenance_resource(resource, snapshot_document_ids, event["receivedAt"], provenance_id(event["eventId"], resource))
        )

    bundle = {
        "resourceType": "Bundle",
        "id": f"bundle-{event['eventId']}",
        "meta": {"tag": meta()["tag"]},
        "identifier": {
            "system": "https://visual-pathway.example.org/identifiers/hospital-event",
            "value": f"{fixture['dataset']['scenarioId']}/{event['eventId']}",
        },
        "type": "collection",
        "timestamp": event["receivedAt"],
        "entry": [{"resource": entry} for entry in entries],
    }
    for entry in entries:
        check_actual_times(entry, received_at)
    if _validate_delivery_references:
        delivered_resource_ids: set[str] = set()
        # Build only the real earlier event prefix. Skipping this outer check in
        # nested builds avoids recursive replay; each prefix is checked here in
        # order before any of its identities are considered available.
        if fixture_events:
            for prior in fixture_events[:event_indices[0]]:
                prior_bundle = build_event_bundle(fixture, prior, _validate_delivery_references=False)
                prior_resources = [entry["resource"] for entry in prior_bundle["entry"]]
                check_reference_targets(prior_resources, delivered_resource_ids, prior["eventId"])
                delivered_resource_ids.update(f"{resource['resourceType']}/{resource['id']}" for resource in prior_resources)
        check_reference_targets(entries, delivered_resource_ids, event["eventId"])
    return bundle


def export_fixture(fixture_path: Path, output_root: Path = OUTPUT_DIR) -> list[Path]:
    fixture = read_fixture(fixture_path)
    case_dir = output_root / fixture_path.stem
    written: list[Path] = []
    for event in fixture.get("inputEvents", []):
        if not isinstance(event, dict):
            raise ValueError("inputEvents must contain objects")
        bundle = build_event_bundle(fixture, event)
        path = case_dir / f"{event['eventId']}.bundle.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(bundle, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        written.append(path)
    return written


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="*", type=Path, help="case fixture paths; defaults to all synthetic cases")
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_DIR)
    args = parser.parse_args(argv)
    paths = [path.resolve() for path in args.paths] if args.paths else sorted(FIXTURE_DIR.glob("case-*.json"))
    if not paths:
        print("ERROR: no case-*.json fixtures found", file=sys.stderr)
        return 1
    try:
        for fixture_path in paths:
            written = export_fixture(fixture_path, args.output_dir)
            print(f"EXPORTED {fixture_path.name}: {len(written)} event bundles")
    except (OSError, json.JSONDecodeError, TypeError, KeyError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
