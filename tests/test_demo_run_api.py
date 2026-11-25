"""演示控制的状态与审核边界；使用离线提取，不替代患者体验验收。"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from pathway_generator.cases import Case, LEGACY_QUEUE_VERSION, SOURCE_QUEUE_VERSION, load_cases
from pathway_generator.config import Settings
from pathway_generator.demo_state import new_run
from pathway_generator.knowledge_admin import DraftStore
from pathway_generator.service import GeneratorService
from pathway_generator.store import Store
from test_generator_runtime import FakeExtractor


class PausingExtractor(FakeExtractor):
    """暂停生成以检查刷新状态和进程中断，不阻塞应用事件循环。"""

    def __init__(self):
        super().__init__()
        self.started = threading.Event()
        self.resume = threading.Event()

    async def extract(self, source, patient_id=None):
        self.started.set()
        while not self.resume.is_set():
            await asyncio.sleep(0.002)
        return await super().extract(source, patient_id)


class DemoRunApiTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory(prefix="pathway-demo-run-")
        self.knowledge_environment = patch.dict(os.environ, {
            "PATHWAY_DATABASE": str(Path(self.temporary.name) / "module-default.sqlite3"),
            "PATHWAY_KNOWLEDGE_ADMIN_DATABASE": str(Path(self.temporary.name) / "knowledge.sqlite3"),
            "PATHWAY_API_KEY": "",
            "PATHWAY_API_BASE_URL": "https://example.invalid/v1",
        })
        self.knowledge_environment.start()
        self.settings = Settings("https://example.invalid/v1", "", "gpt-6.1-sol",
                                 Path(self.temporary.name) / "state.sqlite3")
        self.cases = load_cases()
        self.open_client()

    def open_client(self, extractor=None):
        # 应用模块会创建默认 app，首次导入也必须已处于临时配置中。
        from pathway_generator.app import create_app

        self.extractor = extractor or FakeExtractor()
        self.service = GeneratorService(self.settings, Store(self.settings.database), self.extractor)
        self.knowledge = DraftStore(":memory:")
        self.client = TestClient(create_app(self.settings, self.service, knowledge_store=self.knowledge))
        self.client.__enter__()

    def close_client(self):
        if self.client is not None:
            self.client.__exit__(None, None, None)
            self.client = None
        for owner in (self.knowledge, self.knowledge.snapshots):
            keeper = getattr(owner, "_keeper", None)
            if keeper is not None:
                keeper.close()
                owner._keeper = None

    def tearDown(self):
        self.close_client()
        self.knowledge_environment.stop()
        self.temporary.cleanup()

    def state(self, case_id="influenza"):
        response = self.client.get(f"/api/cases/{case_id}/demo-state")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def patient(self, case_id="influenza"):
        return self.cases[case_id].patient_id

    def published(self, case_id="influenza"):
        response = self.client.get(f"/api/patients/{self.patient(case_id)}/pathway?audience=patient")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def source_keys(self, case_id="influenza"):
        return {row["key"] for row in self.service.store.source_history(self.patient(case_id))}

    def await_job(self, response, expected="completed"):
        self.assertEqual(response.status_code, 202, response.text)
        job_id = response.json()["job_id"]
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            job = self.client.get(f"/api/jobs/{job_id}").json()
            if job["status"] in {"completed", "failed"}:
                self.assertEqual(job["status"], expected, job)
                return job
            time.sleep(0.002)
        self.fail("进程内生成任务没有在限定时间内结束")

    def start(self, scenario_id="influenza-booking-reschedule", case_id="influenza", **extra):
        return self.await_job(self.client.post(f"/api/cases/{case_id}/scenario", json={
            "scenario_id": scenario_id, "catalog_signature": self.state(case_id)["scenario_catalog"]["signature"], **extra,
        }))

    def advance(self, case_id="influenza", **extra):
        return self.await_job(self.client.post(f"/api/cases/{case_id}/advance", json=extra))

    def decide(self, decision="confirm", case_id="influenza"):
        patient_id = self.patient(case_id)
        review = self.client.get(f"/api/patients/{patient_id}/review").json()
        self.assertEqual(review["status"], "pending", review)
        response = self.client.post(f"/api/patients/{patient_id}/review/{decision}", json={
            "proposal_id": review["proposal"]["proposal_id"],
        })
        self.assertEqual(response.status_code, 200, response.text)
        return review

    def decide_patient(self, patient_id, decision="confirm"):
        review = self.client.get(f"/api/patients/{patient_id}/review").json()
        self.assertEqual(review["status"], "pending", review)
        response = self.client.post(f"/api/patients/{patient_id}/review/{decision}", json={
            "proposal_id": review["proposal"]["proposal_id"],
        })
        self.assertEqual(response.status_code, 200, response.text)
        return review

    def reset(self, case_id="influenza"):
        response = self.client.post(f"/api/patients/{self.patient(case_id)}/reset")
        self.assertEqual(response.status_code, 200, response.text)

    def test_reading_empty_state_does_not_invent_a_change_step_or_patient_sources(self):
        first = self.state()
        second = self.state()
        self.assertEqual(first["status"], "empty")
        self.assertEqual(second["status"], "empty")
        self.assertIsNone(first["progress"]["change_step"])
        self.assertEqual(first["progress"]["received"], 0)
        self.assertEqual(self.source_keys(), set())

    def test_demo_catalog_and_switch_permissions_describe_the_same_source_queue(self):
        for case_id in self.cases:
            with self.subTest(case=case_id):
                state = self.state(case_id)
                catalog = state["scenario_catalog"]
                self.assertEqual(catalog["case_id"], case_id)
                self.assertEqual(catalog["queue_unit"], "source_record")
                self.assertEqual(catalog["queue_version"], SOURCE_QUEUE_VERSION)
                self.assertEqual(catalog["options"], state["switch_options"])
                self.assertEqual(catalog["signature"], self.state(case_id)["scenario_catalog"]["signature"])
                for option in catalog["options"]:
                    queue = self.cases[case_id].source_deliveries(self.cases[case_id].scenario_deliveries(option["id"]))
                    self.assertEqual(option["total"], len(queue))
                    self.assertEqual(option["baseline_prefix"], self.cases[case_id].source_baseline_prefix(option["id"]))
                    if option["change_step"] is not None:
                        self.assertEqual(option["change_step"], option["baseline_prefix"] + 1)
                self.assertFalse(self.source_keys(case_id))

    def test_reschedule_branch_copies_current_publication_and_keeps_original_separate(self):
        case = self.cases["influenza"]
        self.start("influenza-sequential")
        state = self.state()
        target_booking = "arr-flu-follow-up-original"
        for _ in range(20):
            if target_booking in self.source_keys():
                if state["status"] == "awaiting_review":
                    self.decide()
                break
            if state["status"] == "awaiting_review":
                self.decide()
            state = self.state()
            self.advance(run_id=state["run_id"])
            state = self.state()
        else:
            self.fail("The nurse follow-up appointment did not arrive in the baseline story")
        original_before = self.service.store.published_view(case.patient_id)
        self.assertIsNotNone(original_before)
        state = self.state()
        self.advance(run_id=state["run_id"])
        pending_state = self.state()
        self.assertEqual(pending_state["status"], "awaiting_review")
        original_pending = self.service.store.pending_proposal(case.patient_id)
        self.assertIsNotNone(original_pending)
        self.assertIn("doc-flu-006-patient-message", self.source_keys())
        signature = self.state()["scenario_catalog"]["signature"]

        request = {
            "patient_id": case.patient_id,
            "scenario_id": "influenza-booking-reschedule",
            "run_id": self.state()["run_id"],
            "catalog_signature": signature,
        }
        with patch.object(Store, "_save_demo_run_db", return_value=False):
            rolled_back = self.client.post("/api/cases/influenza/change-branches", json=request)
        self.assertEqual(rolled_back.status_code, 409, rolled_back.text)
        self.assertEqual(self.service.store.list_demo_branches(case.patient_id), [])
        self.assertEqual(self.service.store.pending_proposal(case.patient_id), original_pending)

        created = self.client.post("/api/cases/influenza/change-branches", json=request)
        self.assertEqual(created.status_code, 200, created.text)
        branch_id = created.json()["patient_id"]
        self.assertNotEqual(branch_id, case.patient_id)
        self.assertEqual(self.service.store.pending_proposal(case.patient_id), original_pending)
        branch_state = self.client.get(f"/api/cases/influenza/demo-state?patient_id={branch_id}").json()
        self.assertEqual(branch_state["mode"], "change_branch")
        branch_before = self.client.get(f"/api/patients/{branch_id}/pathway?audience=patient").json()
        branch_notifications = self.client.get(f"/api/patients/{branch_id}/notifications").json()
        branch_stored_before = self.service.store.published_view(branch_id)
        self.assertEqual(branch_before["version"], original_before["version"])
        self.assertEqual(branch_before["patient_summary"], original_before["patient_summary"])
        self.assertNotEqual(branch_before["publication_id"], original_before.get("publication_id"))
        self.assertEqual(branch_notifications["notifications"], [])
        branch_source_keys = {row["key"] for row in self.service.store.source_history(branch_id)}
        self.assertNotIn("doc-flu-006-patient-message", branch_source_keys)

        changed = self.await_job(self.client.post("/api/cases/influenza/advance", json={
            "patient_id": branch_id, "run_id": branch_state["run_id"],
        }))
        self.assertEqual(changed["status"], "completed", changed)
        proposal = self.client.get(f"/api/patients/{branch_id}/review").json()
        self.assertEqual(proposal["status"], "pending")
        self.assertEqual(self.service.store.published_view(case.patient_id), original_before)
        self.assertEqual(self.service.store.published_view(branch_id), branch_stored_before)
        self.assertEqual(self.service.store.pending_proposal(case.patient_id), original_pending)
        self.assertIn("influenza-booking-moved", {row["key"] for row in self.service.store.source_history(branch_id)})
        self.assertNotIn("influenza-booking-moved", self.source_keys())

        self.decide_patient(branch_id)
        branch_after = self.client.get(f"/api/patients/{branch_id}/pathway?audience=patient").json()
        self.assertNotEqual(branch_after["publication_id"], branch_before["publication_id"])
        self.assertEqual(self.service.store.published_view(case.patient_id), original_before)
        self.assertEqual(self.service.store.pending_proposal(case.patient_id), original_pending)
        branch_after_json = json.dumps(branch_after, ensure_ascii=False)
        self.assertIn("2026-02-11", branch_after_json)
        self.assertIn("2026-02-10", branch_after_json)
        self.assertEqual(self.service.store.published_view(case.patient_id), original_before)
        self.service.store.reset_patient(branch_id)
        self.assertIsNone(self.service.store.demo_branch(branch_id))
        self.assertEqual(self.service.store.published_view(case.patient_id), original_before)
        self.assertEqual(self.service.store.pending_proposal(case.patient_id), original_pending)

        self.decide()
        state = self.state()
        completed_booking = "arr-flu-follow-up-fulfilled"
        for _ in range(20):
            if completed_booking in self.source_keys():
                if state["status"] == "awaiting_review":
                    self.decide()
                break
            if state["status"] == "awaiting_review":
                self.decide()
            state = self.state()
            self.advance(run_id=state["run_id"])
            state = self.state()
        else:
            self.fail("The original nurse follow-up appointment did not reach its completion record")
        ended_original = self.service.store.published_view(case.patient_id)
        stale_branch = self.client.post("/api/cases/influenza/change-branches", json={
            "patient_id": case.patient_id, "scenario_id": "influenza-booking-reschedule",
            "run_id": self.state()["run_id"], "catalog_signature": self.state()["scenario_catalog"]["signature"],
        })
        self.assertEqual(stale_branch.status_code, 409, stale_branch.text)
        self.assertTrue(any(message in stale_branch.json()["detail"] for message in
            ("ended", "not part of the current patient page")), stale_branch.json())
        self.assertEqual(self.service.store.published_view(case.patient_id), ended_original)

    def test_unconfirmed_or_stale_catalog_cannot_clear_or_start_a_different_demo(self):
        self.start()
        self.decide()
        before = self.state()
        keys = self.source_keys()
        published = self.published()
        for action in ("scenario", "import"):
            for signature in (None, "outdated-catalog"):
                with self.subTest(action=action, signature=signature):
                    body = {"reset": True, "run_id": before["run_id"]}
                    if action == "scenario":
                        body["scenario_id"] = "influenza-booking-cancel"
                    if signature is not None:
                        body["catalog_signature"] = signature
                    rejected = self.client.post(f"/api/cases/influenza/{action}", json=body)
                    self.assertEqual(rejected.status_code, 409, rejected.text)
                    self.assertIn("Refresh", rejected.json()["detail"])
                    self.assertEqual(self.source_keys(), keys)
                    self.assertEqual(self.published(), published)
                    self.assertEqual(self.state()["run_id"], before["run_id"])
                    self.assertEqual(self.state()["progress"], before["progress"])

    def test_catalog_definition_change_is_detected_even_when_run_and_position_are_unchanged(self):
        self.start()
        self.decide()
        before = self.state()
        original_metadata = Case.metadata
        def renamed_metadata(case):
            result = original_metadata(case)
            for option in result["scenarios"]:
                if option["id"].endswith("booking-cancel"):
                    option["title"] = "Updated cancellation demonstration"
            return result
        with patch.object(Case, "metadata", renamed_metadata):
            latest = self.state()
            self.assertEqual(latest["run_id"], before["run_id"])
            self.assertEqual(latest["progress"], before["progress"])
            self.assertNotEqual(latest["scenario_catalog"]["signature"], before["scenario_catalog"]["signature"])
            response = self.client.post("/api/cases/influenza/scenario", json={
                "scenario_id": "influenza-booking-cancel", "reset": True, "run_id": before["run_id"],
                "catalog_signature": before["scenario_catalog"]["signature"],
            })
            self.assertEqual(response.status_code, 409, response.text)
            self.assertEqual(self.state()["run_id"], before["run_id"])

    def test_source_queue_preserves_every_source_order_time_and_independent_identity(self):
        for case_id, expected_count in (("influenza", 17), ("type1-diabetes", 79)):
            case = self.cases[case_id]
            queue = case.source_deliveries(case.baseline)
            self.assertEqual(len(queue), expected_count)
            self.assertEqual([d["recordKeys"][0] for d in queue],
                             [key for batch in case.baseline for key in batch["recordKeys"]])
            self.assertEqual(len({d["deliveryId"] for d in queue}), expected_count)
            self.assertTrue(all(len(d["recordKeys"]) == 1 for d in queue))
            self.assertEqual(queue, case.source_deliveries(case.baseline))
            for item in queue:
                parent = next(d for d in case.baseline if d["deliveryId"] == item["parentDeliveryId"])
                self.assertEqual(item["receivedAt"], parent["receivedAt"])
            scenario = case_id + "-booking-reschedule"
            self.assertEqual(case.source_baseline_prefix(scenario), 13 if case_id == "influenza" else 51)
        prescription = self.cases["type1-diabetes"]
        queue = prescription.source_deliveries(prescription.scenario_deliveries("type1-diabetes-prescription-correction"))
        self.assertEqual(queue[51]["recordKeys"], ["t1d-prescription-erroneous-copy"])
        self.assertEqual(queue[52]["recordKeys"], ["t1d-prescription-corrected"])

    def test_review_separates_new_source_from_previously_rejected_unpublished_sources(self):
        self.start()
        self.decide()
        self.advance()
        rejected = self.decide("reject")
        self.advance()
        review = self.client.get(f"/api/patients/{self.patient()}/review").json()
        latest = review["proposed"]["last_update"]
        attempt = self.service.store.processing_attempt(self.patient(),
            review["proposed"]["source_state"]["manifest"]["attempt_id"])
        self.assertEqual(review["source_keys"], [ref["source_key"] for ref in attempt["target_refs"]])
        self.assertEqual(len(review["source_keys"]), 1)
        self.assertEqual(set(review["publication_source_keys"]),
                         set(rejected["source_keys"] + review["source_keys"]))
        self.assertEqual(set(latest["source_keys"]), set(review["publication_source_keys"]),
                         "相对已发布内容的变化应包含前次未发布、这次一并采用的来源")
        self.assertEqual(review["changes"], latest["patient_delta"]["changes"])
        self.assertEqual(review["change_details"], latest["patient_delta"]["change_details"])
        self.assertEqual({row["key"] for row in review["publication_source_records"]},
                         set(review["publication_source_keys"]))

    def test_duplicate_source_advances_with_own_receipt_without_reusing_old_review(self):
        case = self.cases["influenza"]
        delivery = case.source_deliveries(case.baseline)[0]
        result = asyncio.run(self.service.ingest(case.request(delivery), review=True))
        self.service.store.decide_proposal(case.patient_id, result["proposal"]["proposal_id"], "approved")
        version = self.published()["version"]
        run = new_run(case, case.patient_id, "baseline")
        self.assertTrue(self.service.store.save_demo_run(run))
        self.advance(run_id=run["run_id"])
        state = self.state()
        self.assertEqual(state["progress"]["received"], 1)
        self.assertEqual(state["last_receipt"]["outcome"], "duplicate")
        self.assertIsNone(state["last_receipt"]["proposal_id"])
        self.assertFalse(state["last_receipt"]["published"])
        self.assertEqual(state["review"]["status"], "none")
        self.assertEqual(state["status"], "ready")
        self.assertEqual(self.published()["version"], version)

    def test_old_matching_proposal_cannot_recover_new_inflight_step_without_completion_evidence(self):
        case = self.cases["influenza"]
        delivery = case.source_deliveries(case.baseline)[0]
        result = asyncio.run(self.service.ingest(case.request(delivery), review=True))
        self.service.store.decide_proposal(case.patient_id, result["proposal"]["proposal_id"], "approved")
        run = new_run(case, case.patient_id, "baseline")
        self.assertTrue(self.service.store.save_demo_run(run))
        self.assertTrue(self.service.store.start_demo_step(case.patient_id, run["run_id"], 0))
        interrupted = self.state()
        self.assertEqual(interrupted["status"], "interrupted")
        self.assertEqual(interrupted["progress"]["received"], 0)
        self.assertEqual(interrupted["progress"]["inflight_step"], 1)
        self.assertEqual(interrupted["review"]["status"], "none")

    def test_receipt_without_durable_attempt_cannot_claim_completion_and_rejects_late_run(self):
        case = self.cases["influenza"]
        run = new_run(case, case.patient_id, "baseline")
        store = self.service.store
        self.assertTrue(store.save_demo_run(run))
        self.assertTrue(store.start_demo_step(case.patient_id, run["run_id"], 0))
        delivery = case.source_deliveries(case.baseline)[0]
        receipt = {"step": 1, "delivery_id": delivery["deliveryId"], "record_keys": delivery["recordKeys"],
                   "source_count": 1, "outcome": "duplicate", "proposal_id": None, "error": None}
        self.assertFalse(store.save_demo_step_receipt(case.patient_id, run["run_id"], 0, receipt))
        receipt["attempt_id"] = store.demo_run(case.patient_id)["inflight_attempt_id"]
        self.assertTrue(store.save_demo_step_receipt(case.patient_id, run["run_id"], 0, receipt))
        recovered = self.state()
        self.assertEqual(recovered["progress"]["received"], 0)
        self.assertEqual(recovered["status"], "interrupted")
        self.assertEqual(recovered["progress"]["inflight_step"], 1)
        self.assertIsNone(recovered["last_receipt"])
        self.assertEqual(store.demo_run(case.patient_id)["next_delivery_index"], 0, "状态读取不能写入游标")
        self.reset()
        current = new_run(case, case.patient_id, "baseline")
        self.assertTrue(store.save_demo_run(current))
        self.assertFalse(store.save_demo_step_receipt(case.patient_id, run["run_id"], 0, receipt))
        self.assertIsNone(store.demo_step_receipt(case.patient_id, run["run_id"]))

    def test_saved_legacy_and_changed_fingerprint_preserve_state_until_explicit_restart(self):
        self.start()
        self.decide()
        state = self.state()
        before = self.published()
        store = self.service.store
        run = store.demo_run(self.patient())
        for queue_version, fingerprint in ((None, None), (SOURCE_QUEUE_VERSION, "changed-inputs")):
            with self.subTest(queue_version=queue_version):
                replacement = {**run, "queue_version": queue_version, "queue_fingerprint": fingerprint}
                self.assertTrue(store.save_demo_run(replacement, expected_run_id=run["run_id"]))
                changed = self.state()
                self.assertTrue(changed["requires_restart"])
                self.assertFalse(changed["actions"]["advance"])
                response = self.client.post("/api/cases/influenza/advance", json={"run_id": run["run_id"]})
                self.assertEqual(response.status_code, 409, response.text)
                self.assertEqual(self.published()["version"], before["version"])
                self.assertEqual(store.demo_run(self.patient())["next_delivery_index"], 1)
        self.start(reset=True, run_id=state["run_id"])
        self.assertFalse(self.state()["requires_restart"])

    def test_new_context_recovers_source_cursor_and_fingerprint_without_saved_run(self):
        self.start()
        self.decide()
        before = self.state()
        with self.service.store._transaction() as db:
            db.execute("DELETE FROM demo_runs WHERE patient_id=?", (self.patient(),))
        recovered = self.state()
        self.assertEqual(recovered["run_id"], before["run_id"])
        self.assertEqual(recovered["queue_version"], SOURCE_QUEUE_VERSION)
        self.assertFalse(recovered["requires_restart"])
        self.assertEqual(recovered["progress"], before["progress"])
        self.advance(run_id=recovered["run_id"])
        self.assertEqual(self.state()["progress"]["received"], 2)

    def test_rejecting_first_step_keeps_scene_and_advances_instead_of_falling_to_baseline(self):
        scenario_id = "influenza-booking-reschedule"
        self.start(scenario_id)
        received = self.state()
        self.assertEqual(received["status"], "awaiting_review")
        run_id = received["run_id"]
        self.decide("reject")
        rejected = self.state()
        self.assertEqual(rejected["run_id"], run_id)
        self.assertEqual(rejected["scenario_id"], scenario_id)
        self.assertEqual(rejected["progress"]["received"], 1)
        self.assertEqual(rejected["review"]["status"], "rejected")
        self.assertEqual(rejected["review"]["step"], 1)
        self.assertTrue(rejected["actions"]["advance"])
        self.assertIn(self.published()["status"], {"empty", "awaiting_review"})
        self.assertEqual(self.published()["tracks"], [])

        self.advance(run_id=run_id)
        following = self.state()
        self.assertEqual(following["run_id"], run_id)
        self.assertEqual(following["scenario_id"], scenario_id)
        self.assertEqual(following["progress"]["received"], 2)
        review = self.client.get(f"/api/patients/{self.patient()}/review").json()
        expected = self.cases["influenza"].source_deliveries(self.cases["influenza"].scenario_deliveries(scenario_id))[1]
        self.assertEqual(review["proposed"]["last_update"]["delivery_id"], expected["deliveryId"])

    def test_rejecting_later_step_preserves_published_patient_view_without_rewinding_cursor(self):
        self.start()
        self.decide()
        before = self.published()
        run_id = self.state()["run_id"]
        self.advance(run_id=run_id)
        self.decide("reject")
        after = self.published()
        self.assertEqual(after["version"], before["version"])
        self.assertEqual(after["patient_summary"], before["patient_summary"])
        self.assertEqual(self.state()["progress"]["received"], 2)
        self.advance(run_id=run_id)
        self.assertEqual(self.state()["progress"]["received"], 3)

    def test_pending_review_blocks_advance_start_and_import_without_touching_progress(self):
        self.start()
        before = self.state()
        keys = self.source_keys()
        for action, body in (
            ("advance", {}),
            ("scenario", {"scenario_id": "influenza-report-result-correction"}),
            ("import", {}),
        ):
            with self.subTest(action=action):
                response = self.client.post(f"/api/cases/influenza/{action}", json=body)
                self.assertEqual(response.status_code, 409, response.text)
                state = self.state()
                self.assertEqual(state["run_id"], before["run_id"])
                self.assertEqual(state["progress"], before["progress"])
                self.assertEqual(state["status"], "awaiting_review")
                self.assertEqual(self.source_keys(), keys)
        self.assertFalse(before["actions"]["advance"])
        self.assertFalse(before["actions"]["start"])
        self.assertFalse(before["actions"]["import"])

    def test_running_same_scene_again_requires_explicit_reset_and_stale_run_is_rejected(self):
        self.start()
        self.decide()
        before = self.state()
        response = self.client.post("/api/cases/influenza/scenario", json={
            "catalog_signature": self.state()["scenario_catalog"]["signature"],
            "scenario_id": "influenza-booking-reschedule", "run_id": before["run_id"],
        })
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.state()["run_id"], before["run_id"])
        self.start(reset=True, run_id=before["run_id"])
        restarted = self.state()
        self.assertNotEqual(restarted["run_id"], before["run_id"])
        self.assertEqual(restarted["progress"]["received"], 1)
        self.decide()
        keys = self.source_keys()
        for url, body in (
            ("/api/cases/influenza/advance", {}),
            ("/api/cases/influenza/scenario", {"scenario_id": "influenza-booking-reschedule", "reset": True}),
            ("/api/cases/influenza/import", {"reset": True}),
            (f"/api/patients/{self.patient()}/reset", {}),
        ):
            with self.subTest(stale_operation=url):
                response = self.client.post(url, json={**body, "catalog_signature": self.state()["scenario_catalog"]["signature"], "run_id": before["run_id"]})
                self.assertEqual(response.status_code, 409, response.text)
                self.assertEqual(self.source_keys(), keys)
                self.assertEqual(self.state()["run_id"], restarted["run_id"])

    def test_sequential_scene_has_no_extra_change_and_can_switch_at_exact_checkpoint(self):
        case = self.cases["influenza"]
        target = "influenza-booking-reschedule"
        prefix = case.source_baseline_prefix(target)
        self.start("influenza-sequential")
        self.assertIsNone(self.state()["progress"]["change_step"])
        self.decide()
        for _ in range(1, prefix):
            self.advance()
            self.decide()
        before = self.published()
        keys = self.source_keys()
        state = self.state()
        option = next(option for option in state["switch_options"] if option["scenario_id"] == target)
        self.assertTrue(option["can_continue"])
        self.assertFalse(option["requires_reset"])
        self.start(target, run_id=state["run_id"])
        self.assertEqual(self.state()["scenario_id"], target)
        self.assertEqual(self.state()["progress"]["received"], prefix + 1)
        self.assertTrue(keys.issubset(self.source_keys()))
        self.assertEqual(self.published()["version"], before["version"])

    def test_failed_first_job_can_retry_same_scene_step_without_reset(self):
        with patch.object(self.service, "ingest", side_effect=RuntimeError("offline controlled failure")):
            self.await_job(self.client.post("/api/cases/influenza/scenario", json={
                "catalog_signature": self.state()["scenario_catalog"]["signature"],
                "scenario_id": "influenza-booking-reschedule",
            }), expected="failed")
        failed = self.state()
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["scenario_id"], "influenza-booking-reschedule")
        self.assertEqual(failed["progress"]["received"], 0)
        self.assertEqual(failed["progress"]["inflight_step"], 1)
        self.assertTrue(failed["actions"]["advance"])
        self.advance(run_id=failed["run_id"])
        retried = self.state()
        self.assertEqual(retried["run_id"], failed["run_id"])
        self.assertEqual(retried["progress"]["received"], 1)
        self.assertEqual(retried["status"], "awaiting_review")

    def test_failed_source_is_retried_without_an_empty_review_or_silent_skip(self):
        self.extractor.fail.add("doc-flu-001-triage")
        self.await_job(self.client.post("/api/cases/influenza/scenario", json={
            "scenario_id": "influenza-booking-reschedule",
            "catalog_signature": self.state()["scenario_catalog"]["signature"],
        }), expected="failed")
        failed = self.state()
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["progress"]["received"], 0)
        self.assertEqual(failed["progress"]["inflight_step"], 1)
        self.assertEqual(failed["review"]["status"], "none")
        self.assertIsNone(self.service.store.pending_proposal(self.patient()))
        keys = self.source_keys()
        self.extractor.fail.clear()
        self.advance(run_id=failed["run_id"])
        self.assertEqual(self.state()["progress"]["received"], 1)
        self.assertEqual(self.source_keys(), keys)
        self.decide()
        self.advance()
        self.assertEqual(self.state()["progress"]["received"], 2)

    def test_record_example_retries_failed_target_before_receiving_its_next_source(self):
        from pathway_generator.importing import load_record_trials
        trial = load_record_trials()["hearing"]
        first, second = trial.records[:2]
        self.extractor.fail.add(first.key)
        self.await_job(self.client.post("/api/record-trials/hearing/advance"), expected="failed")
        self.assertIsNone(self.service.store.pending_proposal(trial.patient_id))
        self.assertEqual({source["key"] for source in self.service.store.source_history(trial.patient_id)}, {first.key})
        failed_attempt = self.service.store.latest_processing_attempt(trial.patient_id)
        self.assertEqual(failed_attempt["failed_target_refs"][0]["source_key"], first.key)
        self.extractor.fail.clear()
        self.await_job(self.client.post("/api/record-trials/hearing/advance"))
        succeeded = self.service.store.latest_processing_attempt(trial.patient_id)
        self.assertNotEqual(succeeded["attempt_id"], failed_attempt["attempt_id"])
        self.assertEqual(succeeded["target_refs"][0]["source_key"], first.key)
        self.assertNotIn(second.key, self.extractor.calls)
        proposal = self.service.store.pending_proposal(trial.patient_id)
        self.service.store.decide_proposal(trial.patient_id, proposal["proposal_id"], "approved")
        self.await_job(self.client.post("/api/record-trials/hearing/advance"))
        self.assertEqual(self.service.store.latest_processing_attempt(trial.patient_id)["target_refs"][0]["source_key"], second.key)

    def test_reopening_app_keeps_rejected_scene_position(self):
        self.start()
        self.decide("reject")
        before = self.state()
        self.close_client()
        self.open_client()
        after = self.state()
        self.assertEqual(after["run_id"], before["run_id"])
        self.assertEqual(after["scenario_id"], before["scenario_id"])
        self.assertEqual(after["progress"], before["progress"])
        self.assertEqual(after["review"]["status"], "rejected")
        self.advance(run_id=after["run_id"])
        self.assertEqual(self.state()["progress"]["received"], 2)

    def test_legacy_scenario_requires_explicit_restart_after_finishing_review(self):
        case = self.cases["influenza"]
        scenario_id = "influenza-booking-reschedule"
        result = asyncio.run(self.service.ingest(case.request(case.baseline[0]), review=True))
        view = result["pathway"]
        view["demo_context"] = {
            "kind": "scenario", "case_id": case.id, "scenario_id": scenario_id,
            "next_delivery_index": 1,
        }
        self.service.store.update_proposal_view(case.patient_id, result["proposal"]["proposal_id"], view)
        self.assertIsNone(self.service.store.demo_run(case.patient_id))
        recovered = self.state()
        self.assertTrue(recovered["legacy_recovered"])
        self.assertEqual(recovered["scenario_id"], scenario_id)
        self.assertEqual(recovered["progress"]["received"], 1)
        self.assertEqual(recovered["progress"]["total"], 7)
        self.assertEqual(recovered["queue_version"], LEGACY_QUEUE_VERSION)
        self.assertTrue(recovered["requires_restart"])
        self.assertFalse(recovered["actions"]["advance"])
        self.assertIsNone(self.service.store.demo_run(case.patient_id), "读取接口不能偷偷迁移运行数据")
        self.decide("reject")
        response = self.client.post("/api/cases/influenza/advance", json={"run_id": recovered["run_id"]})
        self.assertEqual(response.status_code, 409, response.text)
        self.start(scenario_id, reset=True, run_id=recovered["run_id"])
        restarted = self.state()
        self.assertEqual(restarted["scenario_id"], scenario_id)
        self.assertEqual(restarted["progress"]["received"], 1)
        self.assertEqual(restarted["progress"]["total"], 14)
        self.assertFalse(restarted["requires_restart"])
        self.assertIsNotNone(self.service.store.demo_run(case.patient_id))

    def test_legacy_data_without_scene_evidence_is_unknown_and_keeps_patient_content(self):
        case = self.cases["influenza"]
        asyncio.run(self.service.ingest(case.request(case.baseline[0])))
        before = self.published()
        keys = self.source_keys()
        state = self.state()
        self.assertEqual(state["status"], "unknown")
        self.assertIsNone(state["mode"])
        self.assertIsNone(state["scenario_id"])
        self.assertFalse(state["actions"]["advance"])
        response = self.client.post("/api/cases/influenza/advance", json={"run_id": state["run_id"]})
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.published()["version"], before["version"])
        self.assertEqual(self.source_keys(), keys)

    def test_old_task_updates_cannot_overwrite_a_reset_run(self):
        case = self.cases["influenza"]
        old = new_run(case, case.patient_id, "scenario", "influenza-booking-reschedule")
        store = self.service.store
        self.assertTrue(store.save_demo_run(old))
        self.assertTrue(store.start_demo_step(case.patient_id, old["run_id"], 0))
        store.reset_patient(case.patient_id)
        current = new_run(case, case.patient_id, "baseline")
        self.assertTrue(store.save_demo_run(current))
        self.assertFalse(store.finish_demo_step(case.patient_id, old["run_id"], 0))
        self.assertFalse(store.fail_demo_step(case.patient_id, old["run_id"], 0, "late failure"))
        self.assertFalse(store.start_demo_step(case.patient_id, old["run_id"], 1))
        self.assertFalse(store.save_demo_run(old, expected_run_id=old["run_id"]))
        saved = store.demo_run(case.patient_id)
        self.assertEqual(saved["run_id"], current["run_id"])
        self.assertEqual(saved["next_delivery_index"], 0)
        self.assertIsNone(saved["inflight_delivery_index"])
        self.assertEqual(self.source_keys(), set())

    def test_historical_import_is_its_own_mode_and_failed_reading_retries_same_import(self):
        case = self.cases["influenza"]
        final_source = case.source_deliveries(case.baseline)[-1]["recordKeys"][-1]
        self.extractor.fail.add(final_source)
        self.await_job(self.client.post("/api/cases/influenza/import", json={
            "catalog_signature": self.state()["scenario_catalog"]["signature"],
        }))
        pending = self.state()
        self.assertEqual(pending["mode"], "historical_import")
        self.assertEqual(pending["status"], "awaiting_review")
        self.assertEqual(pending["review"]["step"], 1)
        self.assertEqual(pending["progress"]["received"], 0)
        self.assertIsNone(pending["progress"]["change_step"])
        self.decide()
        failed = self.state()
        self.assertEqual(failed["status"], "failed")
        self.assertTrue(failed["actions"]["advance"])
        self.extractor.fail.clear()
        keys = self.source_keys()
        self.advance(run_id=failed["run_id"])
        retried = self.state()
        self.assertEqual(retried["run_id"], failed["run_id"])
        self.assertEqual(retried["mode"], "historical_import")
        self.assertEqual(retried["progress"]["received"], 1)
        self.assertEqual(self.source_keys(), keys)
        self.decide()
        self.assertEqual(self.state()["status"], "complete")
        self.assertFalse(self.state()["actions"]["advance"])

    def test_refresh_can_find_active_job_and_reopening_detects_interruption(self):
        self.close_client()
        pausing = PausingExtractor()
        self.open_client(pausing)
        response = self.client.post("/api/cases/influenza/scenario", json={
            "catalog_signature": self.state()["scenario_catalog"]["signature"],
            "scenario_id": "influenza-booking-reschedule",
        })
        self.assertEqual(response.status_code, 202, response.text)
        self.assertTrue(pausing.started.wait(5), "离线生成未启动")
        running = self.state()
        self.assertEqual(running["status"], "generating")
        self.assertEqual(running["active_job"]["job_id"], response.json()["job_id"])
        self.assertFalse(running["actions"]["advance"])
        self.assertFalse(running["actions"]["start"])
        self.assertFalse(running["actions"]["import"])
        self.assertEqual(self.state()["run_id"], running["run_id"])
        for url, body in (
            ("/api/cases/influenza/advance", {}),
            ("/api/cases/influenza/scenario", {"scenario_id": "influenza-booking-cancel", "reset": True}),
            ("/api/cases/influenza/import", {"reset": True}),
            (f"/api/patients/{self.patient()}/reset", {}),
        ):
            with self.subTest(generating_operation=url):
                blocked = self.client.post(url, json={**body, "catalog_signature": self.state()["scenario_catalog"]["signature"], "run_id": running["run_id"]})
                self.assertEqual(blocked.status_code, 409, blocked.text)
                self.assertEqual(self.state()["run_id"], running["run_id"])
                self.assertEqual(self.state()["status"], "generating")

        self.close_client()
        self.open_client()
        recovered = self.state()
        self.assertEqual(recovered["run_id"], running["run_id"])
        self.assertEqual(recovered["scenario_id"], running["scenario_id"])
        self.assertEqual(recovered["status"], "interrupted")
        self.assertIsNone(recovered["active_job"])
        self.assertEqual(recovered["progress"]["inflight_step"], 1)
        self.advance(run_id=recovered["run_id"])
        self.assertEqual(self.state()["progress"]["received"], 1)

    def test_interruption_after_proposal_save_does_not_receive_the_same_step_again(self):
        saved = threading.Event()
        original_ingest = self.service.ingest

        async def ingest_then_pause(*args, **kwargs):
            result = await original_ingest(*args, **kwargs)
            saved.set()
            # 模拟原子提交已经落盘、应用还没收到返回值时退出。
            while True:
                await asyncio.sleep(0.002)

        with patch.object(self.service, "ingest", side_effect=ingest_then_pause):
            response = self.client.post("/api/cases/influenza/scenario", json={
                "catalog_signature": self.state()["scenario_catalog"]["signature"],
                "scenario_id": "influenza-booking-reschedule",
            })
            self.assertEqual(response.status_code, 202, response.text)
            self.assertTrue(saved.wait(5), "没有到达提案已保存的截断点")
            run_id = self.state()["run_id"]
            self.close_client()
        self.open_client()
        recovered = self.state()
        self.assertEqual(recovered["run_id"], run_id)
        self.assertEqual(recovered["status"], "awaiting_review")
        self.assertEqual(recovered["progress"]["received"], 1)
        self.decide()
        self.advance(run_id=run_id)
        state = self.state()
        self.assertEqual(state["progress"]["received"], 2)
        review = self.client.get(f"/api/patients/{self.patient()}/review").json()
        expected = self.cases["influenza"].source_deliveries(self.cases["influenza"].scenario_deliveries("influenza-booking-reschedule"))[1]
        self.assertEqual(review["proposed"]["last_update"]["delivery_id"], expected["deliveryId"])

    def test_interrupted_replay_remembers_to_clear_old_sources_and_does_not_reuse_old_proposal(self):
        case = self.cases["influenza"]
        scenario_id = "influenza-booking-reschedule"
        first_delivery = case.source_deliveries(case.scenario_deliveries(scenario_id))[0]
        examples = ((1, False, asyncio.CancelledError), (3, False, asyncio.CancelledError),
                    (1, True, asyncio.CancelledError), (3, False, RuntimeError("controlled reset failure")))
        for old_step, legacy, failure in examples:
            with self.subTest(previous_step=old_step, legacy_without_run_id=legacy, failure=str(failure)):
                self.reset()
                if legacy:
                    result = asyncio.run(self.service.ingest(case.request(first_delivery), review=True))
                    view = result["pathway"]
                    view["demo_context"] = {
                        "kind": "scenario", "case_id": case.id, "scenario_id": scenario_id,
                        "next_delivery_index": 1,
                    }
                    self.service.store.update_proposal_view(case.patient_id, result["proposal"]["proposal_id"], view)
                else:
                    self.start(scenario_id)
                self.decide()
                for _ in range(1, old_step):
                    self.advance()
                    self.decide()
                old_run_id = self.state()["run_id"]
                old_keys = self.source_keys()
                with patch.object(self.service.store, "reset_patient", side_effect=failure):
                    self.await_job(self.client.post("/api/cases/influenza/scenario", json={
                        "catalog_signature": self.state()["scenario_catalog"]["signature"],
                        "scenario_id": scenario_id, "reset": True, "run_id": old_run_id,
                    }), expected="failed")
                interrupted_run = self.service.store.demo_run(case.patient_id)
                self.assertNotEqual(interrupted_run["run_id"], old_run_id)
                self.assertEqual(self.source_keys(), old_keys, "应精确停在旧资料尚未清空的窗口")
                self.close_client()
                self.open_client()
                recovered = self.state()
                self.assertEqual(recovered["run_id"], interrupted_run["run_id"])
                self.assertEqual(recovered["status"], "failed" if isinstance(failure, RuntimeError) else "interrupted")
                self.assertEqual(recovered["progress"]["received"], 0)
                self.assertEqual(recovered["progress"]["inflight_step"], 1)
                self.assertEqual(recovered["review"]["status"], "none", "旧审核结果不能变成新演示已审核")
                self.advance(run_id=recovered["run_id"])
                self.assertEqual(self.source_keys(), set(first_delivery["recordKeys"]))
                self.assertEqual(self.published()["tracks"], [], "重播首步尚未发布，不能保留旧已发布故事")
                pending = self.state()
                self.assertEqual(pending["status"], "awaiting_review")
                self.assertEqual(pending["progress"]["received"], 1)
                self.decide()
                self.advance(run_id=recovered["run_id"])
                self.assertEqual(self.state()["progress"]["received"], 2)

    def test_all_featured_scenes_reach_each_defined_delivery_and_actual_change_sources(self):
        """核查投递/身份，不用离线占位文字声称患者展示正确。"""
        for case_id, case in self.cases.items():
            for metadata in case.metadata()["scenarios"]:
                scenario_id = metadata["id"]
                deliveries = case.source_deliveries(case.scenario_deliveries(scenario_id))
                with self.subTest(case=case_id, scenario=scenario_id):
                    self.reset(case_id)
                    self.start(scenario_id, case_id)
                    run_id = self.state(case_id)["run_id"]
                    definition = case.scenarios[scenario_id]
                    expected_change = (case.source_baseline_prefix(scenario_id) + 1
                                       if definition["kind"] != "first_contact_and_incremental" else None)
                    for position, delivery in enumerate(deliveries, start=1):
                        if position > 1:
                            self.advance(case_id, run_id=run_id)
                        state = self.state(case_id)
                        self.assertEqual(state["run_id"], run_id)
                        self.assertEqual(state["status"], "awaiting_review")
                        self.assertEqual(state["progress"]["received"], position)
                        self.assertEqual(state["progress"]["total"], len(deliveries))
                        self.assertEqual(state["progress"]["change_step"], expected_change)
                        review = self.client.get(f"/api/patients/{case.patient_id}/review").json()
                        self.assertEqual(review["proposed"]["last_update"]["delivery_id"], delivery["deliveryId"])
                        self.assertTrue(set(delivery["recordKeys"]).issubset(self.source_keys(case_id)))
                        self.decide(case_id=case_id)
                        self.assertEqual(self.state(case_id)["status"],
                                         "complete" if position == len(deliveries) else "ready")
                    self.assertFalse(self.state(case_id)["actions"]["advance"])


if __name__ == "__main__":
    unittest.main()
