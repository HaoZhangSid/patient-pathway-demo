"""Small live-model probe; writes to an isolated database, never the demo store.

This is an engineering example of recorded hearing care, not a third active
patient case. The output captures the actual model response and patient cards.
"""
from __future__ import annotations

import argparse
import asyncio
from dataclasses import replace
import json
from pathlib import Path
import sqlite3
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pathway_generator.config import Settings
from pathway_generator.models import IngestRequest, SourceEnvelope
from pathway_generator.service import GeneratorService


def records():
    specifications = [
        ("hearing-contact", "contact-1", "2026-11-02T09:00:00+02:00", "create", None,
         "Hearing assessment", "The patient reports reduced hearing in the left ear. The physician records a possible middle-ear problem; the cause is not yet confirmed. A pure-tone hearing test is requested, order HEAR-101. No medicine was prescribed in this contact."),
        ("hearing-report", "report-1", "2026-11-03T11:00:00+02:00", "create", None,
         "Hearing test report", "Pure-tone audiometry for order HEAR-101 was completed. The report records normal hearing thresholds. The cause of the patient's reported symptoms remains uncertain. This report does not give a new diagnosis or change the recorded care plan."),
        ("hearing-booking", "booking-1", "2026-11-03T12:00:00+02:00", "create", None,
         "Hearing review booking", "A hearing review, appointment HEAR-201, is booked for 12 November 2026 from 10:00 to 10:30 at Example Health Centre, audiology reception B, ground floor. Arrive at 09:50 and bring your current medicine list. The audiologist will review the test report with the patient."),
        ("hearing-booking-moved", "booking-1", "2026-11-04T12:00:00+02:00", "reschedule", "r1",
         "Hearing review rescheduled", "Appointment HEAR-201 is moved to 16 November 2026 from 13:00 to 13:30 at Example Health Centre, audiology reception B, ground floor. Arrive at 12:50 and bring your current medicine list. The earlier 12 November appointment is no longer active. The audiologist will review the test report with the patient."),
    ]
    return [SourceEnvelope(
        key=key, identity={"systemId": "engineering-probe", "sourcePatientId": "fictional-hearing", "recordId": record},
        revisionId="r2" if predecessor else "r1", predecessorRevisionId=predecessor,
        operation=operation, organizationId="engineering-probe", unitId="audiology",
        authorRole="physician" if key == "hearing-contact" else "audiologist",
        authoredAt=when, clinicalTime=when,
        sourcePayload={"documentType": title, "conditionEpisodeId": "recorded-hearing-episode-1",
                       "timeZone": "Europe/Helsinki", "content": content},
    ) for key, record, when, operation, predecessor, title, content in specifications]


async def probe(output: Path, replay_cache: Path | None = None):
    output.mkdir(parents=True, exist_ok=True)
    loaded = Settings.load()
    if not replay_cache and (not loaded.api_key or not loaded.api_base_url):
        raise RuntimeError("The model configuration is missing; no request was sent.")
    service = GeneratorService(replace(loaded, database=output / "probe.sqlite3",
                                       api_key="" if replay_cache else loaded.api_key))
    if replay_cache:
        from scripts.evaluate_generator import OfflineExtractor
        connection = sqlite3.connect(replay_cache.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            for key, extraction, metrics in connection.execute("SELECT cache_key,extraction_json,metrics_json FROM extraction_cache"):
                service.store.put_cached(key, json.loads(extraction), json.loads(metrics))
        finally:
            connection.close()
        service.extractor = OfflineExtractor(service.extractor)
    patient_id = "generic-hearing-probe"
    report = {"kind": "cached_live_model_replay" if replay_cache else "live_model_engineering_probe", "model": loaded.model, "steps": [],
              "limits": "Short fictional engineering records; not evidence of all-disease or clinical validation."}
    try:
        for index, source in enumerate(records(), 1):
            request = IngestRequest(patient_id=patient_id, delivery_id=f"probe-{index}",
                received_at=source.authoredAt, records=[source],
                patient_bindings=[{"systemId": "engineering-probe", "sourcePatientId": "fictional-hearing", "patientId": patient_id}])
            result = await service.ingest(request, review=True)
            service.store.decide_proposal(patient_id, result["proposal"]["proposal_id"], "approved")
            view = service.store.published_view(patient_id)
            (output / f"{index:02d}-view.json").write_text(json.dumps(view, indent=2, ensure_ascii=False), encoding="utf-8")
            report["steps"].append({"source_key": source.key, "metrics": result["metrics"],
                "summary": view.get("patient_summary"), "tracks": [
                    {"id": track["id"], "title": track["title"], "activities": [
                        {"id": activity["id"], "source_keys": activity["source_keys"],
                         "patient_display": activity.get("patient_display")} for activity in track["activities"]]}
                    for track in view["tracks"]], "issues": view.get("issues", [])})
            print(json.dumps({"step": index, "source": source.key, "tracks": [t["id"] for t in view["tracks"]],
                              "facts": view["summary"]["fact_count"], "failed_sources": result["metrics"]["failed_sources"]}), flush=True)
        report["model_calls"] = service.store.get_calls()
    finally:
        await service.close()
        (output / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--replay-cache", type=Path,
                        help="Reuse observed model answers read-only; missing answers fail without network access.")
    args = parser.parse_args()
    asyncio.run(probe(args.output.resolve(), args.replay_cache))
