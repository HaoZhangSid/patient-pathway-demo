#!/usr/bin/env python3
"""Replay fixture inputs without using expected pathway answers as inputs.

This is a deterministic replay contract and audit harness. It does not yet
implement the pathway generator, so generated-pathway comparison is reported as
skipped rather than being presented as a successful generation.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
EXPECTED_KEYS = {
    "expectedPathway", "expectedDemoReviewOutcomes", "expectedPathwayDelta",
    "replayTests", "candidateAssertions", "demoReviewedClinicalProjections",
    "workflowReviewTrail", "patientView", "savedVersions", "nodeStates",
    "pathwayTemplate",
}
STANDARD_SOURCE_FIELDS = {"expectedSupplyDuration"}
EVENT_FIELDS = (
    "eventId",
    "ingestionEventId",
    "dataOrigin",
    "patientId",
    "receivedAt",
    "sourceRecordIds",
)


def parse_received_at(value: Any) -> datetime:
    if not isinstance(value, str):
        raise ValueError("receivedAt must be an ISO date-time string")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("receivedAt must include a UTC offset")
    return parsed


def content_hash(source: dict[str, Any]) -> str:
    content = source.get("content")
    if not isinstance(content, str):
        raise ValueError(f"source {source.get('id')!r} content must be a string")
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def find_forbidden_keys(value: Any, path: str = "input") -> list[str]:
    found: list[str] = []
    if isinstance(value, dict):
        for key, child in value.items():
            child_path = f"{path}.{key}"
            if key in EXPECTED_KEYS or (key.startswith("expected") and key not in STANDARD_SOURCE_FIELDS):
                found.append(child_path)
            found.extend(find_forbidden_keys(child, child_path))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            found.extend(find_forbidden_keys(child, f"{path}[{index}]"))
    return found


def index_sources(fixture: dict[str, Any]) -> dict[str, dict[str, Any]]:
    sources = fixture.get("sourceRecords")
    if not isinstance(sources, list):
        raise ValueError("sourceRecords must be an array")
    result: dict[str, dict[str, Any]] = {}
    for index, source in enumerate(sources):
        if not isinstance(source, dict):
            raise ValueError(f"sourceRecords[{index}] must be an object")
        source_id = source.get("id")
        if not isinstance(source_id, str) or not source_id.strip():
            raise ValueError(f"sourceRecords[{index}].id must be a non-empty string")
        if source_id in result:
            raise ValueError(f"duplicate source record ID {source_id!r}")
        result[source_id] = source
    return result


def build_generator_input(
    fixture: dict[str, Any],
    event: dict[str, Any],
    sources_by_id: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    event_input = {
        key: copy.deepcopy(event[key])
        for key in EVENT_FIELDS
        if key in event
    }
    source_ids = event.get("sourceRecordIds", [])
    if not isinstance(source_ids, list):
        raise ValueError(f"{event.get('eventId')!r}.sourceRecordIds must be an array")
    source_records: list[dict[str, Any]] = []
    for source_id in source_ids:
        if not isinstance(source_id, str) or source_id not in sources_by_id:
            raise ValueError(f"{event.get('eventId')!r} references missing source {source_id!r}")
        source = copy.deepcopy(sources_by_id[source_id])
        # Dataset-authoring explanations belong in the audit, not the source
        # document sent to an extractor.
        source.pop("authoringRevision", None)
        source_records.append(source)
    bounded_input = {
        "inputMode": "source_extraction",
        "fixtureFormatVersion": fixture.get("fixtureFormatVersion"),
        "patientId": fixture.get("patient", {}).get("id") if isinstance(fixture.get("patient"), dict) else None,
        "event": event_input,
        "sourceRecords": source_records,
    }
    forbidden = find_forbidden_keys(bounded_input)
    if forbidden:
        raise ValueError("forbidden evaluation-answer fields: " + ", ".join(forbidden))
    return bounded_input


@dataclass
class EventReplay:
    event_id: str
    received_at: str
    source_ids: list[str]
    candidate_assertion_ids: list[str]
    new_source_hashes: list[str]
    duplicate_source_hashes: list[str]
    input_key_set: list[str]
    expected_decision: str | None
    expected_delta_keys: list[str]


@dataclass
class FixtureReplay:
    path: str
    scenario_id: str | None
    events: list[EventReplay]
    unique_source_hash_count: int
    duplicate_source_hash_count: int
    replay_tests: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    generator_implemented: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "fixture": self.path,
            "scenarioId": self.scenario_id,
            "generatorImplemented": self.generator_implemented,
            "comparisonStatus": "not_run_generator_not_implemented",
            "inputBoundary": {
                "expectedPathwayUsedAsInput": False,
                "expectedDemoReviewOutcomesUsedAsInput": False,
                "expectedPathwayDeltaUsedAsInput": False,
                "inputMode": "source_extraction",
                "authoredAssertionsUsedAsInput": False,
                "reviewedClinicalProjectionsUsedAsInput": False,
                "caseSpecificTemplateUsedAsInput": False,
                "candidateAssertionIdsAreComparisonOnly": True,
                "rejectedInputBoundaryErrors": [
                    error for error in self.errors
                    if "forbidden evaluation-answer" in error
                    or "must not be in inputEvents" in error
                ],
            },
            "uniqueSourceContentHashes": self.unique_source_hash_count,
            "duplicateSourceContentHashes": self.duplicate_source_hash_count,
            "events": [
                {
                    "eventId": event.event_id,
                    "receivedAt": event.received_at,
                    "sourceRecordIds": event.source_ids,
                    "newSourceHashCount": len(event.new_source_hashes),
                    "duplicateSourceHashCount": len(event.duplicate_source_hashes),
                    "inputKeys": event.input_key_set,
                    "expectedComparison": {
                        "status": "not_run_generator_not_implemented",
                        "candidateAssertionIds": event.candidate_assertion_ids,
                        "decision": event.expected_decision,
                        "expectedPathwayDeltaKeys": event.expected_delta_keys,
                    },
                }
                for event in self.events
            ],
            "replayTests": self.replay_tests,
            "errors": self.errors,
            "warnings": self.warnings,
        }


def replay_fixture(fixture: dict[str, Any] | Path, label: str | None = None) -> FixtureReplay:
    if isinstance(fixture, Path):
        path = fixture
        fixture = load_fixture(path)
        label = label or str(path)
    if label is None:
        label = "fixture"
    sources = index_sources(fixture)
    events = fixture.get("inputEvents")
    if not isinstance(events, list):
        raise ValueError("inputEvents must be an array")
    event_objects = [event for event in events if isinstance(event, dict)]
    if len(event_objects) != len(events):
        raise ValueError("inputEvents must contain only objects")
    event_ids = {event.get("eventId") for event in event_objects}
    if any(not isinstance(event_id, str) for event_id in event_ids):
        raise ValueError("inputEvents must have string eventId values")
    ordered_events = sorted(event_objects, key=lambda event: parse_received_at(event.get("receivedAt")))
    ordered_event_ids = [event["eventId"] for event in ordered_events]

    expected_by_event: dict[str, dict[str, Any]] = {}
    expected = fixture.get("expectedDemoReviewOutcomes", [])
    if isinstance(expected, list):
        for outcome in expected:
            if isinstance(outcome, dict) and isinstance(outcome.get("eventId"), str):
                expected_by_event[outcome["eventId"]] = outcome

    seen_hashes: set[str] = set()
    event_reports: list[EventReplay] = []
    errors: list[str] = []
    if len(event_ids) != len(event_objects):
        errors.append("inputEvents contains duplicate eventId values")
    warnings: list[str] = []
    for event in ordered_events:
        event_id = event["eventId"]
        if "expectedPathwayDelta" in event:
            errors.append(f"{event_id}: expectedPathwayDelta must not be in inputEvents")
        try:
            bounded_input = build_generator_input(fixture, event, sources)
        except (TypeError, ValueError) as exc:
            errors.append(f"{event_id}: {exc}")
            continue

        source_ids = [source["id"] for source in bounded_input["sourceRecords"]]
        new_hashes: list[str] = []
        duplicate_hashes: list[str] = []
        for source in bounded_input["sourceRecords"]:
            digest = content_hash(source)
            if digest in seen_hashes:
                duplicate_hashes.append(digest)
            else:
                seen_hashes.add(digest)
                new_hashes.append(digest)
        assertions = event.get("candidateAssertions", [])
        if not isinstance(assertions, list):
            errors.append(f"{event_id}: candidateAssertions must be an array")
            assertions = []
        event_source_id_set = set(source_ids)
        for assertion in assertions:
            if not isinstance(assertion, dict):
                continue
            assertion_id = assertion.get("assertionId", "<missing>")
            assertion_source_ids = assertion.get("sourceDocumentIds", [])
            if isinstance(assertion_source_ids, list):
                for source_id in assertion_source_ids:
                    if isinstance(source_id, str) and source_id not in event_source_id_set:
                        errors.append(f"{event_id}/{assertion_id}: source {source_id!r} is not listed by the input event")
        assertion_ids = [
            assertion["assertionId"]
            for assertion in assertions
            if isinstance(assertion, dict) and isinstance(assertion.get("assertionId"), str)
        ]
        outcome = expected_by_event.get(event_id, {})
        delta = outcome.get("expectedPathwayDelta")
        event_reports.append(
            EventReplay(
                event_id=event_id,
                received_at=event["receivedAt"],
                source_ids=source_ids,
                candidate_assertion_ids=assertion_ids,
                new_source_hashes=new_hashes,
                duplicate_source_hashes=duplicate_hashes,
                input_key_set=sorted(bounded_input["event"]),
                expected_decision=outcome.get("decision") if isinstance(outcome.get("decision"), str) else None,
                expected_delta_keys=sorted(delta) if isinstance(delta, dict) else [],
            )
        )

    replay_reports: list[dict[str, Any]] = []
    for replay_test in fixture.get("replayTests", []):
        if not isinstance(replay_test, dict):
            errors.append("replayTests contains a non-object entry")
            continue
        required_ids: list[str] = []
        for key in ("eventId", "replayOfEventId", "resolutionEventId"):
            if isinstance(replay_test.get(key), str):
                required_ids.append(replay_test[key])
        if isinstance(replay_test.get("eventIds"), list):
            required_ids.extend(value for value in replay_test["eventIds"] if isinstance(value, str))
        missing = sorted(set(required_ids) - event_ids)
        if missing:
            errors.append(f"replay test {replay_test.get('testId', '<unknown>')} references unknown events {missing}")
        complete_timeline = replay_test.get("completeTimeline", False)
        if not isinstance(complete_timeline, bool):
            errors.append(f"replay test {replay_test.get('testId', '<unknown>')}: completeTimeline must be boolean")
        timeline_matches = None
        if complete_timeline is True:
            timeline_matches = replay_test.get("eventIds") == ordered_event_ids
            if not timeline_matches:
                errors.append(
                    f"replay test {replay_test.get('testId', '<unknown>')}: "
                    "completeTimeline eventIds must list every input event once in receivedAt order"
                )
        replay_event_id = replay_test.get("replayEventId")
        replay_reports.append(
            {
                "testId": replay_test.get("testId") or replay_event_id,
                "status": "declared_not_run_generator_not_implemented",
                "referencedEventIds": required_ids,
                "replayEventIdIsSynthetic": isinstance(replay_event_id, str) and replay_event_id not in event_ids,
                "missingEventIds": missing,
                "completeTimeline": complete_timeline,
                "completeTimelineMatchesReceivedOrder": timeline_matches,
                "expected": replay_test.get("expected") or replay_test.get("expectedResult") or replay_test.get("expectedBehavior"),
            }
        )

    if not expected_by_event:
        warnings.append("No expected review outcomes were available for comparison.")
    return FixtureReplay(
        path=label,
        scenario_id=fixture.get("dataset", {}).get("scenarioId") if isinstance(fixture.get("dataset"), dict) else None,
        events=event_reports,
        unique_source_hash_count=len(seen_hashes),
        duplicate_source_hash_count=sum(len(event.duplicate_source_hashes) for event in event_reports),
        replay_tests=replay_reports,
        errors=errors,
        warnings=warnings,
    )


def load_fixture(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("fixture root must be an object")
    return value


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="*", type=Path, help="fixture JSON paths; defaults to data/synthetic/case-*.json")
    parser.add_argument("--json", action="store_true", dest="as_json", help="emit JSON reports")
    args = parser.parse_args(argv)
    paths = [path.resolve() for path in args.paths] if args.paths else sorted((ROOT / "data" / "synthetic").glob("case-*.json"))
    if not paths:
        print("ERROR: no case fixtures found under data/synthetic", file=sys.stderr)
        return 1
    reports: list[dict[str, Any]] = []
    failed = False
    for path in paths:
        try:
            report = replay_fixture(load_fixture(path), str(path))
            output = report.as_dict()
        except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
            failed = True
            output = {"fixture": str(path), "errors": [str(exc)], "warnings": []}
        failed = failed or bool(output.get("errors"))
        reports.append(output)
    if args.as_json:
        print(json.dumps(reports, ensure_ascii=False, indent=2))
    else:
        for report in reports:
            print(f"REPLAY {report['fixture']}")
            print(f"  scenario: {report.get('scenarioId')}")
            print("  input boundary: raw source extraction only; authored assertions and case template excluded; generator not implemented")
            for event in report.get("events", []):
                expected = event["expectedComparison"]
                print(f"  {event['eventId']} @ {event['receivedAt']}: sources={event['sourceRecordIds']}, comparisonAssertionIds={expected['candidateAssertionIds']}, duplicateHashes={event['duplicateSourceHashCount']}, expectedDecision={expected['decision']!r}, deltaKeys={expected['expectedPathwayDeltaKeys']}")
            print(f"  source hashes: {report.get('uniqueSourceContentHashes', 0)} unique, {report.get('duplicateSourceContentHashes', 0)} duplicates")
            for test in report.get("replayTests", []):
                print(f"  replay {test.get('testId')}: {test.get('status')}")
            for message in report.get("errors", []):
                print(f"  ERROR {message}")
            for message in report.get("warnings", []):
                print(f"  WARN {message}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
