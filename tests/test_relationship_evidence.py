"""同次历史导入的准确旧申请关系：批准、只读恢复和等待终点反例。"""
from copy import deepcopy
import json
import unittest

from pathway_generator.extraction import prepare_extraction
from pathway_generator.fact_identity import bind_source_facts
from pathway_generator.models import BoundFact, Extraction, Fact, SourceEnvelope
from pathway_generator.projection import build_pathway, source_document_metadata
from pathway_generator.publication_reads import VerifiedPublicationReads
from pathway_generator.source_coverage import (assert_reviewable_coverage, fact_digest, manifest_digest,
    publication_ref, recover_published_coverage, source_ref)
from pathway_generator.store import Store, _json
from test_source_coverage import row, fact, view, choose, reading


OFFLINE = {"snapshot_id": "offline", "links": {"catalogId": "offline", "sources": [], "entries": []},
           "explanations": {"version": "offline", "sources": [], "entries": []}}


def selected_view(selected, version=1):
    result = view(selected.current_sources, selected.facts, version)
    result["source_documents"] = source_document_metadata([], {s["key"] for s in selected.current_sources}, coverage=selected)
    result["as_of"] = selected.clinical_as_of
    result["source_state"].update(manifest=selected.manifest,
        historical_relation_facts=[fact.model_dump(mode="json") for fact in selected.historical_relation_facts],
        historical_appointment_facts=[fact.model_dump(mode="json") for fact in selected.historical_appointment_facts])
    return result


class RelationshipEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")
        original = row("order-old", record="order", content="An MRI was requested.")
        fulfilled = row("order-new", record="order", revision="r2", predecessor="r1", day=2,
            content="The MRI was performed.")
        for source in (original, fulfilled):
            source["sourcePayload"].update(recordType="HospitalArrangement", kind="diagnostic_order", arrangementId="scan",
                status="requested" if source is original else "completed")
        note = row("note", record="note", day=2, content="The hospital will arrange the MRI.")
        note["links"] = [{"relation": "scheduling-responsibility-for", "recordKey": original["key"],
            "revisionId": original["revisionId"], "targetSystemId": "hospital", "targetSourcePatientId": "p",
            "targetRecordId": "order", "targetArrangementId": "scan", "targetText": original["sourcePayload"]["content"],
            "ownQuote": note["sourcePayload"]["content"]}]
        self.store.bind_patients("patient", [{"systemId": "hospital", "sourcePatientId": "p"}])
        self.store.ingest("patient", "delivery", "2026-02-03T10:00:00+02:00",
            [SourceEnvelope.model_validate({k: v for k, v in source.items() if k in SourceEnvelope.model_fields})
             for source in (original, fulfilled, note)], mode="historical_import", processing_context={"attempt_id": "attempt"})
        self.sources = self.store.source_history("patient")
        self.by_key = {source["key"]: source for source in self.sources}
        self.extractions, self.readings = {}, []
        for source in self.sources:
            values = dict(fact_type="order" if source["key"].startswith("order") else "communication",
                activity_type="test" if source["key"].startswith("order") else "contact", activity_name="MRI",
                care_track="general", phase="investigation", status="ordered" if source["key"] == "order-old" else "completed",
                text=source["sourcePayload"]["content"], evidence_quotes=[source["sourcePayload"]["content"]],
                explicit_id="scan" if source["key"].startswith("order") else None)
            envelope = SourceEnvelope.model_validate({k: v for k, v in source.items() if k in SourceEnvelope.model_fields})
            extraction = Extraction(document_kind="record", title="MRI record", facts=[Fact(**values)])
            self.extractions[source["key"]] = extraction
            facts = bind_source_facts(prepare_extraction(extraction, envelope), envelope, source["received_at"])
            self.readings.append(reading(source, facts=facts, cache_key="cache-" + source["key"]))
        self.selected = choose(self.sources, self.readings, revision=1)
        self.view = selected_view(self.selected)
        self.processing = {"attempt_id": "attempt", "source_revision": 1, "baseline_publication": None,
            "status": "reviewable", "manifest_digest": manifest_digest(self.selected.manifest),
            "target_refs": [source_ref(source) for source in self.sources], "source_results": {}}
        for result in self.readings:
            values = {k: v for k, v in result.items() if k != "facts"}
            values.update(attempt_id="attempt", fact_ids=[f.fact_id for f in result["facts"]],
                fact_digests={f.fact_id: fact_digest(f) for f in result["facts"]},
                appointment_fact_ids=[], relation_order_fact_ids=[f.fact_id for f in result["facts"] if f.fact_type == "order"])
            self.processing["source_results"][result["source_ref"]["source_key"]] = values

    def approve_legacy(self):
        legacy = deepcopy(self.view)
        legacy["source_state"].pop("historical_relation_facts")
        with self.store._transaction() as db:
            db.execute("INSERT INTO pathway_proposals(proposal_id,patient_id,source_revision,view_json,status,created_at) VALUES('approved','patient',1,?,'approved','now')", (_json(legacy),))
            db.execute("INSERT INTO published_view_snapshots(patient_id,source_revision,proposal_id,view_json,published_at) VALUES('patient',1,'approved',?,'now')", (_json(legacy),))
            db.execute("UPDATE delivery_attempts SET result_json=? WHERE patient_id='patient'", (_json({"processing": self.processing}),))
            db.execute("UPDATE patients SET published_view_json=?,published_revision=1,published_proposal_id='approved' WHERE patient_id='patient'", (_json(legacy),))
        for key, extraction in self.extractions.items():
            self.store.put_cached("cache-" + key, extraction.model_dump(mode="json"))
        return legacy

    def test_batch_only_retains_explicitly_referenced_old_order_outside_current_facts(self):
        self.assertEqual([f.source_key for f in self.selected.historical_relation_facts], ["order-old"])
        self.assertNotIn("order-old", {f.source_key for f in self.selected.facts})
        self.assertNotIn("order-old", {s["key"] for s in self.selected.current_sources})
        unrelated = deepcopy(self.sources)
        next(s for s in unrelated if s["key"] == "note")["links"] = []
        self.assertEqual(choose(unrelated, self.readings, revision=1).historical_relation_facts, [])

    def test_failed_original_is_not_relationship_evidence(self):
        readings = deepcopy(self.readings)
        readings[0] = reading(self.by_key["order-old"], "failed")
        self.assertEqual(choose(self.sources, readings, revision=1).historical_relation_facts, [])

    def test_publication_requires_exact_relation_container(self):
        def verify(candidate):
            assert_reviewable_coverage(candidate, current_publication_ref=None, current_source_revision=1,
                saved_processing=self.processing, source_rows=self.sources)
        verify(self.view)
        for problem in ("omitted", "changed", "duplicated"):
            candidate = deepcopy(self.view)
            if problem == "omitted":
                candidate["source_state"]["historical_relation_facts"] = []
            elif problem == "changed":
                candidate["source_state"]["historical_relation_facts"][0]["explicit_id"] = "other"
            else:
                candidate["source_state"]["historical_relation_facts"] *= 2
            with self.subTest(problem=problem), self.assertRaisesRegex(ValueError, "relationship identity"):
                verify(candidate)

    def test_legacy_recovery_requires_actual_approved_payload_and_exact_cache(self):
        legacy = self.approve_legacy()
        self.assertEqual([f.source_key for f in self.store.approved_relation_facts("patient", legacy)], ["order-old"])
        forged = deepcopy(legacy); forged["unapproved"] = True
        self.assertEqual(self.store.approved_relation_facts("patient", forged), [])
        self.assertEqual(self.store.approved_relation_facts("another-patient", legacy), [])
        with self.store._transaction() as db:
            db.execute("DELETE FROM extraction_cache WHERE cache_key='cache-order-old'")
        self.assertEqual(self.store.approved_relation_facts("patient", legacy), [])

    def test_cache_content_change_invalidates_previously_verified_read(self):
        legacy = self.approve_legacy()
        cache = VerifiedPublicationReads()
        def recover():
            return cache.read(legacy, self.sources, relation_facts=self.store.approved_relation_facts("patient", legacy))[0]
        self.assertEqual(len(recover().historical_relation_facts), 1)
        bad = deepcopy(self.extractions["order-old"].model_dump(mode="json"))
        bad["facts"][0]["explicit_id"] = "another-scan"
        with self.store._transaction() as db:
            db.execute("UPDATE extraction_cache SET extraction_json=? WHERE cache_key='cache-order-old'", (_json(bad),))
        self.assertEqual(recover().historical_relation_facts, [])

    def test_published_sources_endpoint_discloses_only_exact_approved_relation_history(self):
        from pathlib import Path
        from fastapi.testclient import TestClient
        from pathway_generator.app import create_app
        from pathway_generator.config import Settings
        from pathway_generator.knowledge_admin import DraftStore
        from pathway_generator.service import GeneratorService
        from test_generator_runtime import FakeExtractor
        legacy = self.approve_legacy()
        # 收到的待审来源永远不能因为开放准确旧申请而一起披露。
        pending = row("unread", record="unread", day=4, content="Unpublished unrelated content.")
        self.store.ingest("patient", "pending", pending["received_at"],
            [SourceEnvelope.model_validate({key: value for key, value in pending.items() if key in SourceEnvelope.model_fields})],
            preserve_view=True)
        settings = Settings("https://example.invalid/v1", "", "offline", Path(":memory:"))
        service = GeneratorService(settings, self.store, FakeExtractor())
        app = create_app(settings, service, knowledge_store=DraftStore(":memory:"), case_catalog={}, record_trial_catalog={})
        with TestClient(app) as client:
            contacts = client.get("/api/patients/patient/contacts").json()
            response = client.get("/api/patients/patient/published-sources")
            self.assertEqual(response.status_code, 200)
            sources = {source["key"]: source for source in response.json()["sources"]}
            self.assertIn("order-old", sources)
            self.assertEqual(source_ref(sources["order-old"]), source_ref(self.by_key["order-old"]))
            self.assertEqual(sources["order-old"]["sourcePayload"], self.by_key["order-old"]["sourcePayload"])
            self.assertNotIn("unread", sources)
            self.assertEqual(client.get("/api/patients/patient/contacts").json(), contacts)
            self.assertEqual(self.store.published_view("patient"), legacy)
            # 同一个端点此前成功后，额外证明失效也必须立即撤回该额外原文。
            with self.store._transaction() as db:
                db.execute("DELETE FROM extraction_cache WHERE cache_key='cache-order-old'")
            after = client.get("/api/patients/patient/published-sources").json()["sources"]
            self.assertNotIn("order-old", {source["key"] for source in after})
            self.assertEqual(client.get("/api/patients/patient/contacts").json(), contacts)

    def test_durable_failure_or_different_attempt_does_not_borrow_success_cache(self):
        legacy = self.approve_legacy()
        for problem in ("failure", "digest", "attempt", "revision", "duplicate"):
            processing = deepcopy(self.processing)
            target = processing["source_results"]["order-old"]
            if problem == "failure": target["outcome"] = "failed"
            if problem == "digest": target["fact_digests"] = {}
            if problem == "attempt": target["attempt_id"] = "another-attempt"
            if problem == "revision": processing["source_revision"] = 2
            if problem == "duplicate": processing["source_results"]["duplicate"] = deepcopy(target)
            with self.store._transaction() as db:
                db.execute("UPDATE delivery_attempts SET result_json=? WHERE patient_id='patient'", (_json({"processing": processing}),))
            with self.subTest(problem=problem):
                self.assertEqual(self.store.approved_relation_facts("patient", legacy), [])

    def test_legacy_recovery_remains_valid_for_next_unrelated_publication(self):
        legacy = self.approve_legacy()
        recovered = self.store.approved_relation_facts("patient", legacy)
        baseline = recover_published_coverage(legacy, self.sources, relation_facts=recovered)
        new = row("other", record="other", day=4)
        sources = [*self.sources, new]
        result = reading(new, facts=[fact(new)])
        selected = choose(sources, [result], baseline, [new], revision=2)
        candidate = selected_view(selected, 2)
        processing = {"attempt_id": "attempt", "source_revision": 2, "baseline_publication": baseline.publication_ref,
            "status": "reviewable", "manifest_digest": manifest_digest(selected.manifest), "target_refs": [source_ref(new)],
            "read_results": [{"source_ref": source_ref(new), "outcome": "facts", "fact_ids": [fact(new).fact_id],
                "fact_digests": {fact(new).fact_id: fact_digest(fact(new))}}]}
        assert_reviewable_coverage(candidate, current_publication_ref=baseline.publication_ref,
            current_source_revision=2, saved_processing=processing, source_rows=sources,
            baseline_view=legacy, baseline_relation_facts=recovered)
        self.assertEqual([f.source_key for f in selected.historical_relation_facts], ["order-old"])


class RelationshipStageTests(unittest.TestCase):
    """按维护病例的真实关系形状检查结果，事实留在临时进程内。"""
    def setUp(self):
        from pathway_generator.cases import load_cases
        from test_scheduling_responsibility import stage_scenario, ORDER
        self.case = load_cases()["type1-diabetes"]
        parts = stage_scenario(performed=True)
        raw = [fact for activity in parts[2].values() for fact in activity["facts"]]
        keys = {fact["source_key"] for fact in raw} | {"arr-t1d-mri-request-fulfilled", "arr-t1d-mri-fulfilled"}
        self.sources = [dict(self.case.records[key].model_dump(mode="json"), received_at=self.case.records[key].authoredAt)
                        for key in sorted(keys)]
        by_key = {source["key"]: source for source in self.sources}
        bound = []
        for value in raw:
            source = by_key[value["source_key"]]
            value = deepcopy(value)
            if value.get("instruction_scope"):
                value["instruction_scope"].setdefault("text", value["text"])
                value["instruction_scope"].setdefault("evidence_quotes", value["evidence_quotes"])
            bound.append(BoundFact.model_validate({**value, "phase": "investigation", "care_track": "foot",
                "organization_id": source["organizationId"], "author_role": source["authorRole"],
                "received_at": source["received_at"]}))
        old = next(fact for fact in bound if fact.source_key == ORDER)
        source = by_key["arr-t1d-mri-request-fulfilled"]
        self.fulfilled = old.model_copy(update=dict(fact_id="fulfilled-request", source_key=source["key"],
            source_revision=source["revisionId"], source_identity=tuple(source["identity"].values()),
            author_role=source["authorRole"], organization_id=source["organizationId"],
            authored_at=source["authoredAt"], clinical_time=source["clinicalTime"], received_at=source["received_at"],
            status="completed", text=source["sourcePayload"]["content"], evidence_quotes=[source["sourcePayload"]["content"]],
            source_links=source["links"]))
        bound.append(self.fulfilled)
        old_booking = next(fact for fact in bound if fact.fact_id == "booking")
        source = by_key["arr-t1d-mri-fulfilled"]
        bound.append(old_booking.model_copy(update=dict(fact_id="fulfilled-booking", source_key=source["key"],
            source_revision=source["revisionId"], source_identity=tuple(source["identity"].values()),
            author_role=source["authorRole"], organization_id=source["organizationId"],
            authored_at=source["authoredAt"], clinical_time=source["clinicalTime"], received_at=source["received_at"],
            status="completed", text=source["sourcePayload"]["content"], evidence_quotes=[source["sourcePayload"]["content"]],
            source_links=source["links"])))
        self.readings = [reading(source, facts=[fact for fact in bound if fact.source_key == source["key"]])
                         for source in self.sources]
        self.selected = choose(self.sources, self.readings, revision=1)

    def project(self, selected):
        return build_pathway("patient", selected.facts, [], coverage=selected,
            as_of=selected.clinical_as_of, version=1, knowledge_snapshot=OFFLINE, build_audit=False)

    @staticmethod
    def state(view):
        return next(activity["instruction_applicability"]["ask"] for track in view["tracks"]
                    for activity in track["activities"] if "ask" in activity.get("instruction_applicability", {}))

    def test_same_batch_and_sequential_approval_end_same_finite_wait(self):
        final = self.project(self.selected)
        self.assertEqual(self.state(final)["state"], "ended")
        self.assertFalse(self.state(final)["completion_claim"])
        original_sources = [source for source in self.sources if source["key"] != self.fulfilled.source_key]
        original_readings = [result for result in self.readings if result["source_ref"]["source_key"] != self.fulfilled.source_key]
        initial = choose(original_sources, original_readings, revision=1)
        baseline = recover_published_coverage(selected_view(initial), original_sources)
        update = choose(self.sources, [result for result in self.readings
            if result["source_ref"]["source_key"] == self.fulfilled.source_key], baseline,
            [source for source in self.sources if source["key"] == self.fulfilled.source_key])
        self.assertTrue(update.complete, update.issues)
        self.assertEqual(self.state(self.project(update))["reason"], self.state(final)["reason"])
        self.assertNotIn("order", {fact["fact_id"] for track in final["tracks"] for activity in track["activities"] for fact in activity["facts"]})

    def test_source_playback_does_not_end_wait_before_completion_sources(self):
        from pathway_generator.playback import build_source_playback_view
        published = selected_view(self.selected)
        # 明确将实际执行和申请完成放在后两步；前面只披露排期与预约。
        late = {"doc-t1d-034-mri-device-completion", self.fulfilled.source_key, "arr-t1d-mri-fulfilled"}
        ordered = [source for source in self.sources if source["key"] not in late]
        ordered.sort(key=lambda source: source["authoredAt"])
        ordered.extend(next(source for source in self.sources if source["key"] == key) for key in
                       ("doc-t1d-034-mri-device-completion", "arr-t1d-mri-fulfilled", self.fulfilled.source_key))
        steps = [{"source_key": source["key"], "authored_at": source["authoredAt"]} for source in ordered]
        early = build_source_playback_view("patient", published, self.sources, steps, len(steps)-4, OFFLINE)
        performed = build_source_playback_view("patient", published, self.sources, steps, len(steps)-3, OFFLINE)
        final = build_source_playback_view("patient", published, self.sources, steps, len(steps)-1, OFFLINE)
        self.assertEqual(self.state(early)["state"], "conditional")
        self.assertEqual(self.state(performed)["state"], "ended")
        self.assertEqual(self.state(final)["state"], "ended")

    def test_same_named_execution_in_another_episode_cannot_end_wait(self):
        facts = [fact.model_copy(update={"episode_id": "another-episode"})
                 if fact.fact_id == "performed" else fact for fact in self.selected.facts]
        selected = deepcopy(self.selected)
        selected.facts = facts
        final = self.project(selected)
        self.assertEqual(self.state(final)["state"], "conditional")


if __name__ == "__main__":
    unittest.main()
