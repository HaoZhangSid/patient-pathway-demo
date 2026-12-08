"""核对逐来源中途失败的发布边界；不替代患者网页验收。"""
from __future__ import annotations

from copy import deepcopy
import unittest

import test_demo_run_api as demo_api
from test_generator_runtime import FakeExtractor

from pathway_generator.extraction import structured_extraction
from pathway_generator.models import Extraction, Fact


class _QueueExtractor(FakeExtractor):
    """沿用离线失败控制，并保留来源中明确的预约字段。"""

    async def extract(self, source, patient_id=None):
        _, usage = await super().extract(source, patient_id)
        structured = structured_extraction(source)
        if structured:
            return structured, usage
        # 普通文书只保留其原文；本检查不模拟诊断或声称离线文字等同真实提取。
        content = source.sourcePayload["content"]
        title = source.sourcePayload.get("title", source.identity.recordId)
        return Extraction(document_kind="Care note", title=title, facts=[Fact(
            fact_type="context", activity_type="background", activity_name=title,
            care_track="general", phase="other", status="reported", text=content,
            evidence_quotes=[content],
        )]), usage


def _facts(view):
    return {
        fact["fact_id"]: fact
        for track in view.get("tracks", [])
        for activity in track.get("activities", [])
        for fact in activity.get("facts", [])
    }


class MidwayGenerationFailureTests(unittest.TestCase):
    def setUp(self):
        # 只借用临时环境和正常接口 helper，不继承并重复运行其整套检查。
        self.demo = demo_api.DemoRunApiTests()
        self.demo.setUp()
        self.addCleanup(self.demo.tearDown)
        self.demo.close_client()
        self.demo.open_client(_QueueExtractor())

    def test_third_source_failure_preserves_published_care_and_recovers_only_that_source(self):
        demo = self.demo
        case = demo.cases["influenza"]
        queue = case.source_deliveries(case.baseline)
        first_two = {item["recordKeys"][0] for item in queue[:2]}
        # 第三步是医生记录加引用它的“预约已完成”更新（cases._source_steps 合成一步），两份一起失败、一起重试。
        third_keys = list(queue[2]["recordKeys"])
        fourth_key = queue[3]["recordKeys"][0]

        demo.start("influenza-sequential")
        demo.decide()
        demo.advance()
        demo.decide()
        before = deepcopy(demo.published())
        before_saved = deepcopy(demo.service.store.published_view(case.patient_id))
        before_facts = deepcopy(_facts(before))
        run_id = demo.state()["run_id"]
        self.assertEqual(demo.source_keys(), first_two)
        # 离线假提取把普通文书写成背景信息，路径投影本来就不显示背景；这里只核对已发布事实全部来自前两份来源，
        # 且确有一份来源（预约记录）进入了路径。
        published_sources = {fact["source_key"] for fact in before_facts.values()}
        self.assertTrue(published_sources and published_sources <= first_two, published_sources)
        self.assertTrue(any(fact.get("scheduled_start") for fact in before_facts.values()),
                        "失败前必须已有真实预约字段，不能只比较空页面")

        def patient_keeps_published_care():
            visible = demo.published()
            for field in ("version", "as_of", "tracks", "next_actions", "patient_summary", "source_state"):
                self.assertEqual(visible.get(field), before.get(field), field)
            self.assertEqual(demo.service.store.published_view(case.patient_id), before_saved)
            response = demo.client.get(f"/api/patients/{case.patient_id}/published-sources")
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual({source["key"] for source in response.json()["sources"]}, first_two)

        demo.extractor.fail.update(third_keys)
        demo.await_job(demo.client.post("/api/cases/influenza/advance", json={"run_id": run_id}), expected="failed")
        pending = demo.state()
        self.assertEqual(pending["status"], "failed")
        self.assertEqual(pending["run_id"], run_id)
        self.assertEqual(pending["progress"]["received"], 2)
        self.assertEqual(pending["progress"]["inflight_step"], 3)
        review = demo.client.get(f"/api/patients/{case.patient_id}/review").json()
        self.assertEqual(review["status"], "none")
        self.assertIsNone(demo.service.store.pending_proposal(case.patient_id), "第3份失败不能生成空的待审更新")
        attempt = demo.service.store.processing_attempt(case.patient_id, pending["last_receipt"]["attempt_id"])
        self.assertEqual({row["source_ref"]["source_key"] for row in attempt["read_results"]
                          if row["outcome"] == "failed"}, set(third_keys))
        patient_keeps_published_care()

        demo.await_job(demo.client.post("/api/cases/influenza/advance", json={"run_id": run_id}), expected="failed")
        self.assertNotEqual(demo.state()["last_receipt"]["attempt_id"], pending["last_receipt"]["attempt_id"])
        self.assertEqual(demo.source_keys(), first_two | set(third_keys))
        self.assertNotIn(fourth_key, demo.extractor.calls)
        self.assertEqual(demo.state()["progress"], pending["progress"], "刷新不能推进位置")
        patient_keeps_published_care()

        failed = demo.state()
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["progress"]["inflight_step"], 3)
        self.assertEqual(failed["progress"]["received"], 2)
        patient_keeps_published_care()
        demo.close_client()
        demo.open_client(_QueueExtractor())
        recovered = demo.state()
        self.assertEqual(recovered["run_id"], run_id)
        self.assertEqual(recovered["status"], "failed")
        self.assertEqual(recovered["progress"], failed["progress"])
        self.assertEqual(demo.extractor.calls, [], "恢复状态不能自行重新提取或接收后面的来源")
        patient_keeps_published_care()

        demo.advance(run_id=run_id)
        retried = demo.state()
        self.assertEqual(retried["status"], "awaiting_review")
        self.assertEqual(retried["run_id"], run_id)
        self.assertEqual(retried["progress"]["received"], 3)
        self.assertIsNone(retried["progress"]["inflight_step"])
        # 预约"已完成"是对原预约的修订，回执会连同被修订的上一版一起列出。
        revised = {key for key, record in case.records.items()
                   for mine in third_keys
                   if record.identity == case.records[mine].identity
                   and record.revisionId == case.records[mine].predecessorRevisionId}
        receipt = set(retried["last_receipt"]["record_keys"])
        self.assertTrue(set(third_keys) <= receipt <= set(third_keys) | revised, receipt)
        review = demo.client.get(f"/api/patients/{case.patient_id}/review").json()
        self.assertEqual(review["proposed"]["last_update"]["delivery_id"], queue[2]["deliveryId"])
        self.assertTrue(set(third_keys) <= set(review["publication_source_keys"]) <= set(third_keys) | revised,
                        review["publication_source_keys"])
        self.assertFalse(any(issue["code"] == "extraction_failed" for issue in review["proposed"]["issues"]))
        self.assertEqual(demo.source_keys(), first_two | set(third_keys))
        self.assertNotIn(fourth_key, demo.extractor.calls)
        patient_keeps_published_care()

        demo.decide()
        after = demo.published()
        after_facts = _facts(after)
        # 同上：背景文书不进路径，只核对没有混入第四份来源；第三份已收到由下面的 received_keys 核对。
        self.assertLessEqual({fact["source_key"] for fact in after_facts.values()}, first_two | set(third_keys))
        # 被本步“已完成”修订取代的上一版预约，其事实由新版替换；其余前两份来源的事实必须原样保留。
        kept = {fact_id: fact for fact_id, fact in before_facts.items() if fact["source_key"] not in revised}
        self.assertTrue(set(kept).issubset(after_facts))
        for fact_id, original in kept.items():
            self.assertEqual(after_facts[fact_id], original, "第3份成功不能改写前两份来源事实")
        self.assertEqual(set(after["source_state"]["received_keys"]), first_two | set(third_keys))
        self.assertTrue(set(third_keys) <= set(after["last_update"]["patient_delta"]["source_keys"]) <= set(third_keys) | revised)
        self.assertEqual(demo.source_keys(), first_two | set(third_keys))
        self.assertNotIn(fourth_key, demo.extractor.calls)
        self.assertNotIn(fourth_key, {fact["source_key"] for fact in after_facts.values()})
        finished = demo.state()
        self.assertEqual(finished["run_id"], run_id)
        self.assertEqual(finished["status"], "ready")
        self.assertEqual(finished["progress"]["received"], 3)
        self.assertIsNone(finished["progress"]["inflight_step"])


if __name__ == "__main__":
    unittest.main()
