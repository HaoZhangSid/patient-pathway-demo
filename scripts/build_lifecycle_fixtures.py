"""Author the two isolated source-lifecycle fixture packages, not pathways.

The booking map is an AI-reviewed authoring artifact. It is never sent to the
raw-record extractor. Additional structured messages are fictional source
records authored here, not recovered hospital data or extraction model output.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / "data/synthetic/lifecycle"
AUTHORING = DEST / "authoring/booking-source-map.json"
AUDIT_FIELDS = {"recordType", "arrangementId", "patientIdAtSource", "authoringOrigin", "originDocumentId", "completionSourceId", "completionEvidenceClinicalTime", "completionTimeMeaning", "implementationEvidenceSourceId", "performanceSourceId", "prescriptionSourceId", "originalSourceRecordKey"}
CONTEXT_FIELDS = {"originQuote", "completionQuote", "implementationEvidence"}


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def file_digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def shifted(value, minutes=0, days=0):
    return (datetime.fromisoformat(value) + timedelta(minutes=minutes, days=days)).isoformat()


def leaves(value, pointer=""):
    if isinstance(value, (dict, list)) and not value:
        yield pointer, value
    elif isinstance(value, dict):
        for key, child in value.items():
            yield from leaves(child, pointer + "/" + str(key).replace("~", "~0").replace("/", "~1"))
    elif isinstance(value, list):
        for i, child in enumerate(value):
            yield from leaves(child, pointer + "/" + str(i))
    else:
        yield pointer, value


def fact_ledger(pack, input_hash, payloads):
    entries = []
    for record in pack["records"]:
        if "sourceRef" in record:
            entries.append({"recordKey": record["key"], "basis": "base_coverage_ledger", "baseSourceRecordId": record["sourceRef"]["sourceRecordId"], "facts": []})
            continue
        payload = payloads[record["key"]]
        target_ids = sorted({target for row in record["coverage"] for target in row["pathwayTargets"]}) or ["source-history"]
        facts = []
        for pointer, value in leaves(payload):
            field = pointer.split("/")[1]
            if pointer == "/content":
                boundaries = [0] + [m.end() for m in re.finditer(r"\r?\n|\\n|(?<=[.!?;])\s+(?=[A-Z])", value)] + [len(value)]
                for a, b in zip(boundaries, boundaries[1:]):
                    if value[a:b].strip():
                        facts.append({"evidence": {"pointer": pointer, "start": a, "end": b, "quote": value[a:b]},
                                      "disposition": "pathway_fact", "pathwayTargets": target_ids})
                continue
            disposition = "identity_or_audit" if field in AUDIT_FIELDS else "historical_context" if field in CONTEXT_FIELDS else "documented_unknown" if value is None else "pathway_fact"
            facts.append({"evidence": {"pointer": pointer, "value": value}, "disposition": disposition,
                          "pathwayTargets": [] if disposition == "identity_or_audit" else target_ids})
        for i, fact in enumerate(facts, 1):
            fact["factId"] = record["key"] + f"-fact-{i:03d}"
        entries.append({"recordKey": record["key"], "basis": "inline_source", "facts": facts})
    return {"formatVersion": "1.0", "inputsSha256": input_hash,
            "reviewType": "AI_reviewed_source_fact_inventory_with_exact_field_and_text_evidence",
            "coverageMeaning": "Field and text-span accounting; automated matching alone does not prove clinical completeness. Existing source documents retain their original detailed case ledgers.",
            "records": entries}


def field_coverage(payload, targets):
    result = []
    for pointer, value in leaves(payload):
        field = pointer.split("/")[1]
        disposition = "identity_or_audit" if field in AUDIT_FIELDS else "historical_context" if field in CONTEXT_FIELDS else "source_text_in_fact_ledger" if field == "content" else "documented_unknown" if value is None else "pathway_fact"
        result.append({"pointer": pointer, "value": value, "disposition": disposition,
                       "pathwayTargets": [] if disposition == "identity_or_audit" else targets})
    return result


def arrangement_unknowns(normalized):
    """Retain authored unknowns and add a missing activity end when needed."""
    return list(normalized.get("unknowns", [])) + (
        ["The activity end is not documented."] if normalized["end"] is None else []
    )


def main():
    audit = json.loads(AUTHORING.read_text(encoding="utf-8"))
    orgs = audit["providerGroups"] + [{"groupId": "org-demo-discharge-pharmacy", "name": "Regional hospital discharge pharmacy"}]
    directory = {
        "formatVersion": "1.0", "identityOrigin": "authored_fictional_directory_not_named_hospital_identifiers",
        "availabilityScope": "Baseline deliveries only; isolated scenarios may receive additional sources.",
        "organizations": [{"organizationId": x["groupId"], "name": x["name"], "kind": "public_care_or_associated_service", "synthetic": True,
                           # 院区地址、入口、服务点和楼层图是虚构目录资料，供预约详情显示“在哪里”。
                           **({"sites": x["sites"]} if x.get("sites") else {})} for x in orgs],
        "systems": [{"systemId": "system-" + x["groupId"][9:], "organizationId": x["groupId"]} for x in orgs],
        "units": [{"unitId": "unit-" + x["groupId"][9:], "organizationId": x["groupId"], "name": x["name"] + " source unit"} for x in orgs],
        "sourceAvailability": [],
    }
    paths = [ROOT / "data/synthetic/case-a-influenza-v0.1.json", ROOT / "data/synthetic/case-b-type1-diabetes-foot-debridement-v0.1.json"]
    # Repair declarations without altering any patient-specific clinical text.
    for path in paths:
        fixture = json.loads(path.read_text(encoding="utf-8"))
        fixture["replayTests"] = [{
            "testId": "replay-" + fixture["patient"]["id"] + "-complete-timeline",
            "completeTimeline": True,
            "eventIds": [e["eventId"] for e in sorted(fixture["inputEvents"], key=lambda e: datetime.fromisoformat(e["receivedAt"]))],
            "expectedBehavior": "All source arrivals are covered in received order; current-stage and next-action expectations remain separate evaluation answers.",
            "generatorStatus": "declared_not_run_generator_not_implemented",
        }]
        write(path, fixture)
    audit["fixtureHashes"] = {p.name: file_digest(p) for p in paths}
    write(AUTHORING, audit)
    for path, name in zip(paths, ("influenza", "type1-diabetes")):
        fixture = json.loads(path.read_text(encoding="utf-8"))
        patient = fixture["patient"]["id"]
        for system in directory["systems"]:
            directory["sourceAvailability"].append({
                "caseId": name, "systemId": system["systemId"],
                "coverageStart": min(s["clinicalTime"] for s in fixture["sourceRecords"]),
                "coverageEnd": max(s["clinicalTime"] for s in fixture["sourceRecords"]),
                "lastReceivedAt": max(s["receivedAt"] for s in fixture["sourceRecords"]),
                "state": "supplied_for_declared_scope" if (name == "type1-diabetes" or system["organizationId"] in {"org-demo-north-health-centre", "org-demo-clinical-microbiology"}) else "not_connected",
                "scopeNote": "Only the declared fictional care journey is supplied; absence outside it is unknown. System-specific dates are refined in the package summary.",
            })
    write(DEST / "provider-directory.json", directory)
    for path, name in zip(paths, ("influenza", "type1-diabetes")):
        build_case(path, name, audit, directory)
    # Availability describes each actual provider feed, not the whole case date
    # range copied onto every institution.
    directory["sourceAvailability"] = []
    for name in ("influenza", "type1-diabetes"):
        pack = json.loads((DEST / (name + ".inputs.json")).read_text(encoding="utf-8"))
        bykey = {r["key"]: r for r in pack["records"]}
        for system in directory["systems"]:
            delivered = [(bykey[k], d) for d in pack["baselineDeliveries"] for k in d["recordKeys"]
                         if bykey[k]["identity"]["systemId"] == system["systemId"]]
            directory["sourceAvailability"].append({
                "caseId": name, "systemId": system["systemId"],
                "coverageStart": min((r["clinicalTime"] for r, _ in delivered), default=None),
                "coverageEnd": max((r["clinicalTime"] for r, _ in delivered), default=None),
                "lastReceivedAt": max((d["receivedAt"] for _, d in delivered), default=None),
                "state": "supplied_for_declared_scope" if delivered else "not_connected",
                "scopeNote": "These dates bound supplied fictional source records only; they do not assert continuous or universal data coverage."})
    write(DEST / "provider-directory.json", directory)
    for name in ("influenza", "type1-diabetes"):
        inputpath = DEST / (name + ".inputs.json")
        pack = json.loads(inputpath.read_text(encoding="utf-8"))
        pack["providerDirectorySha256"] = file_digest(DEST / "provider-directory.json")
        write(inputpath, pack)
        expectedpath = DEST / (name + ".expectations.json")
        expected = json.loads(expectedpath.read_text(encoding="utf-8"))
        expected["inputsSha256"] = file_digest(inputpath)
        write(expectedpath, expected)
        # Directory hash changed after per-feed availability was calculated.
        ledgerpath = DEST / pack["factCoverageLedgerPath"]
        ledger = json.loads(ledgerpath.read_text(encoding="utf-8"))
        ledger["inputsSha256"] = file_digest(inputpath)
        write(ledgerpath, ledger)


def build_case(path, name, audit, directory):
    fixture = json.loads(path.read_text(encoding="utf-8"))
    pid = fixture["patient"]["id"]
    sources = {s["id"]: s for s in fixture["sourceRecords"]}
    base_ledger = json.loads((ROOT / "data/synthetic/coverage" / (path.stem + ".coverage.json")).read_text(encoding="utf-8"))
    source_targets = {entry["sourceRecordId"]: sorted({target for fact in entry["facts"] for target in fact.get("pathwayNodeIds", [])}) for entry in base_ledger["sourceRecords"]}
    records, baseline = [], []
    mappings = {m["sourceRecordId"]: m["providerGroup"] for m in audit["sourceProviderMappingProposals"]}
    bindings = [{"systemId": s["systemId"], "sourcePatientId": name + "-local-001", "patientId": pid} for s in directory["systems"]]
    # The same local number deliberately exists at different systems. The system
    # namespace, not the local value or demographic resemblance, identifies it.
    system_org = {s["systemId"]: s["organizationId"] for s in directory["systems"]}
    def ids(org):
        return "system-" + org[9:], "unit-" + org[9:]
    def record(key, org, time, payload=None, source=None, logical=None, revision="original", predecessor=None, operation="create", links=None, targets=None, author=None):
        sysid, unit = ids(org)
        value = {"key": key, "identity": {"systemId": sysid, "sourcePatientId": name + "-local-001", "recordId": logical or key},
                 "revisionId": revision, "predecessorRevisionId": predecessor, "operation": operation,
                 "organizationId": org, "unitId": unit, "authorRole": author or "Scheduling nurse",
                 "authoredAt": time, "clinicalTime": time, "links": links or [], "coverage": []}
        if source:
            value["sourceRef"] = {"sourceRecordId": source["id"], "contentHash": source["contentHash"]}
            resolved = {k: v for k, v in source.items() if k != "authoringRevision"}
            value["clinicalTime"], value["authoredAt"], value["authorRole"] = source["clinicalTime"], source["authoredAt"], source["authorRole"]
        else:
            value["sourcePayload"] = payload
            resolved = payload
            value["coverage"] = field_coverage(payload, targets or ["source-history"])
        value["payloadHash"] = digest(resolved)
        records.append(value)
        return key
    def revise(oldkey, key, when, operation, changes=None, content=None, revision=None, org=None, links=None):
        old = next(r for r in records if r["key"] == oldkey)
        payload = copy.deepcopy(old.get("sourcePayload") or {k: v for k, v in sources[old["sourceRef"]["sourceRecordId"]].items() if k != "authoringRevision"})
        if "sourceRef" in old:
            # Preserve the complete original note as content while making the
            # amendment an explicit new hospital source revision.
            payload = {"recordType": "ClinicalDocument", "documentType": payload["documentType"], "content": payload["content"]}
        payload.update(changes or {})
        if content is not None:
            payload["content"] = content
        targets = sorted({target for row in old["coverage"] for target in row["pathwayTargets"]})
        if "sourceRef" in old:
            targets = source_targets[sources[old["sourceRef"]["sourceRecordId"]]["sourceRecordId"]]
        key = record(key, org or old["organizationId"], when, payload=payload,
                     logical=old["identity"]["recordId"], revision=revision or key,
                     predecessor=old["revisionId"], operation=operation,
                     links=links if links is not None else copy.deepcopy(old["links"]),
                     targets=targets or ["source-history"], author=old["authorRole"])
        updated = records[-1]
        updated["clinicalTime"] = old["clinicalTime"]
        updated["revisionEffectiveAt"] = when
        updated["clinicalTimeMeaning"] = "original_record_clinical_context; authoredAt and revisionEffectiveAt identify this update"
        return key
    additions = {}
    for source in sources.values():
        record(source["id"], mappings[source["id"]], source["authoredAt"], source=source,
               logical=source["sourceRecordId"])
    # 这些是维护中的作者定义关系；重建不能丢失既有来源关联。
    index = {r["key"]: r for r in records}
    if name == "influenza":
        index["doc-flu-003-specimen-collection"]["links"].append({
            "relation": "fulfills-order", "recordKey": "doc-flu-002-physician-assessment"})
    if name == "type1-diabetes":
        index["doc-t1d-021-wound-healed"]["links"].append({
            "relation": "ends-instruction", "recordKey": "doc-t1d-029-discharge-care-instructions",
            "targetText": "Use the shoe whenever standing or walking"})
    arrangements = [a for a in audit["arrangements"] if a["patientId"] == pid]
    for arrangement in arrangements:
        sid, norm = arrangement["sourceRecordId"], arrangement["normalized"]
        assert arrangement["quote"] in sources[sid]["content"]
        org = arrangement["providerGroup"]
        payload = {"recordType": "HospitalArrangement", "arrangementId": arrangement["arrangementId"],
                   "patientIdAtSource": name + "-local-001", "kind": norm["kind"], "status": norm["status"],
                   "scheduledStart": norm["start"], "scheduledEnd": norm["end"], "arrivalTime": norm["arrival"],
                   "periodMeaning": norm["periodMeaning"], "location": norm["location"],
                   # 服务类型和联系方式对应 FHIR Appointment.serviceType 与是否远程；是否需要空腹是预约附带的
                   # 准备要求（not_required / required）。作者没写就不出现（未知）。
                   **{field: norm[field] for field in ("serviceType", "contactMode", "fasting") if norm.get(field)},
                   "preparation": norm["preparation"], "content": arrangement["quote"],
                   "originDocumentId": sid, "originQuote": arrangement["quote"],
                   "unknowns": arrangement_unknowns(norm),
                   "authoringOrigin": "new_fictional_structured_scheduling_message_consistent_with_case_source"}
        key = "arr-" + arrangement["arrangementId"] + "-original"
        record(key, org, sources[sid]["authoredAt"], payload=payload, logical="ARR-" + arrangement["arrangementId"],
               targets=norm["nodeIds"], links=[{"relation": "corroborates-same-arrangement", "recordKey": sid}], author=sources[sid]["authorRole"])
        additions.setdefault(sid, []).append(key)
        completion = arrangement["completionEvidence"]
        # Aggregate community-nursing summaries do not prove a signed individual visit.
        if completion and norm["kind"] in {"appointment", "expected_contact_window", "procedure_order", "urgent_referral_and_transfer", "device_management_order", "monitoring_order"}:
            csid = completion["sourceRecordId"]
            assert completion["quote"] in sources[csid]["content"]
            ckey = "arr-" + arrangement["arrangementId"] + "-fulfilled"
            revise(key, ckey, sources[csid]["authoredAt"], "amend",
                   {"status": "fulfilled", "completionSourceId": csid,
                    "completionEvidenceClinicalTime": completion["clinicalTime"],
                    "completionTimeMeaning": "source_clinical_time_not_inferred_start_or_end",
                    "completionQuote": completion["quote"]},
                   content=arrangement["quote"] + "\nCompletion record: " + completion["quote"], revision="fulfilled")
            additions.setdefault(csid, []).append(ckey)
            records[-1]["authorRole"] = sources[csid]["authorRole"]
    if name == "influenza":
        # 作者补明实际随访与原预约的关系；不改随访原文或预约状态。
        index = {r["key"]: r for r in records}
        booking = index["arr-flu-follow-up-original"]
        actual = index["doc-flu-007-follow-up"]
        own_quote = "Planned nurse follow-up call completed on 10 February 2026."
        assert sources[actual["key"]]["content"].count(own_quote) == 1
        actual["links"].append({
            "relation": "fulfills-arrangement", "recordKey": booking["key"],
            "targetSystemId": booking["identity"]["systemId"],
            "targetSourcePatientId": booking["identity"]["sourcePatientId"],
            "targetRecordId": booking["identity"]["recordId"],
            "revisionId": booking["revisionId"],
            "targetArrangementId": booking["sourcePayload"]["arrangementId"],
            "ownQuote": own_quote, "targetText": booking["sourcePayload"]["preparation"],
        })
    if name == "type1-diabetes":
        index = {r["key"]: r for r in records}
        def relate(key, relation, other):
            index[key]["links"].append({"relation": relation, "recordKey": other})
        relate("arr-t1d-mri-original", "based-on-order", "arr-t1d-mri-request-original")
        relate("arr-t1d-mri-device-original", "supports-booking", "arr-t1d-mri-original")
        relate("arr-t1d-mri-device-fulfilled", "supports-booking", "arr-t1d-mri-original")
        relate("arr-t1d-mri-fulfilled", "fulfills-order", "arr-t1d-mri-request-original")
        relate("doc-t1d-034-mri-device-completion", "performance-of", "arr-t1d-mri-original")
        relate("doc-t1d-034-mri-device-completion", "fulfills-device-plan", "arr-t1d-mri-device-original")
        relate("doc-t1d-013-operative-note", "fulfills-order", "arr-t1d-surgery-original")
        relate("doc-t1d-013-operative-note", "advances-beyond-preparation-context", "arr-t1d-theatre-transfer-original")
        relate("doc-t1d-030-ward-diabetes-chart", "fulfills-monitoring-order", "arr-t1d-postmeal-recheck-original")
        relate("doc-t1d-006-emergency-assessment", "fulfills-referral", "arr-t1d-ed-referral-original")
        relate("doc-t1d-014-mri-report", "report-of", "arr-t1d-mri-original")
        relate("doc-t1d-032-community-wound-summary", "handover-from", "doc-t1d-029-discharge-care-instructions")
        relate("arr-t1d-daily-continued-original", "continues-plan", "arr-t1d-daily-initial-original")
        relate("arr-t1d-mwf-dressings-original", "supersedes-plan", "arr-t1d-daily-continued-original")
        relate("arr-t1d-weekly-conditional-original", "conditional-successor-plan", "arr-t1d-mwf-dressings-original")
        relate("doc-t1d-018-antibiotic-order", "replaces-order", "doc-t1d-027-iv-antibiotic-order")
        relate("doc-t1d-028-iv-administration-chart", "stops-order", "doc-t1d-027-iv-antibiotic-order")
        relate("doc-t1d-028-iv-administration-chart", "administrations-of", "doc-t1d-027-iv-antibiotic-order")
        mk = revise("arr-t1d-mri-request-original", "arr-t1d-mri-request-fulfilled", sources["doc-t1d-034-mri-device-completion"]["authoredAt"], "amend",
                    {"status": "fulfilled", "performanceSourceId": "doc-t1d-034-mri-device-completion",
                     "performedStart": "2025-10-07T11:05:00+03:00", "performedEnd": "2025-10-07T11:35:00+03:00"},
                    content="The requested foot MRI was performed from 11:05 to 11:35 on 7 October, as recorded in the signed MRI handover chart. The diagnostic report was still pending at that handover.")
        additions.setdefault("doc-t1d-034-mri-device-completion", []).append(mk)
        records[-1]["authorRole"] = sources["doc-t1d-034-mri-device-completion"]["authorRole"]
        d = index["arr-t1d-mri-device-fulfilled"]
        d["sourcePayload"]["deviceCareCompletedAt"] = "2025-10-07T13:45:00+03:00"
        d["payloadHash"] = digest(d["sourcePayload"])
        d["coverage"] = field_coverage(d["sourcePayload"], ["n-mri-device-management"])
        # Separately preserve the scan interval and the later device-care period.
        mri = index["arr-t1d-mri-fulfilled"]
        mri["sourcePayload"].update({"performedStart": "2025-10-07T11:05:00+03:00", "performedEnd": "2025-10-07T11:35:00+03:00",
                                    "deviceCareCompletedAt": "2025-10-07T13:45:00+03:00"})
        mri["payloadHash"] = digest(mri["sourcePayload"])
        mri["coverage"] = field_coverage(mri["sourcePayload"], ["n-mri-device-management"])
        summary = "doc-t1d-032-community-wound-summary"
        for aid, status, end in (("t1d-daily-initial", "completed", "2025-10-10"),
                                 ("t1d-daily-continued", "completed", "2025-10-19"),
                                 ("t1d-mwf-dressings", "completed", "2025-11-05"),
                                 ("t1d-weekly-conditional", "implemented", None)):
            old = "arr-" + aid + "-original"
            new = "arr-" + aid + "-implementation"
            revise(old, new, sources[summary]["authoredAt"], "amend",
                   {"status": status, "implementationEvidenceSourceId": summary, "actualCoverageEnd": end,
                    "implementationEvidence": sources[summary]["content"],
                    **({"actualCoverageStart": "2025-11-07", "criteriaConfirmed": True} if status == "implemented" else {})},
                   content=index[old]["sourcePayload"]["content"] + "\nImplementation reported in community nursing handover:\n" + sources[summary]["content"])
            additions.setdefault(summary, []).append(new)
            records[-1]["authorRole"] = sources[summary]["authorRole"]
        record("t1d-community-care-closed", "org-demo-community-nursing", "2025-11-14T09:20:00+02:00", payload={
            "recordType": "CommunityNursingClosure", "status": "completed", "effectiveDate": "2025-11-14",
            "woundStatus": "Fully epithelialized", "dressingOrdersStatus": "ended", "communityServiceStatus": "closed",
            "orderingRole": "Wound physician", "diabetesCareStatus": "continuing",
            "preventiveFootFollowUpService": "Diabetes clinic",
            "content": "Community nursing closure after the hospital wound review. The wound physician confirmed that the wound was fully epithelialized and ended the temporary wound-dressing orders on 14 November. The community nurse acknowledged the instruction and closed the temporary wound-care service. Preventive foot-risk follow-up remains with the diabetes clinic; type 1 diabetes care continues.",
            "authoringOrigin": "new_fictional_closure_source_to_make_nursing_responsibility_explicit"},
            links=[{"relation": "based-on-review", "recordKey": "doc-t1d-021-wound-healed"},
                   {"relation": "closes-plan", "recordKey": "arr-t1d-weekly-conditional-implementation"}],
            targets=["n-community-wound-care", "n-wound-resolved", "n-t1d-active"], author="Community nurse recording wound physician's closure instruction")
    for event in fixture["inputEvents"]:
        keys = []
        for sid in event["sourceRecordIds"]:
            keys.extend([sid] + additions.get(sid, []))
        baseline.append({"deliveryId": event["eventId"], "receivedAt": event["receivedAt"], "recordKeys": keys,
                         "mode": "incremental", "historyCompleteness": "full"})
    if name == "influenza":
        # 新写的个人用药说明独立到达；不能把原来缺失的药名／剂量倒填到旧记录。
        medication_quote = ("Paracetamol (Panadol) 500 mg tablets: take one tablet (500 mg) by mouth "
                            "only if needed for fever or pain, leave at least 4 hours between doses, "
                            "and take no more than 3 doses (1500 mg) in any 24 hours.")
        replacement_links = []
        for target_key, target_text, target_object in (
            ("doc-flu-005-physician-result-note",
             "use symptom-relief medicine only as discussed with the clinician and according to the product instructions.",
             "symptom-relief medicine"),
            ("doc-flu-006-patient-message", "symptom relief as discussed with the clinician.", "symptom relief"),
        ):
            assert sources[target_key]["content"].count(target_text) == 1
            target_record = next(row for row in records if row["key"] == target_key)
            replacement_links.append({
                "relation": "replaces-instruction", "recordKey": target_key,
                "targetSystemId": target_record["identity"]["systemId"],
                "targetSourcePatientId": target_record["identity"]["sourcePatientId"],
                "targetRecordId": target_record["identity"]["recordId"],
                "revisionId": "original", "targetText": target_text, "targetObject": target_object,
                "replacementQuote": medication_quote,
                "replacementObject": "Paracetamol",
            })
        clarification_payload = {
            "recordType": "ClinicalDocument", "documentType": "Physician written symptom-relief medication clarification",
            "patientId": pid, "conditionEpisodeId": sources["doc-flu-005-physician-result-note"]["conditionEpisodeId"],
            "language": "en", "organizationContext": "Finnish public health centre", "dataOrigin": "synthetic",
            "content": "\n".join([
                "Written physician clarification at 12:55 on 4 February 2026 following the result review and secure patient message; this is a written instruction, not a new telephone contact.",
                "Medication instruction: " + medication_quote,
                "Use window: This instruction applies only from 4 February 2026 at 13:00 until 6 February 2026 at 23:59, Finnish local time. Take it only when needed; there are no fixed dose times, and no dose is required when there is no fever or pain.",
                "Medicine safety: Do not take another product containing paracetamol at the same time. If fever or pain still needs medicine after this window, or if you are unsure about these instructions, request a health-centre nurse callback through this care record before taking further medicine under this instruction.",
                "Scope of clarification: This instruction replaces only the incomplete symptom-relief medicine instruction in the physician result note (source doc-flu-005-physician-result-note, revision original) and the symptom relief recap in the secure patient message (source doc-flu-006-patient-message, revision original). The original notes remain part of the record; their unspecified medicine wording is no longer the current medication instruction.",
                "Other care: The existing rest, fluids, worsening-symptom contact advice and 10 February 10:00-11:00 nurse follow-up arrangements are unchanged. The physician's recorded decisions not to prescribe an antiviral or antibiotic are unchanged; this clarification adds neither medicine.",
                "Supply and use: This written instruction does not record pharmacy dispensing, medicine administration or any dose taken by the patient.",
            ]),
        }
        # 医院系统里医生录入的用药医嘱本来就是结构化的（FHIR MedicationRequest 的剂量字段）；
        # 文档随附同一条医嘱的结构化条目，逐项对应上面的正文，患者页面由代码直接读取，不经 AI 改写。
        clarification_payload["medicationRequest"] = {
            "requestId": "flu-paracetamol-symptom-relief", "status": "active", "intent": "order",
            "medication": "Paracetamol (Panadol)", "ingredient": "paracetamol", "form": "tablet", "strength": "500 mg",
            "route": "oral", "dose": {"value": 1, "unit": "tablet"}, "asNeededFor": ["fever", "pain"],
            "minIntervalHours": 4, "maxDosesPer24Hours": 3, "maxAmountPer24Hours": "1500 mg",
            "validityPeriod": {"start": "2026-02-04T13:00:00+02:00", "end": "2026-02-06T23:59:00+02:00"},
            "additionalInstructions": ["do_not_combine_same_ingredient"],
        }
        result_note_encounter = sources["doc-flu-005-physician-result-note"].get("encounterId")
        if result_note_encounter:
            clarification_payload["encounterId"] = result_note_encounter
        key = record("flu-medication-clarification", "org-demo-north-health-centre", "2026-02-04T12:57:00+02:00", payload=clarification_payload,
                     logical="SYN-FLU-MED-CLARIFICATION-001", links=replacement_links, targets=["pathnode-flu-management-001"], author="Physician")
        authored = records[-1]
        authored["clinicalTime"] = "2026-02-04T12:55:00+02:00"
        authored["clinicalTimeMeaning"] = "time_of_written_medication_clarification_not_a_new_patient_contact"
        # 编写考据只供维护者查阅，不是病例事实或模型提取输入。
        authored["authoringOrigin"] = "new_fictional_individual_medication_instruction_not_recovered_hospital_data_or_model_output"
        authored["authoringReferences"] = [{
            "title": "Panadol 500 mg tablets: Finnish patient leaflet", "publisher": "Lääkeinfo.fi",
            "url": "https://laakeinfo.fi/api/v1/documents/93283238", "leafletDate": "2026-01-19",
            "authoringUse": "Product, strength and dose-spacing reference only. This fictional individual instruction uses a lower maximum of 1500 mg per 24 hours; it is not a patient-specific fact supplied by the reference.",
        }]
        baseline.append({"deliveryId": "flu-medication-clarification-delivery", "receivedAt": "2026-02-04T12:57:00+02:00",
                         "recordKeys": [key], "mode": "incremental", "historyCompleteness": "full"})
        # 补充的是同次随访的讨论对象，不伪造一次新的通话或更早的解释。
        follow_up = sources["doc-flu-007-follow-up"]
        old_sentence = ("The nurse reviewed the result and prior plan with the patient "
                        "and discussed the recovery with the physician.")
        assert follow_up["content"].count(old_sentence) == 1
        clarification = ("The nurse discussed the 4 February 2026 final respiratory-virus PCR report "
                         "(source doc-flu-004-pcr-report, revision original) with the patient: "
                         "influenza A RNA was detected; influenza B RNA and SARS-CoV-2 RNA were not detected. "
                         "The nurse reviewed the prior plan with the patient and discussed the recovery with the physician.")
        amended = follow_up["content"].replace(old_sentence, clarification)
        key = revise("doc-flu-007-follow-up", "flu-follow-up-report-clarification",
            "2026-02-10T10:25:00+02:00", "amend", {
                "encounterId": follow_up["encounterId"],
                "conditionEpisodeId": follow_up["conditionEpisodeId"],
                "patientId": follow_up["patientId"], "language": follow_up["language"],
                "organizationContext": follow_up["organizationContext"], "dataOrigin": "synthetic",
                "originalSourceRecordKey": follow_up["id"],
                "amendmentReason": "Clarify the exact report and three results discussed during the original follow-up call; the call, recovery assessment and plan are unchanged.",
                "authoringOrigin": "new_fictional_amendment_not_recovered_hospital_data_or_model_output",
            }, content=amended, revision="report-clarification",
            links=[*copy.deepcopy(next(r for r in records if r["key"] == "doc-flu-007-follow-up")["links"]),
                   {"relation": "discusses-report", "recordKey": "doc-flu-004-pcr-report", "revisionId": "original"}])
        baseline.append({"deliveryId": "flu-follow-up-report-clarification-delivery",
                         "receivedAt": "2026-02-10T10:27:00+02:00", "recordKeys": [key],
                         "mode": "incremental", "historyCompleteness": "full"})
        baseline.sort(key=lambda d: datetime.fromisoformat(d["receivedAt"]))
    if name == "type1-diabetes":
        # 独立的虚构排期责任说明稍后到达；原申请仍保留日期时间未知。
        mri_order = next(row for row in records if row["key"] == "arr-t1d-mri-request-original")
        scheduling_quote = (
            "The date and time for the requested foot MRI are not yet set. "
            "The hospital radiology scheduling team will arrange this foot MRI appointment, "
            "and the ward nurse will tell the patient when the appointment is available. "
            "The patient does not need to book this foot MRI. "
            "While waiting in hospital for this foot MRI, the patient can ask the ward nurse directly about the arrangement.")
        record("t1d-mri-scheduling-responsibility", "org-demo-regional-public-hospital", "2025-10-05T16:16:00+03:00", payload={
            "recordType": "ClinicalDocument", "documentType": "MRI scheduling responsibility note",
            "encounterId": "enc-emergency-2025-10-05", "conditionEpisodeId": "episode-foot-infection-001",
            "content": "MRI scheduling responsibility note\nScheduling responsibility:\n" + scheduling_quote,
            "authoringOrigin": "new_fictional_scheduling_responsibility_note_not_recovered_hospital_information"},
            logical="SYN-T1D-MRI-SCHEDULING-RESPONSIBILITY-001", author="Ward registered nurse",
            links=[{"relation": "scheduling-responsibility-for", "recordKey": mri_order["key"],
                    "revisionId": mri_order["revisionId"],
                    "targetSystemId": mri_order["identity"]["systemId"],
                    "targetSourcePatientId": mri_order["identity"]["sourcePatientId"],
                    "targetRecordId": mri_order["identity"]["recordId"],
                    "targetArrangementId": mri_order["sourcePayload"]["arrangementId"],
                    "targetText": mri_order["sourcePayload"]["content"], "ownQuote": scheduling_quote}],
            targets=["n-results-review"])
        records[-1]["clinicalTime"] = "2025-10-05T16:15:00+03:00"
        baseline.append({"deliveryId": "t1d-mri-scheduling-responsibility-delivery", "receivedAt": "2025-10-05T16:17:00+03:00",
                         "recordKeys": ["t1d-mri-scheduling-responsibility"], "mode": "incremental", "historyCompleteness": "full"})
        pharmacy = "org-demo-discharge-pharmacy"
        rx = "doc-t1d-018-antibiotic-order"
        record("t1d-pharmacy-dispense", pharmacy, "2025-10-08T14:10:00+03:00", payload={
            "recordType": "MedicationDispensing", "status": "completed", "medication": "Flucloxacillin Orion 750 mg film-coated tablets",
            "quantity": {"value": 32, "unit": "tablet"}, "prescriptionSourceId": rx,
            "preparedAt": "2025-10-08T14:00:00+03:00", "handedOverAt": "2025-10-08T14:10:00+03:00",
            "recipient": "Patient", "repeatSupply": False, "packagePresentation": None,
            "counsellingRegimenSourceId": rx,
            "counsellingTopics": ["The existing 07:00/15:00/23:00 prescription schedule", "Existing food and water instructions; no new regimen issued"],
            "administrationObserved": False,
            "content": "Discharge-pharmacy dispensing record. The pharmacist supplied 32 labelled flucloxacillin 750 mg tablets to the patient at 14:10 on 8 October against the discharge prescription, with no repeat supply. The patient received the recorded 07:00/15:00/23:00 schedule and food/water counselling already prescribed. This dispensing event records supply, not ingestion; no dose is recorded as administered by this record. Retail pack presentation is not recorded.",
            "authoringOrigin": "new_fictional_pharmacy_record_not_inferred_from_prescription"},
            links=[{"relation": "requires", "recordKey": rx}], targets=["n-discharge", "medication-supply"], author="Pharmacist")
        baseline.append({"deliveryId": "t1d-pharmacy-delivery", "receivedAt": "2025-10-08T14:15:00+03:00", "recordKeys": ["t1d-pharmacy-dispense"], "mode": "incremental", "historyCompleteness": "full"})
        baseline.append({"deliveryId": "t1d-community-closure-delivery", "receivedAt": "2025-11-14T09:25:00+02:00", "recordKeys": ["t1d-community-care-closed"], "mode": "incremental", "historyCompleteness": "full"})
        baseline.sort(key=lambda d: datetime.fromisoformat(d["receivedAt"]))
    bykey = lambda: {r["key"]: r for r in records}
    def prefix_before_source(sid):
        return next(i for i, d in enumerate(baseline) if sid in d["recordKeys"])
    def through(sid):
        return prefix_before_source(sid) + 1
    def prefix_keys(n):
        return [k for d in baseline[:n] for k in d["recordKeys"]]
    def current(keys):
        # Authoring expectation only: apply explicit, authored operations in the
        # listed causal order. This is separate from the validator's lineage audit.
        heads = {}
        for k in keys:
            r = bykey()[k]
            heads[tuple(r["identity"].values())] = k
        return sorted(heads.values())
    scenarios, expectations = [], []
    def delivery(keylist, when, label, mode="incremental", completeness="full"):
        return {"deliveryId": label, "receivedAt": when, "recordKeys": keylist, "mode": mode, "historyCompleteness": completeness}
    def view(target, change, sourcekeys, expected, preserve=None):
        return {"target": target, "change": change, "sourceKeys": sourcekeys, "expected": expected, "preserveKeys": preserve or []}
    def add(suffix, kind, n, deliveries=None, heads=None, retained=None, issues=None, checks=None, equivalence=None, processing=None):
        scenarioid = name + "-" + suffix
        rows = deliveries or []
        received = prefix_keys(n) + [k for d in rows for k in d["recordKeys"]]
        scenarios.append({"scenarioId": scenarioid, "kind": kind, "baselinePrefix": n, "excludeRemainingBaseline": True,
                          "deliveries": rows, "equivalenceGroup": equivalence,
                          **({"processingSchedule": processing} if processing else {})})
        expectations.append({"scenarioId": scenarioid, "expectedCurrentKeys": sorted(heads if heads is not None else current(received)),
                             "expectedRetainedKeys": sorted(set(retained if retained is not None else received)),
                             "expectedIssueCodes": sorted(issues or []), "patientViewChecks": checks or [view("patient-pathway", "preserve_documented_history", received, "Use only these delivered source revisions; missing later records remain unavailable.")]})
    allkeys = prefix_keys(len(baseline))
    latest = current(allkeys)
    lasttime = shifted(baseline[-1]["receivedAt"], minutes=5)
    add("sequential", "first_contact_and_incremental", len(baseline), equivalence=name + "-full-history",
        checks=[view("patient-pathway", "receive_one_at_a_time", allkeys, "At every delivery show only then-available facts. Compare the original per-event patient-view expectations for the original clinical records; supplementary source records must not add duplicate care actions.")])
    add("historical-full", "historical_import", 0,
        [delivery(allkeys, lasttime, name + "-bulk", "historical_import")], equivalence=name + "-full-history")
    add("historical-latest", "latest_only_import", 0,
        [delivery(latest, lasttime, name + "-latest", "historical_import", "latest_only")],
        issues=["missing_predecessor"] if any(bykey()[k]["predecessorRevisionId"] for k in latest) else [],
        checks=[view("historical-view", "show_current_without_invented_old_versions", latest, "Show documented care dates. A missing predecessor in a latest-only import is unavailable revision history, not proof the appointment never existed.")])
    targetarr = "flu-follow-up" if name == "influenza" else "t1d-wound-oct10"
    arrkey = "arr-" + targetarr + "-original"
    arrrecord = bykey()[arrkey]
    fork = through("doc-flu-006-patient-message" if name == "influenza" else "doc-t1d-017-discharge-summary")
    basekeys = prefix_keys(fork)
    when = shifted(baseline[fork - 1]["receivedAt"], minutes=10)
    newtime = "2026-02-10T09:30:00+02:00" if name == "influenza" else "2025-10-10T10:30:00+03:00"
    oldpayload = arrrecord["sourcePayload"]
    correction = revise(arrkey, name + "-booking-corrected", when, "correct",
        {"scheduledStart": newtime, "scheduledEnd": None,
         "arrivalTime": None if name == "influenza" else "2025-10-10T10:20:00+03:00",
         "periodMeaning": "planned_start_only_end_unknown",
         "changeReason": "The booking time sent earlier was entered incorrectly; the corrected time is the slot that was actually agreed.",
         "preparation": "No travel or fasting is needed; use the existing callback route if the agreed call is missed." if name == "influenza" else "Arrive at 10:20 with the off-loading shoe, medicine list and glucose meter. No fasting is requested."},
        content="Booking correction signed by the scheduling nurse: the earlier booking time was transcribed incorrectly. The agreed appointment is " + newtime + ". The patient was informed of the corrected record. Other recorded care remains unchanged.", revision="correction-B")
    bykey()[correction]["authorRole"] = "Scheduling nurse"
    baseheads = current(basekeys)
    replaceheads = lambda old, new: sorted([k for k in baseheads if k != old] + [new])
    preserve = [k for k in basekeys if k != arrkey]
    bchecks = [view("next-actions", "correct_booking_time", [arrkey, correction], {"start": newtime, "meaning": "record_correction_not_rescheduling"}, preserve),
               view(targetarr, "keep_item_identity", [correction], "Retain the same arrangement ID and source identity; refresh preparation only from the explicit corrected instructions.", preserve)]
    add("booking-correction", "record_correction", fork, [delivery([correction], shifted(when, minutes=1), "correct-booking")], checks=bchecks)
    movedtime = "2026-02-11T10:00:00+02:00" if name == "influenza" else "2025-10-10T14:00:00+03:00"
    moved = revise(arrkey, name + "-booking-moved", when, "reschedule", {"scheduledStart": movedtime, "scheduledEnd": None,
        "arrivalTime": None if name == "influenza" else "2025-10-10T13:50:00+03:00", "periodMeaning": "planned_start_only_end_unknown",
        "changeReason": "Service moved the booking and agreed the replacement with the patient.",
        "preparation": "No travel or fasting is needed; the existing nurse callback remains available." if name == "influenza" else "Arrive at 13:50 with the shoe, medicine list and meter. No fasting. Existing dressing and urgent-contact instructions continue; call the wound team for worsening symptoms rather than waiting."},
        content="Rescheduling notice: the service and patient agreed to move the appointment to " + movedtime + ". The old slot is replaced. No additional medicine or fasting instruction was issued.")
    add("booking-reschedule", "care_arrangement_change", fork, [delivery([moved], shifted(when, minutes=1), "move-booking")],
        checks=[view(targetarr, "replace_live_booking_keep_old_arrangement_history", [arrkey, moved], {"start": movedtime, "status": "booked"}, preserve)])
    cancelled = revise(arrkey, name + "-booking-cancelled", when, "cancel", {"status": "cancelled", "changeReason": "Patient and service cancelled this slot; replacement date not yet agreed.", "replacementBooking": None, "preparation": None},
        content="Cancellation notice: the booked slot is cancelled. The service will contact the patient to agree a replacement; there is no new date. Existing clinical care and urgent-contact instructions remain in force. This does not record recovery or completion.")
    add("booking-cancel", "appointment_cancellation", fork, [delivery([cancelled], shifted(when, minutes=1), "cancel-booking")],
        checks=[view(targetarr, "cancel_without_marking_completed", [cancelled], "Remove the cancelled slot from next actions; show that a replacement is awaiting arrangement.", preserve)])
    # Import a real prefix, then a genuinely new source and a correction. No
    # incompatible future baseline encounter is silently appended to the branch.
    prior = fork - 1
    imported = prefix_keys(prior)
    add("import-then-update", "historical_import_then_new_record_and_correction", 0,
        [delivery(imported, baseline[prior - 1]["receivedAt"], "import-existing", "historical_import"),
         copy.deepcopy(baseline[prior]), delivery([correction], shifted(when, minutes=1), "correct-after-import")], checks=bchecks)
    duplicate = copy.deepcopy(arrrecord)
    duplicate["key"] = name + "-duplicate-booking-alias"
    records.append(duplicate)
    add("duplicate", "same_revision_duplicate", fork, [delivery([duplicate["key"]], shifted(when, minutes=1), "repeat-source")],
        heads=baseheads, retained=basekeys,
        checks=[view(targetarr, "no_duplicate_card", [arrkey, duplicate["key"]], "Same identity, revision and payload is an audit repeat, not another appointment.", basekeys)])
    add("late-old", "late_predecessor", fork,
        [delivery([correction], shifted(when, minutes=1), "receive-new"), delivery([arrkey], shifted(when, minutes=2), "receive-old-again")],
        heads=replaceheads(arrkey, correction), retained=basekeys + [correction], checks=bchecks)
    add("new-before-old", "successor_before_predecessor", 0,
        [delivery([correction], shifted(when, minutes=1), "new-first"), delivery([arrkey], shifted(when, minutes=2), "old-later")],
        heads=[correction], retained=[correction, arrkey], checks=[view(targetarr, "retain_new_version_after_parent_arrives", [correction, arrkey], newtime)])
    corrupt = copy.deepcopy(arrrecord)
    corrupt["key"] = name + "-same-revision-different-payload"
    corrupt["sourcePayload"]["content"] += "\nAn incompatible second payload was transmitted under the same revision ID."
    corrupt["payloadHash"] = digest(corrupt["sourcePayload"])
    corrupt["coverage"] = field_coverage(corrupt["sourcePayload"], [targetarr])
    records.append(corrupt)
    add("revision-collision", "same_revision_incompatible_payload", fork, [delivery([corrupt["key"]], shifted(when, minutes=1), "incompatible-payload")],
        heads=baseheads, retained=basekeys, issues=["revision_payload_conflict"], checks=[view(targetarr, "retain_original_and_flag_collision", [arrkey, corrupt["key"]], "Do not silently overwrite the existing revision.", basekeys)])
    unlinked = copy.deepcopy(arrrecord)
    unlinked["key"], unlinked["identity"]["sourcePatientId"] = name + "-unlinked-patient", "UNLINKED-001"
    records.append(unlinked)
    add("identity-unlinked", "unmapped_patient", fork, [delivery([unlinked["key"]], shifted(when, minutes=1), "unknown-patient")],
        heads=baseheads, retained=basekeys, issues=["unmapped_patient"], checks=[view("patient-identity", "do_not_merge_by_similar_content", [unlinked["key"]], "Quarantine the unlinked source until an explicit patient mapping is provided.", basekeys)])
    otherorg = "org-demo-community-nursing" if name == "influenza" else "org-demo-north-health-centre"
    collision = copy.deepcopy(arrrecord)
    collision["key"] = name + "-different-system-same-local-ids"
    collision["organizationId"] = otherorg
    collision["identity"]["systemId"], collision["unitId"] = ids(otherorg)
    records.append(collision)
    add("namespace-collision", "different_system_equal_local_identifiers_and_content", fork,
        [delivery([collision["key"]], shifted(when, minutes=1), "other-source-same-ids")],
        checks=[view("source-evidence", "retain_distinct_source_identity", [arrkey, collision["key"]], "Equal local record/patient numbers and equal content from another source do not establish one source record. Do not invent a second independent clinical action either.", basekeys)])
    report = "doc-flu-004-pcr-report" if name == "influenza" else "doc-t1d-014-mri-report"
    reportfork = through("doc-flu-006-patient-message" if name == "influenza" else "doc-t1d-017-discharge-summary")
    reportkeys = prefix_keys(reportfork)
    # 原报告随附的结构化结果条目在修订版里也要随附，并与修订后的正文一致；分配给错误患者的撤回不带任何结果。
    structured_report = sources[report].get("diagnosticReport")
    def structured(status=None, values=None):
        if not structured_report:
            return {}
        entry = copy.deepcopy(structured_report)
        if status:
            entry["status"] = status
        for row in entry["results"]:
            row["value"] = (values or {}).get(row["code"], row["value"])
        return {"diagnosticReport": entry}
    amended = revise(report, name + "-report-amended", when, "amend", {**structured(),
        "amendmentReason": "Added explicit specimen collection-date metadata; the analytical findings and clinical impression are unchanged.",
        "specimenCollectionDate": "2026-02-04" if name == "influenza" else None},
        content=sources[report]["content"] + "\nAddendum: The specimen collection date was 4 February 2026, as recorded in the collection note. Analytical findings and clinical impression are unchanged. This does not issue a new diagnosis or treatment order.", revision="amended-Z")
    # An additive amendment must not invent a previous error absent from source.
    if name == "type1-diabetes":
        rec = bykey()[amended]
        rec["sourcePayload"].pop("specimenCollectionDate")
        rec["sourcePayload"].update({"amendmentReason": "Added explicit structured body-site confirmation consistent with the signed narrative.", "bodySite": "Left foot", "content": sources[report]["content"] + "\nAddendum: The examined body site is the left foot, consistent with the signed narrative. Findings and impression are unchanged; no new treatment order is issued."})
        rec["payloadHash"] = digest(rec["sourcePayload"])
        rec["coverage"] = field_coverage(rec["sourcePayload"], ["n-results-review"])
    preserved_care = [k for k in reportkeys if k != report]
    add("report-amendment", "amended_report", reportfork,
        [delivery([amended], shifted(when, minutes=1), "amended-report")],
        checks=[view("report-and-summary", "replace_report_metadata_preserve_findings_and_clinician_history", [report, amended], "Update report metadata and its dependent summary. Do not reinterpret the old physician decision.", preserved_care)])
    changed_text = (sources[report]["content"].replace("Influenza A RNA: Detected.", "Influenza A RNA: Not detected.")
                    if name == "influenza" else sources[report]["content"].replace(
                        "No residual drainable collection was identified on the MRI.",
                        "A small residual postoperative collection cannot be excluded on this review; clinical correlation is required."))
    resultcorrect = revise(report, name + "-report-result-corrected", when, "correct", {
        **(structured("corrected", {"influenza_a_rna": "not_detected"}) if name == "influenza" else {}),
        "correctionReason": "The originating service corrected the signed analytical result/impression after source reconciliation.",
        "status": "corrected"}, content=changed_text + "\nCorrection: This revised result replaces the earlier report result. The responsible clinical team has been notified. This report does not itself amend any diagnosis, prescribe medicine or cancel planned care.")
    add("report-result-correction", "material_result_correction", reportfork,
        [delivery([resultcorrect], shifted(when, minutes=1), "correct-report-result")],
        checks=[view("report-and-current-stage", "replace_current_result_check_all_dependents", [report, resultcorrect],
                     "Update the current result and any summary quoting it. Preserve dated clinician judgments as historical statements, flag current claims dependent on the superseded result, and do not silently change a diagnosis or treatment. Knowledge selection must follow a supported current diagnosis, not infer one from this result.", preserved_care)])
    if name == "influenza":
        diagnosis_review = record("flu-physician-diagnosis-revised", "org-demo-north-health-centre", shifted(when, minutes=5), payload={
            "recordType": "ClinicalDiagnosisReview", "previousDiagnosis": "Confirmed influenza A", "currentVerification": "Prior confirmation withdrawn",
            "currentAssessment": "Acute respiratory illness; cause not yet confirmed", "newMedicationOrdered": False,
            "existingCareAndFollowUp": "Continue the documented home-care and follow-up arrangements pending clinical review",
            "content": "Physician review after the originating laboratory corrected the influenza A PCR result to not detected. The physician explicitly withdraws the earlier confirmed influenza A judgment for the current assessment. The current assessment is acute respiratory illness with cause not yet confirmed. The original dated judgment remains part of the history. No replacement diagnosis or new medicine is prescribed. Continue the documented home-care, urgent-contact and booked follow-up arrangements pending review; the patient has been informed."},
            links=[{"relation": "updates-current-diagnosis", "recordKey": "doc-flu-005-physician-result-note"}, {"relation": "based-on-report", "recordKey": resultcorrect}],
            targets=["pathnode-flu-result-001", "current-stage", "diagnosis-knowledge-links"], author="General practitioner")
        add("physician-diagnosis-revision", "explicit_clinician_diagnosis_change", reportfork,
            [delivery([resultcorrect], shifted(when, minutes=1), "correct-result"), delivery([diagnosis_review], shifted(when, minutes=6), "physician-reviews-diagnosis")],
            checks=[view("current-stage", "apply_explicit_physician_reassessment", [resultcorrect, diagnosis_review, "doc-flu-005-physician-result-note"],
                         "Current assessment is respiratory illness with cause unconfirmed. Retain the earlier influenza judgment as dated history, not current confirmation. Do not generate a different diagnosis or treatment.", preserved_care),
                    view("diagnosis-knowledge-links", "update_current_disease_attribution_keep_knowledge_history", [diagnosis_review],
                         "Do not attach confirmed-influenza explanation as the patient's current confirmed diagnosis. Keep past link attribution in history and select only an applicable maintained catalog entry; do not invent a new medical article.")])
    retracted = revise(report, name + "-report-retracted", when, "retract", {**structured("entered-in-error"), "status": "entered-in-error", "retractionReason": "The source laboratory/radiology service withdrew this report pending reconciliation; no replacement result is available."},
        content=sources[report]["content"] + "\nRetraction: This report is withdrawn pending source reconciliation. Its findings must not be presented as a current verified result. Previously documented clinical actions remain in the history.")
    add("report-retraction", "report_withdrawn", reportfork, [delivery([retracted], shifted(when, minutes=1), "withdraw-report")],
        checks=[view("report-and-current-stage", "withdraw_current_report_flag_dependent_claims", [report, retracted], "Mark the source report withdrawn; do not delete the dated clinician interpretation or independently documented performed care.", preserved_care)])
    wrongpatient = revise(report, name + "-wrong-patient-retraction", when, "retract", {"status": "entered-in-error", "retractionReason": "This report was assigned to the wrong patient; replacement patient identity is not supplied."},
        content="Source correction: the earlier report was assigned to this patient in error. Remove its clinical content from this patient's current display. The correct patient's identity is not supplied; do not transfer by guessing. Other independently documented records are not retracted.")
    add("wrong-patient", "wrong_patient_record_withdrawn", reportfork, [delivery([wrongpatient], shifted(when, minutes=1), "wrong-patient-report")],
        checks=[view("patient-report", "remove_misattributed_content", [wrongpatient], "Retain an internal retraction audit but no other patient's report content on the current patient page.", preserved_care)])
    reportorg = bykey()[report]["organizationId"]
    forwardorg = "org-demo-north-health-centre" if reportorg != "org-demo-north-health-centre" else "org-demo-regional-public-hospital"
    forwarded = record(name + "-forwarded-report", forwardorg, when, payload={"recordType": "ForwardedClinicalDocument", "content": sources[report]["content"], "originalSourceRecordKey": report, "forwardingPurpose": "Care coordination; no independent test performed."},
                       links=[{"relation": "forwarded-from", "recordKey": report}], targets=["report-evidence"], author="Receiving care-team nurse")
    add("forwarded-report", "forwarded_copy", reportfork, [delivery([forwarded], shifted(when, minutes=1), "forward-report")],
        checks=[view("report-evidence", "link_to_original_not_second_confirmation", [report, forwarded], "Show a forwarded copy with the original source, not a second test or independent confirmation.", reportkeys)])
    disagreed = record(name + "-external-disagreement", forwardorg, when, payload={"recordType": "ClinicalReconciliationNote", "topic": "Confirmed versus not yet reconciled report identity", "content": "The receiving clinician cannot confirm that the imported report header matches this encounter and records the external result as unverified pending reconciliation. This differs from the originating service's final report status. No replacement diagnosis or treatment order is issued.", "resolutionStatus": "unresolved"},
                      links=[{"relation": "disagrees-with", "recordKey": report}], targets=["report-evidence", "current-stage"], author="Receiving physician")
    add("cross-provider-disagreement", "unresolved_cross_provider_conflict", reportfork, [delivery([disagreed], shifted(when, minutes=1), "provider-disagreement")],
        issues=["source_disagreement"], checks=[view("report-evidence", "show_unresolved_disagreement", [report, disagreed], "Preserve attribution and both statements; last arrival is not automatic truth.", reportkeys)])
    dependency = record(name + "-missing-report-reference", forwardorg, when, payload={"recordType": "CareCoordinationMessage", "content": "A report is referenced for care coordination, but the source report has not yet reached this service. No result is copied into this message."}, links=[{"relation": "requires", "recordKey": report}], targets=["report-availability"], author="Care-coordination nurse")
    add("missing-reference", "source_not_yet_received", 0, [delivery([dependency], shifted(when, minutes=1), "reference-before-source")], issues=["missing_reference"],
        checks=[view("report-availability", "show_not_received", [dependency], "A reference is not an available report or proof that its findings are known.")])
    add("late-reference-resolved", "referenced_source_arrives_later", 0,
        [delivery([dependency], shifted(when, minutes=1), "reference-before-source"), delivery([report], shifted(when, minutes=2), "source-arrives")],
        checks=[view("report-availability", "resolve_available_reference", [dependency, report], "Only now can this source report be read.")])
    add("stale-generation", "older_processing_finishes_after_newer", fork,
        [delivery([correction], shifted(when, minutes=1), "receive-correction")], checks=bchecks,
        processing=[{"jobId": "old-job", "sourceRevisionKeys": baseheads, "finishOrder": 2},
                    {"jobId": "new-job", "sourceRevisionKeys": replaceheads(arrkey, correction), "finishOrder": 1}])
    expectations[-1]["processingChecks"] = [{"jobId": "old-job", "expectedPublication": "reject_stale"},
                                              {"jobId": "new-job", "expectedPublication": "publish_current"}]
    if name == "type1-diabetes":
        rxkey, rxfork = "doc-t1d-018-antibiotic-order", through("doc-t1d-017-discharge-summary")
        rxkeys = prefix_keys(rxfork)
        rxwhen = "2025-10-08T13:30:00+03:00"
        # Non-dose correction deliberately keeps the tested clinical regimen;
        # changing treatment requires its own explicit fictional clinician order.
        erroneous = revise(rxkey, "t1d-prescription-erroneous-copy", rxwhen, "amend",
            {"counsellingPerformedByRole": "Prescribing physician"},
            content=sources[rxkey]["content"].replace("The ward nurse reviewed these instructions with the patient.", "The prescribing physician reviewed these instructions with the patient."))
        rxcorrect = revise(erroneous, "t1d-prescription-corrected", shifted(rxwhen, minutes=5), "correct",
            {"counsellingPerformedByRole": "Ward nurse", "correctionReason": "The preceding transcription incorrectly attributed counselling to the prescribing physician; corrected to ward nurse. Medicine, dose, quantity and dates are unchanged."},
            content=sources[rxkey]["content"] + "\nCorrection: Counselling was performed by the ward nurse, not the prescribing physician. The medicine, dose, 32-tablet quantity and treatment dates are unchanged.")
        add("prescription-correction", "prescription_record_correction", rxfork,
            [delivery([erroneous], shifted(rxwhen, minutes=1), "erroneous-transcription"), delivery([rxcorrect], shifted(rxwhen, minutes=6), "correct-prescription")],
            checks=[view("prescription-and-history", "correct_attribution_keep_regimen", [rxkey, erroneous, rxcorrect], "Correct the actually erroneous preceding revision; preserve the recorded IV administrations and operation.", [k for k in rxkeys if k != rxkey])])
        stopwhen = "2025-10-18T23:05:00+03:00"
        rxstop = revise(rxkey, "t1d-prescription-stopped", stopwhen, "stop", {"status": "completed", "stopReason": "The originally prescribed course reached its recorded final dose date; no extension or replacement medicine was ordered."},
            content="Prescription closure signed by the wound-clinic physician: the original course ends on 18 October at the prescribed final dose. Mark this order completed, with no further supply or repeat authorised. This is an order-status closure, not proof of ingestion of every tablet. The pump regimen continues unchanged.")
        bykey()[rxstop]["authorRole"] = "Wound-clinic physician"
        stopfork = through("doc-t1d-020-wound-review-week")
        add("prescription-closure", "order_status_change_not_record_correction", stopfork,
            [delivery([rxstop], shifted(stopwhen, minutes=1), "close-order")],
            checks=[view("current-medication", "close_short_course_preserve_actual_administration", [rxkey, rxstop, "t1d-pharmacy-dispense"], "Do not list the short course as ongoing. Actual IV doses and pharmacy supply remain historical; no witnessed oral administration is invented.", prefix_keys(stopfork))])
        dispensefork = next(i for i, d in enumerate(baseline) if d["deliveryId"] == "t1d-pharmacy-delivery")
        add("dispensing", "prescription_then_actual_supply", dispensefork,
            [copy.deepcopy(baseline[dispensefork])], checks=[view("medication-supply", "mark_supplied_only_after_pharmacy_record", [rxkey, "t1d-pharmacy-dispense"], {"suppliedTablets": 32, "ingestionProven": False}, prefix_keys(dispensefork))])
        add("iv-to-oral", "stop_old_order_and_start_different_order", rxfork,
            checks=[view("medication-transition", "close_iv_order_start_distinct_oral_order", ["doc-t1d-027-iv-antibiotic-order", "doc-t1d-028-iv-administration-chart", rxkey],
                         "Keep cefuroxime and flucloxacillin as separate orders linked by the explicit transition. IV doses were actually given and the IV order was stopped. The oral prescription is not proof of dispensing or ingestion; the pump regimen remains active.", ["doc-t1d-013-operative-note", "doc-t1d-026-anaesthesia-glucose-chart"])])
        nursingfork = through("doc-t1d-032-community-wound-summary")
        add("nursing-frequency", "implemented_nursing_plan_transitions", nursingfork,
            checks=[view("n-community-wound-care", "replace_old_frequencies_by_documented_implementation", ["arr-t1d-daily-initial-implementation", "arr-t1d-daily-continued-implementation", "arr-t1d-mwf-dressings-implementation", "arr-t1d-weekly-conditional-implementation", "doc-t1d-032-community-wound-summary"],
                         "Daily dressing care ended on 19 October; health-centre appointments on Mondays, Wednesdays and Fridays ran from 20 October through 5 November. Weekly review began on 7 November after the condition was assessed. Wound-clinic changes on 10 and 17 October counted as that day's single dressing change; do not show a second nursing change or simultaneous old frequencies.", ["doc-t1d-013-operative-note", "doc-t1d-028-iv-administration-chart"])])
        closurefork = next(i for i, d in enumerate(baseline) if d["deliveryId"] == "t1d-community-closure-delivery")
        add("nursing-closure", "temporary_service_closed_chronic_care_continues", closurefork,
            [copy.deepcopy(baseline[closurefork])], checks=[view("n-community-wound-care", "close_temporary_dressing_service", ["t1d-community-care-closed", "doc-t1d-021-wound-healed"],
                         "No further wound-dressing service is planned after the explicit closure. Preserve ongoing diabetes care and preventive foot-risk follow-up.", ["doc-t1d-001-baseline", "doc-t1d-024-insulin-device-plan"])])
        add("mri-before-report", "performed_test_before_diagnostic_report", through("doc-t1d-034-mri-device-completion"),
            checks=[view("n-mri-device-management", "complete_scan_and_devices_report_pending", ["doc-t1d-034-mri-device-completion", "arr-t1d-mri-request-fulfilled", "arr-t1d-mri-device-fulfilled"],
                         {"scanStart": "2025-10-07T11:05:00+03:00", "scanEnd": "2025-10-07T11:35:00+03:00", "deviceCareComplete": "2025-10-07T13:45:00+03:00", "diagnosticReport": "not_yet_received"})])
        add("mri-report-arrival", "diagnostic_report_after_performance", through("doc-t1d-014-mri-report"),
            checks=[view("n-results-review", "add_report_without_duplicate_scan", ["doc-t1d-014-mri-report", "doc-t1d-034-mri-device-completion"],
                         "Attach the radiologist report to the already completed MRI. Its authored time is not the scan time or device-care completion time.", ["arr-t1d-mri-fulfilled", "arr-t1d-mri-device-fulfilled"])])
    pack = {"formatVersion": "1.0", "caseId": name, "patientId": pid,
            "baseFixturePath": "../" + path.name, "baseFixtureSha256": file_digest(path),
            "baseCoverageLedgerPath": "../coverage/" + path.stem + ".coverage.json",
            "factCoverageLedgerPath": name + ".coverage.json",
            "providerDirectoryPath": "provider-directory.json", "providerDirectorySha256": file_digest(DEST / "provider-directory.json"),
            "patientBindings": bindings, "records": records, "baselineDeliveries": baseline, "scenarios": scenarios,
            "inputContract": "Project-specific source messages, not a certified hospital API or FHIR Bundle. Original source content and explicit structured source payloads only; no authored extraction/pathway answers.",
            "identityOrigin": "Source namespaces and revision labels are newly authored simulation identifiers, not recovered hospital version history."}
    inputpath = DEST / (name + ".inputs.json")
    write(inputpath, pack)
    write(DEST / pack["factCoverageLedgerPath"], fact_ledger(pack, file_digest(inputpath), {r["key"]: r["sourcePayload"] for r in records if "sourcePayload" in r}))
    write(DEST / (name + ".expectations.json"), {"formatVersion": "1.0", "inputsSha256": file_digest(inputpath),
          "reviewType": "authored_evaluation_expectations_not_generator_output", "scenarios": expectations})
    print(f"{name}: {len(records)} source versions, {len(baseline)} baseline deliveries, {len(scenarios)} isolated scenarios")


if __name__ == "__main__":
    main()
