"""把有逐句来源依据的同药安全说明挂到用法入口，不改变医疗事实或任务状态。"""
from __future__ import annotations

import re

from .instruction_replacement import _verified


VERSION = "instruction-context-1.0"
_AUTHOR = re.compile(r"physician|doctor|practitioner|clinician|nurse|midwife|physiotherapist", re.I)
_REGIMEN_ACTION = re.compile(r"\b(?:take|use|inject|administer|apply|start|continue)\b(?!\s+(?:no more\b|it\b|them\b|this\b))", re.I)
_PROHIBITION = re.compile(r"\b(?:do not|don't|never|avoid|stop (?:taking|using))\b", re.I)
_POINTER = re.compile(r"\b(?:this (?:instruction|window|medicine)|these instructions)\b", re.I)
_CONTACT = re.compile(r"\b(?:request|contact|call|ask|check)\b.{0,100}\b(?:nurse|doctor|clinician|pharmacist|callback|care team)\b", re.I)
_MEDICINE_WORD = re.compile(r"\b(?:medicine|medication|dose|tablet|capsule|taking|using|instruction|window)\b", re.I)
_GENERIC = {"medicine", "medication", "drug", "product", "tablet", "tablets", "capsule", "capsules"}


def _words(value):
    return set(re.findall(r"[a-z0-9]+", str(value or "").casefold()))


def _object_words(value):
    return _words(value) - _GENERIC


def _mentions(text, object_text):
    wanted = _object_words(object_text)
    return bool(wanted and wanted.issubset(_words(text)))


def _episode(fact, document):
    own = fact.get("episode_id")
    recorded = document.get("conditionEpisodeId") or document.get("episodeId")
    if own and recorded and own != recorded:
        return None
    return own or recorded


def _normal_statement(value):
    # 只接受同一句的称呼变化；不删除否定、数字、条件或行动。
    value = re.sub(r"^[A-Za-z][A-Za-z -]{1,40}:\s*", "", str(value or "").strip())
    value = re.sub(r"\b(?:the patient|patient)\b", "you", value, flags=re.I)
    value = re.sub(r"\byou are\b", "you is", value, flags=re.I)
    value = re.sub(r"\bor if\b", "or", value, flags=re.I)
    return re.findall(r"[a-z0-9]+", value.casefold())


def _evidence(fact, document):
    """引文本身须对应这条事实，不从共享整篇引文中借另一句。"""
    content = document.get("content")
    if not isinstance(content, str) or not content:
        return None
    own = _normal_statement(fact.get("text"))
    quotes = [quote for quote in fact.get("evidence_quotes", [])
              if isinstance(quote, str) and quote and content.count(quote) == 1
              and _normal_statement(quote) == own]
    return min(quotes, key=len) if quotes else None


def _paragraph(document, quote):
    content = document.get("content") or ""
    if not quote or content.count(quote) != 1:
        return None
    start = content.index(quote)
    end = start + len(quote)
    matches = [part.group() for part in re.finditer(r"[^\r\n]+", content)
               if part.start() <= start and end <= part.end()]
    return matches[0] if len(matches) == 1 else None


def _regimen_count(fact):
    if fact.get("fact_type") not in {"instruction", "order"} or fact.get("activity_type") != "medication":
        return 0
    # 安全句中的“不要服用”不能被当作第二个正向用法。
    return sum(len(_REGIMEN_ACTION.findall(re.sub(r"^\s*[A-Za-z][A-Za-z -]{1,40}:\s*", "", part)))
               for part in re.split(r"[.!?;\n]", str(fact.get("text") or ""))
               if not _PROHIBITION.search(part))


def _positive_regimen(fact):
    return bool(_regimen_count(fact))


def _structured_object(fact, document):
    values = []
    for detail in fact.get("details", []):
        if not isinstance(detail, dict) or str(detail.get("name", "")).casefold() != "medication":
            continue
        name, quote = detail.get("value"), detail.get("evidence_quote")
        if (isinstance(name, str) and _object_words(name) and isinstance(quote, str)
                and quote and quote in str(document.get("content") or "")
                and _mentions(quote, name) and _mentions(fact.get("text"), name)
                and any(quote == item or quote in item for item in fact.get("evidence_quotes", []))):
            values.append((name, quote))
    names = {tuple(_normal_statement(name)) for name, _ in values}
    return values[0] if len(names) == 1 else None


def _replacement_objects(activities, by_id, documents):
    candidates = {}
    for activity in activities:
        for prior_id, prior in activity.get("instruction_applicability", {}).items():
            ids = prior.get("replacement_fact_ids") or []
            if (prior.get("reason") != "recorded_instruction_replaced" or prior_id not in by_id
                    or len(ids) != 1 or ids[0] not in by_id):
                continue
            _owner, fact = by_id[ids[0]]
            document = documents.get(fact.get("source_key"), {})
            _prior_owner, prior_fact = by_id[prior_id]
            prior_episode = _episode(prior_fact, documents.get(prior_fact.get("source_key"), {}))
            if not prior_episode or prior_episode != _episode(fact, document):
                continue
            for row in prior.get("replacement_sources", []):
                name, quote = row.get("replacement_object"), row.get("replacement_quote")
                if (row.get("source_key") == fact.get("source_key")
                        and row.get("source_revision") == fact.get("source_revision")
                        and list(row.get("source_identity") or []) == list(fact.get("source_identity") or [])
                        and isinstance(name, str) and isinstance(quote, str) and quote
                        and quote in str(document.get("content") or "")
                        and _mentions(quote, name) and _mentions(fact.get("text"), name)):
                    candidates.setdefault(fact["fact_id"], []).append((name, quote))
    result = {}
    for identifier, rows in candidates.items():
        if len({tuple(_normal_statement(name)) for name, _ in rows}) == 1:
            result[identifier] = rows[0]
    return result


def build_instruction_contexts(activities, documents, as_of):
    """返回锚事实ID到说明证据的映射；仅消费当前已绑定发布快照。

    未来或结束用法仍可查看当时的安全说明。此函数不延长子事实的
    适用期，不改变事实成员、状态，也不生成患者必须执行的任务。
    """
    rows = [(activity, fact) for activity in activities for fact in activity.get("facts", [])]
    by_id = {}
    duplicated = set()
    for activity, fact in rows:
        identifier = fact.get("fact_id")
        if identifier in by_id:
            duplicated.add(identifier)
        by_id[identifier] = (activity, fact)
    valid = {identifier: pair for identifier, pair in by_id.items() if identifier and identifier not in duplicated
             and _verified(pair[1], documents, as_of)
             and _episode(pair[1], documents.get(pair[1].get("source_key"), {}))
             and _AUTHOR.search(str(documents.get(pair[1].get("source_key"), {}).get("author_role") or ""))}
    objects = _replacement_objects(activities, valid, documents)
    for identifier, (_activity, fact) in valid.items():
        structured = _structured_object(fact, documents.get(fact.get("source_key"), {}))
        if structured and identifier not in objects:
            objects[identifier] = structured
    anchors = {identifier: value for identifier, value in objects.items()
               if identifier in valid and _regimen_count(valid[identifier][1]) == 1}
    result = {}
    for identifier, (name, _anchor_quote) in anchors.items():
        _owner, anchor = valid[identifier]
        key = anchor["source_key"]
        document = documents[key]
        episode = _episode(anchor, document)
        same_source = [(activity, fact) for activity, fact in valid.values() if fact.get("source_key") == key
                       and _episode(fact, document) == episode]
        regimens = [fact for _activity, fact in same_source if _positive_regimen(fact)]
        unique_regimen = (sum(_regimen_count(fact) for fact in regimens) == 1
                          and regimens[0].get("fact_id") == identifier
                          and _regimen_count({"fact_type": "instruction", "activity_type": "medication",
                                             "text": document.get("content")}) == 1)
        contexts = []
        for activity, fact in same_source:
            if fact.get("fact_id") == identifier or fact.get("fact_type") != "instruction" or _positive_regimen(fact):
                continue
            quote = _evidence(fact, document)
            if not quote:
                continue
            own = str(fact.get("text") or "")
            direct = _mentions(own, name) and _mentions(quote, name)
            safety = bool(_PROHIBITION.search(own) and (_MEDICINE_WORD.search(own) or direct))
            contact = bool(_CONTACT.search(own) and _MEDICINE_WORD.search(own))
            if not safety and not contact:
                continue
            paragraph = _paragraph(document, quote)
            # 指代仅沿同一原文段中的明确同药安全句，且整份来源仅一个用法。
            pointing = (not direct and unique_regimen and bool(_POINTER.search(own))
                        and paragraph is not None and any(
                            other.get("fact_id") != fact.get("fact_id")
                            and _PROHIBITION.search(str(other.get("text") or ""))
                            and _mentions(other.get("text"), name)
                            and (other_quote := _evidence(other, document)) is not None
                            and _paragraph(document, other_quote) == paragraph
                            for _other_activity, other in same_source))
            if not direct and not pointing:
                continue
            contexts.append({"activity_id": activity["id"], "fact_id": fact["fact_id"],
                             "source_key": key, "source_revision": fact["source_revision"],
                             "source_identity": list(fact["source_identity"]),
                             "evidence_quote": quote, "patient_text": own})
        if contexts:
            content = str(document.get("content") or "")
            contexts.sort(key=lambda row: (content.index(row["evidence_quote"]), row["fact_id"]))
            result[identifier] = {"object_text": name, "context_items": contexts, "version": VERSION}
    return result
