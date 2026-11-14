"""Source-only demo deliveries. Authored pathways and evaluation answers never enter runtime."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path

from .config import ROOT
from .models import IngestRequest, SourceEnvelope


def _read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _check_boundary(value):
    forbidden = {"candidateAssertions", "demoReviewedClinicalProjections", "workflowReviewTrail", "patientView", "pathwayTemplate", "nodeStates", "savedVersions"}
    if isinstance(value, dict):
        for key, item in value.items():
            if key in forbidden or (key.startswith("expected") and key != "expectedSupplyDuration"):
                raise ValueError("Evaluation-only data cannot enter source input: " + key)
            _check_boundary(item)
    elif isinstance(value, list):
        for item in value: _check_boundary(item)


class Case:
    def __init__(self, path: Path):
        self.path = path
        package = _read(path)
        self.id, self.patient_id = package["caseId"], package["patientId"]
        base = _read((path.parent / package["baseFixturePath"]).resolve())
        # Deliberately select only raw documents and demographics from the base.
        sources = base["sourceRecords"]
        self.name = base["patient"]["name"][0]["text"]
        self.description = "Acute respiratory care" if self.id == "influenza" else "Long-term diabetes care and a foot-care episode"
        self.bindings = package["patientBindings"]
        self.baseline = sorted(
            package["baselineDeliveries"],
            key=lambda delivery: datetime.fromisoformat(delivery["receivedAt"].replace("Z", "+00:00")),
        )
        self.scenarios = {s["scenarioId"]: s for s in package["scenarios"]}
        self.records = {}
        for row in package["records"]:
            if "sourcePayload" in row:
                payload = deepcopy(row["sourcePayload"])
            else:
                ref = row["sourceRef"]
                matches = [s for s in sources if ref["sourceRecordId"] in (s.get("id"), s.get("sourceRecordId"))]
                if len(matches) != 1: raise ValueError("Ambiguous original source")
                payload = deepcopy(matches[0])
                if sha256(payload["content"].encode()).hexdigest() != ref["contentHash"]:
                    raise ValueError("Original source content changed")
            for key in ("authoringOrigin", "authoringRevision"): payload.pop(key, None)
            _check_boundary(payload)
            envelope = {k: deepcopy(row[k]) for k in SourceEnvelope.model_fields if k in row}
            envelope["sourcePayload"] = payload
            self.records[row["key"]] = SourceEnvelope.model_validate(envelope)

    def request(self, delivery: dict, patient_id: str | None = None) -> IngestRequest:
        patient_id = patient_id or self.patient_id
        return IngestRequest(patient_id=patient_id, delivery_id=delivery["deliveryId"],
            received_at=delivery["receivedAt"], records=[self.records[k] for k in delivery["recordKeys"]],
            patient_bindings=[dict(b, patientId=patient_id) for b in self.bindings],
            mode=delivery.get("mode", "incremental"), history_completeness=delivery.get("historyCompleteness", "full"))

    def scenario_deliveries(self, scenario_id: str):
        scenario = self.scenarios[scenario_id]
        deliveries = self.baseline[:scenario.get("baselinePrefix", 0)] + scenario.get("deliveries", [])
        return sorted(deliveries, key=lambda delivery: datetime.fromisoformat(delivery["receivedAt"].replace("Z", "+00:00")))

    def metadata(self):
        featured_kinds = {
            "first_contact_and_incremental",
            "record_correction",
            "care_arrangement_change",
            "appointment_cancellation",
            "material_result_correction",
            "explicit_clinician_diagnosis_change",
            "prescription_record_correction",
        }
        titles = {
            "first_contact_and_incremental": "Full care journey, one update at a time",
            "record_correction": "Correct an appointment detail",
            "care_arrangement_change": "Reschedule an appointment",
            "appointment_cancellation": "Cancel an appointment",
            "material_result_correction": "Correct a test report",
            "explicit_clinician_diagnosis_change": "Update the clinician's assessment",
            "prescription_record_correction": "Correct a prescription record",
        }
        return {"id": self.id, "patient_id": self.patient_id, "name": self.name, "description": self.description,
            "delivery_count": len(self.baseline), "scenarios": [
                {"id": scenario["scenarioId"], "title": titles.get(scenario["kind"], scenario["kind"]),
                 "baseline_prefix": scenario.get("baselinePrefix", 0)}
                for scenario in self.scenarios.values() if scenario["kind"] in featured_kinds
            ]}


def load_cases() -> dict[str, Case]:
    folder = ROOT / "data" / "synthetic" / "lifecycle"
    return {name: Case(folder / (name + ".inputs.json")) for name in ("influenza", "type1-diabetes")}
