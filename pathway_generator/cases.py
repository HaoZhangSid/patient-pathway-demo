"""Source-only demo deliveries. Authored pathways and evaluation answers never enter runtime."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path

from .config import ROOT
from .models import IngestRequest, SourceEnvelope

SOURCE_QUEUE_VERSION = "source-records-v1"
LEGACY_QUEUE_VERSION = "legacy-batches-v1"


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

    def _source_steps(self, keys):
        """包内每份来源单独一步；医院预约“已完成”的更新和它引用的同包临床记录合成一步，
        免得患者页停在“医生已写记录、预约却还没完成”的中间状态。"""
        steps = [[key] for key in keys]
        for key in keys:
            record = self.records.get(key)
            cited = (record.sourcePayload.get("completionSourceId") if record else None)
            if cited in keys and cited != key:
                owner = next(step for step in steps if cited in step)
                mine = next(step for step in steps if key in step)
                if owner is not mine:
                    owner.extend(mine); steps.remove(mine)
        return steps

    def source_deliveries(self, deliveries):
        """保留原包及包内顺序，每次只接收一份来源（见 _source_steps 的合并）；历史导入保持整体。"""
        result = []
        for delivery in deliveries:
            if delivery.get("mode") == "historical_import":
                result.append(deepcopy(delivery))
                continue
            for ordinal, keys in enumerate(self._source_steps(delivery["recordKeys"])):
                identity = json.dumps([self.id, delivery["deliveryId"], ordinal, keys[0] if len(keys) == 1 else keys],
                                      separators=(",", ":"))
                result.append({**deepcopy(delivery), "recordKeys": keys,
                               "deliveryId": "source-" + sha256(identity.encode()).hexdigest()[:32],
                               "parentDeliveryId": delivery["deliveryId"], "sourceOrdinal": ordinal})
        return result

    def source_baseline_prefix(self, scenario_id):
        return len(self.source_deliveries(self.baseline[:self.scenarios[scenario_id].get("baselinePrefix", 0)]))

    def queue_fingerprint(self, deliveries, mode, scenario_id=None):
        raw = {"version": SOURCE_QUEUE_VERSION, "case_id": self.id, "mode": mode,
               "scenario_id": scenario_id, "deliveries": deliveries,
               "records": {key: self.records[key].model_dump(mode="json")
                           for delivery in deliveries for key in delivery["recordKeys"]}}
        return sha256(json.dumps(raw, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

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
            "delivery_count": len(self.source_deliveries(self.baseline)), "scenarios": [
                {"id": scenario["scenarioId"], "title": titles.get(scenario["kind"], scenario["kind"]),
                 "baseline_prefix": self.source_baseline_prefix(scenario["scenarioId"])}
                for scenario in self.scenarios.values() if scenario["kind"] in featured_kinds
            ]}

    def scenario_catalog(self):
        """新启动场景的统一说明；旧运行的批次进度另行保留。"""
        options = []
        for option in self.metadata()["scenarios"]:
            definition = self.scenarios[option["id"]]
            prefix = option["baseline_prefix"]
            options.append({**option, "kind": definition["kind"],
                            "change_step": prefix + 1 if definition.get("deliveries") else None,
                            "total": len(self.source_deliveries(self.scenario_deliveries(option["id"]))),
                            "queue_version": SOURCE_QUEUE_VERSION, "queue_unit": "source_record"})
        catalog = {"version": "demo-scenario-catalog-1", "case_id": self.id,
                   "queue_version": SOURCE_QUEUE_VERSION, "queue_unit": "source_record",
                   "baseline_source_count": len(self.source_deliveries(self.baseline)), "options": options}
        signature = sha256(json.dumps(catalog, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()
        return {**catalog, "signature": signature}


def load_cases() -> dict[str, Case]:
    folder = ROOT / "data" / "synthetic" / "lifecycle"
    return {name: Case(folder / (name + ".inputs.json")) for name in ("influenza", "type1-diabetes")}
