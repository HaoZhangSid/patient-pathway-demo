#!/usr/bin/env python3
"""Audit synthetic source revisions and delivery scenarios, not pathway generation.

Only resolved raw payloads reach the source-input builder. Authored expectations
are loaded separately and used solely to compare the deterministic record-store
audit. Patient-view prose and generation-job schedules remain unexecuted checks.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import sys
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
OPERATIONS = {"create", "correct", "amend", "reschedule", "cancel", "stop", "retract", "forward"}
FORBIDDEN_FIELDS = {
    "candidateAssertions", "demoReviewedClinicalProjections", "workflowReviewTrail",
    "expectedPathway", "expectedDemoReviewOutcomes", "expectedPathwayDelta",
    "patientView", "patientViewChecks", "savedVersions", "nodeStates", "pathwayTemplate",
}
STANDARD_SOURCE_FIELDS = {"expectedSupplyDuration"}
NOT_RUN = "not_run_generator_not_implemented"


class PackageError(ValueError):
    pass


def require(condition: bool, message: str) -> None:
    if not condition:
        raise PackageError(message)


def canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def payload_hash(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        require(key not in result, f"duplicate JSON member {key!r}")
        result[key] = value
    return result


def load_json(path: Path) -> dict[str, Any]:
    value = json.loads(
        path.read_text(encoding="utf-8"), object_pairs_hook=_unique_object,
        parse_constant=lambda value: (_ for _ in ()).throw(PackageError(f"non-finite JSON value {value}")),
    )
    require(isinstance(value, dict), f"{path.name}: root must be an object")
    return value


def nonempty(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def parse_time(value: Any, label: str, *, timestamp: bool = False) -> datetime | date | str:
    require(nonempty(value), f"{label}: time must be a non-empty string")
    if "T" in value:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        require(parsed.tzinfo is not None and parsed.utcoffset() is not None, f"{label}: timestamp needs a UTC offset")
        return parsed
    require(not timestamp, f"{label}: timestamp with UTC offset required")
    if re.fullmatch(r"\d{4}", value):
        require(1 <= int(value) <= 9999, f"{label}: invalid year")
        return value
    if re.fullmatch(r"\d{4}-\d{2}", value):
        date.fromisoformat(value + "-01")
        return value
    return date.fromisoformat(value)


def assert_source_boundary(value: Any, path: str = "input") -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            require(key not in FORBIDDEN_FIELDS and (not key.startswith("expected") or key in STANDARD_SOURCE_FIELDS),
                    f"{path}.{key}: evaluation-answer field is forbidden in source inputs")
            assert_source_boundary(child, f"{path}.{key}")
    elif isinstance(value, list):
        for index, child in enumerate(value):
            assert_source_boundary(child, f"{path}[{index}]")


def identity(record: dict[str, Any]) -> tuple[str, str, str]:
    item = record["identity"]
    return item["systemId"], item["sourcePatientId"], item["recordId"]


def pointer_leaves(value: Any, pointer: str = "") -> dict[str, Any]:
    if isinstance(value, dict) and value:
        result: dict[str, Any] = {}
        for key, child in value.items():
            escaped = key.replace("~", "~0").replace("/", "~1")
            result.update(pointer_leaves(child, pointer + "/" + escaped))
        return result
    if isinstance(value, list) and value:
        result = {}
        for index, child in enumerate(value):
            result.update(pointer_leaves(child, pointer + f"/{index}"))
        return result
    return {pointer: value}


def validate_coverage(record: dict[str, Any], payload: dict[str, Any]) -> None:
    rows = record.get("coverage")
    require(isinstance(rows, list), f"{record['key']}: coverage must be an array")
    leaves = pointer_leaves(payload)
    covered: set[str] = set()
    for row in rows:
        require(isinstance(row, dict), f"{record['key']}: coverage row must be an object")
        pointer = row.get("pointer")
        require(nonempty(pointer) and pointer.startswith("/"), f"{record['key']}: invalid coverage pointer")
        require(pointer in leaves, f"{record['key']}: coverage pointer {pointer!r} is not a payload leaf")
        require(pointer not in covered, f"{record['key']}: duplicate coverage pointer {pointer!r}")
        require("value" in row and canonical_json(row["value"]) == canonical_json(leaves[pointer]),
                f"{record['key']}: coverage value mismatch at {pointer}")
        require(nonempty(row.get("disposition")), f"{record['key']}: coverage disposition missing at {pointer}")
        require(isinstance(row.get("pathwayTargets"), list)
                and all(nonempty(target) for target in row["pathwayTargets"]),
                f"{record['key']}: pathwayTargets must be an array of non-empty strings")
        covered.add(pointer)
    if "sourcePayload" in record:
        require(covered == set(leaves), f"{record['key']}: uncovered inline payload leaves {sorted(set(leaves) - covered)}")


def indexed(rows: Any, key: str, label: str) -> dict[str, dict[str, Any]]:
    require(isinstance(rows, list), f"{label}: must be an array")
    result: dict[str, dict[str, Any]] = {}
    for row in rows:
        require(isinstance(row, dict) and nonempty(row.get(key)), f"{label}: missing {key}")
        require(row[key] not in result, f"{label}: duplicate {key} {row[key]!r}")
        result[row[key]] = row
    return result


def validate_directory(directory: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    require(directory.get("formatVersion") == "1.0", "directory: unsupported formatVersion")
    organizations = indexed(directory.get("organizations"), "organizationId", "organizations")
    systems = indexed(directory.get("systems"), "systemId", "systems")
    units = indexed(directory.get("units"), "unitId", "units")
    for org in organizations.values():
        require(org.get("synthetic") is True, f"{org['organizationId']}: organization must be explicitly synthetic")
        require(nonempty(org.get("name")) and nonempty(org.get("kind")), f"{org['organizationId']}: name/kind missing")
    for row in list(systems.values()) + list(units.values()):
        require(row.get("organizationId") in organizations, "directory: unknown organization reference")
    availability = directory.get("sourceAvailability", [])
    require(isinstance(availability, list), "sourceAvailability must be an array")
    seen_availability: set[tuple[str, str]] = set()
    for item in availability:
        require(isinstance(item, dict) and item.get("systemId") in systems, "sourceAvailability: unknown system")
        require(nonempty(item.get("caseId")) and nonempty(item.get("scopeNote")), "sourceAvailability: caseId/scopeNote missing")
        require(item.get("state") in {"supplied_for_declared_scope", "not_connected"}, "sourceAvailability: unknown state")
        availability_key = item["caseId"], item["systemId"]
        require(availability_key not in seen_availability, f"sourceAvailability: duplicate case/system {availability_key}")
        seen_availability.add(availability_key)
        require(all(field in item for field in ("coverageStart", "coverageEnd", "lastReceivedAt")), "sourceAvailability: explicit coverage/receipt values or null required")
        if item["state"] == "not_connected":
            require(all(item[field] is None for field in ("coverageStart", "coverageEnd", "lastReceivedAt")), "sourceAvailability: not_connected dates must all be null")
        else:
            require(all(item[field] is not None for field in ("coverageStart", "coverageEnd", "lastReceivedAt")), "sourceAvailability: supplied scope needs coverage/receipt dates")
        for field in ("coverageStart", "coverageEnd", "lastReceivedAt"):
            if item.get(field) is not None:
                parse_time(item[field], f"sourceAvailability.{field}", timestamp=field == "lastReceivedAt")
    return organizations, systems, units


def resolve_source_payload(record: dict[str, Any], base_sources: list[dict[str, Any]]) -> dict[str, Any]:
    """Return original raw source content only; never load fixture answers."""
    require(("sourceRef" in record) != ("sourcePayload" in record), f"{record.get('key')}: exactly one sourceRef/sourcePayload required")
    if "sourcePayload" in record:
        payload = copy.deepcopy(record["sourcePayload"])
        require(isinstance(payload, dict) and nonempty(payload.get("recordType")) and nonempty(payload.get("content")),
                f"{record.get('key')}: inline source needs recordType and substantive content")
        if "originDocumentId" in payload or "originQuote" in payload:
            origins = [source for source in base_sources if source.get("id") == payload.get("originDocumentId")]
            require(len(origins) == 1 and nonempty(payload.get("originQuote"))
                    and payload["originQuote"] in origins[0].get("content", ""),
                    f"{record.get('key')}: originQuote does not match the referenced original document")
    else:
        ref = record["sourceRef"]
        require(isinstance(ref, dict) and nonempty(ref.get("sourceRecordId")), f"{record.get('key')}: invalid sourceRef")
        matches = [source for source in base_sources
                   if ref["sourceRecordId"] in (source.get("id"), source.get("sourceRecordId"))]
        require(len(matches) == 1, f"{record.get('key')}: sourceRef must resolve exactly one original source")
        source = matches[0]
        require(isinstance(source.get("content"), str), f"{record.get('key')}: source content missing")
        digest = hashlib.sha256(source["content"].encode("utf-8")).hexdigest()
        require(ref.get("contentHash") == digest == source.get("contentHash"), f"{record.get('key')}: source contentHash mismatch")
        payload = copy.deepcopy(source)
        payload.pop("authoringRevision", None)
    assert_source_boundary(payload, f"record[{record.get('key')}].payload")
    return payload


def build_source_input(record: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    """A source-only boundary; coverage and expected views are audit-only."""
    source_payload = copy.deepcopy(payload)
    source_payload.pop("authoringOrigin", None)
    source_payload.pop("authoringRevision", None)
    value = {
        "inputMode": "source_extraction", "identity": copy.deepcopy(record["identity"]),
        "revisionId": record["revisionId"], "predecessorRevisionId": record.get("predecessorRevisionId"),
        "operation": record["operation"], "organizationId": record["organizationId"],
        "unitId": record["unitId"], "authorRole": record["authorRole"],
        "authoredAt": record["authoredAt"], "clinicalTime": record["clinicalTime"],
        "sourcePayload": source_payload, "links": copy.deepcopy(record.get("links", [])),
    }
    for field in ("revisionEffectiveAt", "clinicalTimeMeaning"):
        if field in record:
            value[field] = copy.deepcopy(record[field])
    assert_source_boundary(value)
    return value


def validate_fact_ledger(
    ledger_path: Path, inputs_path: Path, records: dict[str, Any], base_path: Path,
    base: dict[str, Any], base_sources: list[dict[str, Any]],
) -> dict[str, Any]:
    """Check exact fact evidence separately from source input construction.

    Character coverage and field coverage are mechanical checks, not proof that
    a sentence was interpreted correctly or every medical fact was understood.
    """
    ledger = load_json(ledger_path)
    require(ledger.get("formatVersion") == "1.0", "fact ledger: unsupported formatVersion")
    require(ledger.get("inputsSha256") == file_hash(inputs_path), "fact ledger: inputsSha256 mismatch")
    entries = indexed(ledger.get("records"), "recordKey", "fact ledger records")
    require(set(entries) == set(records), "fact ledger: record entries do not match source records exactly")
    base_ledger = None
    base_ledger_path = None
    total_facts = 0
    span_count = 0
    field_count = 0
    all_fact_ids: set[str] = set()
    for key, record in records.items():
        entry = entries[key]
        facts = entry.get("facts")
        require(isinstance(facts, list), f"fact ledger/{key}: facts must be an array")
        payload = resolve_source_payload(record, base_sources)
        leaves = pointer_leaves(payload)
        if "sourceRef" in record:
            require(entry.get("basis") == "base_coverage_ledger", f"fact ledger/{key}: sourceRef must cite base_coverage_ledger")
            source = next(source for source in base_sources if record["sourceRef"]["sourceRecordId"] in (source.get("id"), source.get("sourceRecordId")))
            require(entry.get("baseSourceRecordId") in (source.get("id"), source.get("sourceRecordId")), f"fact ledger/{key}: incorrect baseSourceRecordId")
            if base_ledger is None:
                relative = base.get("internalMetadata", {}).get("coverageLedgerPath")
                require(nonempty(relative), "fact ledger: base fixture has no coverageLedgerPath")
                candidates = [(base_path.parent / relative).resolve(), (ROOT / relative).resolve()]
                base_ledger_path = next((candidate for candidate in candidates if candidate.exists()), None)
                require(base_ledger_path is not None, "fact ledger: referenced base coverage ledger does not exist")
                base_ledger = load_json(base_ledger_path)
            existing = [row for row in base_ledger.get("sourceRecords", [])
                        if row.get("sourceRecordId") in (source.get("id"), source.get("sourceRecordId"))]
            require(len(existing) == 1 and isinstance(existing[0].get("facts"), list) and bool(existing[0]["facts"]),
                    f"fact ledger/{key}: original source has no matching fact inventory in base coverage ledger")
        else:
            require(entry.get("basis") == "inline_source", f"fact ledger/{key}: inline source needs inline_source basis")
            require(bool(facts), f"fact ledger/{key}: inline source has no fact inventory")
        content = payload.get("content", "")
        content_covered: set[int] = set()
        field_covered: set[str] = set()
        content_units = [part for part in re.split(r"\n|\\n|(?<=[.!?])\s+", content) if part.strip()]
        for fact in facts:
            require(isinstance(fact, dict) and nonempty(fact.get("factId")), f"fact ledger/{key}: factId missing")
            require(fact["factId"] not in all_fact_ids, f"fact ledger/{key}: duplicate factId {fact['factId']!r}")
            all_fact_ids.add(fact["factId"])
            require(fact.get("disposition") in {"pathway_fact", "documented_unknown", "identity_or_audit", "historical_context"},
                    f"fact ledger/{key}: invalid fact disposition")
            require(isinstance(fact.get("pathwayTargets"), list) and all(nonempty(target) for target in fact["pathwayTargets"]),
                    f"fact ledger/{key}: invalid pathwayTargets")
            evidence = fact.get("evidence")
            require(isinstance(evidence, dict) and evidence.get("pointer") in leaves, f"fact ledger/{key}: evidence pointer is not a source leaf")
            pointer = evidence["pointer"]
            if "start" in evidence or "end" in evidence or "quote" in evidence:
                require(pointer == "/content", f"fact ledger/{key}: text offsets must point to /content")
                start, end = evidence.get("start"), evidence.get("end")
                require(isinstance(start, int) and not isinstance(start, bool) and isinstance(end, int) and not isinstance(end, bool)
                        and 0 <= start < end <= len(content), f"fact ledger/{key}: invalid content span offsets")
                require(evidence.get("quote") == content[start:end], f"fact ledger/{key}: content quote does not match offsets")
                require(bool(content[start:end].strip()), f"fact ledger/{key}: content span is whitespace only")
                if len(content_units) > 1:
                    outside = content[:start] + content[end:]
                    require(bool(outside.strip()), f"fact ledger/{key}: multi-sentence content cannot be one whole-document fact span")
                content_covered.update(range(start, end))
                span_count += 1
            else:
                require("value" in evidence and canonical_json(evidence["value"]) == canonical_json(leaves[pointer]),
                        f"fact ledger/{key}: field evidence value mismatch at {pointer}")
                require(pointer != "/content", f"fact ledger/{key}: /content needs exact fact spans, not a whole-field value")
                field_covered.add(pointer)
                field_count += 1
                if pointer in {"/authoringOrigin", "/recordType", "/originDocumentId"}:
                    require(fact["disposition"] == "identity_or_audit", f"fact ledger/{key}: metadata {pointer} must be identity_or_audit")
                if pointer == "/originQuote":
                    require(fact["disposition"] == "historical_context", f"fact ledger/{key}: originQuote must remain historical_context")
            total_facts += 1
        if "sourcePayload" in record:
            require(field_covered == set(leaves) - {"/content"}, f"fact ledger/{key}: uncovered source fields {sorted(set(leaves) - {'/content'} - field_covered)}")
            missing_characters = [index for index, character in enumerate(content) if not character.isspace() and index not in content_covered]
            require(not missing_characters, f"fact ledger/{key}: uncovered non-whitespace content characters starting at {missing_characters[:8]}")
    result = {"path": str(ledger_path), "sha256": file_hash(ledger_path), "recordCount": len(entries),
              "factCount": total_facts, "contentSpanCount": span_count, "fieldEvidenceCount": field_count,
              "status": "pass", "semanticReview": "not_established_by_character_or_field_coverage"}
    if base_ledger_path is not None:
        result["baseLedgerSha256"] = file_hash(base_ledger_path)
    return result


def _bindings(inputs: dict[str, Any], systems: dict[str, Any]) -> dict[tuple[str, str], str]:
    result: dict[tuple[str, str], str] = {}
    require(isinstance(inputs.get("patientBindings"), list), "patientBindings must be an array")
    for row in inputs["patientBindings"]:
        require(isinstance(row, dict) and row.get("systemId") in systems and nonempty(row.get("sourcePatientId"))
                and nonempty(row.get("patientId")), "invalid patient binding")
        key = row["systemId"], row["sourcePatientId"]
        require(key not in result, f"duplicate patient binding {key}")
        result[key] = row["patientId"]
    return result


def validate_deliveries(deliveries: Any, records: dict[str, Any], label: str) -> None:
    require(isinstance(deliveries, list), f"{label}: deliveries must be an array")
    last: datetime | None = None
    delivery_ids: set[str] = set()
    for delivery in deliveries:
        require(isinstance(delivery, dict) and nonempty(delivery.get("deliveryId")), f"{label}: deliveryId missing")
        require(delivery["deliveryId"] not in delivery_ids, f"{label}: duplicate deliveryId {delivery['deliveryId']!r}")
        delivery_ids.add(delivery["deliveryId"])
        received = parse_time(delivery.get("receivedAt"), f"{label}.receivedAt", timestamp=True)
        require(last is None or received >= last, f"{label}: deliveries must be in receivedAt order")
        last = received
        require(delivery.get("mode") in {"incremental", "historical_import"}, f"{label}: invalid delivery mode")
        require(delivery.get("historyCompleteness") in {"full", "latest_only"}, f"{label}: historyCompleteness missing")
        keys = delivery.get("recordKeys")
        require(isinstance(keys, list) and all(nonempty(key) and key in records for key in keys), f"{label}: unknown delivery record key")
        for key in keys:
            authored = parse_time(records[key].get("authoredAt"), f"{key}.authoredAt", timestamp=True)
            require(authored <= received, f"{label}/{key}: authoredAt is later than delivery receivedAt")
            if "revisionEffectiveAt" in records[key]:
                effective = parse_time(records[key]["revisionEffectiveAt"], f"{key}.revisionEffectiveAt", timestamp=True)
                require(effective <= received, f"{label}/{key}: revisionEffectiveAt is later than delivery receivedAt")


def _time_leq(left: str, right: str) -> bool:
    """Compare exact timestamps or only their common documented precision."""
    if "T" in left and "T" in right:
        return datetime.fromisoformat(left.replace("Z", "+00:00")) <= datetime.fromisoformat(right.replace("Z", "+00:00"))
    precision = min(10 if "T" in left else len(left), 10 if "T" in right else len(right))
    return left[:precision] <= right[:precision]


def validate_availability(directory: dict[str, Any], case_id: str, records: dict[str, Any], baseline: list[dict[str, Any]]) -> None:
    entries = {entry["systemId"]: entry for entry in directory.get("sourceAvailability", []) if entry["caseId"] == case_id}
    supplied: dict[str, list[tuple[dict[str, Any], str]]] = defaultdict(list)
    for delivery in baseline:
        for key in delivery["recordKeys"]:
            record = records[key]
            supplied[record["identity"]["systemId"]].append((record, delivery["receivedAt"]))
    for system_id, rows in supplied.items():
        require(system_id in entries, f"sourceAvailability: baseline system {system_id!r} has no case entry")
        entry = entries[system_id]
        require(entry["state"] == "supplied_for_declared_scope", f"sourceAvailability: baseline data delivered by not_connected system {system_id!r}")
        require(_time_leq(entry["coverageStart"], entry["coverageEnd"]), f"sourceAvailability: inverted range for {system_id!r}")
        require(all(_time_leq(entry["coverageStart"], record["clinicalTime"])
                    and _time_leq(record["clinicalTime"], entry["coverageEnd"]) for record, _ in rows),
                f"sourceAvailability: range does not cover baseline clinical times for {system_id!r}")
        last_received = parse_time(entry["lastReceivedAt"], "sourceAvailability.lastReceivedAt", timestamp=True)
        require(all(parse_time(received, "baseline.receivedAt", timestamp=True) <= last_received for _, received in rows),
                f"sourceAvailability: lastReceivedAt is earlier than baseline receipts for {system_id!r}")
    for system_id, entry in entries.items():
        require(entry["state"] != "supplied_for_declared_scope" or system_id in supplied,
                f"sourceAvailability: supplied system {system_id!r} has no baseline records")


def audit_store(
    records: dict[str, dict[str, Any]], deliveries: list[dict[str, Any]],
    bindings: dict[tuple[str, str], str], patient_id: str,
) -> dict[str, Any]:
    """Apply source identity and explicit lineage only; no clinical inference."""
    accepted: dict[tuple[tuple[str, str, str], str], dict[str, Any]] = {}
    aliases: dict[str, dict[str, Any]] = {}
    persistent_issues: list[dict[str, Any]] = []
    duplicates = 0
    delivery_trace: list[dict[str, Any]] = []

    def current_and_issues() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        by_identity: dict[tuple[str, str, str], dict[str, dict[str, Any]]] = defaultdict(dict)
        for (record_identity, revision), record in accepted.items():
            by_identity[record_identity][revision] = record
        heads: list[dict[str, Any]] = []
        issues = list(persistent_issues)
        for record_identity, versions in by_identity.items():
            replaced = {r.get("predecessorRevisionId") for r in versions.values() if r.get("predecessorRevisionId") is not None}
            current = [record for revision, record in versions.items() if revision not in replaced]
            heads.extend(current)
            if len(current) > 1:
                issues.append({"code": "revision_branch_conflict", "recordKeys": sorted(r["key"] for r in current)})
            for record in versions.values():
                predecessor = record.get("predecessorRevisionId")
                if predecessor is not None and predecessor not in versions:
                    issues.append({"code": "missing_predecessor", "recordKeys": [record["key"]], "predecessorRevisionId": predecessor})
                visited: set[str] = set()
                cursor = record["revisionId"]
                while cursor in versions:
                    if cursor in visited:
                        issues.append({"code": "revision_lineage_cycle", "recordKeys": [record["key"]]})
                        break
                    visited.add(cursor)
                    cursor = versions[cursor].get("predecessorRevisionId")
        active_identities = {identity(record) for record in heads if record["operation"] != "retract"}
        for record in heads:
            if record["operation"] == "retract":
                continue
            for link in record.get("links", []):
                target = aliases.get(link["recordKey"])
                if link["relation"] == "requires" and target is None:
                    issues.append({"code": "missing_reference", "recordKeys": [record["key"]], "missingRecordKey": link["recordKey"]})
                if (link["relation"] == "disagrees-with" and target is not None
                        and identity(target) in active_identities):
                    issues.append({"code": "source_disagreement", "recordKeys": [record["key"], target["key"]]})
        return sorted(heads, key=lambda r: r["key"]), issues

    for delivery in deliveries:
        new_keys: list[str] = []
        rejected_keys: list[str] = []
        duplicate_keys: list[str] = []
        for key in delivery["recordKeys"]:
            record = records[key]
            record_identity = identity(record)
            if bindings.get(record_identity[:2]) != patient_id:
                persistent_issues.append({"code": "unmapped_patient", "recordKeys": [key], "deliveryId": delivery["deliveryId"]})
                rejected_keys.append(key)
                continue
            version_key = record_identity, record["revisionId"]
            prior = accepted.get(version_key)
            if prior is not None:
                if prior["payloadHash"] != record["payloadHash"]:
                    persistent_issues.append({"code": "revision_payload_conflict", "recordKeys": [prior["key"], key], "deliveryId": delivery["deliveryId"]})
                    rejected_keys.append(key)
                elif any(canonical_json(prior.get(field)) != canonical_json(record.get(field)) for field in (
                    "predecessorRevisionId", "operation", "organizationId", "unitId", "authorRole", "authoredAt", "clinicalTime", "links",
                    "revisionEffectiveAt", "clinicalTimeMeaning",
                )):
                    persistent_issues.append({"code": "revision_metadata_conflict", "recordKeys": [prior["key"], key], "deliveryId": delivery["deliveryId"]})
                    rejected_keys.append(key)
                else:
                    aliases[key] = prior
                    duplicates += 1
                    duplicate_keys.append(key)
                continue
            accepted[version_key] = record
            aliases[key] = record
            new_keys.append(key)
        heads, issues = current_and_issues()
        delivery_trace.append({
            "deliveryId": delivery["deliveryId"], "receivedAt": delivery["receivedAt"],
            "newRecordKeys": new_keys, "duplicateRecordKeys": duplicate_keys, "rejectedRecordKeys": rejected_keys,
            "currentKeys": [record["key"] for record in heads], "issueCodes": sorted({issue["code"] for issue in issues}),
        })
    heads, issues = current_and_issues()

    def origins(record: dict[str, Any], seen: set[str]) -> set[tuple[str, str, str]]:
        if record["key"] in seen:
            return set()
        forwarding = [link for link in record.get("links", []) if link["relation"] == "forwarded-from"]
        if not forwarding:
            return {identity(record)}
        result: set[tuple[str, str, str]] = set()
        for link in forwarding:
            if link["recordKey"] in aliases:
                result.update(origins(aliases[link["recordKey"]], seen | {record["key"]}))
        return result

    origin_groups: dict[tuple[str, str, str], list[str]] = defaultdict(list)
    for record in heads:
        if record["operation"] != "retract":
            for origin in origins(record, set()):
                origin_groups[origin].append(record["key"])
    return {
        "currentKeys": [record["key"] for record in heads],
        "retainedKeys": sorted(record["key"] for record in accepted.values()),
        "inactiveCurrentKeys": sorted(record["key"] for record in heads if record["operation"] == "retract"),
        "issueCodes": sorted({issue["code"] for issue in issues}), "issues": issues,
        "uniqueRevisionCount": len(accepted), "duplicateRecordCount": duplicates,
        "independentOriginCount": len(origin_groups),
        "originGroups": [{"identity": list(key), "recordKeys": sorted(keys)} for key, keys in sorted(origin_groups.items())],
        "deliveryTrace": delivery_trace,
        "currentRevisionFingerprint": payload_hash(sorted(
            [{"identity": list(identity(record)), "revisionId": record["revisionId"],
              "payloadHash": record["payloadHash"], "operation": record["operation"]} for record in heads],
            key=canonical_json,
        )),
    }


def validate_package(path: str | Path) -> dict[str, Any]:
    path = Path(path).resolve()
    report: dict[str, Any] = {
        "package": str(path), "sourceRevisionAudit": "fail", "pathwayComparison": NOT_RUN,
        "sourceExtraction": "not_run_model_not_implemented", "scenarios": [], "errors": [],
        "inputBoundary": {"mode": "source_extraction", "authoredAnswersProvided": False, "coverageProvidedToExtractor": False},
    }
    try:
        inputs = load_json(path)
        assert_source_boundary(inputs)
        require(inputs.get("formatVersion") == "1.0", "inputs: unsupported formatVersion")
        require(nonempty(inputs.get("caseId")) and nonempty(inputs.get("patientId")), "inputs: caseId/patientId missing")
        if inputs["caseId"] in {"influenza", "type1-diabetes"}:
            require(nonempty(inputs.get("factCoverageLedgerPath")), "active case requires factCoverageLedgerPath")
        report["caseId"] = inputs["caseId"]
        base_path = (path.parent / inputs["baseFixturePath"]).resolve()
        directory_path = (path.parent / inputs["providerDirectoryPath"]).resolve()
        require(file_hash(base_path) == inputs.get("baseFixtureSha256"), "base fixture SHA-256 mismatch")
        require(file_hash(directory_path) == inputs.get("providerDirectorySha256"), "provider directory SHA-256 mismatch")
        base = load_json(base_path)
        require(base.get("patient", {}).get("id") == inputs["patientId"], "base fixture patient does not match package patient")
        base_sources = base.get("sourceRecords")
        require(isinstance(base_sources, list), "base fixture sourceRecords missing")
        indexed(base_sources, "id", "base fixture sourceRecords")
        directory = load_json(directory_path)
        organizations, systems, units = validate_directory(directory)
        bindings = _bindings(inputs, systems)
        records = indexed(inputs.get("records"), "key", "records")
        require(bool(records), "package has no records")
        inline_count = 0
        for key, record in records.items():
            require(isinstance(record.get("identity"), dict) and all(nonempty(record["identity"].get(field)) for field in ("systemId", "sourcePatientId", "recordId")), f"{key}: invalid source identity")
            require(record["identity"]["systemId"] in systems, f"{key}: unknown source system")
            require(nonempty(record.get("revisionId")) and (record.get("predecessorRevisionId") is None or nonempty(record["predecessorRevisionId"])), f"{key}: invalid revision identity")
            require(record.get("operation") in OPERATIONS, f"{key}: unknown operation")
            require(record.get("organizationId") in organizations and record.get("unitId") in units, f"{key}: unknown provider/unit")
            require(systems[record["identity"]["systemId"]]["organizationId"] == record["organizationId"] == units[record["unitId"]]["organizationId"], f"{key}: provider/system/unit mismatch")
            require(nonempty(record.get("authorRole")), f"{key}: authorRole missing")
            parse_time(record.get("authoredAt"), f"{key}.authoredAt", timestamp=True)
            parse_time(record.get("clinicalTime"), f"{key}.clinicalTime")
            if "revisionEffectiveAt" in record:
                parse_time(record["revisionEffectiveAt"], f"{key}.revisionEffectiveAt", timestamp=True)
            if "clinicalTimeMeaning" in record:
                require(nonempty(record["clinicalTimeMeaning"]), f"{key}: clinicalTimeMeaning must be a non-empty string")
            payload = resolve_source_payload(record, base_sources)
            require(payload_hash(payload) == record.get("payloadHash"), f"{key}: payloadHash mismatch")
            validate_coverage(record, payload)
            require(isinstance(record.get("links"), list), f"{key}: links must be an array")
            for link in record["links"]:
                require(isinstance(link, dict) and nonempty(link.get("relation")) and nonempty(link.get("recordKey")), f"{key}: invalid source link")
            build_source_input(record, payload)
            inline_count += int("sourcePayload" in record)
        baseline = inputs.get("baselineDeliveries")
        validate_deliveries(baseline, records, "baseline")
        validate_availability(directory, inputs["caseId"], records, baseline)
        report["baseline"] = audit_store(records, baseline, bindings, inputs["patientId"])
        require(not report["baseline"]["issueCodes"], f"baseline source state has unresolved issues: {report['baseline']['issueCodes']}")
        baseline_references = [records[key]["sourceRef"]["sourceRecordId"] for delivery in baseline
                               for key in delivery["recordKeys"] if "sourceRef" in records[key]]
        require(all(any(source.get("id") == ref or source.get("sourceRecordId") == ref for ref in baseline_references)
                    for source in base_sources), "baseline does not deliver every original source document")
        report["recordCounts"] = {"total": len(records), "inline": inline_count, "baselineReferenced": len(records) - inline_count}
        if "factCoverageLedgerPath" in inputs:
            require(nonempty(inputs["factCoverageLedgerPath"]), "factCoverageLedgerPath must be a non-empty path")
            report["factCoverageLedger"] = validate_fact_ledger(
                (path.parent / inputs["factCoverageLedgerPath"]).resolve(), path, records,
                base_path, base, base_sources,
            )
        else:
            report["factCoverageLedger"] = {"status": "not_supplied"}

        expectation_path = path.with_name(path.name.replace(".inputs.json", ".expectations.json"))
        require(expectation_path != path, "input filename must end in .inputs.json")
        expectations = load_json(expectation_path)
        require(expectations.get("formatVersion") == "1.0", "expectations: unsupported formatVersion")
        require(expectations.get("inputsSha256") == file_hash(path), "expectations inputsSha256 mismatch")
        scenario_map = indexed(inputs.get("scenarios"), "scenarioId", "scenarios")
        expected_map = indexed(expectations.get("scenarios"), "scenarioId", "expectations.scenarios")
        require(set(scenario_map) == set(expected_map), "scenario/expectation identifiers do not match exactly")
        require(bool(scenario_map), "no lifecycle scenarios supplied")
        equivalence: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for scenario_id, scenario in scenario_map.items():
            require(nonempty(scenario.get("kind")), f"{scenario_id}: kind missing")
            prefix = scenario.get("baselinePrefix")
            require(isinstance(prefix, int) and not isinstance(prefix, bool) and 0 <= prefix <= len(baseline), f"{scenario_id}: baselinePrefix out of range")
            require(scenario.get("excludeRemainingBaseline") is True, f"{scenario_id}: excludeRemainingBaseline must be true")
            group = scenario.get("equivalenceGroup")
            require(group is None or nonempty(group), f"{scenario_id}: invalid equivalenceGroup")
            deliveries = baseline[:prefix] + scenario.get("deliveries", [])
            validate_deliveries(deliveries, records, scenario_id)
            actual = audit_store(records, deliveries, bindings, inputs["patientId"])
            result = {
                "scenarioId": scenario_id, "kind": scenario["kind"], **actual,
                "sourceRevisionAudit": "pass", "pathwayComparison": NOT_RUN,
                "processingScheduleStatus": "declared_not_run_generator_not_implemented" if "processingSchedule" in scenario else "not_declared",
            }
            expected = expected_map[scenario_id]
            for expected_field, actual_field in (("expectedCurrentKeys", "currentKeys"), ("expectedRetainedKeys", "retainedKeys"), ("expectedIssueCodes", "issueCodes")):
                values = expected.get(expected_field)
                require(isinstance(values, list) and all(nonempty(value) for value in values) and len(values) == len(set(values)), f"{scenario_id}: {expected_field} must be a unique string array")
                if sorted(values) != sorted(actual[actual_field]):
                    result["sourceRevisionAudit"] = "fail"
                    report["errors"].append(f"{scenario_id}: {expected_field} mismatch; expected={sorted(values)}, actual={sorted(actual[actual_field])}")
            checks = expected.get("patientViewChecks")
            require(isinstance(checks, list) and bool(checks), f"{scenario_id}: patientViewChecks missing")
            for check in checks:
                require(isinstance(check, dict) and nonempty(check.get("target")) and nonempty(check.get("change")) and "expected" in check, f"{scenario_id}: malformed patient view check")
                for field in ("sourceKeys", "preserveKeys"):
                    require(isinstance(check.get(field), list) and all(key in records for key in check[field]), f"{scenario_id}: patient view {field} has unknown record key")
            if "processingSchedule" in scenario:
                jobs = indexed(scenario["processingSchedule"], "jobId", f"{scenario_id}.processingSchedule")
                require(bool(jobs), f"{scenario_id}: processingSchedule has no jobs")
                delivered_keys = {key for delivery in deliveries for key in delivery["recordKeys"]}
                finish_orders = []
                for job in jobs.values():
                    keys = job.get("sourceRevisionKeys")
                    require(isinstance(keys, list) and bool(keys) and all(key in delivered_keys for key in keys),
                            f"{scenario_id}: scheduled job references undelivered/unknown source revision")
                    finish = job.get("finishOrder")
                    require(isinstance(finish, int) and not isinstance(finish, bool) and finish > 0,
                            f"{scenario_id}: processing finishOrder must be a positive integer")
                    finish_orders.append(finish)
                require(len(set(finish_orders)) == len(finish_orders), f"{scenario_id}: processing finishOrder must be unique")
                processing_checks = indexed(expected.get("processingChecks"), "jobId", f"{scenario_id}.processingChecks")
                require(set(processing_checks) == set(jobs), f"{scenario_id}: processing jobs/checks do not match exactly")
                for check in processing_checks.values():
                    require(check.get("expectedPublication") in {"reject_stale", "publish_current"},
                            f"{scenario_id}: invalid processing publication expectation")
                result["declaredProcessingCheckCount"] = len(processing_checks)
            else:
                require(not expected.get("processingChecks"), f"{scenario_id}: processing checks have no matching schedule")
            result["patientViewCheckCount"] = len(checks)
            report["scenarios"].append(result)
            if group is not None:
                equivalence[group].append(result)
        report["equivalenceGroups"] = []
        for group, members in equivalence.items():
            matches = len(members) >= 2 and len({(member["currentRevisionFingerprint"], tuple(member["issueCodes"])) for member in members}) == 1
            report["equivalenceGroups"].append({"group": group, "scenarioIds": [m["scenarioId"] for m in members], "sourceRevisionStateMatches": matches, "pathwayComparison": NOT_RUN})
            if not matches:
                report["errors"].append(f"equivalence group {group!r} needs at least two matching current source states")
        if not report["errors"]:
            report["sourceRevisionAudit"] = "pass"
    except (OSError, KeyError, TypeError, ValueError) as exc:
        report["errors"].append(str(exc))
    return report


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="*", type=Path)
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args(argv)
    paths = args.paths or sorted((ROOT / "data" / "synthetic" / "lifecycle").glob("*.inputs.json"))
    if not paths:
        print("ERROR: no lifecycle inputs found", file=sys.stderr)
        return 1
    reports = [validate_package(path) for path in paths]
    if args.as_json:
        print(json.dumps(reports, ensure_ascii=False, indent=2))
    else:
        for report in reports:
            print(f"LIFECYCLE {report['package']}: sourceRevisionAudit={report['sourceRevisionAudit']}")
            print(f"  pathway comparison: {report['pathwayComparison']}")
            for scenario in report["scenarios"]:
                print(f"  {scenario['scenarioId']}: {scenario['sourceRevisionAudit']}; revisions={scenario['uniqueRevisionCount']}; issues={scenario['issueCodes']}")
            for error in report["errors"]:
                print(f"  ERROR {error}")
    return int(any(report["sourceRevisionAudit"] != "pass" for report in reports))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
