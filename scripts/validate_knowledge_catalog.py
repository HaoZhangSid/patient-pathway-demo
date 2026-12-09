#!/usr/bin/env python3
"""Check fixed knowledge routing; this does not approve medical content."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
CATALOG_PATH = ROOT / "data" / "knowledge" / "catalog-v0.2.json"


def validate_catalog(catalog: dict[str, Any], fixtures: list[dict[str, Any]]) -> list[str]:
    errors: list[str] = []
    sources = {item["sourceId"]: item for item in catalog["sources"]}
    entries = {item["knowledgeId"]: item for item in catalog["entries"]}
    if len(sources) != len(catalog["sources"]):
        errors.append("duplicate knowledge source ID")
    if len(entries) != len(catalog["entries"]):
        errors.append("duplicate knowledge entry ID")
    if catalog["policy"].get("runtimeMedicalTextGeneration") != "prohibited":
        errors.append("runtime medical text generation must be prohibited")
    for source_id, source in sources.items():
        if not re.fullmatch(r"[0-9a-f]{64}", source.get("articleTextSha256", "")):
            errors.append(f"{source_id}: missing checked article revision digest")
        if not source.get("url", "").startswith("https://"):
            errors.append(f"{source_id}: source URL must use HTTPS")
    for entry_id, entry in entries.items():
        if entry.get("sourceId") not in sources:
            errors.append(f"{entry_id}: unknown source")
        if not entry.get("version"):
            errors.append(f"{entry_id}: missing fixed entry version")
        if entry.get("contentMode") != "original_publisher_link":
            errors.append(f"{entry_id}: this catalog version supports original publisher links only")
        if any(key in entry for key in ("generatedMedicalText", "medicalSummary", "translatedMedicalText")):
            errors.append(f"{entry_id}: unreleased medical content cannot be published in a link entry")
    for fixture in fixtures:
        case_id = fixture["dataset"]["scenarioId"]
        for link in fixture["expectedPathway"]["knowledgeReferences"]:
            entry = entries.get(link.get("knowledgeId"))
            if entry is None:
                errors.append(f"{case_id}: unknown knowledge ID {link.get('knowledgeId')!r}")
                continue
            source = sources[entry["sourceId"]]
            for field, expected in (("sourceId", source["sourceId"]), ("url", source["url"]),
                                    ("sourceLanguage", source["sourceLanguage"]),
                                    ("knowledgeVersion", entry["version"]),
                                    ("catalogVersion", catalog["version"])):
                if link.get(field) != expected:
                    errors.append(f"{case_id}/{entry['knowledgeId']}: {field} differs from the maintained catalog")
    return errors


# 已放弃的病例：数据保留，但不再随知识库维护，校验时跳过。
RETIRED_FIXTURES = frozenset({"case-b-type1-diabetes-foot-debridement-v0.1.json"})


def maintained_fixtures() -> list[dict[str, Any]]:
    return [json.loads(path.read_text(encoding="utf-8"))
            for path in sorted((ROOT / "data" / "synthetic").glob("case-*.json")) if path.name not in RETIRED_FIXTURES]


def main() -> int:
    catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    fixtures = maintained_fixtures()
    errors = validate_catalog(catalog, fixtures)
    for error in errors:
        print(f"ERROR {error}")
    if errors:
        return 1
    print(f"CATALOG ROUTING PASS: {len(catalog['entries'])} fixed entries; {len(fixtures)} cases")
    print("CONTENT MODE: fixed original-publisher links; source language shown; no generated medical text")
    return 0


if __name__ == "__main__":
    sys.exit(main())
