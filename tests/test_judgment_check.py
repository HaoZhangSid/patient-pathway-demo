"""第二个模型独立复核：一致才照用，不一致取保守做法并记下分歧，调用失败记为未核对。"""
import asyncio
import unittest
from pathlib import Path
from types import SimpleNamespace

from pathway_generator.config import Settings
from pathway_generator.fact_identity import bind_source_facts
from pathway_generator.judgment_check import (JudgmentChecker, _Judgment, _JudgmentBatch, apply_text_fallback)
from pathway_generator.models import Extraction, ReportEvent, SourceEnvelope
from pathway_generator.source_coverage import fact_digest

STAMP = "2026-02-04T12:00:00+02:00"


def source(record_type=None):
    payload = {"documentType": "Nurse telephone note",
               "content": "A nurse call is booked for 10 February. No further appointment is arranged."}
    if record_type:
        payload["recordType"] = record_type
    return SourceEnvelope(key="note-1", identity={"systemId": "s", "sourcePatientId": "p", "recordId": "r"},
                          revisionId="r1", operation="create", organizationId="h", unitId="u", authorRole="nurse",
                          authoredAt=STAMP, clinicalTime=STAMP, sourcePayload=payload)


def fact(text, quote, *, fact_type="appointment", status="booked", negated=False):
    return {"fact_type": fact_type, "activity_type": "contact", "activity_name": "Nurse call",
            "care_track": "general", "phase": "recovery", "status": status, "text": text,
            "patient_text": "Rewritten: " + text, "patient_title": "Nurse call",
            "evidence_quotes": [quote], "is_negated": negated}


def extraction():
    return Extraction.model_validate({"document_kind": "note", "title": "Note", "facts": [
        fact("A nurse call is booked.", "A nurse call is booked for 10 February."),
        fact("No further appointment.", "No further appointment is arranged.", status="planned", negated=True)]})


class Cache:
    def __init__(self):
        self.values, self.calls = {}, []

    def get_cached(self, key):
        return self.values.get(key)

    def put_cached(self, key, value, metrics=None):
        self.values[key] = {"extraction": value, "metrics": metrics}

    def add_call(self, patient_id=None, metrics=None):
        self.calls.append(metrics)


def checker(answers):
    settings = Settings("https://example.invalid/v1", "unused", "first-model", Path(":memory:"), second_model="second-model")
    cache = Cache()
    calls = []

    async def parse(**kwargs):
        calls.append(kwargs["model"])
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return SimpleNamespace(model=kwargs["model"], usage=None,
                               choices=[SimpleNamespace(message=SimpleNamespace(parsed=answer))])

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(parse=parse)))
    return JudgmentChecker(settings, cache, client, asyncio.Semaphore(1)), calls


def batch(*items):
    return _JudgmentBatch(items=[_Judgment(statement_index=index, **item) for index, item in enumerate(items)])


AGREE_1 = {"kind": "appointment", "timing": "upcoming", "negated": False, "historical": False, "result_told": "no", "identifier": None}
AGREE_2 = {"kind": "appointment", "timing": "upcoming", "negated": True, "historical": False, "result_told": "no", "identifier": None}


class JudgmentCheckTests(unittest.TestCase):
    def test_agreement_keeps_first_answer_and_is_cached(self):
        check, calls = checker([batch(AGREE_1, AGREE_2)])
        result, metrics = asyncio.run(check.check(extraction(), source()))
        self.assertEqual([item["status"] for item in metrics["reviews"]], ["agreed", "agreed"])
        self.assertEqual([value.status for value in result.facts], ["booked", "planned"])
        self.assertEqual(calls, ["second-model"])
        again, cached = asyncio.run(check.check(extraction(), source()))
        self.assertEqual((cached["model_calls"], calls), (0, ["second-model"]))
        self.assertEqual(cached["reviews"], metrics["reviews"])

    def test_timing_disagreement_makes_status_unknown_and_records_both_answers(self):
        # 第二个模型认为这次电话已经打过：两边一个说“还没发生”，一个说“已经发生”，页面不能替原文下结论。
        check, _ = checker([batch({**AGREE_1, "timing": "happened"}, AGREE_2)])
        result, metrics = asyncio.run(check.check(extraction(), source()))
        self.assertEqual(result.facts[0].status, "unknown")
        self.assertEqual(metrics["reviews"][0]["fields"], ["timing"])
        self.assertEqual(metrics["reviews"][0]["first"]["status"], "booked")
        self.assertEqual(metrics["reviews"][0]["second"]["timing"], "happened")
        self.assertEqual(metrics["disagreements"], 1)

    def test_low_risk_timing_words_are_not_disagreements(self):
        # “报告的情况”“现在适用”不决定页面说已完成还是将要发生，不算分歧；“说不清”算。
        check, _ = checker([batch({**AGREE_1, "timing": "current"}, {**AGREE_2, "timing": "unknown"})])
        result, metrics = asyncio.run(check.check(extraction(), source()))
        self.assertEqual([item["fields"] for item in metrics["reviews"]], [[], ["timing"]])
        self.assertEqual([value.status for value in result.facts], ["booked", "unknown"])

    def test_completed_and_ended_agree_only_for_condition_statements(self):
        # “这次流感已痊愈”说已经发生或已经结束是一回事；一次预约“做完了”和“取消了”不是。
        value = Extraction.model_validate({"document_kind": "note", "title": "Note", "facts": [
            fact("The episode is resolved.", "A nurse call is booked for 10 February.", fact_type="outcome", status="completed"),
            fact("The call took place.", "No further appointment is arranged.", status="completed")]})
        check, _ = checker([batch({**AGREE_1, "kind": "condition", "timing": "ended"},
                                  {**AGREE_1, "timing": "ended"})])
        result, metrics = asyncio.run(check.check(value, source()))
        self.assertEqual([item["fields"] for item in metrics["reviews"]], [[], ["timing"]])
        self.assertEqual([item.status for item in result.facts], ["completed", "unknown"])

    def test_booking_written_before_the_visit_is_not_a_visit_that_happened(self):
        # “the slot was booked for 09:45”写于更早：第二个模型说“已发生”指的是约好这件事，不算分歧；
        # 预约时间早于记录时间时，“已发生”和“已预约”仍是分歧。
        later, earlier = (fact("A slot is booked.", "A nurse call is booked for 10 February."),
                          fact("A slot is booked.", "No further appointment is arranged."))
        later["scheduled_start"], earlier["scheduled_start"] = "2099-02-10T10:00:00+02:00", "2000-02-10T10:00:00+02:00"
        value = Extraction.model_validate({"document_kind": "note", "title": "Note", "facts": [later, earlier]})
        check, _ = checker([batch({**AGREE_1, "timing": "happened"}, {**AGREE_1, "timing": "happened"})])
        result, metrics = asyncio.run(check.check(value, source()))
        self.assertEqual([item["fields"] for item in metrics["reviews"]], [[], ["timing"]])
        self.assertEqual([item.status for item in result.facts], ["booked", "unknown"])

    def test_negation_disagreement_falls_back_to_source_quote_after_rewording(self):
        check, _ = checker([batch(AGREE_1, {**AGREE_2, "negated": False}, )])
        result, metrics = asyncio.run(check.check(extraction(), source()))
        reworded = apply_text_fallback(result, metrics["reviews"])
        self.assertEqual(reworded.facts[0].patient_text, "Rewritten: A nurse call is booked.")
        self.assertEqual(reworded.facts[1].patient_text, "No further appointment is arranged.")
        self.assertIsNone(reworded.facts[1].patient_title)

    def test_historical_disagreement_treats_fact_as_earlier(self):
        check, _ = checker([batch({**AGREE_1, "historical": True}, AGREE_2)])
        result, _ = asyncio.run(check.check(extraction(), source()))
        self.assertTrue(result.facts[0].is_historical)

    def test_result_told_disagreement_removes_the_told_claim_only(self):
        # 第一个模型认为电话里已经把结果告诉了患者，第二个模型认为没有：页面不说“已经告诉您”，医生看过结果照留。
        value = extraction()
        value.facts[0].report_events = [
            ReportEvent(action="review", status="completed", object_text="the result", evidence_quote="A nurse call"),
            ReportEvent(action="discussion", status="completed", recipient="patient", object_text="the result",
                        evidence_quote="A nurse call")]
        check, _ = checker([batch(AGREE_1, AGREE_2)])
        result, metrics = asyncio.run(check.check(value, source()))
        self.assertEqual(metrics["reviews"][0]["fields"], ["result_told"])
        self.assertEqual(metrics["reviews"][0]["first"]["result_told"], "told")
        self.assertEqual([event.action for event in result.facts[0].report_events], ["review"])

    def test_identifier_disagreement_drops_the_link_to_another_event(self):
        value = extraction()
        value.facts[0].explicit_id = "BK-1"
        check, _ = checker([batch({**AGREE_1, "identifier": " bk-1 "}, {**AGREE_2, "identifier": "BK-2"})])
        result, metrics = asyncio.run(check.check(value, source()))
        self.assertEqual([item["fields"] for item in metrics["reviews"]], [[], ["identifier"]])
        self.assertEqual([fact.explicit_id for fact in result.facts], ["BK-1", None])

    def test_failed_second_model_marks_every_fact_unchecked(self):
        check, calls = checker([RuntimeError("down"), RuntimeError("down")])
        result, metrics = asyncio.run(check.check(extraction(), source()))
        self.assertEqual([item["status"] for item in metrics["reviews"]], ["unchecked", "unchecked"])
        self.assertEqual([value.status for value in result.facts], ["booked", "planned"])
        self.assertEqual(len(calls), 2)

    def test_incomplete_answer_is_rejected(self):
        check, _ = checker([batch(AGREE_1), batch(AGREE_1)])
        _, metrics = asyncio.run(check.check(extraction(), source()))
        self.assertEqual({item["status"] for item in metrics["reviews"]}, {"unchecked"})

    def test_structured_source_needs_no_second_opinion(self):
        check, calls = checker([])
        _, metrics = asyncio.run(check.check(extraction(), source("HospitalArrangement")))
        self.assertEqual((metrics["status"], metrics["reviews"], calls), ("not_applicable", None, []))

    def test_review_is_kept_on_bound_fact_but_not_in_fingerprint(self):
        check, _ = checker([batch({**AGREE_1, "timing": "happened"}, AGREE_2)])
        result, metrics = asyncio.run(check.check(extraction(), source()))
        bound = bind_source_facts(result, source(), STAMP, metrics["reviews"])
        plain = bind_source_facts(result, source(), STAMP)
        self.assertEqual(bound[0].judgment_review["status"], "disagreed")
        self.assertIsNone(plain[0].judgment_review)
        self.assertEqual([value.fact_id for value in bound], [value.fact_id for value in plain])
        self.assertEqual(fact_digest(bound[0]), fact_digest(plain[0]))


if __name__ == "__main__":
    unittest.main()
