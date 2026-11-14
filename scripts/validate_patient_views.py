#!/usr/bin/env python3
"""Check authored patient-view expectations against the delivered event boundary.

This checks evaluation fixtures. It neither generates a pathway nor proves that
the English text accurately summarizes its sources; semantic review is separate.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

if __package__:
    from .export_fhir_fixtures import build_event_bundle
else:
    from export_fhir_fixtures import build_event_bundle

ROOT = Path(__file__).resolve().parents[1]


def future(value: str, as_of: str) -> bool:
    if "T" not in value:
        return date.fromisoformat(value) > datetime.fromisoformat(as_of).date()
    instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if instant.tzinfo is None:
        raise ValueError("date-time requires a UTC offset")
    return instant > datetime.fromisoformat(as_of.replace("Z", "+00:00"))


def validate_patient_views(fixture: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if fixture.get("fixtureFormatVersion") != "0.3":
        return ["patient-view checks require fixtureFormatVersion 0.3"]
    pathway = fixture.get("expectedPathway", {})
    versions = pathway.get("savedVersions", [])
    event_ids = [event["eventId"] for event in fixture.get("inputEvents", [])]
    version_events = [version.get("basedOnEventId") for version in versions]
    if len(version_events) != len(set(version_events)) or set(version_events) != set(event_ids):
        errors.append("each received event must have exactly one saved patient-view version")
    version_by_event = {version.get("basedOnEventId"): version for version in versions}
    known_node_ids = {node["nodeId"] for node in pathway.get("nodes", [])}
    sources = {source["id"]: source for source in fixture.get("sourceRecords", [])}
    delivered: set[str] = set()
    known_resources: set[str] = set()

    for event in fixture.get("inputEvents", []):
        event_id = event["eventId"]
        as_of = event["receivedAt"]
        delivered.update(event.get("sourceRecordIds", []))
        try:
            bundle = build_event_bundle(fixture, event)
            known_resources.update(
                f"{entry['resource']['resourceType']}/{entry['resource']['id']}"
                for entry in bundle.get("entry", [])
            )
        except (KeyError, TypeError, ValueError) as exc:
            errors.append(f"{event_id}: hospital input export failed: {exc}")
        version = version_by_event.get(event_id, {})
        view = version.get("patientView")
        if not isinstance(view, dict):
            errors.append(f"{event_id}: missing patientView")
            continue
        if view.get("asOf") != as_of:
            errors.append(f"{event_id}: patientView.asOf must equal receivedAt")
        if not isinstance(view.get("currentStage"), str) or not view["currentStage"].strip():
            errors.append(f"{event_id}: currentStage must explain the current stage")
        nodes = view.get("nodes")
        actions = view.get("nextActions")
        if not isinstance(nodes, list) or not isinstance(actions, list):
            errors.append(f"{event_id}: nodes and nextActions must be arrays")
            continue
        if not all(isinstance(item, dict) for item in nodes + actions):
            errors.append(f"{event_id}: displayed nodes/actions must be objects")
            continue
        node_ids = [node.get("nodeId") for node in nodes]
        if len(set(node_ids)) != len(node_ids) or set(node_ids) - known_node_ids:
            errors.append(f"{event_id}: duplicate or unknown displayed node")
        states = version.get("nodeStates", [])
        declared = {state.get("nodeId"): state.get("status") for state in states}
        displayed = {node.get("nodeId"): node.get("status") for node in nodes}
        if declared != displayed or len(states) != len(declared):
            errors.append(f"{event_id}: patientView node status differs from nodeStates")

        for index, item in enumerate(nodes + actions):
            where = f"{event_id}: display[{index}]"
            if not isinstance(item.get("text"), str) or not item["text"].strip():
                errors.append(f"{where}: text must be non-empty")
            references = item.get("sourceReferences")
            if not isinstance(references, list) or not references:
                errors.append(f"{where}: exact sourceReferences are required")
                references = []
            for reference in references:
                source = sources.get(reference) if isinstance(reference, str) else None
                if source is None or reference not in delivered:
                    errors.append(f"{where}: source {reference!r} has not been delivered")
                    continue
                for field in ("authoredAt", "receivedAt"):
                    try:
                        if future(source[field], as_of):
                            errors.append(f"{where}: source {reference} has future {field}")
                    except (KeyError, ValueError, TypeError) as exc:
                        errors.append(f"{where}: invalid source {field}: {exc}")
            resource_refs = item.get("referenceRefs", [])
            if not isinstance(resource_refs, list):
                errors.append(f"{where}: referenceRefs must be an array")
            else:
                for reference in resource_refs:
                    if not isinstance(reference, str) or reference not in known_resources:
                        errors.append(f"{where}: resource {reference!r} has not been delivered")
            actual = item.get("actualPeriod")
            if actual is not None:
                if not isinstance(actual, dict):
                    errors.append(f"{where}: actualPeriod must be an object")
                    continue
                if item.get("status") == "planned" and actual:
                    errors.append(f"{where}: planned node must not claim actual care")
                for boundary, value in actual.items():
                    try:
                        if future(value, as_of):
                            errors.append(f"{where}: {boundary} contains future actual care")
                    except (ValueError, TypeError, AttributeError) as exc:
                        errors.append(f"{where}: invalid actualPeriod: {exc}")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="*", type=Path)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    paths = args.paths or sorted((ROOT / "data" / "synthetic").glob("case-*.json"))
    reports = []
    for path in paths:
        try:
            fixture = json.loads(path.read_text(encoding="utf-8"))
            errors = validate_patient_views(fixture)
            reports.append({
                "fixture": path.name,
                "fixtureSha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "checkedAt": datetime.now(timezone.utc).isoformat(),
                "validatorSha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
                "exporterSha256": hashlib.sha256((ROOT / "scripts" / "export_fhir_fixtures.py").read_bytes()).hexdigest(),
                "eventCount": len(fixture["inputEvents"]),
                "generatorImplemented": False,
                "semanticOrClinicalValidation": False,
                "errors": errors,
            })
        except (OSError, KeyError, ValueError, TypeError) as exc:
            reports.append({"fixture": path.name, "errors": [str(exc)]})
    if args.json:
        print(json.dumps(reports, indent=2))
    else:
        for report in reports:
            print(f"PATIENT-VIEW {'FAIL' if report['errors'] else 'PASS'} {report['fixture']}")
            for error in report["errors"]:
                print(f"  ERROR {error}")
        print("Checks authored expectations and delivery boundaries; no generator or clinical validation.")
    return int(not reports or any(report["errors"] for report in reports))


if __name__ == "__main__":
    raise SystemExit(main())
