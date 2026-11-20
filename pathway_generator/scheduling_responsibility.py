"""只把准确关联同一申请的排期职责和患者说明用于预约等待，不改变病例。"""
from __future__ import annotations

import re
from copy import deepcopy

from .instruction_replacement import _not_after, _verified
from .patient_copy import patient_text


VERSION = "scheduling-responsibility-1.2"
RELATION = "scheduling-responsibility-for"
_TERMINAL = {"completed", "performed", "final", "cancelled", "stopped", "refuted", "unknown"}
_SCHEDULE = re.compile(r"\b(?:will|is assigned to|are assigned to|is responsible for)\s+"
                       r"(?:arrange|book|schedule|organise|organize)\w*\b", re.I)
_NOTIFY = re.compile(r"\b(?:nurse|staff|team|clinic|service)\b.{0,50}\bwill\s+"
                     r"(?:tell|inform|notify|contact)\b.{0,100}\b(?:patient|you)\b", re.I)
_NO_SELF = re.compile(r"\b(?:the patient does not|you do not|the patient need not|you need not)\s+"
                      r"(?:need to\s+)?(?:book|arrange|schedule)\b", re.I)
_ASK = re.compile(r"\b(?:patient|you)\s+(?:can|may)\s+ask\b.{0,60}\b(?:ward nurse|nurse|care team)\b", re.I)
_UNSET = re.compile(r"\b(?:date|time)\b.{0,80}\b(?:not (?:yet )?(?:set|recorded|confirmed|available)|unknown)\b", re.I)
_OTHER_STAGE = re.compile(r"\b(?:transfer|transport|escort|wheelchair|pump|sensor|implant|metal|fasting|sedation|report|result)\w*\b", re.I)
_STAFF = re.compile(r"\b(?:team|staff|nurse|clinic|service|department|scheduler|radiology|imaging)\b", re.I)


def scoped_scheduling_source(fact, documents):
    """专用关系不能被旧的仅按文档键匹配入口再次捡回，包括已清空的旧副本。"""
    source = (documents or {}).get(fact.get("source_key"), {})
    return any(isinstance(link, dict) and link.get("relation") == RELATION
               for links in (source.get("links") or [], fact.get("source_links") or []) for link in links)


def scheduling_scope_documents(documents):
    """历史引用只供本模块使用，不能恢复成通用当前来源或医疗事实。"""
    result = dict(documents or {})
    for document in (documents or {}).values():
        for key, reference in document.get("scheduling_reference_documents", {}).items():
            result.setdefault(key, reference)
    return result


def scheduling_identity_facts(documents, as_of):
    """已核旧申请/预约仅作准确关系与阶段证据，不加入当前医疗事实。"""
    values, blocked = {}, set()
    for key, document in scheduling_scope_documents(documents).items():
        for fact in document.get("scheduling_identity_facts") or []:
            if (not isinstance(fact, dict) or fact.get("source_key") != key
                    or fact.get("fact_type") not in {"order", "appointment"}
                    or not fact.get("fact_id") or not _verified(fact, {key: document}, as_of)):
                continue
            identifier = fact["fact_id"]
            if identifier in values and values[identifier] != fact:
                values.pop(identifier, None)
                blocked.add(identifier)
            elif identifier not in blocked:
                values[identifier] = fact
    return list(values.values())


def missing_scheduling_references(documents):
    available = scheduling_scope_documents(documents)
    targets = {link.get("recordKey") for document in documents.values()
               for link in document.get("links") or [] if link.get("relation") == RELATION}
    wanted = set(targets)
    for document in documents.values():
        if (document.get("kind") == "appointment" and any(link.get("relation") in {"based-on-order", "fulfills-order"}
                and link.get("recordKey") in targets for link in document.get("links") or [])):
            wanted.update(alias.get("key") for alias in document.get("record_aliases", []))
    return wanted - set(available) - {None}


def published_scheduling_references(view, publications):
    """旧显示仅从当时确有成功发布事实的原版本取引用，绝不读待审原文。"""
    wanted = missing_scheduling_references(view.get("source_documents") or {})
    result = {}
    for publication in reversed(publications):
        prior = publication.get("view") or {}
        if (publication.get("revision", 0) >= view.get("version", 0)
                or not _not_after(prior.get("as_of"), view.get("as_of"))):
            continue
        documents = prior.get("source_documents") or {}
        for track in prior.get("tracks", []):
            for activity in track.get("activities", []):
                for fact in activity.get("facts", []):
                    key = fact.get("source_key")
                    if key in wanted and key not in result and _verified(fact, documents, view.get("as_of")):
                        result[key] = deepcopy(documents[key])
        if wanted <= set(result):
            break
    return result


def retain_scheduling_references(documents, references, as_of):
    """保留曾有成功事实的准确原版本；调用者负责提供已确认的引用来源。"""
    available = {**references, **documents}
    available.update({key: value for key, value in scheduling_scope_documents(references).items()
                      if key not in available})
    for document in documents.values():
        links = [link for link in document.get("links") or []
                 if isinstance(link, dict) and link.get("relation") == RELATION]
        archive = {}
        for link in links:
            target = _target_source(link, available, as_of)
            if not target:
                continue
            if link["recordKey"] not in documents:
                archive[link["recordKey"]] = deepcopy(target)
            for key, candidate in available.items():
                if (key in documents or candidate.get("recordType") != "HospitalArrangement"
                        or candidate.get("kind") != "appointment"
                        or candidate.get("source_identity", [])[:2] != target.get("source_identity", [])[:2]
                        or not any(relation.get("relation") == "based-on-order"
                                   and relation.get("recordKey") == link["recordKey"]
                                   and (not relation.get("revisionId") or relation["revisionId"] == link["revisionId"])
                                   for relation in candidate.get("links") or [])):
                    continue
                # 准确已核的旧预约事实也可证明当时确已排期；只留在关系专用引用。
                verified_identity = any(fact.get("fact_type") == "appointment"
                    and fact.get("explicit_id") == candidate.get("arrangementId")
                    for fact in scheduling_identity_facts({key: candidate}, as_of))
                if verified_identity or any(current.get("source_identity") == candidate.get("source_identity")
                       and current.get("arrangementId") == candidate.get("arrangementId")
                       and any(alias.get("key") == key
                               and alias.get("source_revision") == candidate.get("source_revision")
                               and alias.get("source_identity") == candidate.get("source_identity")
                               and alias.get("arrangementId") == candidate.get("arrangementId")
                               for alias in current.get("record_aliases", [])) for current in documents.values()):
                    archive[key] = deepcopy(candidate)
        if archive:
            document["scheduling_reference_documents"] = archive
    return documents


def _normal(value):
    value = re.sub(r"\bmagnetic resonance(?: imaging)?\b", "mri", str(value or ""), flags=re.I)
    value = re.sub(r"\bcomputed tomography\b", "ct", value, flags=re.I)
    value = re.sub(r"\b(?:ultrasonography|sonography)\b", "ultrasound", value, flags=re.I)
    value = re.sub(r"\bx[ -]?ray\b", "xray", value, flags=re.I)
    value = re.sub(r"\bthe patient\b", "you", value, flags=re.I)
    value = re.sub(r"\byou does\b", "you do", value, flags=re.I)
    value = re.sub(r"^[A-Za-z][A-Za-z -]{1,45}:\s*", "", value.strip())
    return " ".join(re.findall(r"[a-z0-9]+", value.casefold()))


def _sentences(value):
    return [part.strip() for part in re.findall(r"[^.!?\n]+[.!?]?", str(value or "")) if part.strip()]


def _episode(fact, document):
    values = {value for value in (fact.get("episode_id"), document.get("conditionEpisodeId"),
                                  document.get("episodeId")) if value}
    return (next(iter(values)) if len(values) == 1 else None), len(values) > 1


def _visible(fact, documents, as_of):
    source = documents.get(fact.get("source_key"), {})
    return bool(_verified(fact, documents, as_of) and fact.get("status") not in _TERMINAL
                and (fact.get("instruction_scope") or {}).get("context_basis") != "unresolved"
                and _not_after(fact.get("clinical_time"), as_of)
                and _not_after(source.get("clinical_time"), as_of))


def _named(text, target):
    content = " " + _normal(text) + " "
    name = _normal(target.get("activity_name"))
    # 已有明确订单身份，常见检查的方法短称可以作为原句对象；不靠共同部位认检查。
    methods = set(re.findall(r"\b(?:mri|ct|xray|ultrasound|biopsy|ecg|eeg|pcr)\b", name))
    if methods:
        return any(" " + method + " " in content for method in methods)
    words = [word for word in name.split() if word not in {"the", "your", "requested", "ordered", "test", "scan", "appointment"}]
    return bool(words and " " + " ".join(words) + " " in content)


def _kinds(text, target):
    if _OTHER_STAGE.search(text):
        return set()
    kinds = set()
    schedule = _SCHEDULE.search(text)
    subject = re.split(r"[.;!?]|,\s+and\s+", text[:schedule.start()], flags=re.I)[-1] if schedule else ""
    if schedule and _STAFF.search(subject) and not re.search(r"\b(?:patient|you)\b", subject, re.I) and _named(text, target):
        kinds.add("schedule")
    if _NOTIFY.search(text) and re.search(r"\b(?:appointment|booking|date|time|scan)\b", text, re.I):
        kinds.add("notify")
    if _NO_SELF.search(text):
        kinds.add("no_self")
    if _ASK.search(text) and re.search(r"\b(?:arrangement|appointment|booking|waiting)\b", text, re.I):
        kinds.add("ask")
    if _UNSET.search(text):
        kinds.add("unset")
    return kinds


def _evidence(fact, document, paragraph):
    """短事实只接受单句证据；整段原句事实仍可分别消费其有据子句。"""
    own = str(fact.get("text") or "").strip()
    normal = _normal(own)
    if not normal:
        return None
    quotes = []
    for quote in fact.get("evidence_quotes") or []:
        if (not isinstance(quote, str) or not quote or quote not in paragraph
                or str(document.get("content") or "").count(quote) != 1):
            continue
        exact = _normal(quote)
        if normal == exact or len(_sentences(quote)) == 1:
            quotes.append(quote)
    return min(quotes, key=len) if quotes else None


def _fact_kinds(fact, target):
    """事实可忠实转述原句，来源子句仍是最终展示和证据，不以逐字改写为前提。"""
    own = str(fact.get("text") or "")
    result = _kinds(own, target)
    if _OTHER_STAGE.search(own):
        return set()
    passive_staff = re.search(r"\b(?:arrang|book|schedul|organis|organiz)\w*\b.{0,30}\bby\b.{0,70}"
                             r"\b(?:team|staff|nurse|clinic|service|department|scheduler|radiology|imaging)\b", own, re.I)
    if (_named(own, target) and passive_staff
            and not re.search(r"\b(?:not|never)\b", own, re.I)):
        result.add("schedule")
    if (_STAFF.search(own) and re.search(r"\b(?:patient|you)\b", own, re.I)
            and re.search(r"\b(?:tell|told|inform|notif|communicat)\w*\b|provid\w*.{0,50}\bdetails\b", own, re.I)):
        result.add("notify")
    if (re.search(r"\b(?:not|no)\b", own, re.I) and re.search(r"\b(?:book|arrang|schedul)\w*\b", own, re.I)
            and re.search(r"\b(?:patient|you|self|independent)\b", own, re.I)):
        result.add("no_self")
    if (_STAFF.search(own) and re.search(r"\b(?:ask|question|quer|clarif)\w*\b", own, re.I)):
        result.add("ask")
    return result


def _supported_parts(fact, document, paragraph, target):
    quote = _evidence(fact, document, paragraph)
    if not quote:
        return []
    own_kinds = _fact_kinds(fact, target)
    exact = fact.get("responsibility_text")
    if isinstance(exact, str) and exact and exact in quote:
        # responsibility_text 已是来源精确子句，允许原子事实忠实转述。
        supported = _kinds(exact, target)
        if supported and supported.issubset(own_kinds):
            return [(exact, supported, quote)]
    clauses = [clause.strip().rstrip(",") for sentence in _sentences(quote)
               for clause in re.split(r",?\s+and\s+(?=(?:the\s+)?(?:ward|staff|nurse|patient|team|you)\b)", sentence, flags=re.I)]
    result = []
    for clause in clauses:
        kinds = _kinds(clause, target)
        if kinds and kinds.issubset(own_kinds):
            result.append((clause, kinds, quote))
    return result


def _patient_copy(text):
    text = re.sub(r"\bThe patient does\b", "You do", text)
    text = re.sub(r"\bthe patient does\b", "you do", text)
    text = re.sub(r"\bThe patient\b", "You", text)
    text = re.sub(r"\bthe patient\b", "you", text)
    text = re.sub(r"\byou has\b", "you have", text)
    text = re.sub(r"\bYou has\b", "You have", text)
    text = patient_text(text)
    return text[:1].upper() + text[1:]


def _target_source(link, documents, as_of):
    """准确绑定原申请版本，不把当时申请状态当成今天的状态。"""
    key, revision = link.get("recordKey"), link.get("revisionId")
    identity = [link.get(name) for name in ("targetSystemId", "targetSourcePatientId", "targetRecordId")]
    source = documents.get(key, {})
    identifier, quote = link.get("targetArrangementId"), link.get("targetText")
    if (not key or not revision or not all(identity) or not identifier or not quote
            or source.get("source_revision") != revision or source.get("source_identity") != identity
            or source.get("arrangementId") != identifier
            or source.get("recordType") != "HospitalArrangement"
            or source.get("kind") not in {"diagnostic_order", "test_order"}
            or source.get("operation") in {"retract", "cancel", "stop"}
            or not _not_after(source.get("authored_at"), as_of)
            or not _not_after(source.get("clinical_time"), as_of)
            or str(source.get("content") or "").count(quote) != 1):
        return None
    return source


def _target(link, activity, rows, documents, as_of):
    source = _target_source(link, documents, as_of)
    if (not source or source.get("scheduledStart") or source.get("scheduledEnd")
            or source.get("status") not in {"requested", "ordered", "planned"}):
        return None
    key, revision = link["recordKey"], link["revisionId"]
    identity, identifier, quote = source["source_identity"], link["targetArrangementId"], link["targetText"]
    targets = [(owner, fact) for owner, fact in rows if fact.get("source_key") == key
               and fact.get("source_revision") == revision and fact.get("source_identity") == identity
               and fact.get("fact_type") == "order" and fact.get("explicit_id") == identifier
               and _visible(fact, documents, as_of)
               and any(q and q in quote and len(_sentences(q)) == 1 and _named(q, fact)
                       for q in fact.get("evidence_quotes") or [])]
    if len(targets) != 1 or targets[0][0].get("id") != activity.get("id"):
        return None
    owner, fact = targets[0]
    own_episode, conflict = _episode(fact, source)
    if conflict:
        return None
    if not own_episode:
        # 正式订单可缺病程编号；只能沿其明确同一安排关系和相同订单原句
        # 使用外科申请的病程，不能从同卡任意context或共同检查名借编号。
        linked = {relation.get("recordKey") for relation in source.get("links") or []
                  if isinstance(relation, dict) and relation.get("relation") == "corroborates-same-arrangement"}
        supports = [other for other in owner.get("facts", [])
                    if other.get("source_key") in linked and other.get("fact_type") == "order"
                    and _visible(other, documents, as_of) and _named(quote, other)
                    and (not other.get("explicit_id") or other["explicit_id"] == identifier)
                    and any(q and q in quote and len(_sentences(q)) == 1
                            and q in str(documents.get(other.get("source_key"), {}).get("content") or "")
                            for q in other.get("evidence_quotes") or [])]
        if any(_episode(other, documents.get(other.get("source_key"), {}))[1] for other in supports):
            return None
        episodes = {_episode(other, documents.get(other.get("source_key"), {}))[0] for other in supports} - {None}
        if len(episodes) != 1:
            return None
        own_episode = episodes.pop()
    return fact, own_episode


def _historical_target(link, rows, documents, as_of):
    """只沿准确原版和当前明确前驱链认同一申请，不能用新正文冒充旧原句。"""
    original = _target_source(link, documents, as_of)
    if not original:
        return None
    matches = []
    # 回看旧申请时，末态current facts可能只保留尚未到达的fulfilled修订。
    # 原申请仍可作身份锚；它没有生成旧任务或改写当前状态的权力。
    candidates = [fact for _, fact in rows]
    if not any(fact.get("fact_type") == "order" and fact.get("explicit_id") == link["targetArrangementId"]
               and fact.get("source_identity") == original["source_identity"] for fact in candidates):
        candidates += [fact for fact in scheduling_identity_facts(documents, as_of)
                       if fact.get("fact_type") == "order"]
    for fact in candidates:
        current = documents.get(fact.get("source_key"), {})
        if (fact.get("fact_type") != "order" or fact.get("explicit_id") != link["targetArrangementId"]
                or fact.get("source_identity") != original["source_identity"]
                or current.get("arrangementId") != link["targetArrangementId"]
                or not _named(link["targetText"], fact)
                or not _verified(fact, documents, as_of)
                or not _not_after(fact.get("clinical_time"), as_of)):
            continue
        direct = fact.get("source_key") == link["recordKey"] and fact.get("source_revision") == link["revisionId"]
        aliases = [alias for alias in current.get("record_aliases", [])
                   if alias.get("key") == link["recordKey"] and alias.get("source_revision") == link["revisionId"]
                   and alias.get("source_identity") == original["source_identity"]
                   and alias.get("arrangementId") == link["targetArrangementId"]]
        if not direct and len(aliases) != 1:
            continue
        if not any(q and q in str(current.get("content") or "") for q in fact.get("evidence_quotes") or []):
            continue
        episode, conflict = _episode(fact, current)
        if conflict:
            continue
        if not episode:
            linked = {relation.get("recordKey") for relation in original.get("links") or []
                      if relation.get("relation") == "corroborates-same-arrangement"}
            supports = [other for _, other in rows if other.get("source_key") in linked
                        and other.get("fact_type") == "order" and _visible(other, documents, as_of)
                        and _named(link["targetText"], other)
                        and any(q and q in link["targetText"]
                                and q in str(documents.get(other.get("source_key"), {}).get("content") or "")
                                for q in other.get("evidence_quotes") or [])]
            values = [_episode(other, documents.get(other["source_key"], {})) for other in supports]
            episodes = {value for value, _ in values if value}
            if any(conflict for _, conflict in values) or len(episodes) != 1:
                continue
            episode = episodes.pop()
        matches.append((fact, episode))
    return matches[0] if len(matches) == 1 else None


def scheduling_fact_bindings(activities, documents, as_of):
    """逐事实返回排期段和原申请；不推断排期、通知或执行已经发生。"""
    owners = list(activities.values()) if isinstance(activities, dict) else list(activities)
    rows = [(owner, fact) for owner in owners for fact in owner.get("facts", [])]
    counts = {}
    for _, fact in rows:
        counts[fact.get("fact_id")] = counts.get(fact.get("fact_id"), 0) + 1
    rows = [(owner, fact) for owner, fact in rows if fact.get("fact_id") and counts[fact["fact_id"]] == 1]
    for key, document in documents.items():
        content = str(document.get("content") or "")
        for link in document.get("links") or []:
            if not isinstance(link, dict) or link.get("relation") != RELATION:
                continue
            target = _historical_target(link, rows, documents, as_of)
            paragraph = link.get("ownQuote")
            if (not target or not isinstance(paragraph, str) or not paragraph
                    or content.count(paragraph) != 1 or "\n" in paragraph or "\r" in paragraph
                    or _OTHER_STAGE.search(paragraph) or len(_SCHEDULE.findall(paragraph)) != 1
                    or not any(part.strip() == paragraph.strip() for part in content.splitlines())):
                continue
            parent, episode = target
            target_tokens = {(relation.get("recordKey"), relation.get("revisionId"), relation.get("targetArrangementId"))
                             for relation in document.get("links") or [] if relation.get("relation") == RELATION
                             and relation.get("ownQuote") == paragraph}
            if len(target_tokens) != 1 or not _named(paragraph, parent):
                continue
            for owner, fact in rows:
                own_episode, conflict = _episode(fact, document)
                if (fact.get("source_key") != key or fact.get("fact_type") not in {"work_plan", "instruction"}
                        or conflict or own_episode != episode or not _visible(fact, documents, as_of)):
                    continue
                parts = _supported_parts(fact, document, paragraph, parent)
                # 责任摘要可只取尾句；患者指令必须保留唯一原句的有限条件。
                scoped_parts = []
                for piece, kinds, evidence in parts:
                    if kinds & {"ask", "no_self"}:
                        complete = [sentence for sentence in _sentences(paragraph)
                                    if piece in sentence and kinds == _kinds(sentence, parent)
                                    and not re.search(r"\b(?:and|or)\b", sentence, re.I)
                                    and len(_ASK.findall(sentence)) + len(_NO_SELF.findall(sentence)) == 1
                                    and ("ask" not in kinds or len(re.findall(r"\bask\b", sentence, re.I)) == 1)]
                        if len(complete) != 1:
                            scoped_parts = []
                            break
                        piece = complete[0]
                    scoped_parts.append((piece, kinds, evidence))
                parts = scoped_parts
                own = str(fact.get("text") or "")
                # 混入段落外的行动时不整体结束，也不把共享长引文借给短事实。
                unsafe = re.search(r"\b(?:take|inject|start|stop|continue|monitor|check|remove|insert|eat|drink|transfer|transport|fast|wear|bring)\b", own, re.I)
                methods = set(re.findall(r"\b(?:mri|ct|xray|ultrasound|biopsy|ecg|eeg|pcr)\b", _normal(own)))
                source_methods = set(re.findall(r"\b(?:mri|ct|xray|ultrasound|biopsy|ecg|eeg|pcr)\b", _normal(paragraph)))
                sides = set(re.findall(r"\b(?:left|right|bilateral)\b", own, re.I))
                recorded_sides = set(re.findall(r"\b(?:left|right|bilateral)\b", paragraph + " " + link["targetText"], re.I))
                if (not parts or unsafe or ":" in own or ";" in own or methods - source_methods
                        or {side.casefold() for side in sides} - {side.casefold() for side in recorded_sides}
                        or re.search(r"\b(?:if|unless)\b", own, re.I) and not re.search(r"\b(?:if|unless)\b", paragraph, re.I)
                        or any(not _fact_kinds({**fact, "text": sentence}, parent) for sentence in _sentences(own))):
                    continue
                yield {"activity": owner, "fact": fact, "target": parent, "episode": episode,
                       "link": link, "parts": parts}


def resolve_scheduling_responsibility(item, activity, activities, source_documents, as_of):
    """为当前未排期申请返回逐句有据的职责；资料不足或责任冲突时返回None。"""
    documents = source_documents or {}
    if (activity.get("status") not in {"ordered", "planned", "requested"}
            or any(item.get(key) or activity.get(key) for key in ("scheduled_start", "scheduled_end", "planned_start", "planned_end"))
            or any(fact.get("fact_type") in {"result", "procedure"} and fact.get("status") in {"final", "performed", "completed"}
                   for fact in activity.get("facts", []))):
        return None
    owners = list(activities.values()) if isinstance(activities, dict) else list(activities)
    rows = [(owner, fact) for owner in owners for fact in owner.get("facts", [])]
    counts = {}
    for _owner, fact in rows:
        counts[fact.get("fact_id")] = counts.get(fact.get("fact_id"), 0) + 1
    rows = [(owner, fact) for owner, fact in rows if fact.get("fact_id") and counts[fact["fact_id"]] == 1]
    bundles = []
    for key, document in documents.items():
        content = document.get("content")
        if not isinstance(content, str):
            continue
        # 只有已发布来源元数据里的准确关系有效，绝不借事实中的旧副本。
        links = [link for link in document.get("links") or [] if isinstance(link, dict) and link.get("relation") == RELATION]
        for link in links:
            target = _target(link, activity, rows, documents, as_of)
            paragraph = link.get("ownQuote")
            if (not target or not isinstance(paragraph, str) or not paragraph
                    or content.count(paragraph) != 1 or "\n" in paragraph or "\r" in paragraph
                    or _OTHER_STAGE.search(paragraph) or len(_SCHEDULE.findall(paragraph)) != 1):
                continue
            target_fact, episode = target
            # ownQuote必须是一个单独段落，不能把相邻的其它医嘱顺手带入。
            if not any(part.strip() == paragraph.strip() for part in content.splitlines()):
                continue
            supported = []
            for owner, fact in rows:
                if fact.get("source_key") != key or fact.get("fact_type") not in {"work_plan", "instruction", "communication", "context", "order"}:
                    continue
                fact_episode, conflict = _episode(fact, document)
                scope = owner.get("instruction_applicability", {}).get(fact["fact_id"], {})
                if (conflict or fact_episode != episode or not _visible(fact, documents, as_of)
                        or scope.get("state") in {"ended", "upcoming"}
                        or (fact.get("instruction_scope") or {}).get("starts_at")
                        and not _not_after(fact["instruction_scope"]["starts_at"], as_of)):
                    continue
                parts = _supported_parts(fact, document, paragraph, target_fact)
                if (not parts or fact.get("status") == "conditional"
                        and any(kind - {"ask", "no_self", "unset"} for _piece, kind, _quote in parts)):
                    continue
                supported.extend((owner, fact, quote, [(piece, kind)]) for piece, kind, quote in parts if kind != {"unset"})
            if not any("schedule" in kind for _owner, _fact, _quote, pieces in supported for _piece, kind in pieces):
                continue
            selected = [(owner, fact, quote, piece, kind) for owner, fact, quote, pieces in supported for piece, kind in pieces]
            # 同一个长事实与它的原子事实可同时存在；只去重相同文字，不补全未提取的句子。
            texts = list(dict.fromkeys(piece for _owner, _fact, _quote, piece, _kind in selected))
            texts = [text for text in texts if not any(text != other and " " + _normal(text) + " " in " " + _normal(other) + " " for other in texts)]
            texts.sort(key=lambda text: paragraph.find(text) if text in paragraph else min(paragraph.find(quote) for _owner, _fact, quote, piece, _kind in selected if piece == text))
            signature = tuple(sorted(_normal(text) for text in texts))
            bundles.append((signature, texts, selected))
    if not bundles or len({signature for signature, _texts, _selected in bundles}) != 1:
        return None
    texts = bundles[0][1]
    selected = [row for _signature, _texts, rows in bundles for row in rows]
    evidence = list({(fact["fact_id"], quote): {"activity_id": owner["id"], "fact_id": fact["fact_id"],
                    "source_key": fact["source_key"], "source_revision": fact["source_revision"],
                    "source_identity": list(fact["source_identity"]), "evidence_quote": quote}
                     for owner, fact, quote, _piece, _kind in selected}.values())
    return {"responsible_party": "care_team", "responsibility_text": " ".join(_patient_copy(text if text.endswith((".", "!", "?")) else text + ".") for text in texts),
            "responsibility_activity_id": next(owner["id"] for owner, _fact, _quote, _piece, kinds in selected if "schedule" in kinds),
            "responsibility_activity_ids": list(dict.fromkeys(row["activity_id"] for row in evidence)),
            "responsibility_fact_ids": list(dict.fromkeys(row["fact_id"] for row in evidence)),
            "source_keys": list(dict.fromkeys(row["source_key"] for row in evidence)),
            "responsibility_evidence": evidence, "responsibility_version": VERSION}
