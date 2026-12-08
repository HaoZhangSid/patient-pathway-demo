import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from scripts.validate_lifecycle_fixtures import (
    NOT_RUN, audit_store, build_source_input, file_hash, payload_hash,
    pointer_leaves, resolve_source_payload, validate_package,
)


ROOT = Path(__file__).resolve().parents[1]


def revision(key, version="r-z", predecessor=None, *, system="system-a", patient="source-patient", operation="create", payload=None, links=None):
    payload = payload or {"recordType": "Booking notice", "content": "The booked appointment is at 10:00.", "start": "2025-01-02T10:00:00+02:00", "end": None}
    return {
        "key": key, "identity": {"systemId": system, "sourcePatientId": patient, "recordId": "source-record-1"},
        "revisionId": version, "predecessorRevisionId": predecessor, "operation": operation,
        "organizationId": "org-a" if system == "system-a" else "org-b",
        "unitId": "unit-a" if system == "system-a" else "unit-b", "authorRole": "Booking nurse",
        "authoredAt": "2025-01-01T09:00:00+02:00", "clinicalTime": "2025-01-02T10:00:00+02:00",
        "sourcePayload": payload, "payloadHash": payload_hash(payload), "links": links or [],
        "coverage": [{"pointer": pointer, "value": value, "disposition": "identity_or_audit", "pathwayTargets": []}
                     for pointer, value in pointer_leaves(payload).items()],
    }


def delivery(keys, number=1, *, mode="incremental"):
    return {"deliveryId": f"delivery-{number}", "receivedAt": f"2025-01-01T10:{number:02d}:00+02:00",
            "recordKeys": keys, "mode": mode, "historyCompleteness": "full"}


class LifecycleStoreTests(unittest.TestCase):
    bindings = {("system-a", "source-patient"): "patient-1", ("system-b", "source-patient"): "patient-1"}

    def run_store(self, records, deliveries):
        return audit_store({record["key"]: record for record in records}, deliveries, self.bindings, "patient-1")

    def test_late_predecessor_does_not_replace_successor_and_pending_issue_clears(self):
        old = revision("old", "r-z")
        new = revision("new", "r-a", "r-z", operation="correct")
        result = self.run_store([old, new], [delivery(["new"]), delivery(["old"], 2)])
        self.assertEqual(result["currentKeys"], ["new"])
        self.assertEqual(result["retainedKeys"], ["new", "old"])
        self.assertEqual(result["deliveryTrace"][0]["issueCodes"], ["missing_predecessor"])
        self.assertEqual(result["issueCodes"], [])

    def test_duplicate_revision_does_not_create_a_new_clinical_record(self):
        old = revision("original")
        duplicate_alias = revision("duplicate-alias")
        result = self.run_store([old, duplicate_alias], [delivery(["original"]), delivery(["duplicate-alias"], 2)])
        self.assertEqual(result["currentKeys"], ["original"])
        self.assertEqual(result["retainedKeys"], ["original"])
        self.assertEqual(result["uniqueRevisionCount"], 1)
        self.assertEqual(result["duplicateRecordCount"], 1)

    def test_different_payload_under_same_revision_is_rejected(self):
        old = revision("original")
        bad = revision("collision", payload={"recordType": "Booking notice", "content": "Different appointment."})
        result = self.run_store([old, bad], [delivery(["original"]), delivery(["collision"], 2)])
        self.assertEqual(result["currentKeys"], ["original"])
        self.assertEqual(result["retainedKeys"], ["original"])
        self.assertEqual(result["issueCodes"], ["revision_payload_conflict"])
        self.assertEqual(result["deliveryTrace"][-1]["rejectedRecordKeys"], ["collision"])

    def test_same_payload_cannot_hide_changed_revision_metadata(self):
        for field, value in (
            ("links", [{"relation": "forwarded-from", "recordKey": "different-origin"}]),
            ("authorRole", "Different author"),
            ("authoredAt", "2025-01-01T09:30:00+02:00"),
            ("clinicalTime", "2025-01-03T10:00:00+02:00"),
        ):
            with self.subTest(field=field):
                original = revision("original")
                changed = revision("changed")
                changed[field] = value
                result = self.run_store([original, changed], [delivery(["original"]), delivery(["changed"], 2)])
                self.assertEqual(result["currentKeys"], ["original"])
                self.assertEqual(result["issueCodes"], ["revision_metadata_conflict"])

    def test_same_text_from_different_systems_is_not_deduplicated(self):
        one = revision("one")
        two = revision("two", system="system-b")
        result = self.run_store([one, two], [delivery(["one", "two"])])
        self.assertEqual(result["uniqueRevisionCount"], 2)
        self.assertEqual(result["independentOriginCount"], 2)
        self.assertEqual(result["currentKeys"], ["one", "two"])

    def test_unmapped_source_patient_is_rejected(self):
        record = revision("wrong-patient", patient="unmapped-patient")
        result = self.run_store([record], [delivery([record["key"]])])
        self.assertEqual(result["retainedKeys"], [])
        self.assertEqual(result["currentKeys"], [])
        self.assertEqual(result["issueCodes"], ["unmapped_patient"])

    def test_retraction_keeps_revision_history_but_is_inactive(self):
        original = revision("original")
        retracted = revision("retraction", "r-a", "r-z", operation="retract")
        result = self.run_store([original, retracted], [delivery(["original"]), delivery(["retraction"], 2)])
        self.assertEqual(result["currentKeys"], ["retraction"])
        self.assertEqual(result["inactiveCurrentKeys"], ["retraction"])
        self.assertEqual(result["retainedKeys"], ["original", "retraction"])
        self.assertEqual(result["independentOriginCount"], 0)

    def test_missing_required_record_is_resolved_by_later_delivery(self):
        source = revision("source", links=[{"relation": "requires", "recordKey": "required"}])
        required = revision("required", system="system-b")
        result = self.run_store([source, required], [delivery(["source"]), delivery(["required"], 2)])
        self.assertEqual(result["deliveryTrace"][0]["issueCodes"], ["missing_reference"])
        self.assertEqual(result["issueCodes"], [])

    def test_forwarded_copy_is_not_independent_confirmation(self):
        source = revision("source")
        forwarded = revision("forwarded", system="system-b", operation="forward", links=[{"relation": "forwarded-from", "recordKey": "source"}])
        result = self.run_store([source, forwarded], [delivery(["source", "forwarded"])])
        self.assertEqual(result["uniqueRevisionCount"], 2)
        self.assertEqual(result["independentOriginCount"], 1)
        self.assertEqual(result["originGroups"][0]["recordKeys"], ["forwarded", "source"])

    def test_clinical_disagreement_is_preserved_as_an_issue(self):
        source = revision("source")
        other = revision("other", system="system-b", links=[{"relation": "disagrees-with", "recordKey": "source"}])
        result = self.run_store([source, other], [delivery(["source", "other"])])
        self.assertEqual(result["issueCodes"], ["source_disagreement"])
        self.assertEqual(result["currentKeys"], ["other", "source"])

    def test_concurrent_branches_do_not_select_a_last_arrival(self):
        original = revision("original")
        a = revision("branch-a", "v2", "r-z", operation="correct")
        b = revision("branch-b", "v3", "r-z", operation="correct")
        result = self.run_store([original, a, b], [delivery(["original", "branch-a", "branch-b"])])
        self.assertEqual(result["currentKeys"], ["branch-a", "branch-b"])
        self.assertEqual(result["issueCodes"], ["revision_branch_conflict"])


class LifecyclePackageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / "test.inputs.json"
        self.source = {"id": "raw-document", "sourceRecordId": "raw-source-id", "content": "A documented first contact.",
                       "contentHash": hashlib.sha256(b"A documented first contact.").hexdigest(),
                       "authoringRevision": "Do not send this authoring note to the extractor."}
        self.base = {"patient": {"id": "patient-1", "futureBackground": "Do not extract future background."},
                     "sourceRecords": [self.source], "expectedPathway": {"answer": "Never send this answer."}}
        self.directory = {
            "formatVersion": "1.0",
            "organizations": [{"organizationId": f"org-{suffix}", "name": f"Fictional {suffix}", "kind": "clinic", "synthetic": True} for suffix in ("a", "b")],
            "systems": [{"systemId": f"system-{suffix}", "organizationId": f"org-{suffix}"} for suffix in ("a", "b")],
            "units": [{"unitId": f"unit-{suffix}", "organizationId": f"org-{suffix}", "name": f"Unit {suffix}"} for suffix in ("a", "b")],
            "sourceAvailability": [
                {"caseId": "case-test", "systemId": "system-a", "coverageStart": "2025-01-02T10:00:00+02:00",
                 "coverageEnd": "2025-01-02T10:00:00+02:00", "lastReceivedAt": "2025-01-01T10:01:00+02:00",
                 "state": "supplied_for_declared_scope", "scopeNote": "Only supplied fictional records, not continuous coverage."},
                {"caseId": "case-test", "systemId": "system-b", "coverageStart": None, "coverageEnd": None,
                 "lastReceivedAt": None, "state": "not_connected", "scopeNote": "No baseline feed connected."},
            ],
        }
        self.record = revision("baseline")
        self.record.pop("sourcePayload")
        self.record["sourceRef"] = {"sourceRecordId": "raw-document", "contentHash": self.source["contentHash"]}
        self.record["payloadHash"] = payload_hash({key: value for key, value in self.source.items() if key != "authoringRevision"})
        self.record["coverage"] = []
        self.inputs = {
            "formatVersion": "1.0", "caseId": "case-test", "patientId": "patient-1",
            "baseFixturePath": "base.json", "providerDirectoryPath": "providers.json",
            "patientBindings": [{"systemId": f"system-{suffix}", "sourcePatientId": "source-patient", "patientId": "patient-1"} for suffix in ("a", "b")],
            "records": [self.record], "baselineDeliveries": [delivery(["baseline"])],
            "scenarios": [{"scenarioId": "unchanged", "kind": "first-contact", "baselinePrefix": 1,
                           "excludeRemainingBaseline": True, "deliveries": [], "equivalenceGroup": None}],
        }
        self.expected = {"formatVersion": "1.0", "scenarios": [{"scenarioId": "unchanged",
            "expectedCurrentKeys": ["baseline"], "expectedRetainedKeys": ["baseline"], "expectedIssueCodes": [],
            "patientViewChecks": [{"target": "first-contact", "change": "preserve", "sourceKeys": ["baseline"],
                                   "expected": "Documented first contact remains visible.", "preserveKeys": ["baseline"]}]}]}
        self.write_package()

    def write_json(self, path, value):
        path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    def write_package(self):
        self.write_json(self.root / "base.json", self.base)
        self.write_json(self.root / "providers.json", self.directory)
        self.inputs["baseFixtureSha256"] = file_hash(self.root / "base.json")
        self.inputs["providerDirectorySha256"] = file_hash(self.root / "providers.json")
        self.write_json(self.path, self.inputs)
        self.expected["inputsSha256"] = file_hash(self.path)
        self.write_json(self.root / "test.expectations.json", self.expected)

    def add_fact_ledger(self):
        payload = {
            "recordType": "Booking notice", "content": "First sentence. Second sentence.",
            "start": "2025-01-02T10:00:00+02:00", "end": None, "unknowns": [],
            "originDocumentId": "raw-document", "originQuote": self.source["content"],
            "authoringOrigin": "New fictional structured scheduling source.",
        }
        inline = revision("inline", payload=payload)
        inline["identity"]["recordId"] = "inline-record"
        self.inputs["records"].append(inline)
        self.inputs["baselineDeliveries"].append(delivery(["inline"], 2))
        self.directory["sourceAvailability"][0]["lastReceivedAt"] = "2025-01-01T10:02:00+02:00"
        self.inputs["factCoverageLedgerPath"] = "test.facts.json"
        self.base["internalMetadata"] = {"coverageLedgerPath": "base.coverage.json"}
        self.write_json(self.root / "base.coverage.json", {"sourceRecords": [
            {"sourceRecordId": self.source["sourceRecordId"], "facts": [{"factId": "old-fact", "exactQuote": self.source["content"]}]},
        ]})
        self.write_package()
        facts = []
        for pointer, value in pointer_leaves(payload).items():
            if pointer == "/content":
                continue
            disposition = "identity_or_audit" if pointer in {"/recordType", "/originDocumentId", "/authoringOrigin"} else "pathway_fact"
            if pointer == "/originQuote":
                disposition = "historical_context"
            facts.append({"factId": f"inline-field-{len(facts)}", "evidence": {"pointer": pointer, "value": value},
                          "disposition": disposition, "pathwayTargets": [] if disposition == "identity_or_audit" else ["booking"]})
        content = payload["content"]
        split = content.index(".") + 1
        for start, end in ((0, split), (split + 1, len(content))):
            facts.append({"factId": f"inline-span-{start}", "evidence": {"pointer": "/content", "start": start, "end": end, "quote": content[start:end]},
                          "disposition": "pathway_fact", "pathwayTargets": ["booking"]})
        self.fact_ledger = {"formatVersion": "1.0", "inputsSha256": file_hash(self.path), "records": [
            {"recordKey": "baseline", "basis": "base_coverage_ledger", "baseSourceRecordId": "raw-document", "facts": []},
            {"recordKey": "inline", "basis": "inline_source", "facts": facts},
        ]}
        self.write_fact_ledger()

    def write_fact_ledger(self):
        self.write_json(self.root / "test.facts.json", self.fact_ledger)

    def assert_invalid(self, snippet):
        report = validate_package(self.path)
        self.assertEqual(report["sourceRevisionAudit"], "fail")
        self.assertTrue(any(snippet in error for error in report["errors"]), report["errors"])
        return report

    def test_valid_package_checks_source_store_without_claiming_generation(self):
        report = validate_package(self.path)
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["sourceRevisionAudit"], "pass")
        self.assertEqual(report["pathwayComparison"], NOT_RUN)
        self.assertEqual(report["scenarios"][0]["pathwayComparison"], NOT_RUN)

    def test_source_loader_does_not_include_answers_future_background_or_coverage(self):
        payload = resolve_source_payload(self.record, self.base["sourceRecords"])
        source_input = build_source_input(self.record, payload)
        serialized = json.dumps(source_input)
        self.assertNotIn("authoringRevision", serialized)
        self.assertNotIn("expectedPathway", serialized)
        self.assertNotIn("futureBackground", serialized)
        self.assertNotIn("coverage", source_input)
        self.assertEqual(payload["content"], self.source["content"])

    def test_inline_authoring_metadata_is_not_sent_to_extractor(self):
        record = revision("inline")
        record["sourcePayload"]["authoringOrigin"] = "Internal explanation of synthetic authoring."
        source_input = build_source_input(record, record["sourcePayload"])
        self.assertNotIn("authoringOrigin", source_input["sourcePayload"])
        self.assertIn("authoringOrigin", record["sourcePayload"])

    def test_fhir_expected_supply_duration_is_a_legal_raw_source_field(self):
        record = revision("prescription")
        duration = {"value": 8, "unit": "days", "system": "http://unitsofmeasure.org", "code": "d"}
        record["sourcePayload"]["structuredPayload"] = {
            "resourceType": "MedicationRequest", "status": "active", "intent": "order",
            "medicationCodeableConcept": {"text": "Flucloxacillin 750 mg"},
            "subject": {"reference": "Patient/patient-1"},
            "dispenseRequest": {"expectedSupplyDuration": duration},
        }
        payload = resolve_source_payload(record, self.base["sourceRecords"])
        source_input = build_source_input(record, payload)
        self.assertEqual(source_input["sourcePayload"]["structuredPayload"]["dispenseRequest"]["expectedSupplyDuration"], duration)

    def test_inline_origin_quote_must_match_original_document(self):
        record = revision("inline")
        record["sourcePayload"].update(originDocumentId="raw-document", originQuote="An invented quotation.")
        with self.assertRaisesRegex(ValueError, "originQuote does not match"):
            resolve_source_payload(record, self.base["sourceRecords"])

    def test_base_file_tampering_is_detected(self):
        self.base["sourceRecords"][0]["content"] = "Changed behind the signature."
        self.write_json(self.root / "base.json", self.base)
        self.assert_invalid("base fixture SHA-256 mismatch")

    def test_provider_directory_tampering_is_detected(self):
        self.directory["organizations"][0]["name"] = "Changed behind the signature."
        self.write_json(self.root / "providers.json", self.directory)
        self.assert_invalid("provider directory SHA-256 mismatch")

    def test_payload_hash_mismatch_is_detected(self):
        self.inputs["records"][0]["payloadHash"] = "0" * 64
        self.write_package()
        self.assert_invalid("payloadHash mismatch")

    def test_source_content_hash_mismatch_is_detected(self):
        self.inputs["records"][0]["sourceRef"]["contentHash"] = "0" * 64
        self.write_package()
        self.assert_invalid("source contentHash mismatch")

    def test_nested_answer_fields_are_rejected(self):
        self.inputs["records"][0]["metadata"] = [{"candidateAssertions": ["answer"]}]
        self.write_package()
        self.assert_invalid("evaluation-answer field is forbidden")

    def test_inline_coverage_cannot_omit_a_payload_leaf_or_null(self):
        self.inputs["records"] = [revision("baseline")]
        self.inputs["records"][0]["coverage"] = [row for row in self.inputs["records"][0]["coverage"] if row["pointer"] != "/end"]
        self.write_package()
        self.assert_invalid("uncovered inline payload leaves ['/end']")

    def test_coverage_must_match_the_actual_payload_value(self):
        self.inputs["records"] = [revision("baseline")]
        self.inputs["records"][0]["coverage"][0]["value"] = "Invented value"
        self.write_package()
        self.assert_invalid("coverage value mismatch")

    def test_expected_source_state_is_a_real_comparison(self):
        self.expected["scenarios"][0]["expectedCurrentKeys"] = []
        self.write_package()
        self.assert_invalid("expectedCurrentKeys mismatch")

    def test_source_scope_cannot_silently_continue_the_remaining_baseline(self):
        self.inputs["scenarios"][0]["excludeRemainingBaseline"] = False
        self.write_package()
        self.assert_invalid("excludeRemainingBaseline must be true")

    def test_zero_prefix_does_not_import_unrequested_baseline(self):
        self.inputs["scenarios"][0]["baselinePrefix"] = 0
        self.expected["scenarios"][0]["expectedCurrentKeys"] = []
        self.expected["scenarios"][0]["expectedRetainedKeys"] = []
        self.write_package()
        report = validate_package(self.path)
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["scenarios"][0]["retainedKeys"], [])

    def test_every_scenario_needs_exactly_one_matching_expectation(self):
        self.expected["scenarios"][0]["scenarioId"] = "wrong-scenario"
        self.write_package()
        self.assert_invalid("scenario/expectation identifiers do not match")

    def test_changed_inputs_invalidate_expectation_binding(self):
        self.inputs["scenarios"][0]["kind"] = "changed-kind"
        self.write_json(self.path, self.inputs)
        self.assert_invalid("inputsSha256 mismatch")

    def test_naive_timestamp_is_rejected(self):
        self.inputs["baselineDeliveries"][0]["receivedAt"] = "2025-01-01T10:01:00"
        self.write_package()
        self.assert_invalid("timestamp needs a UTC offset")

    def test_source_cannot_be_received_before_it_was_authored(self):
        self.inputs["records"][0]["authoredAt"] = "2025-01-01T10:02:00+02:00"
        self.write_package()
        self.assert_invalid("authoredAt is later than delivery receivedAt")

    def test_revision_effective_time_needs_offset_and_cannot_be_in_future_receipt(self):
        for effective, snippet in (("2025-01-01T10:00:00", "timestamp needs a UTC offset"),
                                   ("2025-01-01T10:02:00+02:00", "revisionEffectiveAt is later than delivery receivedAt")):
            with self.subTest(effective=effective):
                self.inputs["records"][0]["revisionEffectiveAt"] = effective
                self.write_package()
                self.assert_invalid(snippet)

    def test_revision_time_and_original_clinical_time_are_separate_raw_fields(self):
        record = copy.deepcopy(self.record)
        record["revisionEffectiveAt"] = "2025-01-01T09:30:00+02:00"
        record["clinicalTimeMeaning"] = "Original planned activity date, unchanged by the amendment."
        payload = resolve_source_payload(record, self.base["sourceRecords"])
        source_input = build_source_input(record, payload)
        self.assertEqual(source_input["revisionEffectiveAt"], record["revisionEffectiveAt"])
        self.assertEqual(source_input["clinicalTime"], record["clinicalTime"])
        self.assertEqual(source_input["clinicalTimeMeaning"], record["clinicalTimeMeaning"])

    def test_planned_future_clinical_time_does_not_block_receipt(self):
        report = validate_package(self.path)
        self.assertEqual(report["errors"], [])
        self.assertGreater(self.inputs["records"][0]["clinicalTime"], self.inputs["baselineDeliveries"][0]["receivedAt"])

    def test_delivery_id_must_be_unique_across_prefix_and_scenario(self):
        self.inputs["scenarios"][0]["deliveries"] = [copy.deepcopy(self.inputs["baselineDeliveries"][0])]
        self.write_package()
        self.assert_invalid("duplicate deliveryId")

    def test_source_availability_case_system_pair_must_be_unique(self):
        self.directory["sourceAvailability"].append(copy.deepcopy(self.directory["sourceAvailability"][0]))
        self.write_package()
        self.assert_invalid("duplicate case/system")

    def test_disconnected_source_cannot_claim_coverage_dates(self):
        self.directory["sourceAvailability"][1]["coverageStart"] = "2025-01-01"
        self.write_package()
        self.assert_invalid("not_connected dates must all be null")

    def test_source_availability_range_must_cover_baseline_records(self):
        self.directory["sourceAvailability"][0]["coverageStart"] = "2025-01-03T10:00:00+02:00"
        self.directory["sourceAvailability"][0]["coverageEnd"] = "2025-01-04T10:00:00+02:00"
        self.write_package()
        self.assert_invalid("range does not cover baseline clinical times")

    def test_source_availability_last_receipt_cannot_precede_baseline_receipts(self):
        self.directory["sourceAvailability"][0]["lastReceivedAt"] = "2025-01-01T10:00:00+02:00"
        self.write_package()
        self.assert_invalid("lastReceivedAt is earlier than baseline receipts")

    def test_provider_unit_and_system_must_belong_together(self):
        self.inputs["records"][0]["unitId"] = "unit-b"
        self.write_package()
        self.assert_invalid("provider/system/unit mismatch")

    def test_baseline_must_account_for_every_original_source_document(self):
        missing = copy.deepcopy(self.source)
        missing.update(id="unmapped-document", sourceRecordId="unmapped-source")
        self.base["sourceRecords"].append(missing)
        self.write_package()
        self.assert_invalid("baseline does not deliver every original source document")

    def test_equivalence_group_cannot_pass_with_only_one_member(self):
        self.inputs["scenarios"][0]["equivalenceGroup"] = "bulk-vs-incremental"
        self.write_package()
        self.assert_invalid("needs at least two matching current source states")

    def test_bulk_and_incremental_current_source_states_match(self):
        bulk = copy.deepcopy(self.inputs["scenarios"][0])
        bulk.update(scenarioId="bulk", baselinePrefix=0, equivalenceGroup="bulk-vs-incremental",
                    deliveries=[delivery(["baseline"], 2, mode="historical_import")])
        self.inputs["scenarios"][0]["equivalenceGroup"] = "bulk-vs-incremental"
        self.inputs["scenarios"].append(bulk)
        expected = copy.deepcopy(self.expected["scenarios"][0])
        expected["scenarioId"] = "bulk"
        self.expected["scenarios"].append(expected)
        self.write_package()
        report = validate_package(self.path)
        self.assertEqual(report["errors"], [])
        self.assertTrue(report["equivalenceGroups"][0]["sourceRevisionStateMatches"])
        self.assertEqual(report["equivalenceGroups"][0]["pathwayComparison"], NOT_RUN)

    def test_generation_job_schedule_is_declared_not_executed(self):
        self.inputs["scenarios"][0]["processingSchedule"] = [{"jobId": "old-job", "sourceRevisionKeys": ["baseline"], "finishOrder": 1}]
        self.expected["scenarios"][0]["processingChecks"] = [{"jobId": "old-job", "expectedPublication": "reject_stale"}]
        self.write_package()
        report = validate_package(self.path)
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["scenarios"][0]["processingScheduleStatus"], "declared_not_run_generator_not_implemented")

    def test_declared_generation_job_cannot_reference_an_unknown_revision(self):
        self.inputs["scenarios"][0]["processingSchedule"] = [{"jobId": "old-job", "sourceRevisionKeys": ["not-delivered"], "finishOrder": 1}]
        self.expected["scenarios"][0]["processingChecks"] = [{"jobId": "old-job", "expectedPublication": "reject_stale"}]
        self.write_package()
        self.assert_invalid("scheduled job references undelivered/unknown source revision")

    def test_every_scheduled_job_has_a_separate_expectation(self):
        self.inputs["scenarios"][0]["processingSchedule"] = [{"jobId": "old-job", "sourceRevisionKeys": ["baseline"], "finishOrder": 1}]
        self.expected["scenarios"][0]["processingChecks"] = []
        self.write_package()
        self.assert_invalid("processing jobs/checks do not match exactly")

    def test_valid_fact_ledger_binds_sources_and_records_its_hash(self):
        self.add_fact_ledger()
        report = validate_package(self.path)
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["factCoverageLedger"]["status"], "pass")
        self.assertEqual(report["factCoverageLedger"]["sha256"], file_hash(self.root / "test.facts.json"))
        self.assertEqual(report["factCoverageLedger"]["contentSpanCount"], 2)
        self.assertEqual(report["pathwayComparison"], NOT_RUN)

    def test_fact_ledger_inputs_hash_must_match(self):
        self.add_fact_ledger()
        self.fact_ledger["inputsSha256"] = "0" * 64
        self.write_fact_ledger()
        self.assert_invalid("fact ledger: inputsSha256 mismatch")

    def test_active_cases_cannot_omit_the_fact_ledger(self):
        self.inputs["caseId"] = "influenza"
        self.write_package()
        self.assert_invalid("active case requires factCoverageLedgerPath")

    def test_fact_ledger_must_account_for_every_record(self):
        self.add_fact_ledger()
        self.fact_ledger["records"].pop()
        self.write_fact_ledger()
        self.assert_invalid("record entries do not match source records exactly")

    def test_fact_ledger_field_inventory_includes_null_and_empty_values(self):
        self.add_fact_ledger()
        original_ledger = copy.deepcopy(self.fact_ledger)
        for pointer in ("/end", "/unknowns"):
            with self.subTest(pointer=pointer):
                self.fact_ledger = copy.deepcopy(original_ledger)
                facts = self.fact_ledger["records"][1]["facts"]
                self.fact_ledger["records"][1]["facts"] = [fact for fact in facts if fact["evidence"]["pointer"] != pointer]
                self.write_fact_ledger()
                self.assert_invalid("uncovered source fields")

    def test_fact_ledger_quote_offsets_must_match_exact_source_content(self):
        self.add_fact_ledger()
        span = next(fact for fact in self.fact_ledger["records"][1]["facts"] if "quote" in fact["evidence"])
        span["evidence"]["quote"] = "An invented phrase."
        self.write_fact_ledger()
        self.assert_invalid("content quote does not match offsets")

    def test_fact_ledger_cannot_skip_a_sentence(self):
        self.add_fact_ledger()
        facts = self.fact_ledger["records"][1]["facts"]
        facts.pop(next(index for index, fact in enumerate(facts) if "quote" in fact["evidence"]))
        self.write_fact_ledger()
        self.assert_invalid("uncovered non-whitespace content characters")

    def test_fact_ledger_cannot_hide_multiple_sentences_in_one_document_fact(self):
        self.add_fact_ledger()
        facts = self.fact_ledger["records"][1]["facts"]
        facts[:] = [fact for fact in facts if "quote" not in fact["evidence"]]
        content = self.inputs["records"][1]["sourcePayload"]["content"]
        facts.append({"factId": "whole-document", "evidence": {"pointer": "/content", "start": 0, "end": len(content), "quote": content},
                      "disposition": "pathway_fact", "pathwayTargets": ["booking"]})
        self.write_fact_ledger()
        self.assert_invalid("multi-sentence content cannot be one whole-document fact span")

    def test_a_genuine_single_sentence_can_have_one_fact_span(self):
        self.add_fact_ledger()
        record = self.inputs["records"][1]
        record["sourcePayload"]["content"] = "One documented sentence."
        record["payloadHash"] = payload_hash(record["sourcePayload"])
        for row in record["coverage"]:
            if row["pointer"] == "/content":
                row["value"] = record["sourcePayload"]["content"]
        content = record["sourcePayload"]["content"]
        facts = self.fact_ledger["records"][1]["facts"]
        facts[:] = [fact for fact in facts if "quote" not in fact["evidence"]]
        facts.append({"factId": "single-sentence", "evidence": {"pointer": "/content", "start": 0, "end": len(content), "quote": content},
                      "disposition": "pathway_fact", "pathwayTargets": ["booking"]})
        self.write_package()
        self.fact_ledger["inputsSha256"] = file_hash(self.path)
        self.write_fact_ledger()
        self.assertEqual(validate_package(self.path)["errors"], [])

    def test_fact_ledger_metadata_is_not_a_patient_fact(self):
        self.add_fact_ledger()
        fact = next(fact for fact in self.fact_ledger["records"][1]["facts"] if fact["evidence"]["pointer"] == "/authoringOrigin")
        fact["disposition"] = "pathway_fact"
        self.write_fact_ledger()
        self.assert_invalid("metadata /authoringOrigin must be identity_or_audit")

    def test_fact_ledger_original_quote_remains_historical(self):
        self.add_fact_ledger()
        fact = next(fact for fact in self.fact_ledger["records"][1]["facts"] if fact["evidence"]["pointer"] == "/originQuote")
        fact["disposition"] = "pathway_fact"
        self.write_fact_ledger()
        self.assert_invalid("originQuote must remain historical_context")

    def test_fact_ledger_base_reference_must_really_exist(self):
        self.add_fact_ledger()
        self.fact_ledger["records"][0]["baseSourceRecordId"] = "another-source"
        self.write_fact_ledger()
        self.assert_invalid("incorrect baseSourceRecordId")

    def test_real_lifecycle_packages_when_present(self):
        paths = sorted((ROOT / "data" / "synthetic" / "lifecycle").glob("*.inputs.json"))
        if not paths:
            self.skipTest("Root agent has not written the authored lifecycle packages yet.")
        self.assertEqual(len(paths), 2)
        for path in paths:
            with self.subTest(package=path.name):
                report = validate_package(path)
                self.assertEqual(report["errors"], [])
                self.assertEqual(report["sourceRevisionAudit"], "pass")
                self.assertEqual(report["factCoverageLedger"]["status"], "pass")


class WoundDressingLocationSourceTests(unittest.TestCase):
    """Keep unknown early locations distinct from the later booked service site."""

    def test_daily_location_stays_unknown_and_later_health_centre_is_preserved(self):
        from pathway_generator.cases import load_cases

        records = load_cases()["type1-diabetes"].records
        for key in ("arr-t1d-daily-initial-original", "arr-t1d-daily-continued-original"):
            with self.subTest(arrangement=key):
                payload = records[key].sourcePayload
                self.assertIsNone(payload["location"])
                self.assertTrue(any("where the daily dressing changes" in item for item in payload["unknowns"]))
                self.assertTrue(any("individual appointment times" in item for item in payload["unknowns"]))

        later = records["arr-t1d-mwf-dressings-original"].sourcePayload
        self.assertIn("health-centre", later["location"].lower())
        self.assertEqual(later["scheduledStart"], "2025-10-20")
        self.assertNotIn("arr-t1d-home-first-original", records)

    def test_lifecycle_builder_preserves_unknowns_when_adding_missing_end(self):
        from scripts.build_lifecycle_fixtures import arrangement_unknowns

        self.assertEqual(
            arrangement_unknowns({"unknowns": ["Location is not recorded."], "end": None}),
            ["Location is not recorded.", "The activity end is not documented."],
        )


class MriSchedulingResponsibilitySourceTests(unittest.TestCase):
    """核对作者新增的安排来源边界，不把数据检查当作生成或患者验收。"""

    @classmethod
    def setUpClass(cls):
        from pathway_generator.cases import load_cases
        cls.case = load_cases()["type1-diabetes"]
        cls.note = cls.case.records["t1d-mri-scheduling-responsibility"]
        cls.order = cls.case.records["arr-t1d-mri-request-original"]

    def test_responsibility_arrives_independently_after_the_unchanged_request(self):
        queue = self.case.source_deliveries(self.case.baseline)
        position = next(i for i, delivery in enumerate(queue) if delivery["recordKeys"] == [self.note.key])
        # 引用同批文档完成的安排记录并入该文档那一步（cases._source_steps），所以前面少两步。
        self.assertEqual(position, 9)
        self.assertEqual(queue[position - 1]["recordKeys"], [self.order.key])
        self.assertEqual(queue[position + 1]["recordKeys"], ["doc-t1d-013-operative-note", "arr-t1d-surgery-fulfilled"])
        self.assertEqual(queue[position - 1]["receivedAt"], "2025-10-05T16:10:00+03:00")
        self.assertEqual(queue[position]["receivedAt"], "2025-10-05T16:17:00+03:00")
        self.assertEqual(self.note.clinicalTime, "2025-10-05T16:15:00+03:00")
        self.assertEqual(self.note.authoredAt, "2025-10-05T16:16:00+03:00")
        self.assertEqual(self.order.clinicalTime, "2025-10-05T16:00:00+03:00")
        self.assertEqual(self.order.sourcePayload["status"], "requested")
        self.assertIsNone(self.order.sourcePayload["scheduledStart"])
        self.assertIsNone(self.order.sourcePayload["scheduledEnd"])
        self.assertEqual(len(queue), 42)
        queued_keys = {key for delivery in queue for key in delivery["recordKeys"]}
        self.assertNotIn("arr-t1d-home-first-original", queued_keys)
        self.assertEqual(len(self.case.baseline), 21)

    def test_relation_identifies_one_exact_order_and_one_responsibility_paragraph(self):
        self.assertEqual(len(self.note.links), 1)
        link = self.note.links[0]
        self.assertEqual(link["relation"], "scheduling-responsibility-for")
        self.assertEqual(link["recordKey"], self.order.key)
        self.assertEqual(link["revisionId"], self.order.revisionId)
        self.assertEqual((link["targetSystemId"], link["targetSourcePatientId"], link["targetRecordId"]), self.order.identity.token())
        self.assertEqual(link["targetArrangementId"], self.order.sourcePayload["arrangementId"])
        self.assertEqual(link["targetText"], self.order.sourcePayload["content"])
        self.assertEqual(self.note.sourcePayload["content"].count(link["ownQuote"]), 1)
        self.assertNotIn("Scheduling responsibility:", link["ownQuote"])
        self.assertEqual(len([sentence for sentence in link["ownQuote"].split(". ") if sentence]), 4)
        self.assertNotEqual(self.note.identity, self.order.identity)

    def test_note_supplies_only_the_unknown_time_and_recorded_arranging_roles(self):
        content = self.note.sourcePayload["content"]
        for text in ("date and time for the requested foot MRI are not yet set",
                     "hospital radiology scheduling team will arrange this foot MRI appointment",
                     "ward nurse will tell the patient when the appointment is available",
                     "patient does not need to book this foot MRI",
                     "patient can ask the ward nurse directly about the arrangement"):
            self.assertIn(text, content)
        for term in ("2025-10-07", "11:00", "fasting", "wheelchair", "sensor", "implant", "report", "result"):
            self.assertNotIn(term, content.lower())
        self.assertFalse(any(key in self.note.sourcePayload for key in (
            "scheduledStart", "scheduledEnd", "arrivalTime", "preparation", "nextContactDeadline")))

    def test_note_requires_normal_clinical_document_extraction(self):
        from pathway_generator.extraction import structured_extraction
        self.assertEqual(self.note.sourcePayload["recordType"], "ClinicalDocument")
        self.assertEqual(self.note.sourcePayload["documentType"], "MRI scheduling responsibility note")
        self.assertEqual(self.note.authorRole, "Ward registered nurse")
        self.assertEqual(self.note.sourcePayload["encounterId"], "enc-emergency-2025-10-05")
        self.assertEqual(self.note.sourcePayload["conditionEpisodeId"], "episode-foot-infection-001")
        self.assertIsNone(structured_extraction(self.note))
        self.assertFalse(any(key in self.note.sourcePayload for key in (
            "facts", "patientView", "patient_title", "patient_text", "expected", "candidateAssertions")))


class FluMedicationClarificationSourceTests(unittest.TestCase):
    """检查后续个人医嘱的事实范围，不把数据检查当成生成或患者体验验收。"""

    @classmethod
    def setUpClass(cls):
        from pathway_generator.cases import load_cases
        cls.case = load_cases()["influenza"]
        cls.package = json.loads((ROOT / "data/synthetic/lifecycle/influenza.inputs.json").read_text(encoding="utf-8"))
        cls.record = next(row for row in cls.package["records"] if row["key"] == "flu-medication-clarification")

    def test_new_written_instruction_does_not_rewrite_the_original_unknown_notes(self):
        current = self.case.records[self.record["key"]]
        doctor = self.case.records["doc-flu-005-physician-result-note"]
        message = self.case.records["doc-flu-006-patient-message"]
        self.assertEqual((current.operation, current.revisionId, current.predecessorRevisionId), ("create", "original", None))
        self.assertNotIn(current.identity, (doctor.identity, message.identity))
        self.assertIn("No specific product or dose is recorded.", doctor.sourcePayload["content"])
        self.assertIn("symptom relief as discussed with the clinician.", message.sourcePayload["content"])
        self.assertNotIn("500 mg", doctor.sourcePayload["content"])
        self.assertNotIn("500 mg", message.sourcePayload["content"])
        self.assertEqual(current.clinicalTime, "2026-02-04T12:55:00+02:00")
        self.assertEqual(current.authoredAt, "2026-02-04T12:57:00+02:00")
        deliveries = self.case.baseline
        index = next(i for i, row in enumerate(deliveries) if current.key in row["recordKeys"])
        self.assertEqual(deliveries[index]["receivedAt"], "2026-02-04T12:57:00+02:00")
        self.assertEqual(deliveries[index - 1]["recordKeys"], [message.key])
        self.assertIn("doc-flu-007-follow-up", deliveries[index + 1]["recordKeys"])

    def test_written_result_records_do_not_claim_a_patient_encounter(self):
        records = [self.case.records[key] for key in (
            "doc-flu-005-physician-result-note", "doc-flu-006-patient-message", "flu-medication-clarification")]
        for record in records:
            with self.subTest(record=record.key):
                self.assertNotIn("encounterId", record.sourcePayload)

    def test_replacement_links_are_limited_to_the_two_exact_old_medicine_instructions(self):
        current = self.case.records[self.record["key"]]
        self.assertEqual(len(current.links), 2)
        for link in current.links:
            with self.subTest(target=link["recordKey"]):
                target = self.case.records[link["recordKey"]]
                self.assertEqual(link["relation"], "replaces-instruction")
                self.assertEqual((link["targetSystemId"], link["targetSourcePatientId"], link["targetRecordId"]), target.identity.token())
                self.assertEqual(link["revisionId"], target.revisionId)
                self.assertEqual(target.sourcePayload["content"].count(link["targetText"]), 1)
                self.assertIn(link["targetObject"], link["targetText"])
                self.assertNotIn("rest", link["targetText"].lower())
                self.assertNotIn("fluids", link["targetText"].lower())
                self.assertIn(link["replacementQuote"], current.sourcePayload["content"])
                self.assertEqual(link["replacementObject"], "Paracetamol")
                self.assertIn(link["replacementObject"], link["replacementQuote"])
        self.assertEqual({row["recordKey"] for row in current.links},
                         {"doc-flu-005-physician-result-note", "doc-flu-006-patient-message"})

    def test_as_needed_order_keeps_the_time_limit_and_does_not_claim_supply_or_use(self):
        content = self.record["sourcePayload"]["content"]
        for text in (
            "one tablet (500 mg) by mouth only if needed for fever or pain",
            "at least 4 hours between doses", "no more than 3 doses (1500 mg) in any 24 hours",
            "from 4 February 2026 at 13:00 until 6 February 2026 at 23:59, Finnish local time",
            "there are no fixed dose times", "no dose is required when there is no fever or pain",
            "Do not take another product containing paracetamol at the same time",
            "request a health-centre nurse callback through this care record",
            "rest, fluids, worsening-symptom contact advice", "not to prescribe an antiviral or antibiotic are unchanged",
            "does not record pharmacy dispensing, medicine administration or any dose taken",
        ):
            with self.subTest(required=text):
                self.assertIn(text, content)

    def test_authoring_reference_is_not_sent_as_a_patient_source_fact(self):
        self.assertTrue(self.record["authoringReferences"])
        source_input = build_source_input(self.record, self.record["sourcePayload"])
        self.assertNotIn("authoringReferences", source_input)
        self.assertNotIn("authoringReferences", source_input["sourcePayload"])
        self.assertNotIn("authoringOrigin", source_input)

    def test_actual_follow_up_and_its_amendment_identify_the_original_booking(self):
        booking = self.case.records["arr-flu-follow-up-original"]
        original = self.case.records["doc-flu-007-follow-up"]
        amended = self.case.records["flu-follow-up-report-clarification"]
        for actual in (original, amended):
            links = [row for row in actual.links if row["relation"] == "fulfills-arrangement"]
            self.assertEqual(len(links), 1)
            link = links[0]
            self.assertEqual(link["recordKey"], booking.key)
            self.assertEqual((link["targetSystemId"], link["targetSourcePatientId"], link["targetRecordId"]), booking.identity.token())
            self.assertEqual(link["revisionId"], booking.revisionId)
            self.assertEqual(link["targetArrangementId"], booking.sourcePayload["arrangementId"])
            self.assertEqual(actual.sourcePayload["content"].count(link["ownQuote"]), 1)
            self.assertEqual(link["targetText"], booking.sourcePayload["preparation"])
        self.assertIn("reviewed the result and prior plan", original.sourcePayload["content"])
        self.assertNotIn("doc-flu-004-pcr-report", original.sourcePayload["content"])
        self.assertEqual(booking.sourcePayload["status"], "booked")
        self.assertNotIn("authoringReferences", self.case.records[self.record["key"]].sourcePayload)

    def test_existing_change_branches_keep_the_original_cutoff_and_target(self):
        # 独立场景仍从消息后分叉，不得把后来的用药说明或随访偷偷提前。
        for scenario_id in ("influenza-booking-correction", "influenza-booking-reschedule", "influenza-booking-cancel",
                            "influenza-report-result-correction", "influenza-physician-diagnosis-revision"):
            with self.subTest(scenario=scenario_id):
                scenario = self.case.scenarios[scenario_id]
                prefix = self.case.baseline[:scenario["baselinePrefix"]]
                self.assertEqual(prefix[-1]["recordKeys"], ["doc-flu-006-patient-message"])
                self.assertNotIn(self.record["key"], [key for row in prefix for key in row["recordKeys"]])
                # 医生评估、采样两步各自与“已完成”安排记录合并，消息之前共 9 步。
                self.assertEqual(self.case.source_baseline_prefix(scenario_id), 9)
                self.assertEqual(scenario["deliveries"][0]["recordKeys"], [{
                    "influenza-booking-correction": "influenza-booking-corrected",
                    "influenza-booking-reschedule": "influenza-booking-moved",
                    "influenza-booking-cancel": "influenza-booking-cancelled",
                    "influenza-report-result-correction": "influenza-report-result-corrected",
                    "influenza-physician-diagnosis-revision": "influenza-report-result-corrected",
                }[scenario_id]])
        self.assertIn(self.record["key"], [key for row in self.case.scenario_deliveries("influenza-historical-full") for key in row["recordKeys"]])
        self.assertIn(self.record["key"], [key for row in self.case.scenario_deliveries("influenza-historical-latest") for key in row["recordKeys"]])


if __name__ == "__main__":
    unittest.main()
