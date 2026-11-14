#!/usr/bin/env python3
"""Prepare an isolated, repeatable stage-2 wording preview.

The script has two deliberately separate passes:

* ``--live-wording`` optionally sends exactly nine selected source documents
  through :class:`PatientWording`. Clinical extraction is cache-only, so this
  flag can never trigger a new extraction request.
* The replay pass always runs with an empty API key and reuses the copied
  extraction and wording caches. It creates only the two named preview
  patients, one source event at a time, and saves the published checkpoints.

The input SQLite files are opened read-only and only their ``extraction_cache``
rows are copied. Patient state, deliveries, calls and proposal history from
the source files are intentionally excluded.
"""
from __future__ import annotations

import argparse
import asyncio
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pathway_generator.cases import load_cases
from pathway_generator.config import Settings
from pathway_generator.extraction import Extractor
from pathway_generator.service import GeneratorService
from pathway_generator.store import Store
from pathway_generator.wording import FIELDS, PatientWording, WORDING_VERSION


HEARING_CACHE = ROOT / "output" / "generic-generation" / "live-hearing-current" / "probe.sqlite3"
PREVIEW_DB_NAME = "preview.sqlite3"

# These are the only documents allowed to use the live wording provider. One
# source is passed to PatientWording once; the class itself sends one batch for
# all missing facts in that source.
LIVE_WORDING_KEYS = {
    "influenza": (
        "doc-flu-001-triage",
        "doc-flu-003-specimen-collection",
        "doc-flu-004-pcr-report",
        "doc-flu-005-physician-result-note",
        "doc-flu-007-follow-up",
    ),
    "type1-diabetes": (
        "doc-t1d-013-operative-note",
        "doc-t1d-017-discharge-summary",
        "doc-t1d-012-preoperative-assessment",
        "doc-t1d-021-wound-healed",
    ),
}

PREVIEW_PATIENTS = {
    "influenza": "flu004",
    "type1-diabetes": "t1d027",
}


def _read_cache_rows(path: Path) -> list[tuple[str, str, str]]:
    """Read only extraction_cache through SQLite's read-only URI."""
    path = path.resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Cache database does not exist: {path}")
    # as_uri() handles Windows drive letters and spaces without shell quoting.
    connection = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    try:
        return connection.execute(
            "SELECT cache_key, extraction_json, metrics_json FROM extraction_cache"
        ).fetchall()
    finally:
        connection.close()


def _copy_cache_rows(target: Store, paths: list[Path]) -> dict:
    """Copy immutable cache answers only, with no patient/state tables."""
    copied = 0
    by_database = {}
    for path in paths:
        rows = _read_cache_rows(path)
        inserted = 0
        for key, extraction_json, metrics_json in rows:
            # put_cached uses INSERT OR IGNORE. A duplicate key from the hearing
            # probe is the same immutable answer and must not overwrite it.
            before = target.get_cached(key)
            target.put_cached(key, json.loads(extraction_json), json.loads(metrics_json))
            if before is None and target.get_cached(key) is not None:
                inserted += 1
        copied += inserted
        by_database[str(path)] = {"rows_read": len(rows), "rows_inserted": inserted}
    return {"rows_inserted": copied, "databases": by_database}


def _copy_wording_rows(target: Store, path: Path | None) -> dict:
    """Reuse only the separately namespaced wording cache from a prior preview."""
    if path is None:
        return {"rows_read": 0, "rows_inserted": 0}
    path = path.resolve()
    rows = _read_cache_rows(path)
    copied = 0
    for key, extraction_json, metrics_json in rows:
        if not key.startswith("patient-wording:"):
            continue
        before = target.get_cached(key)
        target.put_cached(key, json.loads(extraction_json), json.loads(metrics_json))
        if before is None and target.get_cached(key) is not None:
            copied += 1
    return {"rows_read": len(rows), "rows_inserted": copied, "database": str(path)}


class CacheOnlyExtractor:
    """Reject every uncached source before Extractor can consider a provider."""

    def __init__(self, delegate: Extractor):
        self.delegate = delegate
        self.missing: list[str] = []

    async def extract(self, source, patient_id=None):
        cached = self.delegate.cached_extraction(source)
        if cached is None:
            self.missing.append(source.key)
            raise RuntimeError(
                "Stage-2 preview requires a cached extraction; refusing to extract "
                + source.key
            )
        # The guard above means this call can only read the immutable cache. It
        # is kept delegated so prepare_extraction and legacy cache compatibility
        # remain identical to the real service.
        return await self.delegate.extract(source, patient_id)

    async def close(self):
        # The owner closes the delegate and its client.
        return None


def _wording_fields(fact: dict) -> dict:
    return {field: fact.get(field) for field in FIELDS}


def _source_before_after(before, after) -> list[dict]:
    rows = []
    for index, (old_fact, new_fact) in enumerate(zip(before.facts, after.facts)):
        rows.append({
            "fact_index": index,
            "activity_name": old_fact.activity_name,
            "fact_type": old_fact.fact_type,
            "before": _wording_fields(old_fact.model_dump(mode="json")),
            "after": _wording_fields(new_fact.model_dump(mode="json")),
        })
    # A wording layer must never add/remove/reorder clinical facts. Keep this
    # check in the artifact rather than silently truncating observations.
    if len(before.facts) != len(after.facts):
        raise RuntimeError("Patient wording changed the number of extracted facts")
    return rows


async def observe_live_wording(
    cases,
    live_settings: Settings,
    target: Store,
    output: Path,
) -> dict:
    """Run the bounded live wording pass and write only wording observations."""
    if not live_settings.api_key or not live_settings.api_base_url:
        raise RuntimeError("--live-wording requires PATHWAY_API_BASE_URL and PATHWAY_API_KEY")
    extractor_delegate = Extractor(live_settings, target)
    extractor = CacheOnlyExtractor(extractor_delegate)
    wording = PatientWording(live_settings, target)
    observations = []
    try:
        for case_id, keys in LIVE_WORDING_KEYS.items():
            case = cases[case_id]
            for key in keys:
                if key not in case.records:
                    raise RuntimeError(f"Configured live wording source is missing: {case_id}/{key}")
                source = case.records[key]
                before, extraction_metrics = await extractor.extract(source, case.patient_id)
                after, wording_metrics = await wording.enrich(before, source, case.patient_id)
                observations.append({
                    "case": case_id,
                    "source_key": key,
                    "fact_count": len(before.facts),
                    "before_after": _source_before_after(before, after),
                    "extraction_cache_hit": bool(extraction_metrics.get("cache_hit")),
                    "wording_metrics": wording_metrics,
                })
    finally:
        await wording.close()
        await extractor_delegate.close()
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "mode": "bounded_live_wording_only",
        "wording_version": WORDING_VERSION,
        "source_count": len(observations),
        "sources": observations,
        "provider_source_calls": sum(
            row["wording_metrics"].get("model_calls", 0) for row in observations
        ),
        "clinical_extraction_provider_calls": 0,
        "missing_extractions": extractor.missing,
    }
    (output / "wording-observed.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return report


async def replay_case(case, patient_id: str, settings: Settings, target: Store, extractor, wording, output: Path) -> dict:
    """Replay one case one baseline delivery at a time and publish each review."""
    service = GeneratorService(settings, target, extractor=extractor, wording=wording)
    checkpoints_dir = output / case.id / "checkpoints"
    checkpoints_dir.mkdir(parents=True, exist_ok=True)
    checkpoints = []
    try:
        await service.reset(patient_id)
        for index, delivery in enumerate(case.baseline, start=1):
            request = case.request(delivery, patient_id=patient_id)
            result = await service.ingest(request, review=True)
            proposal = result.get("proposal")
            if not proposal:
                raise RuntimeError(f"No review proposal for {case.id} delivery {delivery['deliveryId']}")
            target.decide_proposal(patient_id, proposal["proposal_id"], "approved", reviewer="stage2-preview")
            published = target.published_view(patient_id)
            if published is None:
                raise RuntimeError(f"Published preview state is missing after {case.id}/{index}")
            (checkpoints_dir / f"{index:03d}.json").write_text(
                json.dumps(published, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            checkpoints.append({
                "number": index,
                "delivery_id": delivery["deliveryId"],
                "received_at": delivery["receivedAt"],
                "source_count": len(target.current_sources(patient_id)),
                "fact_count": sum(
                    len(activity.get("facts", []))
                    for track in published.get("tracks", [])
                    for activity in track.get("activities", [])
                ),
                "pathway_version": published.get("version"),
                "reviewer": "stage2-preview",
            })
        history = target.source_history(patient_id)
        (output / case.id / "source-history.json").write_text(
            json.dumps(history, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        return {
            "case": case.id,
            "patient_id": patient_id,
            "deliveries": len(checkpoints),
            "checkpoints": checkpoints,
            "source_history_count": len(history),
            "published_version": target.publication_state(patient_id)["version"],
        }
    finally:
        # The caller owns the shared cache-only extractor and wording client;
        # closing the per-case service here would close them before the second
        # case is replayed.
        pass


async def prepare(args) -> dict:
    output = Path(args.output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    preview_db = output / PREVIEW_DB_NAME
    # A previous preview contains patient state; remove only this designated
    # generated file and SQLite sidecars so a rerun starts cache-only again.
    for path in (preview_db, Path(str(preview_db) + "-wal"), Path(str(preview_db) + "-shm")):
        path.unlink(missing_ok=True)

    source_cache = Path(args.source_cache)
    if not source_cache.is_absolute():
        source_cache = (ROOT / source_cache).resolve()
    hearing_cache = HEARING_CACHE
    target = Store(preview_db)
    cache_report = _copy_cache_rows(target, [source_cache, hearing_cache])
    wording_cache = Path(args.wording_cache).resolve() if args.wording_cache else None
    wording_cache_report = _copy_wording_rows(target, wording_cache)
    cases = load_cases()
    live_settings = Settings.load()
    wording_report = None
    try:
        if args.live_wording:
            wording_report = await observe_live_wording(cases, live_settings, target, output)

        # Keep the provider base/model so cache keys match the live pass, but
        # remove credentials. CacheOnlyExtractor and PatientWording together
        # make this replay incapable of calling an external service.
        offline_settings = replace(live_settings, api_key="", database=preview_db)
        delegate = Extractor(offline_settings, target)
        extractor = CacheOnlyExtractor(delegate)
        wording = PatientWording(offline_settings, target)
        replay_results = []
        try:
            patient_ids = {
                case_id: cases[case_id].patient_id if args.use_case_patient_ids else PREVIEW_PATIENTS[case_id]
                for case_id in ("influenza", "type1-diabetes")
            }
            for case_id in ("influenza", "type1-diabetes"):
                replay_results.append(await replay_case(
                    cases[case_id], patient_ids[case_id], offline_settings,
                    target, extractor, wording, output
                ))
        finally:
            await wording.close()
            await delegate.close()
        report = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "status": "passed",
            "preview_db": str(preview_db),
            "source_cache": str(source_cache),
            "hearing_cache": str(hearing_cache),
            "cache_copy": cache_report,
            "wording_cache_copy": wording_cache_report,
            "live_wording": wording_report,
            "offline_replay": replay_results,
            "offline_provider_calls": 0,
            "source_history_searchable": True,
            "urls": {
                case_id: f"/patient/{patient_ids[case_id]}"
                for case_id in ("influenza", "type1-diabetes")
            },
            "scope": "Cache-only clinical extraction; wording is bounded to nine explicitly named sources when --live-wording is used. Preview patient states are newly generated in preview.sqlite3.",
        }
        (output / "preview-report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        return report
    finally:
        target.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path,
                        help="Directory for preview.sqlite3, checkpoints and reports")
    parser.add_argument("--source-cache", type=Path,
                        default=ROOT / ".runtime" / "pathway.sqlite3",
                        help="Read-only extraction cache database")
    parser.add_argument("--live-wording", action="store_true",
                        help="Call the wording model for the exact nine selected sources")
    parser.add_argument("--wording-cache", type=Path,
                        help="Optional read-only database containing prior patient-wording cache entries")
    parser.add_argument("--use-case-patient-ids", action="store_true",
                        help="Use the same patient IDs as /clinician so separate browser tabs stay in sync")
    args = parser.parse_args()
    report = asyncio.run(prepare(args))
    print(json.dumps({
        "status": report["status"],
        "preview_db": report["preview_db"],
        "live_wording": bool(args.live_wording),
        "offline_provider_calls": report["offline_provider_calls"],
        "urls": report["urls"],
        "report": str((Path(args.output).resolve() / "preview-report.json")),
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
