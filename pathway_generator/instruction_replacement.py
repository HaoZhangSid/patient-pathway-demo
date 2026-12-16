"""按明确来源关系替代单条说明，保留原记录，不推断停药或完成。

调用者只传同一患者已经绑定、同一发布快照中的事实和来源版本。
跨系统来源可以关联；本地患者号或共享引文不能代替完整来源身份。
"""
from copy import deepcopy
import re

from .temporal_instructions import unique_instant, local_day


VERSION = "instruction-replacement-1.0"
_RELATION = "replaces-instruction"
_INVALID = {"cancelled", "refuted", "entered-in-error"}
_INSTRUCTIONS = {"instruction", "order"}
_TYPES = {"care", "medication", "communication"}
_AUTHOR = re.compile(r"physician|doctor|practitioner|clinician|nurse|midwife|physiotherapist", re.I)
_COMMAND = re.compile(r"^\s*(?:(?:you|the patient)\s+(?:(?:should|must|may|can)\s+)?)?(?:rest|drink|eat|take|use|keep|avoid|bring|contact|call|apply|clean|change|check|monitor|walk|wear|inject)\b", re.I)
_SPLIT = re.compile(r"[.;,]|\s+and\s+(?=(?:rest|drink|eat|take|use|keep|avoid|bring|contact|call|apply|clean|change|check|monitor|walk|wear|inject)\b)", re.I)
_GENERIC_OBJECT = {"medicine", "medication", "drug", "product", "tablet", "tablets", "capsule", "capsules"}
_PROHIBITION = re.compile(r"\b(?:avoid|do not|don't|must not|never|not to|stop (?:using|taking))\b", re.I)


def _words(value):
    aliases = {"symptoms": "symptom", "relieve": "relief", "relieving": "relief"}
    return {aliases.get(word, word) for word in re.findall(r"[a-z0-9]+", str(value or "").casefold())}


def _object_words(value):
    return _words(value) - _GENERIC_OBJECT


def _not_after(value, as_of):
    if not value or not as_of:
        return False
    stamp, cutoff = unique_instant(value), unique_instant(as_of)
    if stamp and cutoff:
        return stamp <= cutoff
    day, end = local_day(value), local_day(as_of)
    return bool(day and end and day <= end)


def _episode(fact, document):
    return fact.get("episode_id") or document.get("conditionEpisodeId") or document.get("episodeId")


def _verified(fact, documents, as_of):
    document = documents.get(fact.get("source_key"), {})
    if (not document or not fact.get("fact_id")
            or document.get("operation") in {"retract", "cancel", "stop"}
            or fact.get("is_historical") or fact.get("is_negated") or fact.get("status") in _INVALID
            or list(document.get("source_identity") or []) != list(fact.get("source_identity") or [])
            or len(document.get("source_identity") or []) != 3
            or not document.get("source_revision")
            or document.get("source_revision") != fact.get("source_revision")
            or not _not_after(fact.get("authored_at"), as_of)
            or not _not_after(document.get("authored_at"), as_of)
            or fact.get("received_at") and not _not_after(fact["received_at"], as_of)):
        return False
    return True


def _matches_own_object(fact, object_text, source_clause):
    """事实自己的文字必须识别对象，共享整段引文和标题不借给它对象。"""
    wanted = _object_words(object_text)
    own = str(fact.get("text") or "")
    if (fact.get("fact_type") not in _INSTRUCTIONS or fact.get("activity_type") not in _TYPES
            or not wanted or not wanted.issubset(_words(own))):
        return False
    scope = fact.get("instruction_scope") or {}
    quotes = [own, *fact.get("evidence_quotes", []), scope.get("text"), *scope.get("evidence_quotes", [])]
    if not any(isinstance(quote, str) and quote and wanted.issubset(_words(quote))
               and (source_clause in quote or quote in source_clause) for quote in quotes):
        return False
    # 同一文档可同时写“使用甲药”和“不要使用甲药”。来源含药名，
    # 不能让另一句相反的事实借到这句肯定说明的替代资格。
    if bool(_PROHIBITION.search(own)) != bool(_PROHIBITION.search(source_clause)):
        return False
    # 一条提取结果若把其它独立行动混在同一事实中，不能整条关闭。
    # 只接受能分别核对的简单说明；不尝试在这里重写或拆分模型事实。
    source_words = _words(source_clause)
    for clause in _SPLIT.split(own):
        if (_COMMAND.search(clause) and not wanted.issubset(_words(clause))
                and not _words(clause).issubset(source_words)):
            return False
    return True


def _link_identity(link):
    identity = [link.get("targetSystemId"), link.get("targetSourcePatientId"), link.get("targetRecordId")]
    return identity if all(isinstance(value, str) and value for value in identity) else None


def _pairs(pool, documents, as_of):
    """只保留两个来源中各自唯一、逐字有据的说明对象。"""
    verified = [fact for fact in pool if _verified(fact, documents, as_of)]
    for key in sorted(documents):
        document = documents[key]
        if not _AUTHOR.search(str(document.get("author_role") or "")):
            continue
        content = str(document.get("content") or "")
        owner = [fact for fact in verified if fact.get("source_key") == key]
        if not owner:
            continue
        links = {tuple(sorted(link.items())) for link in document.get("links", [])
                 if isinstance(link, dict) and link.get("relation") == _RELATION
                 and all(isinstance(name, str) and isinstance(value, str) for name, value in link.items())}
        for raw in sorted(links):
            link = dict(raw)
            identity = _link_identity(link)
            target_key, revision = link.get("recordKey"), link.get("revisionId")
            target_text, target_object = link.get("targetText"), link.get("targetObject")
            replacement_quote, replacement_object = link.get("replacementQuote"), link.get("replacementObject")
            target_document = documents.get(target_key, {})
            target_content = str(target_document.get("content") or "")
            if (not identity or not revision or not target_text or not target_object
                    or not replacement_quote or not replacement_object
                    or target_key == key
                    or not _AUTHOR.search(str(target_document.get("author_role") or ""))
                    or list(target_document.get("source_identity") or []) != identity
                    or target_document.get("source_revision") != revision
                    or target_text not in target_content or target_object not in target_text
                    or replacement_quote not in content or replacement_object not in replacement_quote):
                continue
            targets = [fact for fact in verified if fact.get("source_key") == target_key
                       and list(fact.get("source_identity") or []) == identity
                       and fact.get("source_revision") == revision
                       and _matches_own_object(fact, target_object, target_text)]
            # 新说明这一方只需认出“哪条事实给出了替换句”：事实原文逐字包含记录指明的替换句时，
            # 它就是替换来源，即使同一条事实还写了“不要同时服用其他含同成分的药”等附带句。
            # 被替换的旧说明一方仍按下面的严格规则核对，避免整条关掉其它独立行动。
            replacements = [fact for fact in owner
                            if _matches_own_object(fact, replacement_object, replacement_quote)
                            or (fact.get("fact_type") in _INSTRUCTIONS and fact.get("activity_type") in _TYPES
                                and replacement_quote in str(fact.get("text") or "")
                                and _object_words(replacement_object).issubset(_words(fact.get("text"))))]
            if len(targets) != 1 or len(replacements) != 1:
                continue
            target, replacement = targets[0], replacements[0]
            target_episode = _episode(target, target_document)
            replacement_episode = _episode(replacement, document)
            # care_track 是模型组织页面的分类，不是病程或患者身份。
            # 精确来源替代关系已确定同一病程，不能因分类名不同而拒绝。
            if (not target_episode or target_episode != replacement_episode
                    or not _not_after(target.get("authored_at"), replacement.get("authored_at"))):
                continue
            yield target, replacement, link


def annotate_instruction_replacements(activities, pool, as_of, documents):
    """替代关系不因新说明的适用时段结束而消失；不写任何医疗事实。"""
    owners = {}
    for activity in activities:
        for fact in activity.get("facts", []):
            owners.setdefault(fact.get("fact_id"), []).append(activity)
    matches = {}
    for target, replacement, link in _pairs(pool, documents, as_of):
        matches.setdefault(target["fact_id"], []).append((target, replacement, link))
    for identifier, rows in matches.items():
        # 两个不同澄清若同时声称替代同一旧说明，不能自行选最新的治疗。
        replacement_ids = {row[1]["fact_id"] for row in rows}
        if len(replacement_ids) != 1 or len(owners.get(identifier, [])) != 1:
            continue
        target, replacement, _link = rows[0]
        replacement_owners = owners.get(replacement["fact_id"], [])
        if len(replacement_owners) != 1:
            continue
        prior = owners[identifier][0].get("instruction_applicability", {}).get(identifier)
        if prior is None or prior.get("reason") == "not_current_source_fact":
            continue
        evidence = [{"source_key": replacement["source_key"],
                     "source_identity": list(replacement["source_identity"]),
                     "source_revision": replacement["source_revision"],
                     "replacement_quote": link["replacementQuote"], "replacement_object": link["replacementObject"],
                     "target_text": link["targetText"], "target_object": link["targetObject"]}
                    for _target, _replacement, link in rows]
        prior.update(state="ended", reason="recorded_instruction_replaced",
            resolved_at=replacement.get("authored_at"),
            fact_ids=[replacement["fact_id"]], source_keys=[replacement["source_key"]],
            evidence_quotes=list(dict.fromkeys([*prior.get("evidence_quotes", []),
                *(link["replacementQuote"] for _target, _replacement, link in rows)])),
            replacement_activity_ids=[replacement_owners[0]["id"]],
            replacement_fact_ids=[replacement["fact_id"]], replacement_source_keys=[replacement["source_key"]],
            replacement_sources=deepcopy(evidence), replacement_version=VERSION)
        temporal = owners[identifier][0].get("temporal_instructions", {}).get(identifier)
        if temporal and temporal.get("resolved"):
            parts = [dict(part, state="ended", reason="recorded_instruction_replaced",
                          replacement_fact_ids=[replacement["fact_id"]])
                     for part in (temporal.get("items") or temporal.get("context_items", []))]
            temporal.update(items=parts, current_lines=[], context_items=deepcopy(parts))
