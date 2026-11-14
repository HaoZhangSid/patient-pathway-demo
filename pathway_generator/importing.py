"""Source-only record trials and a small text/JSON import boundary.

This is deliberately not a hospital adapter. Imported records use a separate
patient namespace and enter the normal extraction and confirmation pipeline.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import date, datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .cases import _check_boundary
from .config import ROOT
from .models import IngestRequest, SourceEnvelope


MAX_IMPORT_BYTES = 1_000_000
MAX_IMPORT_RECORDS = 50
IMPORT_ID = re.compile(r"import-[0-9a-f]{32}\Z")
_DERIVED_KEYS = {"facts", "tracks", "next_actions", "patient_summary", "patient_display",
                 "explanation_ids", "explanation_ids_by_audience", "changes", "generation"}


class RecordImport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    content: str = Field(min_length=1, max_length=MAX_IMPORT_BYTES)
    filename: str | None = Field(default=None, max_length=255)
    patient_id: str | None = Field(default=None, max_length=80)
    patient_name: str | None = Field(default=None, max_length=120)
    record_date: str | None = Field(default=None, max_length=40)


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _source_only(value):
    _check_boundary(value)
    if isinstance(value, dict):
        if _DERIVED_KEYS.intersection(value):
            raise ValueError("Import source records, not extracted facts or a generated pathway.")
        for item in value.values():
            _source_only(item)
    elif isinstance(value, list):
        for item in value:
            _source_only(item)


def _date_value(value):
    if not value:
        return None
    value = str(value).strip()
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            date.fromisoformat(value)
            return value
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.utcoffset() is not None:
            return value
    except ValueError:
        pass
    raise ValueError("Record date must be a calendar date (YYYY-MM-DD) or a date and time with a UTC offset.")


def _record_date(payload, supplied):
    if supplied:
        return _date_value(supplied)
    # These are record metadata, not arbitrary dates found in appointment text.
    for key in ("clinicalTime", "recordDate", "documentDate", "authoredAt"):
        value = payload.get(key)
        if value:
            return _date_value(value)
    text = str(payload.get("content") or "")
    match = re.search(r"(?im)^\s*(?:record(?:\s+date)?|document\s+date|date|recorded|authored)\s*:\s*"
                      r"(\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:\d{2}))?)\s*$", text)
    if match:
        return _date_value(match.group(1))
    raise ValueError("Record date is not provided. Add the record's date; an appointment date is not a record date.")


def _rows(value):
    if isinstance(value, dict):
        if isinstance(value.get("sourceRecords"), list):
            return value["sourceRecords"]
        if isinstance(value.get("records"), list):
            return value["records"]
        if value.get("resourceType") == "Bundle":
            raise ValueError("FHIR Bundle import is not supported here. Use source-record JSON or plain text.")
        return [value]
    if isinstance(value, list):
        return value
    raise ValueError("JSON must contain a source record or a list of source records.")


def prepare_import(body: RecordImport, patient_id: str, *, previous_sources=(), received_at=None):
    """Wrap source material without requiring callers to construct fact fields."""
    if not IMPORT_ID.fullmatch(patient_id):
        raise ValueError("Imported records must use their own patient record.")
    if len(body.content.encode("utf-8")) > MAX_IMPORT_BYTES:
        raise ValueError("Choose a text or JSON file smaller than 1 MB.")
    content = body.content.strip().lstrip("\ufeff")
    if not content:
        raise ValueError("Paste a record or choose a text or JSON file first.")
    filename = (body.filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    suffix = Path(filename).suffix.lower()
    if suffix and suffix not in {".txt", ".json"}:
        raise ValueError("Choose a .txt or .json source file. PDF and other document formats are not supported here.")
    as_json = suffix == ".json" or content.startswith(("{", "["))
    if as_json:
        try:
            value = json.loads(content)
        except (ValueError, RecursionError):
            raise ValueError("This JSON cannot be read. Check the file or paste the original record as text.") from None
        _source_only(value)
        rows = _rows(value)
    else:
        rows = [{"documentType": filename or "Imported care record", "content": content}]
    if not 1 <= len(rows) <= MAX_IMPORT_RECORDS:
        raise ValueError("Import between 1 and 50 source records at a time.")
    if not all(isinstance(row, dict) and row for row in rows):
        raise ValueError("Each source record must be a non-empty JSON object.")
    received_at = received_at or datetime.now(timezone.utc).isoformat()
    old = {row["key"]: row for row in previous_sources}
    sources = []
    patients_by_system = {}
    for row in rows:
        if {"identity", "sourcePayload", "revisionId"}.issubset(row):
            try:
                source = SourceEnvelope.model_validate(row)
            except ValidationError as exc:
                raise ValueError("The source record envelope is incomplete: " + str(exc.errors()[0]["loc"][0])) from None
            _source_only(source.sourcePayload)
            original_system = source.identity.systemId
            original_patient = source.identity.sourcePatientId
            patients_by_system.setdefault(original_system, set()).add(original_patient)
            # Keep document/revision IDs and predecessor edges. Namespace the
            # source system so imports cannot rebind an active demo patient.
            source = source.model_copy(deep=True)
            source.identity.systemId = f"record-import:{patient_id}:{original_system}"
        else:
            payload = deepcopy(row)
            when = _record_date(payload, body.record_date)
            digest = sha256(_canonical([payload, when]).encode()).hexdigest()[:24]
            key = "import-source-" + digest
            if key in old:
                # A retry of the same plain source reuses its original wrapper
                # metadata; receiving it again must not create an immutable
                # revision conflict merely because today's clock changed.
                source = SourceEnvelope.model_validate({k: old[key][k] for k in SourceEnvelope.model_fields if k in old[key]})
            else:
                authored = payload.get("authoredAt")
                authored = _date_value(authored) if authored else None
                if authored and "T" not in authored:
                    authored = None
                source = SourceEnvelope(
                    key=key, identity={"systemId": f"record-import:{patient_id}", "sourcePatientId": patient_id, "recordId": key},
                    revisionId="original", operation="create", organizationId="imported-source", unitId="not-provided",
                    authorRole=str(payload.get("authorRole") or "Source author not provided"),
                    authoredAt=authored or received_at, clinicalTime=when,
                    clinicalTimeMeaning="Recorded source date; wrapper authoring time is the import time when original authoring time is absent",
                    sourcePayload=payload,
                )
        sources.append(source)
    if any(len(patient_ids) > 1 for patient_ids in patients_by_system.values()):
        raise ValueError("These records identify more than one patient in the same source system. Import one patient's records at a time.")
    if len({source.key for source in sources}) != len(sources):
        raise ValueError("This import repeats a source record key. Keep each source revision once.")
    bindings = list({(source.identity.systemId, source.identity.sourcePatientId): {
        "systemId": source.identity.systemId, "sourcePatientId": source.identity.sourcePatientId, "patientId": patient_id,
    } for source in sources}.values())
    return IngestRequest(patient_id=patient_id, delivery_id="record-import-" + uuid4().hex,
        received_at=received_at, records=sources, patient_bindings=bindings,
        mode="incremental", history_completeness="latest_only")


class RecordTrial:
    def __init__(self, path: Path):
        package = json.loads(path.read_text(encoding="utf-8"))
        self.id = package["id"]
        self.patient_id = package["patient_id"]
        self.name = package["name"]
        self.description = package["description"]
        self.records = [SourceEnvelope.model_validate(row) for row in package["records"]]
        for source in self.records:
            _source_only(source.sourcePayload)

    def metadata(self, received_keys=()):
        keys = set(received_keys)
        completed = sum(source.key in keys for source in self.records)
        return {"id": self.id, "patient_id": self.patient_id, "name": self.name,
            "description": self.description, "delivery_count": len(self.records),
            "progress": {"completed": completed, "total": len(self.records)},
            "next_record_title": next((source.sourcePayload.get("documentType", "Care record") for source in self.records if source.key not in keys), None),
            "patient_url": "/patient/" + self.patient_id}

    def request(self, indexes, *, historical=False):
        sources = [self.records[index] for index in indexes]
        bindings = list({(source.identity.systemId, source.identity.sourcePatientId): {
            "systemId": source.identity.systemId, "sourcePatientId": source.identity.sourcePatientId, "patientId": self.patient_id,
        } for source in sources}.values())
        return IngestRequest(patient_id=self.patient_id,
            delivery_id="record-trial-" + self.id + ("-all" if historical else "-" + str(indexes[0] + 1)),
            received_at=max((source.authoredAt for source in sources), key=lambda value: datetime.fromisoformat(value.replace("Z", "+00:00"))),
            records=sources, patient_bindings=bindings,
            mode="historical_import" if historical else "incremental")


def load_record_trials():
    folder = ROOT / "data" / "synthetic" / "record-trials"
    return {"hearing": RecordTrial(folder / "hearing.sources.json")}
