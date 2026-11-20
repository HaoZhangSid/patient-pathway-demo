"""逐条核对有限说明的执行证据；不改医嘱、事实或原始来源。

先证明唯一计划，再核对动作或明确的阶段终点。只处理可验证的简单
动作句式；未知句式保留原适用性，不用整份来源的完成状态替代。
"""
from copy import deepcopy
from hashlib import sha256
from datetime import date
import re

from .temporal_instructions import unique_instant, local_day, FINNISH, MONTHS
from .arrangement_resolution import confirmed_contact_completion, is_actual_contact, quoted_contact_window as _quoted_contact_window
from .scheduling_responsibility import (scheduling_fact_bindings, scheduling_scope_documents, scheduling_identity_facts,
                                      _named as _names_investigation, _patient_copy as _scheduling_patient_copy)


VERSION = "instruction-completion-1.4"
_ACTUAL = {"performed", "completed", "final", "confirmed"}
_INVALID = {"cancelled", "stopped", "refuted", "entered-in-error"}
_LINKS = {"fulfills-order", "fulfills-device-plan", "performance-of", "implements-order"}
_FUTURE = re.compile(r"\b(?:will|would|should|must|planned|awaiting|not yet|not performed|not completed)\b", re.I)
_NEGATIVE = re.compile(r"\b(?:no|not|never|without|if|unless)\b", re.I)
_STOP = set("the a an its their this that these those new manual established usual for of in on at to and or by from with is was were be been are has had have it your you before after entering entry".split())


def _words(value):
    return set(re.findall(r"[a-z0-9]+", str(value or "").casefold()))


def _details(fact):
    return {re.sub(r"[^a-z]", "", row.get("name", "").casefold()): row.get("value")
            for row in fact.get("details", [])}


def _same_context(first, second):
    a, b = first.get("source_identity") or [], second.get("source_identity") or []
    return (len(a) >= 2 and len(b) >= 2 and a[:2] == b[:2]
            and not any(first.get(k) and second.get(k) and first[k] != second[k]
                        for k in ("encounter_id", "episode_id")))


def _not_future(value, as_of):
    if not value or not as_of:
        return False
    first, second = unique_instant(value), unique_instant(as_of)
    if first and second:
        return first <= second
    day, today = local_day(value), local_day(as_of)
    return bool(day and today and day <= today)


def _verified(fact, documents, as_of):
    source = (documents or {}).get(fact.get("source_key"), {})
    if (not source or source.get("operation") in {"retract", "cancel", "stop"}
            or fact.get("is_negated") or fact.get("is_historical")
            or fact.get("status") in _INVALID
            or source.get("source_revision") != fact.get("source_revision")
            or source.get("source_identity") != fact.get("source_identity")
            or not _not_future(fact.get("authored_at"), as_of)
            or fact.get("received_at") and not _not_future(fact["received_at"], as_of)):
        return False
    if any(fact.get(field) and not _not_future(fact[field], as_of)
           for field in ("occurred_at", "performed_start", "performed_end")):
        return False
    return True


def _links(fact, documents):
    return [*fact.get("source_links", []), *(documents or {}).get(fact.get("source_key"), {}).get("links", [])]


def _source_quote(fact, documents):
    source = documents.get(fact.get("source_key"), {})
    fields = [str(source.get(k) or "") for k in ("content", "preparation")]
    if fact.get("text") and any(fact["text"] in field for field in fields):
        return fact["text"]
    quotes = [q for q in fact.get("evidence_quotes", []) if q and any(q in field for field in fields)]
    # A broad supporting document is not the scope of one extracted sentence.
    quotes = [q for q in quotes if len(q) <= max(200, len(fact.get("text", "")) * 2)]
    return quotes[0] if len(quotes) == 1 else None


def _plan(fact, quote, pool, documents, as_of):
    reference = (fact.get("instruction_scope") or {}).get("reference_id")
    candidates = {}
    for parent in pool:
        if (parent.get("fact_type") not in {"order", "appointment"}
                or not _same_context(fact, parent) or not _verified(parent, documents, as_of)):
            continue
        source = documents[parent["source_key"]]
        values = _details(parent)
        identifier = source.get("arrangementId") or values.get("arrangementid") or parent.get("explicit_id")
        if not identifier or reference and reference != identifier:
            continue
        fields = [str(source.get(k) or "") for k in ("content", "preparation")]
        # An unrelated paragraph in a multi-order document cannot lend an
        # instruction to this order. Require the parent's own source evidence
        # or its explicitly recorded preparation field.
        sections = [q for q in parent.get("evidence_quotes", []) if q and any(q in field for field in fields)]
        preparation = source.get("preparation")
        if preparation and preparation == values.get("preparation"):
            sections.append(preparation)
        if not any(quote in section for section in sections):
            continue
        if parent.get("source_key") != fact.get("source_key") and not any(
                link.get("relation") == "corroborates-same-arrangement"
                and link.get("recordKey") == fact.get("source_key")
                and (not link.get("revisionId") or link["revisionId"] == fact.get("source_revision"))
                for link in _links(parent, documents)):
            continue
        token = (tuple(parent["source_identity"]), parent["source_revision"], identifier)
        candidates[token] = parent
    return next(iter(candidates.values())) if len(candidates) == 1 else None


def _plan_aliases(parent, activities, documents, as_of):
    """旧版本只提供记录身份，不把过去的事实重新当成当前证据。"""
    source = documents[parent["source_key"]]
    identifier = source.get("arrangementId") or parent.get("explicit_id")
    candidates = list(source.get("record_aliases", []))
    for activity in activities:
        if not any(f.get("fact_id") == parent.get("fact_id") for f in activity.get("facts", [])):
            continue
        for entry in activity.get("history", []):
            if not _not_future(entry.get("as_of"), as_of):
                continue
            for old in entry.get("activity", {}).get("facts", []):
                if (old.get("fact_type") == parent.get("fact_type")
                        and old.get("source_identity") == parent.get("source_identity")
                        and (old.get("explicit_id") or _details(old).get("arrangementid")) == identifier
                        and _not_future(old.get("authored_at"), parent.get("authored_at"))):
                    candidates.append({"key": old.get("source_key"), "source_revision": old.get("source_revision"),
                                       "source_identity": old.get("source_identity"), "arrangementId": identifier})
    return [a for a in candidates if a.get("key") and a.get("source_revision")
            and a.get("source_identity") == parent.get("source_identity")
            and identifier and a.get("arrangementId") == identifier]


def _executions(fact, parent, pool, documents, as_of, aliases):
    source = documents[parent["source_key"]]
    result = []
    for actual in pool:
        if (actual.get("fact_type") not in {"procedure", "outcome", "measurement", "administration", "care_transition"}
                or actual.get("status") not in _ACTUAL
                or not _same_context(fact, actual) or not _same_context(parent, actual)
                or not _verified(actual, documents, as_of)
                or not _not_future(fact.get("authored_at"), actual.get("authored_at"))):
            continue
        links = [l for l in _links(actual, documents) if l.get("relation") in _LINKS]
        direct = any(link.get("recordKey") == parent["source_key"]
                     and (not link.get("revisionId") or link["revisionId"] == parent.get("source_revision"))
                     for link in links)
        # A later status notice may point back to the already published actual
        # record. This is an exact source-and-quote relationship, not an alias
        # guessed from the source key or latest version of a record.
        completion_quote = source.get("completionQuote")
        completion_record = (parent.get("status") in {"completed", "performed"}
                   and source.get("completionSourceId") == actual.get("source_key") and completion_quote
                   and completion_quote in documents[actual["source_key"]].get("content", ""))
        legacy = completion_record and any(
            l.get("recordKey") == a["key"]
            and (not l.get("revisionId") or l["revisionId"] == a["source_revision"])
            for l in links for a in aliases)
        if not direct and not legacy and not (completion_record and not links):
            continue
        content = documents[actual["source_key"]].get("content", "")
        quotes = [q for q in actual.get("evidence_quotes", []) if q and q in content
                  and not _FUTURE.search(q) and not _NEGATIVE.search(q)]
        if not direct and not legacy:
            quotes = [q for q in quotes if q in completion_quote]
        if not quotes or _FUTURE.search(actual.get("text", "")) or re.match(r"\s*(?:no|not)\b", actual.get("text", ""), re.I):
            continue
        result.extend((actual, q) for q in quotes)
    return result


def _noun_words(value):
    words = _words(value) - _STOP
    return {w[:-1] if w.endswith("s") and len(w) > 4 else w for w in words}


def _object_matches(object_text, actual, evidence, plan_text="", context=""):
    wanted = _noun_words(object_text)
    known = _noun_words(evidence)
    if wanted and wanted <= known:
        return True
    # 同一计划的“sensor session”可在执行句中省略sensor修饰；
    # 其余具体名称及session本身仍须在动作的主语内。
    if (re.search(r"\bsensor session\b", object_text, re.I) and "session" in known
            and len(wanted - {"sensor"}) > 1 and wanted - {"sensor"} == known):
        return True
    # A bare noun can refer back to the sole explicitly named object in this
    # plan ("the pump" after "the manual insulin pump"). Do not borrow a
    # clinical object from an extractor title, or discard a conflicting type.
    words = [w for w in re.findall(r"[a-z0-9]+", object_text.casefold()) if w not in _STOP]
    if not words or re.search(r"\b(?:and|or)\b|,", object_text, re.I):
        return False
    head = words[-1]
    # 如果实际原文出现另一种同名设备，不能把裸称强行接回计划。
    modifiers = re.findall(r"\b(?:the|a|an)\s+((?:[a-z-]+\s+){1,3}" + re.escape(head)
                          + r")\s+(?:must|should|will|is|was|were|remains|remained)\b", context, re.I)
    if any(_noun_words(name) != wanted for name in modifiers):
        return False
    if not re.search(r"\b(?:the|its|their)\s+" + re.escape(head) + r"\b", evidence, re.I):
        return False
    names = {frozenset(_noun_words(m)) for m in re.findall(
        r"\b(?:the|a|an)\s+((?:[a-z-]+\s+){0,3}" + re.escape(head)
        + r")\s+(?:must|should|will|is|was|remains|remained)\b", plan_text, re.I)}
    qualified = {name for name in names if name != frozenset({head})}
    return len(qualified) == 1 and next(iter(qualified)) == wanted


def _select(executions, pattern, object_text="", *, fact_types=None, plan_text=""):
    result = []
    for actual, evidence in executions:
        if fact_types and actual.get("fact_type") not in fact_types:
            continue
        # 一条引用也可能同时叙述两个不同动作。只在动作自己的分句匹配对象。
        clauses = re.split(r"[.;]|\b(?:while|whereas|but)\b|\s+and\s+(?=(?:the|a|an)\s)", evidence, flags=re.I)
        for clause in clauses:
            action = re.search(pattern, clause, re.I)
            if not action:
                continue
            if not object_text:
                result.append((actual, evidence))
                break
            before, after = clause[:action.start()], clause[action.end():]
            passive = re.search(r"\b(?:was|were|is|are|been)\s*$", before, re.I)
            outside = bool(re.search(r"outside", action.group(), re.I))
            # 仅接受简单被动句、场所状态句，或明确的主动动作宾语。
            # 无助动词的省略被动句只接受确切对象＋过去分词＋时间／地点。
            bare_passive = (re.match(r"\s*(?:before|after|at|from|during|$)\b", after, re.I)
                            and _noun_words(before) == _noun_words(object_text))
            nouns = ([before[:passive.start()]] if passive else [before] if outside or bare_passive else [after])
            context = " ".join(q for f, q in executions if f.get("source_key") == actual.get("source_key"))
            if any(not re.search(r"\b(?:checked|connected|stayed|said|reported|removed|stopped|inserted|when|while|who|which|accompanied)\b", noun, re.I)
                   and _object_matches(object_text, actual, noun, plan_text, context) for noun in nouns):
                result.append((actual, evidence))
                break
    return result


def _event_end(executions, place="", parent=None, documents=None):
    # A device removal or safety questionnaire is not the diagnostic procedure.
    targets = {l.get("recordKey") for l in _links(parent or {}, documents or {}) if l.get("relation") == "supports-booking"}
    if len(targets) > 1:
        return []
    anchors = _words(place) - {"the", "room", "unit", "procedure", "scan", "scanning"}
    matches = [(f, q) for f, q in executions if f.get("fact_type") == "procedure"
               and f.get("activity_type") == "test"
               and re.search(r"\b(?:performed|ran|completed)\b", q, re.I)
               and (anchors <= _words(q) if anchors else bool(targets))]
    # Two performed investigations do not prove which stage one generic
    # "before entry" instruction belonged to.
    return matches if len({f["fact_id"] for f, _ in matches}) == 1 else []


def _phase_is_unique(actual, phase, pool, documents):
    identifiers = set()
    for parent in pool:
        if parent.get("fact_type") not in {"order", "appointment"} or not _same_context(parent, actual):
            continue
        source = documents.get(parent.get("source_key"), {})
        if not re.search(r"\b" + re.escape(phase) + r"\b", str(source.get("content") or "") + " " + str(source.get("preparation") or ""), re.I):
            continue
        if (any(l.get("relation") in _LINKS and l.get("recordKey") == parent.get("source_key")
                for l in _links(actual, documents))
                or source.get("completionSourceId") == actual.get("source_key")):
            identifiers.add(parent.get("explicit_id") or source.get("arrangementId") or parent.get("source_key"))
    return len(identifiers) == 1


def _check_object(instruction_text, instruction_quote):
    """只从这条原句确认测量对象，不借标题或同计划的其它测量。"""
    explicit = re.search(r"\bcheck\s+(?P<object>[^.;]+?)\s+again\b", instruction_text, re.I)
    if (explicit and _words(explicit["object"]) not in ({"it"}, {"them"}, {"this"}, {"that"})
            and explicit["object"].casefold() in instruction_quote.casefold()):
        return explicit["object"]
    # 省略对象的“check again”只能回指同句明确写出的 measured X；
    # 不能从设备计划的另一段或执行记录倒推原来要测什么。
    antecedent = re.search(r"\buse measured\s+(?P<object>[^.;]+?)\s+(?:for|throughout)\b[^.;]*;\s*check again\b",
                           instruction_quote, re.I)
    return antecedent["object"] if antecedent else None


def _clause_evidence(text, executions, parent, documents, pool, *, instruction_text="", instruction_quote=""):
    """Return evidence, [] for descriptive context, or None when unproven."""
    if re.search(r"\b(?:every|each time|daily|indefinitely|ongoing|long.term)\b", text, re.I):
        return None
    if (re.match(r"\s*(?:the )?.*\b(?:physician|doctor|nurse|radiographer|team|staff)\b.{0,15}(?:is|remains) responsible for\b", text, re.I)
            and not re.search(r"\b(?:you|checking|monitoring|until|daily|continue)\b", text, re.I)
            or re.search(r"\b(?:no claim|compatibility is not|not asserted)\b", text, re.I)):
        return []
    if re.search(r"^\s*if\b", text, re.I):
        return _event_end(executions, parent=parent, documents=documents) or None if re.search(r"\bbefore proceeding\b", text, re.I) else None
    found = []
    plan_text = " ".join(parent.get("evidence_quotes", []))
    if re.search(r"\b(?:until|continue|keep|avoid|contact|return|take|stay)\b", text, re.I) and not re.search(r"\b(?:outside|warmup)\b", text, re.I):
        return None
    # Exclusion is a place-bound restriction. Seeing the equipment outside
    # alone does not end it while the procedure may still be running.
    outside = re.search(r"(?P<object>[^.;]+?)\b(?:kept|keep|remain(?:ed)?) outside(?: the)?(?P<place>[^.;]*)", text, re.I)
    if outside:
        objects = outside["object"]
        objects = re.split(r"\b(?:must|should|will)\b", objects, flags=re.I)[0]
        objects = re.sub(r"^.*?:", "", objects)
        excluded = _select(executions, r"\b(?:kept|remained) outside\b", objects, plan_text=plan_text)
        place_words = _words(outside["place"])
        excluded = [(f, q) for f, q in excluded if place_words <= _words(q)]
        boundary = _event_end(executions, outside["place"], parent, documents)
        if not excluded or not boundary:
            return None
        found.extend(excluded + boundary)
        # A combined disconnect-and-exclude direction has ceased to apply;
        # this does not certify an unrecorded disconnection action.
        if re.search(r"\bdisconnected\b", text, re.I):
            return found
    remove = re.search(r"\bremove\s+(?P<object>.+?)(?:\s+before\b|[;.]|$)", text, re.I)
    if remove:
        matched = _select(executions, r"\bremoved\b", remove["object"], plan_text=plan_text)
        if not matched:
            return None
        found.extend(matched)
    stop = re.search(r"\bstop\s+(?P<object>[^.;]+)", text, re.I)
    if stop:
        matched = _select(executions, r"\bstopped\b", stop["object"], plan_text=plan_text)
        if not matched:
            return None
        found.extend(matched)
    insert = re.search(r"\binsert\s+(?P<object>.+?)(?:\s+and\s+start\b|[;.]|$)", text, re.I)
    if insert:
        matched = _select(executions, r"\binserted\b", insert["object"], plan_text=plan_text)
        if not matched:
            return None
        found.extend(matched)
    # The explicitly named finite phase ends monitoring limited to that phase;
    # it never certifies that all readings or treatments were performed.
    warmup = re.search(r"\bwarmup\b", text, re.I)
    if warmup and (insert or re.search(r"\b(?:start|throughout|during|until)\b", text, re.I)):
        matched = _select(executions, r"\bwarmup\s+(?:was\s+)?completed\b", fact_types={"outcome", "procedure"})
        matched = [(f, q) for f, q in matched if _phase_is_unique(f, "warmup", pool, documents)]
        if not matched:
            return None
        found.extend(matched)
    check = re.search(r"\bcheck\s+(?:[^.;]+?\s+)?again\s+(?P<limit>[^.;]+)", text, re.I)
    if check:
        object_text = _check_object(instruction_text or text, instruction_quote or text)
        if not object_text:
            return None
        matched = [(f, q) for f, q in executions if f.get("fact_type") == "measurement"
                   and _words(check["limit"]) <= _words(q)
                   and _noun_words(object_text) <= _noun_words(q)
                   and _words(check["limit"]) <= _words(f.get("text"))
                   and _noun_words(object_text) <= _noun_words(f.get("text"))]
        if not matched:
            return None
        found.extend(matched)
    return found or None


def _missed_contact_completion(fact, activities, pool, documents, as_of):
    """预约已明确履行只结束该次失约条件，不结束复发/安全条件。"""
    scope = fact.get("instruction_scope") or {}
    if (fact.get("fact_type") != "instruction" or scope.get("kind") not in {"condition", "event"}
            or not _verified(fact, documents, as_of)):
        return None
    missed_pattern = (
            r"\bif\b.{0,50}(?:\bcall\b.{0,30}\b(?:missed|not arrived|does not arrive|has not arrived)\b"
            r"|\bno call\b.{0,20}\barrives\b|\bfollow.up call\b.{0,20}\bhas not arrived\b)")
    own_condition = fact.get("text") or ""
    if (not re.search(missed_pattern, own_condition, re.I)
            or re.search(r"\b(?:symptoms?|fever|pain|worse|worsens|breathing)\b", own_condition, re.I)):
        return None
    quote = _source_quote(fact, documents)
    if not quote or not re.search(missed_pattern, quote, re.I):
        return None
    parents = []
    for parent in pool:
        if (parent.get("fact_type") != "appointment" or parent.get("source_key") != fact.get("source_key")
                or not _same_context(fact, parent) or not _verified(parent, documents, as_of)):
            continue
        source = documents[parent["source_key"]]
        parent_quotes = [q for q in parent.get("evidence_quotes", []) if q and q in source.get("content", "")]
        if not any(_quoted_contact_window(q, parent) for q in parent_quotes):
            continue
        # 条件本身有完整窗口时逐字核对；仅写by某时刻时，需要同源
        # 唯一预约和该窗口终点。不能凭“护士电话”泛称选择别次电话。
        if _quoted_contact_window(quote, parent):
            parents.append(parent)
        elif deadline := re.search(r"\bby\s+(\d{1,2}:\d{2})\b", quote, re.I):
            end = unique_instant(parent.get("scheduled_end"))
            if end and end.astimezone(FINNISH).strftime("%H:%M") == deadline[1].zfill(5):
                parents.append(parent)
    if len(parents) != 1:
        return None
    parent = parents[0]
    owning = [a for a in activities if any(f.get("fact_id") == parent.get("fact_id") for f in a.get("facts", []))]
    if len(owning) != 1:
        return None
    direct = {}
    for booking in owning[0].get("facts", []):
        source = documents.get(booking.get("source_key"), {})
        identifier = source.get("arrangementId")
        if (booking.get("fact_type") != "appointment" or not identifier
                or booking.get("explicit_id") != identifier
                or not _verified(booking, documents, as_of) or not _same_context(parent, booking)
                or not _quoted_contact_window(source.get("preparation") or source.get("content", ""), parent)
                or any(unique_instant(source.get(field)) != unique_instant(parent.get(target))
                       or unique_instant(booking.get(target)) != unique_instant(parent.get(target))
                       for field, target in (("scheduledStart", "scheduled_start"), ("scheduledEnd", "scheduled_end")))):
            continue
        for actual in pool:
            if (not is_actual_contact(actual) or not _verified(actual, documents, as_of)
                    or not _not_future(actual.get("clinical_time"), as_of)
                    or actual.get("episode_id") and parent.get("episode_id")
                    and actual["episode_id"] != parent["episode_id"]
                    or not confirmed_contact_completion(actual, booking, documents, pool)):
                continue
            quotes = [q for q in actual.get("evidence_quotes", []) if q and q in documents[actual["source_key"]].get("content", "")]
            if len(quotes) != 1:
                continue
            token = (tuple(booking.get("source_identity") or ()), booking.get("source_revision"),
                     identifier, actual["fact_id"])
            # 这类完成原句只证明电话日期；记录录入时刻不能冒充
            # 实际电话的准确发生时刻。
            direct[token] = (parent, actual, quotes[0], local_day(actual.get("occurred_at") or actual.get("clinical_time")))
    if direct:
        return next(iter(direct.values())) if len(direct) == 1 else None
    candidates = {}
    for completed in owning[0].get("facts", []):
        source = documents.get(completed.get("source_key"), {})
        quote_done = source.get("completionQuote") or ""
        wording = re.sub(r"\b\d{1,2}\s+(?:" + "|".join(MONTHS) + r")(?:\s+\d{4})?\b", "", quote_done, flags=re.I)
        identifier = source.get("arrangementId")
        if (completed.get("fact_type") != "appointment" or completed.get("status") != "completed"
                or source.get("status") not in {"fulfilled", "completed"}
                or not identifier or completed.get("explicit_id") != identifier
                or not _verified(completed, documents, as_of) or not _same_context(parent, completed)
                or not quote_done or quote_done not in source.get("content", "")
                or not source.get("completionSourceId")
                or not _quoted_contact_window(source.get("preparation") or source.get("content", ""), parent)
                or not re.search(r"\b(?:call|telephone|phone)\b.{0,45}\bcompleted\b", quote_done, re.I)
                or re.search(r"\b(?:not|never|if|unless|when|will|would|should|may|might|could|awaiting)\b", wording, re.I)
                or len(re.findall(r"\bcompleted\b", quote_done, re.I)) != 1
                or any(unique_instant(source.get(field)) != unique_instant(parent.get(target))
                       or unique_instant(completed.get(target)) != unique_instant(parent.get(target))
                       for field, target in (("scheduledStart", "scheduled_start"), ("scheduledEnd", "scheduled_end")))):
            continue
        # 完成声明必须能在正式安排的同一电话日期核对，不能把其录入
        # 时间或另一电话的完成通知借给本次失约条件。
        start = unique_instant(parent["scheduled_start"]).astimezone(FINNISH)
        month = next(name for name, number in MONTHS.items() if number == start.month)
        if not re.search(rf"\b{start.day}\s+{month}\s+{start.year}\b", quote_done, re.I):
            continue
        evidence_time = source.get("completionEvidenceClinicalTime") or completed.get("authored_at")
        if not _not_future(evidence_time, as_of) or local_day(evidence_time) != start.date().isoformat():
            continue
        token = (tuple(completed.get("source_identity") or ()), completed.get("source_revision"), identifier)
        candidates[token] = (parent, completed, quote_done, start.date().isoformat())
    return next(iter(candidates.values())) if len(candidates) == 1 else None


def _scheduling_reference(link, target, documents):
    source = documents.get(target.get("source_key"), {})
    if (link.get("recordKey") == target.get("source_key")
            and (not link.get("revisionId") or link["revisionId"] == target.get("source_revision"))):
        return True
    aliases = [a for a in source.get("record_aliases", [])
               if a.get("key") == link.get("recordKey")
               and (not link.get("revisionId") or a.get("source_revision") == link["revisionId"])
               and a.get("source_identity") == target.get("source_identity")
               and a.get("arrangementId") == target.get("explicit_id")]
    if len(aliases) != 1:
        return False
    old = documents.get(aliases[0]["key"], {})
    return bool(old and old.get("source_revision") == aliases[0].get("source_revision")
                and old.get("source_identity") == target.get("source_identity")
                and old.get("arrangementId") == target.get("explicit_id")
                and old.get("operation") not in {"retract", "cancel", "stop"}
                and old.get("scheduledStart") == source.get("scheduledStart"))


def _same_scheduling_episode(fact, document, episode, target):
    values = {value for value in (fact.get("episode_id"), document.get("conditionEpisodeId"),
                                  document.get("episodeId")) if value}
    return (len(values) <= 1 and (not values or values == {episode})
            and fact.get("source_identity", [])[:2] == target.get("source_identity", [])[:2])


def _booked_scheduling_target(binding, pool, documents, as_of):
    target, episode = binding["target"], binding["episode"]
    candidates = {}
    for fact in pool:
        source = documents.get(fact.get("source_key"), {})
        if (fact.get("fact_type") != "appointment" or fact.get("status") not in {"booked", "completed", "performed"}
                or source.get("recordType") != "HospitalArrangement" or source.get("kind") != "appointment"
                or source.get("status") not in {"booked", "fulfilled", "completed"}
                or not source.get("arrangementId") or fact.get("explicit_id") != source["arrangementId"]
                or not _verified(fact, documents, as_of)
                or not _not_future(fact.get("clinical_time"), as_of)
                or not _same_scheduling_episode(fact, source, episode, target)):
            continue
        start, recorded = fact.get("scheduled_start"), source.get("scheduledStart")
        try:
            dated = bool(start and (unique_instant(start) if "T" in start else date.fromisoformat(start)))
        except (TypeError, ValueError):
            dated = False
        if (not dated or not recorded
                or not (unique_instant(start) == unique_instant(recorded)
                if unique_instant(start) and unique_instant(recorded) else start == recorded)):
            continue
        if not _not_future(binding["fact"].get("authored_at"), fact.get("authored_at")):
            continue
        if not any(link.get("relation") in {"based-on-order", "fulfills-order"}
                   and _scheduling_reference(link, target, documents) for link in source.get("links") or []):
            continue
        content = str(source.get("content") or "")
        quotes = [sentence.strip() for quote in fact.get("evidence_quotes") or []
                  if quote and quote in content for sentence in re.findall(r"[^.!?\n]+[.!?]?", quote)
                  if re.search(r"\b(?:is|was|has been)\s+booked\b", sentence, re.I)
                  and not re.search(r"\b(?:not|never|cancelled|canceled|unknown|pending)\b", sentence, re.I)
                  and _names_investigation(sentence, target)]
        if quotes:
            candidates[(tuple(fact["source_identity"]), fact["explicit_id"])] = (fact, quotes[0])
    return next(iter(candidates.values())) if len(candidates) == 1 else None


def _scheduling_execution(binding, booking, pool, documents, as_of):
    parent, _ = booking
    candidates = []
    for fact in pool:
        source = documents.get(fact.get("source_key"), {})
        if (fact.get("fact_type") != "procedure" or fact.get("activity_type") != "test"
                or fact.get("status") not in {"performed", "completed"}
                or not _verified(fact, documents, as_of)
                or not _not_future(fact.get("clinical_time"), as_of)
                or not _not_future(binding["fact"].get("authored_at"), fact.get("authored_at"))
                or not _not_future(binding["fact"].get("clinical_time"),
                                   fact.get("performed_end") or fact.get("occurred_at") or fact.get("clinical_time"))
                or not _same_scheduling_episode(fact, source, binding["episode"], binding["target"])
                or not any(link.get("relation") in {"performance-of", "fulfills-arrangement"}
                           and _scheduling_reference(link, parent, documents) for link in source.get("links") or [])):
            continue
        content = str(source.get("content") or "")
        quotes = [quote for quote in fact.get("evidence_quotes") or []
                  if quote and quote in content and _names_investigation(quote, binding["target"])
                  and re.search(r"\b(?:performed|completed|ran)\b", quote, re.I)
                  and not _FUTURE.search(quote) and not _NEGATIVE.search(quote)]
        if quotes and not _FUTURE.search(fact.get("text", "")) and not _NEGATIVE.search(fact.get("text", "")):
            candidates.append((fact, quotes[0]))
    return candidates[0] if len({fact["fact_id"] for fact, _ in candidates}) == 1 else None


def _annotate_scheduling_stages(activities, pool, as_of, documents):
    """结束有据的排期阶段或有限等待，不认证通知或患者询问已经执行。"""
    documents = scheduling_scope_documents(documents)
    identity_pool = scheduling_identity_facts(documents, as_of)
    current_ids = {fact.get("fact_id") for fact in pool}
    scheduling_pool = [*pool, *(fact for fact in identity_pool if fact.get("fact_id") not in current_ids)]
    for binding in scheduling_fact_bindings(activities, documents, as_of):
        owner, fact, target = binding["activity"], binding["fact"], binding["target"]
        prior = owner.get("instruction_applicability", {}).get(fact["fact_id"])
        if prior is None or prior.get("state") in {"ended", "upcoming"}:
            continue
        booking = _booked_scheduling_target(binding, scheduling_pool, documents, as_of)
        execution = _scheduling_execution(binding, booking, pool, documents, as_of) if booking else None
        parts = []
        for quote, kinds, evidence in binding["parts"]:
            # 只有明确限于此次检查等待的咨询才能随实际执行结束。
            finite_wait = bool(re.search(r"\bwhile waiting\b", evidence, re.I)
                               and _names_investigation(evidence, target)
                               and re.search(r"\bwhile waiting\b", fact.get("text", ""), re.I))
            stage_end = bool(booking and kinds <= {"schedule", "notify", "unset"})
            wait_end = bool(execution and (kinds <= {"ask", "no_self"}) and (finite_wait or kinds == {"no_self"}))
            ended = stage_end or wait_end
            reason = "recorded_scheduling_stage_ended" if stage_end else "recorded_waiting_event_ended" if wait_end else prior.get("reason")
            parts.append({"item_id": "is-" + sha256(repr((fact["fact_id"], quote)).encode()).hexdigest()[:20],
                          "parent_fact_id": fact["fact_id"], "source_key": fact["source_key"],
                          "source_revision": fact["source_revision"], "exact_quote": quote,
                          "display_text": _scheduling_patient_copy(quote), "parent_scope": deepcopy(fact.get("instruction_scope")),
                          "state": "ended" if ended else "conditional" if kinds & {"ask"}
                              and (fact.get("instruction_scope") or {}).get("context_basis") != "unresolved"
                              else prior.get("state", "unknown"),
                          "reason": reason, "resolution_status": "resolved", "kind": "recorded_instruction"})
        if not parts:
            continue
        all_ended = all(part["state"] == "ended" for part in parts)
        used = [booking, execution] if execution and any(p["reason"] == "recorded_waiting_event_ended" for p in parts) else [booking] if booking else []
        facts = [target, *(record for record, _ in used)]
        earlier_wait = all_ended and any(p["reason"] == "recorded_waiting_event_ended" for p in parts)
        if all_ended:
            last = execution[0] if earlier_wait else booking[0]
            prior.update(state="ended", reason="recorded_waiting_event_ended" if earlier_wait else "recorded_scheduling_stage_ended",
                         scheduling_stage="investigation_performed" if earlier_wait else "booking_available",
                         resolved_at=(last.get("performed_end") or last.get("occurred_at")
                                      or local_day(last.get("clinical_time"))) if earlier_wait else last.get("authored_at"),
                         history_label="Earlier instructions for waiting" if earlier_wait else "Earlier scheduling plan",
                         history_note="These instructions were for waiting for this investigation. The investigation is now recorded as performed." if earlier_wait
                         else "This was the plan before your appointment was booked. It is kept as a record of that stage.",
                         completion_claim=False, completion_version=VERSION,
                         fact_ids=list(dict.fromkeys(f["fact_id"] for f in facts)),
                         source_keys=list(dict.fromkeys([fact["source_key"], binding["link"]["recordKey"], *(f["source_key"] for f in facts)])),
                         evidence_quotes=list(dict.fromkeys([*(q for _, _, q in binding["parts"]), *(q for _, q in used)])))
        elif any(part["state"] == "conditional" for part in parts):
            prior.update(state="conditional", reason="recorded_condition")
        prior["temporal_item_ids"] = [part["item_id"] for part in parts]
        owner.setdefault("temporal_instructions", {})[fact["fact_id"]] = {
            "resolved": True, "version": VERSION, "items": parts,
            "current_lines": [p["display_text"] for p in parts if p["state"] == "current"],
            "context_items": [deepcopy(p) for p in parts if p["state"] != "current"]}


def annotate_instruction_completion(activities, pool, as_of, documents):
    """Only derive per-fact/per-clause applicability from supplied facts."""
    _annotate_scheduling_stages(activities, pool, as_of, documents)
    for activity in activities:
        for fact in activity.get("facts", []):
            scope = fact.get("instruction_scope") or {}
            prior = activity.get("instruction_applicability", {}).get(fact.get("fact_id"), {})
            if prior.get("state") not in {"ended", "upcoming"}:
                matched = _missed_contact_completion(fact, activities, pool, documents, as_of)
                if matched:
                    parent, completed, quote, resolved = matched
                    prior.update(state="ended", reason="recorded_contact_arrangement_completed", resolved_at=resolved,
                                 fact_ids=[parent["fact_id"], completed["fact_id"]],
                                 source_keys=list(dict.fromkeys([parent["source_key"], completed["source_key"]])),
                                 evidence_quotes=list(dict.fromkeys([*prior.get("evidence_quotes", []), quote])),
                                 parent_order_fact_id=parent["fact_id"], completion_version=VERSION)
                    continue
            if (fact.get("fact_type") not in {"instruction", "order"} or fact.get("activity_type") == "medication"
                    or scope.get("kind") != "event" or prior.get("state") in {"ended", "upcoming"}
                    or not _verified(fact, documents, as_of)):
                continue
            source_quote = _source_quote(fact, documents)
            quote = source_quote
            # 一句支持证据可同时写持续监测和一次复测。独立有限医嘱
            # 有经过核验的逐字范围时，只核对它自己的动作；宽引用只供
            # 明确省略的测量对象，不把整段都变成该医嘱的完成要求。
            scope_text = scope.get("text")
            if (fact.get("fact_type") == "order" and scope_text and source_quote
                    and scope_text in source_quote):
                quote = scope_text
            parent = _plan(fact, quote, pool, documents, as_of) if quote else None
            if parent is None:
                continue
            aliases = _plan_aliases(parent, activities, documents, as_of)
            executions = _executions(fact, parent, pool, documents, as_of, aliases)
            if not executions:
                continue
            clauses = [part.strip() for part in re.split(
                r"(?<=[.;])\s+|,?\s+then\s+|\s+and(?:\s+then)?\s+(?=(?:start|stop|remove|insert|keep|continue|check|use|return|contact|take|stay|avoid)\b)", quote, flags=re.I) if part.strip()]
            evidence = [_clause_evidence(part, executions, parent, documents, pool,
                        instruction_text=fact.get("text", ""), instruction_quote=source_quote) for part in clauses]
            if not any(e for e in evidence):
                continue
            all_ended = all(e is not None for e in evidence)
            parts, used = [], []
            for part, matches in zip(clauses, evidence):
                ended = bool(matches) or matches == [] and all_ended
                selected = matches or []
                used.extend(selected)
                token = (fact["fact_id"], part)
                content = documents[fact["source_key"]].get("content", "")
                start = content.find(part)
                parts.append({"item_id": "ic-" + sha256(repr(token).encode()).hexdigest()[:20],
                    "parent_fact_id": fact["fact_id"], "source_key": fact["source_key"],
                    "source_revision": fact.get("source_revision"), "exact_quote": part,
                    "quote_span": [start, start + len(part)] if start >= 0 else None,
                    "quote_field": "content" if start >= 0 else "preparation",
                    "display_text": part, "parent_scope": deepcopy(scope),
                    "kind": "recorded_instruction", "resolution_status": "resolved",
                    "state": "ended" if ended else prior.get("state", "unknown"),
                    "reason": "recorded_instruction_completion" if ended else prior.get("reason"),
                    "completion_fact_ids": list(dict.fromkeys(f["fact_id"] for f, _ in selected)),
                    "completion_basis": "instruction_or_stage_evidence" if ended else None})
            chosen = next((p for p in parts if p["state"] != "ended"), parts[0])
            if all_ended:
                times = [f.get("performed_end") or f.get("occurred_at") for f, _ in used]
                # Retain the recorded precision; authorship is not execution.
                resolved = max((t for t in times if t), default=None)
                prior.update(state="ended", reason="recorded_instruction_completion", resolved_at=resolved,
                    fact_ids=list(dict.fromkeys([parent["fact_id"], *(f["fact_id"] for f, _ in used)])),
                    source_keys=list(dict.fromkeys([parent["source_key"], *(f["source_key"] for f, _ in used)])),
                    evidence_quotes=list(dict.fromkeys([*prior.get("evidence_quotes", []), *(q for _, q in used)])),
                    parent_order_fact_id=parent["fact_id"], completion_version=VERSION)
            else:
                prior.update(state=chosen["state"], reason=chosen["reason"])
            # Reuse the existing source-bound display path so home, history and
            # an already opened detail all read the same clauses.
            activity.setdefault("temporal_instructions", {})[fact["fact_id"]] = {
                "resolved": True, "version": VERSION, "items": parts,
                "current_lines": [p["display_text"] for p in parts if p["state"] == "current"],
                "context_items": [deepcopy(p) for p in parts if p["state"] != "current"]}
