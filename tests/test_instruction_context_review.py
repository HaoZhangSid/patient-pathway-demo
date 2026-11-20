"""用内存库验证范围补充的原缓存、审核、失败及并发边界。"""
import asyncio
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pathway_generator.config import Settings
from pathway_generator.extraction import canonical, prepare_extraction
from pathway_generator.models import BoundFact, Extraction, Fact, InstructionScope, ScopeTransition, SourceEnvelope, IngestRequest
from pathway_generator.scope_review import assert_scope_only
from pathway_generator.service import GeneratorService
from pathway_generator.source_coverage import recover_published_coverage
from pathway_generator.store import Store


def record(key="plan", content=None):
    paragraph = content or "During this hospital stay, use the temporary support plan.\nIf the device stops, ask the ward nurse."
    return SourceEnvelope(key=key, identity={"systemId": "hospital", "sourcePatientId": "local", "recordId": key},
        revisionId="original", operation="create", organizationId="hospital", unitId="ward", authorRole="ward physician",
        authoredAt="2026-05-01T10:00:00+03:00", clinicalTime="2026-05-01T10:00:00+03:00",
        sourcePayload={"encounterId": "stay-1", "content": paragraph})


def request(records, delivery="initial"):
    return IngestRequest(patient_id="p", delivery_id=delivery, received_at="2026-05-01T10:30:00+03:00", records=records,
        patient_bindings=[{"systemId": "hospital", "sourcePatientId": "local", "patientId": "p"}])


def facts(view):
    return {fact["fact_id"]: fact for track in view["tracks"] for activity in track["activities"] for fact in activity["facts"]}


class ContextExtractor:
    def __init__(self, store):
        self.store, self.failed, self.mutation = store, set(), None
        self.calls, self.context_calls, self.before_return = [], [], None
        self.entered, self.release = asyncio.Event(), None

    async def extract(self, source, patient_id=None):
        self.calls.append(source.key)
        text = "If the device stops, ask the ward nurse."
        extracted = [Fact(
            fact_type="instruction", activity_type="care", activity_name="Temporary support", care_track="general",
            phase="treatment", status="conditional", text=text, evidence_quotes=[text], patient_action=True,
            patient_title="Temporary support", patient_text=text, responsible_party="patient", responsibility_text=text,
            instruction_scope=InstructionScope(kind="condition", text=text, condition="If the device stops", evidence_quotes=[text]))]
        if source.key == "mixed":
            appointment = "An MRI appointment is booked."
            background = "The patient has type 1 diabetes."
            transition_text = "The procedure was completed."
            extracted.extend([
                Fact(fact_type="appointment", activity_type="administrative", activity_name="MRI appointment",
                    care_track="foot", phase="assessment", status="booked", text=appointment,
                    evidence_quotes=[appointment], patient_action=False),
                Fact(fact_type="context", activity_type="background", activity_name="Medical background",
                    care_track="diabetes", phase="ongoing", status="reported", text=background,
                    evidence_quotes=[background], patient_action=False),
                Fact(fact_type="care_transition", activity_type="care", activity_name="Procedure completed",
                    care_track="foot", phase="treatment", status="completed", text=transition_text,
                    evidence_quotes=[transition_text], patient_action=False,
                    scope_transition=ScopeTransition(kind="stage_reached", scope_kind="event", text=transition_text,
                        evidence_quotes=[transition_text])),
            ])
        if source.key == "legacy-context-mixed":
            for fact in extracted:
                if fact.fact_type in {"appointment", "care_transition"}:
                    quote = fact.evidence_quotes[0]
                    fact.instruction_scope = InstructionScope(kind="event", text=quote,
                        stage="During this hospital stay", evidence_quotes=[quote])
        value = Extraction(document_kind="Nursing plan", title="Temporary support", facts=extracted)
        value = prepare_extraction(value, source)
        key = "clinical:" + source.key
        self.store.put_cached(key, value.model_dump(mode="json"))
        return value, {"mode": "model", "cache_key": key, "cache_hit": False}

    async def supplement_instruction_context(self, value, source, patient_id=None):
        self.context_calls.append(source.key)
        self.entered.set()
        if self.release:
            await self.release.wait()
        if source.key in self.failed:
            raise RuntimeError("provider unavailable")
        result = value.model_copy(deep=True)
        for fact in result.facts:
            if fact.fact_type in {"instruction", "order", "work_plan"}:
                fact.instruction_scope = InstructionScope(kind="event",
                    text="During this hospital stay", stage="During this hospital stay",
                    condition="If the device stops", evidence_quotes=[source.sourcePayload["content"]],
                    context_basis="bounded", context_evidence=[source.sourcePayload["content"]])
        if self.mutation:
            self.mutation(result)
        key = "context:" + sha256(canonical(result.model_dump(mode="json")).encode()).hexdigest()
        self.store.put_cached(key, result.model_dump(mode="json"))
        if self.before_return:
            self.before_return()
        return result, {"status": "completed", "cache_key": key, "scope_context_version": "test-context-1"}

    async def close(self):
        pass


class InstructionContextReviewTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="pathway-scope-review-")
        self.environment = patch.dict(os.environ, {"PATHWAY_KNOWLEDGE_ADMIN_DATABASE":
            str(Path(self.temporary.name) / "knowledge.sqlite3")})
        self.environment.start()
        self.settings = Settings("https://example.invalid/v1", "test-key", "test-model", Path(":memory:"))
        self.store = Store(":memory:")
        self.extractor = ContextExtractor(self.store)
        self.service = GeneratorService(self.settings, self.store, self.extractor)
        result = asyncio.run(self.service.ingest(request([record()]), review=True))
        self.store.decide_proposal("p", result["proposal_id"], "approved")
        self.store.save_demo_run({"patient_id": "p", "run_id": "existing-run", "case_id": "influenza", "mode": "baseline",
            "next_delivery_index": 9, "phase": "idle", "queue_version": "source-v1", "queue_fingerprint": "saved"})

    def tearDown(self):
        asyncio.run(self.service.close())
        self.environment.stop()
        self.temporary.cleanup()

    def refresh(self):
        return asyncio.run(self.service.refresh_instruction_context("p"))

    def assert_unmodified(self, original):
        self.assertEqual(self.store.published_view("p"), original)
        self.assertEqual(self.store.demo_run("p")["next_delivery_index"], 9)

    def test_scope_requires_approval_preserves_sources_facts_and_demo_position(self):
        original = self.store.published_view("p")
        sources, run = self.store.source_history("p"), self.store.demo_run("p")
        old_cache = self.store.get_cached("clinical:plan")
        result = self.refresh()
        self.assertEqual(result["status"], "pending")
        self.assertEqual(result["source_count"], 1)
        self.assertEqual(result["failed_sources"], [])
        self.assert_unmodified(original)
        pending = self.store.pending_proposal("p")["view"]
        self.assertEqual(set(facts(original)), set(facts(pending)))
        for key, before in facts(original).items():
            after = facts(pending)[key]
            self.assertEqual({k: v for k, v in before.items() if k not in {"instruction_scope", "scope_transition"}},
                             {k: v for k, v in after.items() if k not in {"instruction_scope", "scope_transition"}})
        self.assertEqual(pending["as_of"], original["as_of"])
        self.assertEqual(pending["last_update"], original["last_update"])
        self.assertEqual(result["scope_review"]["review_changes"][0]["context_evidence"], [record().sourcePayload["content"]])
        self.assertEqual(self.store.publication_state("p")["review_kind"], "scope")
        self.assertEqual(self.extractor.calls, ["plan"])
        self.store.decide_proposal("p", result["proposal"]["proposal_id"], "approved")
        current = self.store.published_view("p")
        self.assertEqual(next(iter(facts(current).values()))["instruction_scope"]["context_basis"], "bounded")
        self.assertEqual(self.store.source_history("p"), sources)
        self.assertEqual(self.store.demo_run("p"), run)
        self.assertEqual(self.store.revision("p"), original["version"])
        self.assertEqual(self.store.get_cached("clinical:plan"), old_cache)
        with self.store._read() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM deliveries").fetchone()[0], 1)
        self.assertTrue(recover_published_coverage(current, sources).complete)

    def test_rejection_and_model_failure_keep_published_content(self):
        original = self.store.published_view("p")
        notices = self.store.list_notifications("p")
        self.extractor.failed.add("plan")
        failed = self.refresh()
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["failed_sources"][0]["source_key"], "plan")
        self.assertIsNone(self.store.pending_proposal("p"))
        self.assert_unmodified(original)
        self.extractor.failed.clear()
        pending = self.refresh()
        self.store.decide_proposal("p", pending["proposal"]["proposal_id"], "rejected")
        self.assert_unmodified(original)
        self.assertEqual(self.store.list_notifications("p"), notices)

    def test_scope_approval_notifies_context_once_without_repeating_medical_changes(self):
        original = self.store.published_view("p")
        initial = self.store.list_notifications("p")
        result = self.refresh()
        self.assertEqual(self.store.list_notifications("p"), initial)
        proposal_id = result["proposal"]["proposal_id"]
        self.store.decide_proposal("p", proposal_id, "approved")
        notices = self.store.list_notifications("p")
        added = [item for item in notices if item["notification_id"] not in {row["notification_id"] for row in initial}]
        self.assertEqual(len(added), 1)
        self.assertEqual(added[0]["title"], "Earlier care instructions clarified")
        self.assertEqual(added[0]["priority"], "routine")
        self.assertEqual(added[0]["target_route"], "care")
        self.assertIsNone(added[0]["occurred_at"])
        self.assertTrue(added[0]["event_id"].startswith("instruction-context:"))
        self.assertIn("already in your care record", added[0]["body"])
        self.assertEqual(added[0]["source_refs"], ["plan"])
        current = self.store.published_view("p")
        with self.store._transaction() as db:
            self.assertEqual(self.store._publish_notifications_db(db, "p", proposal_id,
                current["version"], original, current, "2026-05-01T12:00:00+03:00"), 0)
            self.assertEqual(self.store._publish_notifications_db(db, "p", "resaved-scope",
                current["version"], current, current, "2026-05-01T12:01:00+03:00"), 0)
        self.assertEqual(self.store.list_notifications("p"), notices)

    def test_scope_only_publication_does_not_repeat_existing_result_or_medicine(self):
        original_extract = self.extractor.extract
        async def with_medical_facts(source, patient_id=None):
            if source.key == "lab":
                self.extractor.calls.append(source.key)
                usage = {"mode": "model", "cache_key": "clinical:lab", "cache_hit": False}
                text = source.sourcePayload["content"]
                value = Extraction(document_kind="Laboratory report", title="Test result", facts=[Fact(
                    fact_type="result", activity_type="test", activity_name="Marker A result", care_track="general",
                    phase="investigation", status="final", text=text, evidence_quotes=[text])])
            else:
                value, usage = await original_extract(source, patient_id)
                if source.key == "medicine":
                    value.facts[0].fact_type = "order"
                    value.facts[0].activity_type = "medication"
                    value.facts[0].activity_name = "Temporary medicine instruction"
            self.store.put_cached(usage["cache_key"], value.model_dump(mode="json"))
            return value, usage
        lab = record("lab")
        lab.authorRole = "laboratory scientist"
        lab.unitId = "laboratory"
        lab.sourcePayload = {"documentType": "Laboratory report", "content": "Marker A is 10."}
        with patch.object(self.extractor, "extract", with_medical_facts):
            result = asyncio.run(self.service.ingest(request([lab, record("medicine")], "medical-records"), review=True))
        self.store.decide_proposal("p", result["proposal_id"], "approved")
        original = self.store.published_view("p")
        notices = self.store.list_notifications("p")
        self.assertTrue(any(item["kind"] == "result" for item in notices))
        result = self.refresh()
        self.store.decide_proposal("p", result["proposal"]["proposal_id"], "approved")
        added = [item for item in self.store.list_notifications("p")
            if item["notification_id"] not in {row["notification_id"] for row in notices}]
        self.assertEqual(len(added), 1)
        self.assertEqual(added[0]["title"], "Earlier care instructions clarified")
        self.assertEqual(added[0]["kind"], "care")
        self.assertEqual(added[0]["priority"], "routine")
        before, after = facts(original), facts(self.store.published_view("p"))
        for key in before:
            if before[key]["fact_type"] in {"order", "result"}:
                self.assertEqual({name: value for name, value in before[key].items() if name not in {"instruction_scope", "scope_transition"}},
                    {name: value for name, value in after[key].items() if name not in {"instruction_scope", "scope_transition"}})

    def test_partial_failure_retains_exact_failed_source_and_requires_review(self):
        result = asyncio.run(self.service.ingest(request([record("other")], "second"), review=True))
        self.store.decide_proposal("p", result["proposal_id"], "approved")
        original = self.store.published_view("p")
        self.extractor.failed.add("other")
        result = self.refresh()
        self.assertEqual(result["status"], "pending")
        self.assertEqual(result["source_count"], 2)
        self.assertEqual(result["failed_sources"][0]["source_key"], "other")
        pending = self.store.pending_proposal("p")["view"]
        for key, before in facts(original).items():
            if before["source_key"] == "other":
                self.assertEqual(facts(pending)[key], before)
        self.assert_unmodified(original)
        self.store.decide_proposal("p", result["proposal"]["proposal_id"], "approved")
        published = facts(self.store.published_view("p"))
        for key, before in facts(original).items():
            if before["source_key"] == "other":
                self.assertEqual(published[key], before)
        plan_fact = next(value for value in published.values() if value["source_key"] == "plan")
        self.assertEqual(plan_fact["instruction_scope"]["context_basis"], "bounded")

    def test_non_scope_edits_are_rejected_per_source_including_wording_and_responsibility(self):
        original = self.store.published_view("p")
        for field, value in (("text", "A new treatment."), ("status", "active"),
                             ("patient_text", "New patient words."), ("responsible_party", "care_team"),
                             ("responsibility_text", None), ("report_events_verified", True)):
            with self.subTest(field=field):
                self.extractor.mutation = lambda result, f=field, v=value: setattr(result.facts[0], f, v)
                result = self.refresh()
                self.assertEqual(result["status"], "failed")
                self.assertIsNone(self.store.pending_proposal("p"))
                self.assert_unmodified(original)

    def test_scope_review_cannot_change_non_instruction_scope_or_any_recorded_transition(self):
        original = self.store.published_view("p")
        fact_id, row = next(iter(facts(original).items()))
        instruction = BoundFact.model_validate(row)
        appointment = instruction.model_copy(update={"fact_type": "appointment"})
        without_appointment_scope = appointment.model_copy(update={"instruction_scope": None})
        with self.assertRaisesRegex(ValueError, "non-instruction facts"):
            assert_scope_only({fact_id: appointment}, {fact_id: without_appointment_scope})

        transition = ScopeTransition(kind="scope_ended", scope_kind="event", text="The procedure ended.",
                                     evidence_quotes=["The procedure ended."])
        with self.assertRaisesRegex(ValueError, "recorded events"):
            assert_scope_only({fact_id: instruction}, {fact_id: instruction.model_copy(update={"scope_transition": transition})})

    def test_mixed_source_scope_review_publishes_only_instruction_context_changes(self):
        content = ("During this hospital stay, use the temporary support plan. If the device stops, ask the ward nurse. "
                   "An MRI appointment is booked. The patient has type 1 diabetes. The procedure was completed.")
        received = asyncio.run(self.service.ingest(request([record("mixed", content)], "mixed-record"), review=True))
        self.store.decide_proposal("p", received["proposal_id"], "approved")
        original = self.store.published_view("p")
        original_facts = facts(original)

        result = self.refresh()

        self.assertEqual(result["status"], "pending")
        proposal = self.store.pending_proposal("p")["view"]
        proposed_facts = facts(proposal)
        self.assertEqual(set(original_facts), set(proposed_facts))
        changes = proposal["scope_review"]["review_changes"]
        self.assertTrue(changes)
        self.assertTrue(all(row["fact_type"] in {"instruction", "order", "work_plan"} for row in changes))
        for fact_id, before in original_facts.items():
            if before["fact_type"] not in {"instruction", "order", "work_plan"}:
                self.assertEqual(proposed_facts[fact_id], before)

        self.store.decide_proposal("p", result["proposal"]["proposal_id"], "approved")
        published_facts = facts(self.store.published_view("p"))
        for fact_id, before in original_facts.items():
            if before["fact_type"] not in {"instruction", "order", "work_plan"}:
                self.assertEqual(published_facts[fact_id], before)
        appointment = next(row for row in published_facts.values() if row["fact_type"] == "appointment")
        context = next(row for row in published_facts.values() if row["fact_type"] == "context")
        transition = next(row for row in published_facts.values() if row["fact_type"] == "care_transition")
        self.assertEqual(appointment["text"], "An MRI appointment is booked.")
        self.assertEqual(context["text"], "The patient has type 1 diabetes.")
        self.assertEqual(transition["scope_transition"]["text"], "The procedure was completed.")

    def test_scope_review_keeps_legacy_scope_metadata_on_non_instruction_facts(self):
        content = ("During this hospital stay, use the temporary support plan. If the device stops, ask the ward nurse. "
                   "An MRI appointment is booked. The patient has type 1 diabetes. The procedure was completed.")
        received = asyncio.run(self.service.ingest(
            request([record("legacy-context-mixed", content)], "legacy-context-mixed-record"), review=True))
        self.store.decide_proposal("p", received["proposal_id"], "approved")
        original = self.store.published_view("p")
        original_facts = facts(original)

        result = self.refresh()

        self.assertEqual(result["status"], "pending")
        self.assertEqual(result["failed_sources"], [])
        proposal = self.store.pending_proposal("p")["view"]
        proposed = facts(proposal)
        self.assertEqual(set(proposed), set(original_facts))
        for fact_id, before in original_facts.items():
            if before["fact_type"] not in {"instruction", "order", "work_plan"}:
                self.assertEqual(proposed[fact_id], before)
        self.assertTrue(any(row["fact_type"] == "instruction"
                             for row in proposal["scope_review"]["review_changes"]))

    def test_confirm_api_rejects_non_instruction_scope_tampering_without_publication_or_notification(self):
        from fastapi.testclient import TestClient
        with patch.object(Settings, "load", return_value=self.settings):
            from pathway_generator.app import create_app
        from pathway_generator.knowledge_admin import DraftStore
        content = ("During this hospital stay, use the temporary support plan. If the device stops, ask the ward nurse. "
                   "An MRI appointment is booked. The patient has type 1 diabetes. The procedure was completed.")
        received = asyncio.run(self.service.ingest(request([record("mixed", content)], "mixed-record"), review=True))
        self.store.decide_proposal("p", received["proposal_id"], "approved")
        original = self.store.published_snapshot("p")
        notifications = self.store.list_notifications("p")
        result = self.refresh()
        proposal = self.store.pending_proposal("p")
        appointment = next(row for row in facts(proposal["view"]).values() if row["fact_type"] == "appointment")
        appointment["instruction_scope"] = InstructionScope(kind="event", text="An MRI appointment is booked.",
            evidence_quotes=["An MRI appointment is booked."]).model_dump(mode="json")
        with self.store._transaction() as db:
            db.execute("UPDATE pathway_proposals SET view_json=? WHERE proposal_id=?",
                       (json.dumps(proposal["view"]), proposal["proposal_id"]))

        with TestClient(create_app(self.settings, self.service, knowledge_store=DraftStore(":memory:"))) as client:
            response = client.post("/api/patients/p/review/confirm", json={"proposal_id": result["proposal"]["proposal_id"]})
            self.assertEqual(response.status_code, 409, response.text)
            self.assertEqual(self.store.published_snapshot("p"), original)
            self.assertEqual(self.store.list_notifications("p"), notifications)

    def test_missing_original_cache_fails_without_reextracting(self):
        original = self.store.published_view("p")
        with self.store._transaction() as db:
            db.execute("DELETE FROM extraction_cache WHERE cache_key='clinical:plan'")
        result = self.refresh()
        self.assertEqual(result["status"], "failed")
        self.assertEqual(self.extractor.context_calls, [])
        self.assertEqual(self.extractor.calls, ["plan"])
        self.assert_unmodified(original)

    def test_old_or_missing_context_is_not_accepted_as_a_reviewed_supplement(self):
        original = self.store.published_view("p")
        def old_context(result):
            result.facts[0].instruction_scope.context_basis = None
            result.facts[0].instruction_scope.context_evidence = None
        for mutation in (old_context, lambda result: setattr(result.facts[0], "instruction_scope", None),
                         lambda result: setattr(result.facts[0].instruction_scope, "context_evidence", ["Invented paragraph."])):
            with self.subTest(mutation=mutation):
                self.extractor.mutation = mutation
                result = self.refresh()
                self.assertEqual(result["status"], "failed")
                self.assertIsNone(self.store.pending_proposal("p"))
                self.assert_unmodified(original)

    def test_pending_update_and_unpublished_source_block_refresh(self):
        pending = asyncio.run(self.service.ingest(request([record("other")], "second"), review=True))
        with self.assertRaisesRegex(ValueError, "waiting update"):
            self.refresh()
        self.store.decide_proposal("p", pending["proposal_id"], "rejected")
        with self.assertRaisesRegex(ValueError, "newly received"):
            self.refresh()

    def test_deleted_supplement_cache_blocks_publication(self):
        original = self.store.published_view("p")
        result = self.refresh()
        with self.store._transaction() as db:
            db.execute("DELETE FROM extraction_cache WHERE cache_key LIKE 'context:%'")
        with self.assertRaisesRegex(ValueError, "cache"):
            self.store.decide_proposal("p", result["proposal"]["proposal_id"], "approved")
        self.assert_unmodified(original)

    def test_tampered_scope_review_metadata_blocks_publication(self):
        original = self.store.published_view("p")
        result = self.refresh()
        proposal = self.store.pending_proposal("p")
        proposal["view"]["scope_review"]["review_changes"][0]["text"] = "Pretend this says something else."
        with self.store._transaction() as db:
            db.execute("UPDATE pathway_proposals SET view_json=? WHERE proposal_id=?",
                       (json.dumps(proposal["view"]), proposal["proposal_id"]))
        with self.assertRaisesRegex(ValueError, "differences"):
            self.store.decide_proposal("p", result["proposal"]["proposal_id"], "approved")
        self.assert_unmodified(original)

    def test_patient_wording_tamper_cannot_use_the_ordinary_display_exception(self):
        original = self.store.published_view("p")
        result = self.refresh()
        proposal = self.store.pending_proposal("p")
        next(iter(facts(proposal["view"]).values()))["patient_text"] = "An unreviewed new instruction."
        with self.store._transaction() as db:
            db.execute("UPDATE pathway_proposals SET view_json=? WHERE proposal_id=?",
                       (json.dumps(proposal["view"]), proposal["proposal_id"]))
        with self.assertRaisesRegex(ValueError, "wording|clinical facts"):
            self.store.decide_proposal("p", result["proposal"]["proposal_id"], "approved")
        self.assert_unmodified(original)

    def test_scope_review_cannot_be_disguised_as_wording_only(self):
        original = self.store.published_view("p")
        result = self.refresh()
        proposal = self.store.pending_proposal("p")
        proposal["view"]["wording_review"] = {"id": "pretend-wording"}
        with self.store._transaction() as db:
            db.execute("UPDATE pathway_proposals SET view_json=? WHERE proposal_id=?",
                       (json.dumps(proposal["view"]), proposal["proposal_id"]))
        with self.assertRaisesRegex(ValueError, "wording-only"):
            self.store.decide_proposal("p", result["proposal"]["proposal_id"], "approved")
        self.assert_unmodified(original)

    def test_api_uses_a_job_and_the_normal_approval_endpoint(self):
        from fastapi.testclient import TestClient
        # app模块保留一个默认app；导入时也必须隔离到内存，不能触及维护库。
        with patch.object(Settings, "load", return_value=self.settings):
            from pathway_generator.app import create_app
        from pathway_generator.knowledge_admin import DraftStore
        original = self.store.published_snapshot("p")
        with TestClient(create_app(self.settings, self.service, knowledge_store=DraftStore(":memory:"))) as client:
            started = client.post("/api/patients/p/scope-review")
            self.assertEqual(started.status_code, 202)
            for _ in range(100):
                job = client.get("/api/jobs/" + started.json()["job_id"]).json()
                if job["status"] in {"completed", "failed"}:
                    break
            self.assertEqual(job["status"], "completed", job)
            self.assertEqual(job["result"]["status"], "pending")
            self.assertEqual(self.store.published_snapshot("p"), original)
            self.assertEqual(client.post("/api/patients/p/scope-review").status_code, 409)
            response = client.post("/api/patients/p/review/confirm", json={"proposal_id": job["result"]["proposal"]["proposal_id"]})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertNotEqual(self.store.published_snapshot("p")["publication_ref"], original["publication_ref"])

    def test_confirm_api_rejects_scope_transition_mutation_and_keeps_publication_and_notifications(self):
        from fastapi.testclient import TestClient
        with patch.object(Settings, "load", return_value=self.settings):
            from pathway_generator.app import create_app
        from pathway_generator.knowledge_admin import DraftStore
        original = self.store.published_snapshot("p")
        notifications = self.store.list_notifications("p")
        result = self.refresh()
        proposal = self.store.pending_proposal("p")
        changed_fact = next(iter(facts(proposal["view"]).values()))
        changed_fact["scope_transition"] = {"kind": "scope_ended", "scope_kind": "event",
            "text": "The procedure ended.", "evidence_quotes": ["The procedure ended."]}
        with self.store._transaction() as db:
            db.execute("UPDATE pathway_proposals SET view_json=? WHERE proposal_id=?",
                       (json.dumps(proposal["view"]), proposal["proposal_id"]))
        with TestClient(create_app(self.settings, self.service, knowledge_store=DraftStore(":memory:"))) as client:
            response = client.post("/api/patients/p/review/confirm", json={"proposal_id": result["proposal"]["proposal_id"]})
            self.assertEqual(response.status_code, 409, response.text)
            self.assertEqual(self.store.published_snapshot("p"), original)
            self.assertEqual(self.store.list_notifications("p"), notifications)

    def test_publication_changed_while_model_running_discards_result(self):
        original = self.store.published_view("p")
        replacement = deepcopy(original)
        replacement["last_update"]["received_at"] = "2026-05-01T11:00:00+03:00"
        self.extractor.before_return = lambda: self.store.save_view("p", original["version"], replacement)
        with self.assertRaisesRegex(ValueError, "changed"):
            self.refresh()
        self.assertEqual(self.store.published_view("p"), replacement)
        self.assertIsNone(self.store.pending_proposal("p"))
        self.assertEqual(self.store.latest_processing_attempt("p")["status"], "discarded")

    def test_cancelled_review_has_a_terminal_durable_result_without_reading_the_source(self):
        original = self.store.published_view("p")
        async def cancel_review():
            self.extractor.release = asyncio.Event()
            task = asyncio.create_task(self.service.refresh_instruction_context("p"))
            await self.extractor.entered.wait()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        asyncio.run(cancel_review())
        processing = self.store.latest_processing_attempt("p")
        self.assertEqual(processing["status"], "discarded")
        self.assertTrue(processing["completed_at"])
        self.assertEqual(processing["read_results"], [])
        self.assertIsNone(self.store.pending_proposal("p"))
        self.assert_unmodified(original)

    def test_new_source_during_review_discards_only_this_review(self):
        original = self.store.published_view("p")
        previous_run = self.store.demo_run("p")
        self.extractor.before_return = lambda: self.store.ingest("p", "new-source",
            "2026-05-01T11:00:00+03:00", [record("new-plan")], preserve_view=True)
        with self.assertRaisesRegex(ValueError, "changed"):
            self.refresh()
        with self.store._read() as db:
            row = db.execute("SELECT result_json FROM delivery_attempts WHERE patient_id='p' "
                "AND json_extract(result_json,'$.processing.purpose')='scope_review' ORDER BY id DESC LIMIT 1").fetchone()
        processing = json.loads(row[0])["processing"]
        self.assertEqual(processing["status"], "discarded")
        self.assertTrue(processing["completed_at"])
        self.assertEqual(len(processing["read_results"]), 1)
        self.assertEqual({row["key"] for row in self.store.source_history("p")}, {"plan", "new-plan"})
        self.assertEqual(self.store.demo_run("p"), previous_run)
        self.assertIsNone(self.store.pending_proposal("p"))
        self.assert_unmodified(original)

    def test_failed_durable_save_cancels_other_source_workers_before_discarding(self):
        result = asyncio.run(self.service.ingest(request([record("other")], "second"), review=True))
        self.store.decide_proposal("p", result["proposal_id"], "approved")
        original = self.store.published_view("p")
        supplement = self.extractor.supplement_instruction_context
        cancelled = []
        async def run_review():
            other_started, never_release = asyncio.Event(), asyncio.Event()
            async def coordinated(value, source, patient_id=None):
                if source.key == "other":
                    other_started.set()
                    try:
                        await never_release.wait()
                    except asyncio.CancelledError:
                        cancelled.append(source.key)
                        raise
                await other_started.wait()
                return await supplement(value, source, patient_id)
            with patch.object(self.extractor, "supplement_instruction_context", coordinated), \
                    patch.object(self.store, "record_processing_source_result", side_effect=RuntimeError("save failed")):
                with self.assertRaisesRegex(RuntimeError, "save failed"):
                    await self.service.refresh_instruction_context("p")
        asyncio.run(run_review())
        self.assertEqual(cancelled, ["other"])
        processing = self.store.latest_processing_attempt("p")
        self.assertEqual(processing["status"], "discarded")
        self.assertTrue(processing["completed_at"])
        self.assertEqual(processing["read_results"], [])
        self.assertEqual(len(processing["failed_target_refs"]), 2)
        self.assertIsNone(self.store.pending_proposal("p"))
        self.assert_unmodified(original)

    def test_later_medical_update_keeps_scope_and_cache_provenance(self):
        reviewed = self.refresh()
        self.store.decide_proposal("p", reviewed["proposal"]["proposal_id"], "approved")
        approved = next(iter(facts(self.store.published_view("p")).values()))
        result = asyncio.run(self.service.ingest(request([record("other")], "second"), review=True))
        self.store.decide_proposal("p", result["proposal_id"], "approved")
        current = self.store.published_view("p")
        self.assertEqual(facts(current)[approved["fact_id"]], approved)
        entry = next(e for e in current["source_state"]["manifest"]["entries"] if e["source_ref"]["source_key"] == "plan")
        self.assertTrue(entry["cache_key"].startswith("context:"))
        result = self.refresh()
        self.assertNotIn("plan", [row["source_key"] for row in result["failed_sources"]])

    def test_pipeline_change_preserves_approved_context_and_exact_cache(self):
        reviewed = self.refresh()
        self.store.decide_proposal("p", reviewed["proposal"]["proposal_id"], "approved")
        before = self.store.published_view("p")
        approved = next(iter(facts(before).values()))
        cache = next(entry["cache_key"] for entry in before["source_state"]["manifest"]["entries"]
            if entry["source_ref"]["source_key"] == "plan")
        signature = self.service.pipeline_signature()
        self.service.pipeline_signature = lambda: signature + "-knowledge-or-display-change"
        result = asyncio.run(self.service.ingest(request([record("other")], "second"), review=True))
        pending = self.store.pending_proposal("p")["view"]
        self.assertEqual(facts(pending)[approved["fact_id"]], approved)
        entry = next(entry for entry in pending["source_state"]["manifest"]["entries"]
            if entry["source_ref"]["source_key"] == "plan")
        self.assertEqual(entry["cache_key"], cache)
        self.assertEqual(self.extractor.calls, ["plan", "other"])
        self.store.decide_proposal("p", result["proposal_id"], "approved")
        self.assertEqual(facts(self.store.published_view("p"))[approved["fact_id"]], approved)
        self.assertNotIn("plan", [row["source_key"] for row in self.refresh()["failed_sources"]])

    def test_source_revision_does_not_inherit_predecessor_context(self):
        reviewed = self.refresh()
        self.store.decide_proposal("p", reviewed["proposal"]["proposal_id"], "approved")
        corrected = record("revised-plan").model_copy(update={"identity": record().identity,
            "revisionId": "amended", "predecessorRevisionId": "original", "operation": "correct"})
        signature = self.service.pipeline_signature()
        self.service.pipeline_signature = lambda: signature + "-new-version"
        result = asyncio.run(self.service.ingest(request([corrected], "correction"), review=True))
        self.assertIn("revised-plan", self.extractor.calls)
        pending = self.store.pending_proposal("p")["view"]
        values = list(facts(pending).values())
        self.assertEqual({item["source_revision"] for item in values}, {"amended"})
        self.assertTrue(all(item["instruction_scope"]["kind"] == "condition" for item in values))
        self.assertTrue(all(not item["instruction_scope"].get("context_basis") for item in values))


if __name__ == "__main__":
    unittest.main()
