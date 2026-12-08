"""AI 判断的第二意见：两个模型独立判断，一致才采用。

第一个模型整理来源记录时，除了写句子，还对每条事实做了几项判断：它是哪一类（预约、结果、沟通……），
状态是已发生、计划中还是已结束，句子是不是否定（“没有再安排预约”），是不是以前的情况。这些判断决定
页面上的步骤身份、是否已完成和分类。

这里让第二个模型只看来源原文和每条事实引用的原句（看不到第一个模型的答案），独立回答同样的问题，
再逐条比较。一致就照用；不一致就采用保守做法，并把分歧记在事实上，供题库逐条统计：
- 时间状态不一致：状态改为“未知”，页面不说已经发生，也不说还会发生；
- 是否以前的情况不一致：按以前的情况处理，不当作现在要做的事；
- 是否已把结果告诉患者不一致：去掉“已告诉／将联系患者”的报告动作，页面不作这一断言；
- 指的是哪一项（记录编号）不一致：不靠编号把它并到别的事件里；
- 类别或否定不一致：不用 AI 改写的说法，退回来源原句。
第二个模型调用失败时不猜，事实标为“未核对”，题库会把它算作不通过。
时间状态只比较会改变页面说法的三类（已经发生、还没发生、已经停止或取消）。
"""
from __future__ import annotations

import asyncio
import hashlib
from datetime import datetime
import re
import time
from typing import Literal

from pydantic import Field

from .models import Extraction, SourceEnvelope, StrictModel

JUDGMENT_VERSION = "judgment-check-1.2"
_STRUCTURED = {"HospitalArrangement", "MedicationDispensing", "CommunityNursingClosure"}

# 时间状态只比较高风险的三类：已经发生、还没发生、已经停止或取消。“报告的情况”“现在适用的指导”
# 这类说法不决定页面说“已完成”还是“将要发生”，不算分歧。
_STATUS_GROUP = {
    "performed": "happened", "final": "happened", "completed": "happened",
    "ordered": "upcoming", "planned": "upcoming", "booked": "upcoming",
    "stopped": "ended", "cancelled": "ended",
}
_TIMING_GROUP = {"happened": "happened", "upcoming": "upcoming", "ended": "ended", "unknown": "unknown"}
_TYPE_GROUP = {
    "appointment": "appointment", "result": "result", "communication": "communication",
    "procedure": "procedure", "administration": "medicine", "dispensing": "medicine",
    "instruction": "instruction", "order": "instruction", "work_plan": "instruction",
    "diagnosis": "condition", "symptom": "condition", "outcome": "condition", "measurement": "condition",
    "context": "background", "care_transition": "background",
}
_STATE_KINDS = {"condition", "background"}

SYSTEM_PROMPT = """You check how statements from a health-care record should be classified.
You get the full source record and a list of statements; each statement is given only as the exact
quotes from the record that support it. For every statement, decide from the record alone:

- kind: appointment (a booked or planned visit, call or slot), result (a test result or report finding),
  communication (staff and patient talked, a message was sent, a call took place), procedure (something
  done to the patient, such as taking a sample), medicine (a medicine given or supplied), instruction
  (advice, an order or a plan someone should follow), condition (a symptom, diagnosis, measurement or
  outcome), background (other context).
- timing: happened (it has already taken place or is final), upcoming (planned, booked or ordered and not
  yet done), ended (stopped or cancelled), current (an instruction or plan that applies now), stated
  (something reported or confirmed), suspected, refuted, unknown (the record does not make it clear).
- negated: true only when the statement says something did not happen, is absent or will not happen
  ("No further appointment is arranged", "She denies chest pain").
- historical: true only when the statement describes an earlier situation or plan that no longer applies
  at the time the record was written.

Answer every statement by its statement_index. Do not guess: when the record does not settle the timing,
answer unknown.
- result_told: told only when the statement says a test result was actually explained, discussed or
  communicated to the patient or caregiver (a call or message that took place); planned when such
  contact is only planned or promised; no otherwise. A clinician reviewing a result, approving a
  message, or a report being final is not telling the patient.
- identifier: the booking, order, report or other record identifier that the statement's own quotes
  name for the thing described (copy it exactly), or null when the quotes name none. The record's
  own encounter number is not an identifier for a separate thing."""


class _Judgment(StrictModel):
    statement_index: int
    kind: Literal["appointment", "result", "communication", "procedure", "medicine", "instruction",
                  "condition", "background"]
    timing: Literal["happened", "upcoming", "ended", "current", "stated", "suspected", "refuted", "unknown"]
    negated: bool
    historical: bool
    result_told: Literal["told", "planned", "no"]
    identifier: str | None


class _JudgmentBatch(StrictModel):
    items: list[_Judgment] = Field(default_factory=list)


def _told(fact) -> str:
    """第一个模型的报告事件里，这句话是否说已经把结果告诉了患者（或照护者）。"""
    events = [event for event in fact.report_events if event.action in {"discussion", "contact"}
              and event.recipient in {"patient", "caregiver"}]
    if any(event.status == "completed" for event in events):
        return "told"
    return "planned" if any(event.status == "planned" for event in events) else "no"


def _identifier(value) -> str:
    return re.sub(r"\s+", "", str(value or "")).casefold()


def _parse_time(value):
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else None


def _booking_written_before_visit(fact, record_time) -> bool:
    """记录写成时预约时间还没到：这时说“已经发生”只能是指“约好了”这个动作，不是去过了。"""
    start, written = _parse_time(fact.scheduled_start), _parse_time(record_time)
    return bool(start and written and written < start)


def _compare(fact, judgment: _Judgment, record_time=None) -> list[str]:
    """两边给出的答案会让页面说法不同的项。第一个模型状态未知时不算分歧（已经是保守的）。"""
    fields = []
    if _TYPE_GROUP.get(fact.fact_type) != judgment.kind:
        fields.append("kind")
    first, second = _STATUS_GROUP.get(fact.status), _TIMING_GROUP.get(judgment.timing)
    if {first, second} == {"happened", "ended"} and _TYPE_GROUP.get(fact.fact_type) in _STATE_KINDS \
            and judgment.kind in _STATE_KINDS:
        # 病情、结局这类状态句（“这次流感已痊愈”）说“已经发生”和“已经结束”是同一个意思；
        # 预约、操作、用药则不同（做完了还是取消了），仍算分歧。
        second = first
    if (first, second) == ("upcoming", "happened") and _TYPE_GROUP.get(fact.fact_type) == "appointment"             and judgment.kind == "appointment" and _booking_written_before_visit(fact, record_time):
        # “the slot was booked for 09:45”写于 09:28：第二个模型说的“已发生”是预约动作本身。
        second = first
    if first and second and first != second:
        # 包括第二个模型认为原文说不清是否已经发生：同样按分歧处理，不替原文下结论。
        fields.append("timing")
    if bool(fact.is_negated) != judgment.negated:
        fields.append("negated")
    if bool(fact.is_historical) != judgment.historical:
        fields.append("historical")
    if _told(fact) != judgment.result_told:
        fields.append("result_told")
    if _identifier(fact.explicit_id) != _identifier(judgment.identifier):
        fields.append("identifier")
    return fields


def _conservative(fact, fields: list[str]) -> None:
    """改变事实本身的保守做法（状态、是否以前的情况）；文字退回原句由 apply_text_fallback 在改写之后做。"""
    if "timing" in fields:
        fact.status = "unknown"
    if "historical" in fields:
        fact.is_historical = True
    if "identifier" in fields:
        # 这句话指的是哪一项（编号）意见不一：不靠编号把它并到别的事件里，留在本记录这次接触中。
        fact.explicit_id = None
    if "result_told" in fields:
        # 是否已告知患者意见不一：不说“已经告诉您”，也不说“会联系您”；医护自己看过结果等其它报告动作照留。
        fact.report_events = [event for event in fact.report_events if not (
            event.action in {"discussion", "contact"} and event.recipient in {"patient", "caregiver"})]


def apply_text_fallback(extraction: Extraction, reviews: list[dict | None] | None) -> Extraction:
    """类别或否定不一致的事实不用 AI 改写的说法，退回来源原句。患者语言改写之后调用，免得被改写覆盖。"""
    if not reviews or not any(review and set(review.get("fields") or []) & {"kind", "negated"} for review in reviews):
        return extraction
    result = extraction.model_copy(deep=True)
    for fact, review in zip(result.facts, reviews):
        if review and set(review.get("fields") or []) & {"kind", "negated"}:
            fact.patient_text = " ".join(fact.evidence_quotes)
            fact.patient_title = None
    return result


class JudgmentChecker:
    def __init__(self, settings, cache_store, client, semaphore):
        self.settings, self.cache, self.client, self.semaphore = settings, cache_store, client, semaphore
        self._inflight: dict[str, asyncio.Task] = {}

    @property
    def model(self) -> str:
        return self.settings.second_model

    def cache_key(self, extraction: Extraction, source: SourceEnvelope) -> str:
        from .extraction import canonical, source_material
        material = {"version": JUDGMENT_VERSION, "model": self.model, "provider": self.settings.api_base_url,
                    "source": source_material(source),
                    "statements": [list(fact.evidence_quotes) for fact in extraction.facts]}
        return hashlib.sha256(canonical(material).encode()).hexdigest()

    async def check(self, extraction: Extraction, source: SourceEnvelope, patient_id=None):
        """返回 (加上第二意见的整理结果, 统计)。结构化来源（预约系统、发药记录）不经 AI 判断，不需要第二意见。"""
        if (source.sourcePayload.get("recordType") in _STRUCTURED or extraction.outcome == "no_relevant_facts"
                or not extraction.facts):
            return extraction, {"version": JUDGMENT_VERSION, "status": "not_applicable", "model_calls": 0, "reviews": None}
        key = self.cache_key(extraction, source)
        cached = self.cache.get_cached(key)
        if cached is not None:
            batch, metrics = _JudgmentBatch.model_validate(cached.get("extraction", cached)), {
                "version": JUDGMENT_VERSION, "status": "completed", "model": self.model, "model_calls": 0, "cache_hit": True}
        else:
            if key not in self._inflight:
                self._inflight[key] = asyncio.create_task(self._uncached(extraction, source, key, patient_id))
            task = self._inflight[key]
            try:
                batch, metrics = await asyncio.shield(task)
            finally:
                if task.done():
                    self._inflight.pop(key, None)
        metrics = dict(metrics)  # 同一次调用的结果可能被并发的几份来源共用，不改共享的字典
        return self._apply(extraction, batch, metrics, source.authoredAt), metrics

    def _apply(self, extraction: Extraction, batch: _JudgmentBatch | None, metrics: dict,
               record_time: str | None = None) -> Extraction:
        result = extraction.model_copy(deep=True)
        answers = {item.statement_index: item for item in (batch.items if batch else [])}
        reviews, disagreements = [], 0
        for index, fact in enumerate(result.facts):
            judgment = answers.get(index)
            if judgment is None:
                reviews.append({"version": JUDGMENT_VERSION, "model": self.model, "status": "unchecked"})
                continue
            fields = _compare(fact, judgment, record_time)
            reviews.append({"version": JUDGMENT_VERSION, "model": self.model,
                            "status": "disagreed" if fields else "agreed", "fields": fields,
                            "first": {"kind": _TYPE_GROUP.get(fact.fact_type), "status": fact.status,
                                      "result_told": _told(fact), "identifier": fact.explicit_id,
                                      "negated": fact.is_negated, "historical": fact.is_historical},
                            "second": judgment.model_dump(exclude={"statement_index"})})
            if fields:
                disagreements += 1
                _conservative(fact, fields)
        metrics["disagreements"] = disagreements
        metrics["reviews"] = reviews
        return result

    async def _uncached(self, extraction, source, key, patient_id):
        from .extraction import canonical, source_material
        metrics = {"version": JUDGMENT_VERSION, "mode": "judgment_check", "model": self.model, "model_calls": 1,
                   "cache_hit": False, "cache_key": key, "source_key": source.key}
        started = time.perf_counter()
        material = {"source": source_material(source),
                    "statements": [{"statement_index": index, "quotes": list(fact.evidence_quotes)}
                                   for index, fact in enumerate(extraction.facts)]}
        batch = None
        for attempt in range(2):
            try:
                async with self.semaphore:
                    response = await self.client.chat.completions.parse(
                        model=self.model,
                        messages=[{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": canonical(material)}],
                        response_format=_JudgmentBatch, max_completion_tokens=8000, reasoning_effort="low")
                parsed = response.choices[0].message.parsed
                if parsed is None:
                    raise ValueError("No parsed judgment batch")
                batch = _JudgmentBatch.model_validate(parsed)
                indices = {item.statement_index for item in batch.items}
                if indices != set(range(len(extraction.facts))):
                    raise ValueError("Judgment batch does not answer every statement exactly once")
                metrics.update(status="completed", response_model=response.model,
                               **(response.usage.model_dump() if response.usage else {}))
                self.cache.put_cached(key, batch.model_dump(), metrics)
                break
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                batch = None
                metrics.update(status="failed", error_type=type(exc).__name__, attempts=attempt + 1)
        metrics["seconds"] = round(time.perf_counter() - started, 4)
        recorder = getattr(self.cache, "add_call", None)
        if callable(recorder):
            try:
                recorder(patient_id=patient_id, metrics=metrics)
            except Exception:
                pass
        return batch, metrics
