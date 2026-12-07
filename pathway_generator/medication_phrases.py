"""用药说明：状态加句式。

医院系统里医生录入的用药医嘱（FHIR MedicationRequest 的剂量字段）是结构化的。来源文档随附的
medicationRequest 条目由代码原样附在事实明细里，这里只读这些字段，不读 AI 写的句子。
药名、规格、剂量、途径、按需原因、间隔、每日上限和有效期原样填进一次性写好的中英文句式；
有效、已结束等时态在打开页面时按“这一版内容的时间”选择。用词表里没有的值、缺字段或字段对不上时
返回 None，调用方保持原来的显示（宁可显示原样，也不显示拼错的句子）。
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from .appointment_phrases import _clock, _date_text, _day, _parse, register_fixed
from .config import ROOT

PHRASES_PATH = ROOT / "data" / "knowledge" / "medication-phrases-v1.json"
LANGS = ("en", "zh")
_DETAIL_NAME = "medication Request"
_STOPPED = {"stopped", "cancelled", "entered-in-error", "revoked"}
# 更正说明（“本条只替换……原记录仍保留”）是写给病历系统的话；患者要看的是现在该怎么做。
RECORD_MANAGEMENT = re.compile(
    r"\breplaces only\b|\bremains? part of the (?:care )?record\b|\bis no longer the current\b|\bsupersedes\b", re.I)


@lru_cache(maxsize=1)
def phrase_table() -> dict[str, Any]:
    return json.loads(Path(PHRASES_PATH).read_text(encoding="utf-8"))


def requests_in(fact: dict) -> list[dict]:
    """事实明细里原样附带的结构化用药医嘱（一份文档可以附带一条或几条）。"""
    found = []
    for row in fact.get("details") or []:
        if not isinstance(row, dict) or row.get("name") != _DETAIL_NAME:
            continue
        try:
            value = json.loads(row.get("value") or "")
        except (TypeError, ValueError):
            continue
        for request in value if isinstance(value, list) else [value]:
            if isinstance(request, dict) and request.get("requestId"):
                found.append(request)
    return found


def _moment(value: Any, lang: str) -> str | None:
    day, time = _day(value), _clock(value)
    if not day or not time:
        return None
    return phrase_table()["moment"][lang].format(date=_date_text(day, lang), time=time)


def medication_state(request: dict, source_key: str | None, cutoff: Any) -> dict | None:
    """一条用药医嘱此刻的状态：not_started / active / ended / stopped。字段不全或不在用词表里时返回 None。"""
    table = phrase_table()
    dose = request.get("dose") or {}
    period = request.get("validityPeriod") or {}
    reasons = request.get("asNeededFor") or []
    required = (request.get("medication"), request.get("strength"), request.get("ingredient"),
                request.get("minIntervalHours"), request.get("maxDosesPer24Hours"), request.get("maxAmountPer24Hours"))
    if (not all(required) or request.get("form") not in table["forms"] or request.get("route") not in table["routes"]
            or dose.get("unit") != request.get("form") or not isinstance(dose.get("value"), int) or dose["value"] < 1
            or not reasons or any(reason not in table["reasons"] for reason in reasons)
            or any(code not in table["additional_instructions"] for code in request.get("additionalInstructions") or [])
            or not _parse(period.get("start")) or not _parse(period.get("end"))):
        return None
    reference = _parse(cutoff)
    if str(request.get("status") or "") in _STOPPED:
        status = "stopped"
    elif reference and reference >= _parse(period["end"]):
        status = "ended"
    elif reference and reference < _parse(period["start"]):
        status = "not_started"
    else:
        status = "active"
    return {"request": request, "source_key": source_key, "status": status,
            "start": period["start"], "end": period["end"]}


def _render(state: dict, lang: str) -> dict[str, list[str]]:
    """{"summary": [...], "dose": [...], "validity": [...]}：摘要、剂量和注意事项、有效期。"""
    table, request = phrase_table(), state["request"]
    sentences = table["sentences"]
    count = request["dose"]["value"]
    form = table["forms"][request["form"]][lang]
    if lang == "en":
        form = form["one" if count == 1 else "many"]
        dose = table["numbers"]["en"].get(str(count), str(count))
    else:
        dose = str(count)
    reasons = table["joiners"]["or"][lang].join(table["reasons"][reason][lang] for reason in request["asNeededFor"])
    values = {"medication": request["medication"], "strength": request["strength"], "form": form, "dose": dose,
              "route": table["routes"][request["route"]][lang], "reasons": reasons,
              "hours": request["minIntervalHours"], "count": request["maxDosesPer24Hours"],
              "amount": request["maxAmountPer24Hours"], "ingredient": request["ingredient"],
              "start": _moment(state["start"], lang), "end": _moment(state["end"], lang)}
    # 剂量和间隔、上限是同一条用法规则，放在同一条里。
    dose_lines = [("" if lang == "zh" else " ").join([sentences["dose_as_needed"][lang].format(**values),
                                                       sentences["interval_and_limit"][lang].format(**values)])]
    dose_lines += [table["additional_instructions"][code][lang].format(**values)
                   for code in request.get("additionalInstructions") or []]
    status = state["status"]
    validity = [sentences["stopped"][lang]] if status == "stopped" else [sentences["valid_" + status][lang].format(**values)]
    return {"summary": [sentences["summary_" + status][lang].format(**values)], "dose": dose_lines, "validity": validity}


def phrase_lines(state: dict) -> dict[str, list[str]]:
    """英文句子（页面数据里的原文），同时登记每句的固定译文；各种状态都登记，通知里保存的是发布当时的说法。"""
    rendered = {lang: _render(state, lang) for lang in LANGS}
    for status in ("not_started", "active", "ended", "stopped"):
        variant = rendered if status == state["status"] else {lang: _render({**state, "status": status}, lang)
                                                              for lang in LANGS}
        for part, lines in variant["en"].items():
            for index, text in enumerate(lines):
                register_fixed(text, {lang: variant[lang][part][index] for lang in LANGS if lang != "en"})
    register_fixed(phrase_table()["name"]["en"], {lang: phrase_table()["name"][lang] for lang in LANGS if lang != "en"})
    return rendered["en"]


def step_name(lang: str = "en") -> str:
    return phrase_table()["name"][lang]


def restates_medication(text: str, state: dict) -> bool:
    """句子在复述这条医嘱的药名、规格、剂量间隔、每日上限、有效期，或同成分提醒。
    “如果……就联系护士”这类带条件的规则不是复述，保留原样。"""
    request = state["request"]
    lowered = str(text or "").casefold()
    if re.match(r"\s*if\b", lowered):
        return False
    names = {request["medication"], request["strength"], request["maxAmountPer24Hours"],
             *re.findall(r"[A-Za-z][\w-]+", request["medication"])}
    if any(str(name).casefold() in lowered for name in names if len(str(name)) > 3):
        return True
    return bool(re.search(r"\bbetween doses\b|\bin any 24 hours\b|\bdoses? (?:a|per) day\b|"
                          r"\b(?:until|from) \d{1,2} (?:january|february|march|april|may|june|july|august|september|"
                          r"october|november|december) \d{4}\b", lowered))
