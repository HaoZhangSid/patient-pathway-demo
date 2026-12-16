"""患者看到的步骤标题：固定清单。

标题只按结构化信息查表：步骤类型、这一步的事实类型、记录作者的角色、它属于哪个结构化预约，
以及它是不是整条路径的第一步。不读 AI 起的名字，也不拿某个检测项或发现（如 “Influenza B virus
not detected”）当标题，所以同一步在每次发布和来源回看里都叫同一个名字。

名字来自几张名称表：预约用 appointment-phrases 的服务名称，消息用 message-phrases 的发信人标题，
用药用 medication-phrases 的名称，其余步骤用 step-names。医护在审核里亲手改过的标题（wording_edited）
保持原样。每个用到的英文名都登记中文固定译文，翻译时不送机器翻译。
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from .appointment_phrases import _details, arrangement_fact, arrangement_name, generic_name, phrase_table, register_fixed, service_name
from .config import ROOT

NAMES_PATH = ROOT / "data" / "knowledge" / "step-names-v1.json"
LANGS = ("en", "zh")
_DOCTOR = re.compile(r"physician|practitioner|doctor", re.I)
_NURSE = re.compile(r"\bnurse\b", re.I)


@lru_cache(maxsize=1)
def name_table() -> dict[str, Any]:
    return json.loads(Path(NAMES_PATH).read_text(encoding="utf-8"))


def _entry(key: str) -> dict[str, str]:
    table = name_table()
    return table["names"].get(key) or table["generic"].get(key) or table["generic"]["other"]


def _named(translations: dict[str, str]) -> str:
    register_fixed(translations["en"], {lang: translations[lang] for lang in LANGS if lang != "en"})
    return translations["en"]


def _booked_service(facts: list[dict]) -> tuple[str, str] | None:
    """还没有正式预约记录的预约：按这条预约明确提到的概念对上名称表里的一类预约和联系方式；对不上就是 None。"""
    concepts = {key for fact in facts if fact.get("fact_type") == "appointment" and fact.get("status") != "cancelled"
                for key in fact.get("concept_keys") or []}
    table = name_table()["booking_concepts"]
    services = [service for service, keys in table["services"].items() if concepts.intersection(keys)]
    if len(services) != 1:
        return None
    modes = [mode for mode, keys in table["modes"].items() if concepts.intersection(keys)]
    offered = list(phrase_table()["services"][services[0]]["names"])
    mode = modes[0] if len(modes) == 1 else offered[0] if len(offered) == 1 and not modes else None
    return (services[0], mode) if mode in offered else None


def performed_service(facts: list[dict]) -> str | None:
    """已发生的就诊、采样、电话属于名称表里哪一类预约：只按非预约事实明确标出的概念，对上恰好一类才算。"""
    concepts = {key for fact in facts if fact.get("fact_type") != "appointment" and not fact.get("is_negated")
                for key in fact.get("concept_keys") or []}
    services = [service for service, keys in name_table()["booking_concepts"]["performed"].items()
                if concepts.intersection(keys)]
    return services[0] if len(services) == 1 else None


def event_service(event: dict, facts: list[dict]) -> str | None:
    """预约或已发生的一步属于哪一类预约；看不出来就是 None（不参与合并）。"""
    kind = event.get("kind")
    if kind == "appointment":
        structured = {_details(fact).get("serviceType") for fact in facts if fact.get("fact_type") == "appointment"} - {None}
        if len(structured) == 1:
            return structured.pop()
        booked = _booked_service(facts)
        return booked[0] if booked else None
    if kind == "assessment" and _DOCTOR.search(_roles(facts)):
        return "physician_assessment"
    return performed_service(facts)


def _performed_name(facts: list[dict]) -> tuple[str, str] | None:
    """已发生的采样、随访电话：按名称表里这类预约起名；联系方式看不出来又有几种可能时不起。"""
    service = performed_service(facts)
    if not service:
        return None
    booked = _booked_service(facts)
    offered = list(phrase_table()["services"][service]["names"])
    concepts = {key for fact in facts for key in fact.get("concept_keys") or []}
    modes = [mode for mode, keys in name_table()["booking_concepts"]["modes"].items() if concepts.intersection(keys)]
    mode = (booked[1] if booked and booked[0] == service else modes[0] if len(modes) == 1
            else offered[0] if len(offered) == 1 else None)
    return (service, mode) if mode in offered else None


def _is_pcr(facts: list[dict]) -> bool:
    """这一步的检查明确是 PCR：概念里有 pcr，或结构化报告的项目是呼吸道病毒 PCR。"""
    from .result_phrases import reports_in
    return any("pcr" in (fact.get("concept_keys") or []) for fact in facts) or any(
        "pcr" in str(report.get("panel") or "") for fact in facts for report in reports_in(fact))


def _sample_done(event: dict, facts: list[dict], service: str | None) -> bool:
    """采样预约已经做完、采的是 PCR 样本：标题按设计稿写 “PCR sample collected”。"""
    return (service == "specimen_collection" and event.get("status") == "completed" and _is_pcr(facts)
            and any(fact.get("fact_type") == "procedure" and fact.get("status") == "performed" for fact in facts))


def _confirmed_diagnosis(facts: list[dict]) -> dict[str, str] | None:
    """医生看结果的记录明确写了“结果确认了某病”（如 “The result confirms influenza A”）时，标题写确诊了什么；
    只认医生自己的结果事实，概念和原句都要对上名称表里的同一项，否则不起这个名字。"""
    table = name_table().get("confirmed_diagnoses") or {}
    hits = []
    for key, entry in table.items():
        for fact in facts:
            if (fact.get("fact_type") == "result" and _DOCTOR.search(str(fact.get("author_role") or ""))
                    and key in (fact.get("concept_keys") or [])
                    and re.search(entry["pattern"], " ".join([str(fact.get("text") or ""), *map(str, fact.get("evidence_quotes") or [])]), re.I)):
                hits.append(key)
    hits = list(dict.fromkeys(hits))
    return {lang: table[hits[0]][lang] for lang in LANGS} if len(hits) == 1 else None


def confirmed_key(facts: list[dict]) -> str | None:
    """同上，返回确诊的是名称表里哪一项。"""
    entry = _confirmed_diagnosis(facts)
    table = name_table().get("confirmed_diagnoses") or {}
    return next((key for key, value in table.items() if entry and value["en"] == entry["en"]), None)


def care_summary(facts: list[dict]) -> str | None:
    """医生确诊并决定居家护理的一步，首页卡用的两句固定概述（设计稿 Diagnosis and care instructions）：
    “医生确诊了某病，建议居家护理。”＋（记录写明结果和护理计划已用安全消息发出时）“已通过安全消息发给您。”
    只用结构化信息：确诊项、居家护理的去向记录、已完成的“发给患者消息”的沟通记录；缺一项就不写。"""
    key = confirmed_key(facts)
    home = any(fact.get("fact_type") == "care_transition" and "home_care" in (fact.get("concept_keys") or [])
               and not fact.get("is_negated") for fact in facts)
    if not key or not home:
        return None
    table = name_table()
    names = table["confirmed_diagnoses"][key]["name"]
    templates = table["care_summary"]
    lines = {lang: [templates["confirmed_home_care"][lang].format(diagnosis=names[lang])] for lang in LANGS}
    sent = any(fact.get("fact_type") == "communication" and fact.get("status") == "completed"
               and "patient_message" in (fact.get("concept_keys") or []) for fact in facts)
    if sent:
        for lang in LANGS:
            lines[lang].append(templates["message_sent"][lang])
    english = " ".join(lines["en"])
    register_fixed(english, {"zh": "".join(lines["zh"])})
    for index, sentence in enumerate(lines["en"]):
        register_fixed(sentence, {"zh": lines["zh"][index]})
    return english


def _roles(facts: list[dict]) -> str:
    return " ".join(str(fact.get("author_role") or "") for fact in facts)


def _structured_names(view: dict[str, Any]) -> dict[str, tuple[str, dict[str, str]]]:
    """结构化预约记录的事实 → (服务类型, 名称表里这次预约的中英文名字)。"""
    names = {}
    for track in view.get("tracks") or []:
        for activity in track.get("activities") or []:
            fact = arrangement_fact(activity)
            english = arrangement_name(activity) if fact else None
            if english:
                names[fact.get("fact_id")] = (_details(fact).get("serviceType"),
                                              {lang: arrangement_name(activity, lang) for lang in LANGS})
    return names


def step_identity(event: dict, facts: list[dict], *, first_step: bool,
                  arrangements: dict[str, tuple[str, dict[str, str]]]) -> tuple[str, str]:
    """一步的固定类型（step_key）和标题。类型给一般就医流程判断“走到了哪一步”用，不随措辞变化。"""
    from .medication_phrases import step_name as medication_name
    from .message_phrases import sender_titles

    kind = event.get("kind")
    roles = _roles(facts)
    types = {fact.get("fact_type") for fact in facts}
    if kind == "message":
        return "message", _named(sender_titles([fact.get("author_role") for fact in facts]))
    if kind == "medication":
        return "medication", _named({lang: medication_name(lang) for lang in LANGS})
    if kind == "result":
        # 结构化报告是 PCR 检测时按设计稿叫 “PCR test results”；类型仍是 test_result。
        return "test_result", _named(_entry("pcr_test_results" if _is_pcr(facts) else "test_result"))
    # 这一步属于一个结构化预约（就诊、取样、随访电话）：从计划到做完都用这次预约在名称表里的名字。
    own = {json.dumps(arrangements[fact_id], sort_keys=True) for fact_id in event.get("fact_ids") or []
           if fact_id in arrangements}
    if len(own) == 1:
        service, names = json.loads(own.pop())
        if _sample_done(event, facts, service):
            return service, _named(_entry("pcr_sample_collected"))
        # 还没做的 PCR 采样预约按设计稿叫 “PCR test”。
        if service == "specimen_collection" and event.get("status") != "completed" and _is_pcr(facts):
            return service, _named(_entry("pcr_test"))
        return service, _named(names)
    if kind == "assessment":
        if _DOCTOR.search(roles):
            return "physician_assessment", _named({lang: service_name("physician_assessment", "in_person", lang)
                                                   for lang in LANGS})
        if _NURSE.search(roles):
            return "nurse_assessment", _named(_entry("nurse_appointment"))
        return "assessment", _named(_entry("assessment"))
    if kind == "appointment":
        # 还没有带服务类型和联系方式的正式预约记录：按记录明确提到的概念对上一类预约；对不上才用通用名，不猜。
        booked = _booked_service(facts)
        if booked:
            return booked[0], _named({lang: service_name(*booked, lang) for lang in LANGS})
        return "booked_appointment", _named({lang: generic_name(lang) for lang in LANGS})
    if kind in {"procedure", "contact"}:
        # 已发生的采样、随访电话：和预约同名，计划和做完是同一步的名字。
        performed = _performed_name(facts)
        if performed:
            # 采样已经做完、开的是 PCR：按设计稿叫 “PCR sample collected”；类型不变，计划阶段仍叫预约名。
            if _sample_done(event, facts, performed[0]):
                return performed[0], _named(_entry("pcr_sample_collected"))
            return performed[0], _named({lang: service_name(*performed, lang) for lang in LANGS})
    if kind == "contact":
        if "result" in types and _DOCTOR.search(roles):
            confirmed = _confirmed_diagnosis(facts)
            return "doctor_reviewed_result", _named(confirmed or _entry("doctor_reviewed_result"))
        if "symptom" in types and "result" not in types:
            return "symptom_contact", _named(_entry("first_contact_symptoms" if first_step else "contact_symptoms"))
    generic = kind if kind in name_table()["generic"] else "other"
    return generic, _named(_entry(generic))


def apply_step_names(events: list[dict], view: dict[str, Any]) -> None:
    """按固定清单给已排好顺序的步骤起名；医护审核里改过的标题不动。"""
    for entry in (name_table().get("home_titles") or {}).values():
        _named(entry)
    facts = {fact.get("fact_id"): fact for track in view.get("tracks") or []
             for activity in track.get("activities") or [] for fact in activity.get("facts") or []
             if fact.get("fact_id")}
    arrangements = _structured_names(view)
    for index, event in enumerate(events):
        rows = [facts[fact_id] for fact_id in event.get("fact_ids") or [] if fact_id in facts]
        key, title = step_identity(event, rows, first_step=index == 0, arrangements=arrangements)
        event["step_key"] = key
        summary = care_summary(rows) if key == "doctor_reviewed_result" else None
        if summary:
            event["care_summary"] = summary
        if not event.get("wording_edited"):
            event["title"] = title
