"""Check two real synthetic-case pipelines using a read-only extraction cache.

This never resets the demo database or calls a model provider. Case sources and
current generated outputs are checked; a test-double integration suite separately
checks an unfamiliar hearing-care fixture.
"""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter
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
from pathway_generator.models import IngestRequest
from pathway_generator.service import GeneratorService
from pathway_generator.store import Store
from scripts.evaluate_generator import (
    OfflineExtractor, RecordingExtractor, activities, check_view, facts, semantic_signature,
)


def copy_cache_read_only(path):
    source = sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)
    target = Store(":memory:")
    try:
        rows = source.execute("SELECT cache_key,extraction_json,metrics_json FROM extraction_cache").fetchall()
        for key, extraction, metrics in rows:
            target.put_cached(key, json.loads(extraction), json.loads(metrics))
        return target, len(rows)
    except BaseException:
        target.close()
        raise
    finally:
        source.close()


def legacy_catalog():
    package = json.loads((ROOT / "data/knowledge/catalog-v0.2.json").read_text(encoding="utf-8"))
    sources = {s["sourceId"]: s for s in package["sources"]}
    return {e["knowledgeId"]: {**e, "source": sources[e["sourceId"]],
                              "catalogId": package["catalogId"], "catalogVersion": package["version"]}
            for e in package["entries"]}


async def check_case(case, settings, extractor, output, catalog):
    store = Store(":memory:")
    recorder = RecordingExtractor(extractor)
    service = GeneratorService(settings, store, recorder)
    errors, checkpoints = [], []
    before_counts = None
    (output / "checkpoints").mkdir(parents=True, exist_ok=True)
    try:
        for index, delivery in enumerate(case.baseline):
            result = await service.ingest(case.request(delivery), review=True)
            proposal = result["proposal"]["proposal_id"]
            view = result["pathway"]
            current = store.current_sources(case.patient_id, include_inactive=True)
            observed_errors = check_view(view, store.source_history(case.patient_id), current,
                                         view["as_of"], catalog, extractions=recorder.extractions)
            errors.extend(dict(e, checkpoint=index + 1) for e in observed_errors)
            published_before = store.published_view(case.patient_id)
            count_before = sum(p["status"] == "approved" for p in store.proposal_history(case.patient_id))
            if index == 0 and published_before is not None:
                errors.append({"code": "first_proposal_already_published", "checkpoint": index + 1})
            if before_counts is not None and count_before != before_counts:
                errors.append({"code": "pending_update_published_without_confirmation", "checkpoint": index + 1})
            store.decide_proposal(case.patient_id, proposal, "approved", reviewer="automated-integration-check")
            before_counts = sum(p["status"] == "approved" for p in store.proposal_history(case.patient_id))
            (output / "checkpoints" / f"{index + 1:03d}.json").write_text(
                json.dumps(view, ensure_ascii=False, indent=2), encoding="utf-8")
            home = view.get("patient_summary", {}).get("home", {})
            checkpoints.append({
                "number": index + 1, "delivery_id": delivery["deliveryId"],
                "source_count": len(current), "fact_count": len(facts(view)),
                "activity_count": len(activities(view)), "track_titles": [t["title"] for t in view["tracks"]],
                "home": deepcopy(home), "issues": view.get("issues", []),
                "errors": observed_errors,
            })
        final = store.published_view(case.patient_id)
        output.mkdir(parents=True, exist_ok=True)
        (output / "baseline-final.json").write_text(json.dumps(final, ensure_ascii=False, indent=2), encoding="utf-8")
        all_records = {source.key: source for delivery in case.baseline for source in case.request(delivery).records}
        last = case.request(case.baseline[-1])
        imported_store = Store(":memory:")
        imported_recorder = RecordingExtractor(extractor)
        imported_service = GeneratorService(settings, imported_store, imported_recorder)
        try:
            full = IngestRequest(patient_id=case.patient_id, delivery_id="generic-verification-full-import",
                                 received_at=last.received_at, records=list(all_records.values()),
                                 patient_bindings=last.patient_bindings, mode="historical_import")
            imported = (await imported_service.ingest(full))["pathway"]
            equivalent = semantic_signature(final) == semantic_signature(imported)
            if not equivalent:
                errors.append({"code": "incremental_import_mismatch"})
        finally:
            imported_store.close()
        return {"case_id": case.id, "status": "passed" if not errors else "failed", "checkpoints": checkpoints,
                "clinical_end_state_equivalent": equivalent, "failures": errors}
    finally:
        store.close()


async def verify(cache_path, output):
    settings = Settings.load()
    # A second guard: even if the offline extractor were misconfigured, it has
    # no provider credential. The original database is opened read-only above.
    settings = replace(settings, api_key="", database=Path(":memory:"))
    cache, count = copy_cache_read_only(cache_path)
    delegate = Extractor(settings, cache)
    offline = OfflineExtractor(delegate)
    output.mkdir(parents=True, exist_ok=True)
    try:
        results = []
        for case in load_cases().values():
            results.append(await check_case(case, settings, offline, output / case.id, legacy_catalog()))
        new_calls = cache.get_calls()
        failures = [dict(e, case_id=result["case_id"]) for result in results for e in result["failures"]]
        if new_calls:
            failures.append({"code": "unexpected_provider_attempts", "count": len(new_calls)})
        report = {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "mode": "read_only_cache_copied_to_memory", "cached_answers_copied": count,
            "status": "passed" if not failures else "failed", "cases": results,
            "missing_cached_sources": sorted(offline.missing), "provider_attempts": len(new_calls),
            "failure_count": len(failures), "failure_codes": dict(Counter(e["code"] for e in failures)),
            "failures": failures,
            "scope": "Actual source extraction outputs through grouping, presentation, batch approval and full-history import. Does not prove live AI generalization, patient understanding or clinical validation.",
        }
        (output / "verification.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        return report
    finally:
        await delegate.close()
        cache.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=Settings.load().database)
    parser.add_argument("--output", type=Path, default=ROOT / "output/generic-generation")
    args = parser.parse_args()
    report = asyncio.run(verify(args.database, args.output))
    print(json.dumps({"status": report["status"], "cases": len(report["cases"]),
                      "failures": report["failure_count"], "provider_attempts": report["provider_attempts"],
                      "report": str((args.output / "verification.json").resolve())}))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
