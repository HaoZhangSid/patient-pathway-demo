"""安排与实际联系的证据关系；可能相关不等于预约已经完成。"""
from datetime import datetime
import re
from .temporal_instructions import FINNISH, MONTHS, unique_instant, local_day


_ACTUAL = {"completed", "performed", "final"}
_COMPLETION_RELATIONS = {"fulfills-order", "performance-of", "fulfills-arrangement"}
_GENERIC = {
    "a", "an", "the", "your", "patient", "patient's", "call", "calls", "phone", "telephone",
    "contact", "appointment", "booking", "booked", "planned", "plan", "expected", "window",
    "review", "assessment", "follow", "up", "followup", "doctor", "doctors", "physician",
    "nurse", "practitioner", "general", "consultant", "specialist", "medical", "clinical",
    "note", "record", "and", "of", "for", "with", "by", "completed", "performed", "confirmation",
}


def _normal(value):
    return " ".join(str(value or "").split())


def is_actual_contact(fact):
    """实际沟通与预约、完成通知、准备说明分别识别。"""
    return (fact.get("status") in _ACTUAL and not fact.get("is_negated")
            and not fact.get("is_historical")
            and fact.get("fact_type") in {"communication", "procedure", "outcome", "care_transition"}
            and fact.get("activity_type") in {"contact", "communication"}
            and bool(re.search(r"\bcall\b|(?:phone|telephone)\s+(?:review|assessment|consultation|conversation|follow.?up|visit|contact)(?!\s+confirmation)",
                               fact.get("activity_name", ""), re.I)))


_live_actual_contact = is_actual_contact


def _same_patient(first, second):
    a, b = first.get("source_identity") or [], second.get("source_identity") or []
    return len(a) >= 2 and len(b) >= 2 and tuple(a[:2]) == tuple(b[:2])


def _source_matches(key, fact, documents):
    if key == fact.get("source_key"):
        return True
    identity = documents.get(key, {}).get("source_identity")
    return bool(identity and tuple(identity) == tuple(fact.get("source_identity") or []))


def _verified_bound_source(fact, documents):
    source = documents.get(fact.get("source_key"), {})
    return bool(source and source.get("operation") not in {"retract", "cancel", "stop"}
                and source.get("source_revision") == fact.get("source_revision")
                and tuple(source.get("source_identity") or ()) == tuple(fact.get("source_identity") or ())
                and len(fact.get("source_identity") or ()) == 3)


def _quoted_contact_day(quote, day):
    """原句必须明确对应这一天；结构日期不能盖过冲突的正文日期。"""
    if not day:
        return False
    year, month, date = map(int, day.split("-"))
    mentioned = [(int(y) if y else year, MONTHS[name.casefold()], int(d))
                 for d, name, y in re.findall(
                     r"\b(\d{1,2})\s+(" + "|".join(MONTHS) + r")(?:\s+(\d{4}))?\b", quote or "", re.I)]
    mentioned.extend(tuple(map(int, value)) for value in re.findall(r"\b(\d{4})-(\d{2})-(\d{2})\b", quote or ""))
    return bool(mentioned and set(mentioned) == {(year, month, date)})


def quoted_contact_window(quote, parent):
    """核对原句中的完整日期、窗口和执行角色，不能借同文档其它电话。"""
    start, end = unique_instant(parent.get("scheduled_start")), unique_instant(parent.get("scheduled_end"))
    if not start or not end or end <= start:
        return False
    start, end = start.astimezone(FINNISH), end.astimezone(FINNISH)
    if start.date() != end.date() or not _quoted_contact_day(quote, start.date().isoformat()):
        return False
    windows = re.findall(r"\b(\d{1,2}:\d{2})\s*(?:[-–—]|to|and)\s*(\d{1,2}:\d{2})\b", quote, re.I)
    normalize = lambda clock: tuple(map(int, clock.split(":")))
    if set((normalize(a), normalize(b)) for a, b in windows) != {((start.hour, start.minute), (end.hour, end.minute))}:
        return False
    roles = {"doctor" if value == "physician" else value for value in
             re.findall(r"\b(?:nurse|physician|doctor)\b", quote.casefold())}
    names = {"doctor" if value == "physician" else value for value in
             re.findall(r"\b(?:nurse|physician|doctor)\b", parent.get("activity_name", "").casefold())}
    return bool(roles and roles == names)


def _actual_quote_matches(actual, quote, documents):
    if not _live_actual_contact(actual) or not _verified_bound_source(actual, documents):
        return False
    source = documents[actual["source_key"]]
    if (not quote or quote not in source.get("content", "")
            or not _quoted_contact_day(quote, local_day(actual.get("occurred_at") or actual.get("clinical_time")))
            or not any(q and (q == quote or q in quote) for q in actual.get("evidence_quotes", []))):
        return False
    # 日期中的May不是“可能”；其它否定、条件和未来句不能证明执行。
    wording = re.sub(r"\b\d{1,2}\s+(?:" + "|".join(MONTHS) + r")(?:\s+\d{4})?\b", "", quote, flags=re.I)
    if (not re.search(r"\b(?:call|phone|telephone)\b.{0,45}\bcompleted\b", wording, re.I)
            or re.search(r"\b(?:not|never|no|if|unless|when|will|would|should|may|might|could|awaiting)\b", wording, re.I)
            or len(re.findall(r"\bcompleted\b", wording, re.I)) != 1):
        return False
    quote_roles = set(re.findall(r"\b(?:nurse|doctor|physician)\b", quote, re.I))
    quote_roles = {"doctor" if role.casefold() == "physician" else role.casefold() for role in quote_roles}
    return bool(quote_roles and quote_roles == _roles([actual]))


def _explicit_contact_conflict(actual, booking):
    """旧式明确链接也不能盖过已知的执行人或发生日期冲突。"""
    def named_roles(fact):
        return {"doctor" if role.casefold() == "physician" else role.casefold()
                for role in re.findall(r"\b(?:nurse|doctor|physician)\b", fact.get("activity_name", ""), re.I)}
    a, b = named_roles(actual), named_roles(booking)
    # 预约作者可能不是执行者；未知角色不能从作者或同一机构补出。
    if a and b and a != b:
        return True
    actual_day = local_day(actual.get("performed_start") or actual.get("occurred_at"))
    booking_day = local_day(booking.get("scheduled_start"))
    return bool(actual_day and booking_day and actual_day != booking_day)


def _scoped_booking_source(booking, link, documents):
    source = documents[booking["source_key"]]
    key = link.get("recordKey") or link.get("sourceKey") or link.get("targetKey")
    if key == booking["source_key"] and link.get("revisionId") == booking.get("source_revision"):
        return source
    # 完成通知可能替换了原预约来源；只有明确、准确的前驱版本仍
    # 可沿用原完成关系，且当前预约的日期窗口不能已经改变。
    aliases = [alias for alias in source.get("record_aliases", [])
               if alias.get("key") == key and alias.get("source_revision") == link.get("revisionId")
               and tuple(alias.get("source_identity") or ()) == tuple(booking.get("source_identity") or ())
               and alias.get("arrangementId") == booking.get("explicit_id")]
    old = documents.get(key, {})
    if (len(aliases) != 1 or not old or old.get("operation") in {"retract", "cancel", "stop"}
            or old.get("source_revision") != aliases[0]["source_revision"]
            or tuple(old.get("source_identity") or ()) != tuple(booking.get("source_identity") or ())
            or old.get("arrangementId") != booking.get("explicit_id")
            or any(unique_instant(old.get(field)) != unique_instant(source.get(field))
                   for field in ("scheduledStart", "scheduledEnd"))):
        return None
    return old


def _scoped_completion_matches(actual, booking, link, documents, contact_facts):
    """提供了准确范围就逐项执行，不能降级回只看文档键的关系。"""
    if not _verified_bound_source(booking, documents) or not _verified_bound_source(actual, documents):
        return False
    source = _scoped_booking_source(booking, link, documents)
    if (not source or not link.get("revisionId") or link["revisionId"] != source.get("source_revision")
            or not link.get("targetArrangementId")
            or link["targetArrangementId"] != source.get("arrangementId")
            or booking.get("explicit_id") != source.get("arrangementId")):
        return False
    for field, value in zip(("targetSystemId", "targetSourcePatientId", "targetRecordId"), booking.get("source_identity") or []):
        if not link.get(field) or link[field] != value:
            return False
    own, target = link.get("ownQuote"), link.get("targetText")
    if (not _actual_quote_matches(actual, own, documents) or not target
            or target not in source.get("content", "")
            or not quoted_contact_window(target, booking)
            or not any(q and (q == target or q in target or target in q) for q in booking.get("evidence_quotes", []))):
        return False
    def stated_roles(value):
        return {"doctor" if role.casefold() == "physician" else role.casefold()
                for role in re.findall(r"\b(?:nurse|doctor|physician)\b", value or "", re.I)}
    actual_roles = stated_roles(own)
    booking_roles = stated_roles(target) | stated_roles(booking.get("activity_name"))
    # 预约作者可能是医生，执行人却是护士；只读对象与原句中的角色。
    if not booking_roles or actual_roles != booking_roles:
        return False
    start, end = unique_instant(booking.get("scheduled_start")), unique_instant(booking.get("scheduled_end"))
    if (not start or not end or end <= start
            or unique_instant(source.get("scheduledStart")) != start
            or unique_instant(source.get("scheduledEnd")) != end
            or local_day(actual.get("occurred_at") or actual.get("clinical_time")) != local_day(booking.get("scheduled_start"))):
        return False
    # 指向这一日期和角色的唯一实际事实。共享来源中的另一通电话
    # 不能因为文档有链接就一起借到完成状态。
    matches = [fact for fact in (contact_facts or [actual])
               if fact.get("source_key") == actual.get("source_key")
               and _actual_quote_matches(fact, own, documents)]
    return len(matches) == 1 and matches[0].get("fact_id") == actual.get("fact_id")


def confirmed_contact_completion(actual, booking, documents, contact_facts=None):
    """只接受指向这份来源的完成关系，或逐字可核对的结构化完成证据。"""
    if (not _live_actual_contact(actual) or booking.get("fact_type") != "appointment" or not _same_patient(actual, booking)
            or not _verified_bound_source(actual, documents) or not _verified_bound_source(booking, documents)
            or _explicit_contact_conflict(actual, booking)):
        return False
    episodes = [fact.get("episode_id") for fact in (actual, booking)]
    if all(episodes) and episodes[0] != episodes[1]:
        return False
    if _conflicting_purpose(_purpose(actual.get("activity_name")), _purpose(booking.get("activity_name"))):
        return False
    for owner, target in ((actual, booking), (booking, actual)):
        source = documents.get(owner.get("source_key"), {})
        # 来源已明确保存关系时，以该准确版本为准；空列表也不能被
        # 事实里的旧副本绕过。仅旧快照缺少这个字段时兼容事实副本。
        links = source.get("links") if "links" in source else owner.get("source_links")
        for link in links or []:
            key = link.get("recordKey") or link.get("sourceKey") or link.get("targetKey")
            if link.get("relation") in _COMPLETION_RELATIONS and key and _source_matches(key, target, documents):
                scoped = any(field in link for field in ("revisionId", "targetSystemId", "targetSourcePatientId",
                    "targetRecordId", "targetArrangementId", "ownQuote", "targetText"))
                if scoped:
                    if owner is not actual or target is not booking or not _scoped_completion_matches(
                            actual, booking, link, documents, contact_facts):
                        continue
                    return True
                # 文档链接不是该文档每一通电话的完成证明。无法按实际
                # 目的筛出唯一电话时，保持分开，等待逐事实的完成引文。
                possible = [fact for fact in (contact_facts or [actual])
                            if fact.get("source_key") == actual.get("source_key") and _live_actual_contact(fact)
                            and not _conflicting_purpose(_purpose(fact.get("activity_name")), _purpose(booking.get("activity_name")))]
                if len(possible) == 1:
                    return True
    source = documents.get(booking.get("source_key"), {})
    key, quote = source.get("completionSourceId"), _normal(source.get("completionQuote"))
    if not key or not _source_matches(key, actual, documents) or len(quote) < 12:
        return False
    content = _normal(documents.get(actual.get("source_key"), {}).get("content"))
    candidates = [fact for fact in (contact_facts or [actual]) if _live_actual_contact(fact)
                  and fact.get("source_key") == actual.get("source_key")
                  and not _conflicting_purpose(_purpose(fact.get("activity_name")), _purpose(booking.get("activity_name")))
                  and any(len(exact := _normal(value)) >= 12 and (exact in quote or quote in exact)
                          for value in fact.get("evidence_quotes", []))]
    return bool(quote in content and len(candidates) == 1 and candidates[0].get("fact_id") == actual.get("fact_id"))


def _instant(value):
    if not value or "T" not in value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.utcoffset() is not None else None
    except (ValueError, TypeError):
        return None


def _purpose(value):
    text = re.sub(r"\bresults\b", "result", str(value or "").casefold())
    return set(re.findall(r"[a-z]+", text)) - _GENERIC - {"s"}


def _conflicting_purpose(first, second):
    # test/result 是联系方式的普通目的词，不能把不同检查或药物电话合一。
    generic = {"test", "result", "report", "laboratory", "blood"}
    a, b = first - generic, second - generic
    return bool(a and b and not a.intersection(b))


def _roles(facts):
    names = " ".join(f.get("activity_name", "") for f in facts)
    roles = set()
    if re.search(r"\bnurse\b", names, re.I):
        roles.add("nurse")
    if re.search(r"\bdoctor\b|\bphysician\b|general practitioner", names, re.I):
        roles.add("doctor")
    if roles:
        return roles
    author = " ".join(f.get("author_role", "") for f in facts)
    return ({"nurse"} if re.search(r"\bnurse\b", author, re.I) else
            {"doctor"} if re.search(r"doctor|physician|general practitioner", author, re.I) else set())


def unconfirmed_contact_contexts(activities, documents):
    """返回未完成预约的相关电话背景；不合并事实、不改变任何来源状态。"""
    actuals = [(activity, fact) for activity in activities for fact in activity.get("facts", [])
               if _live_actual_contact(fact)]
    result = {}
    for activity in activities:
        if activity.get("status") not in {"planned", "booked", "ordered", "unknown"}:
            continue
        bookings = [fact for fact in activity.get("facts", []) if fact.get("fact_type") == "appointment"
                    and not fact.get("is_historical") and not fact.get("is_negated")
                    and fact.get("activity_type") in {"contact", "communication"}]
        if not bookings:
            continue
        plan = next((fact for fact in bookings if fact.get("fact_id") == activity.get("planning_fact_id")), bookings[-1])
        start = _instant(plan.get("scheduled_start") or activity.get("planned_start"))
        end = _instant(plan.get("scheduled_end") or activity.get("planned_end"))
        if not start or not end or end < start:
            continue
        purpose = set().union(*(_purpose(fact.get("activity_name")) for fact in bookings))
        if not purpose:
            continue
        matches = []
        for other, actual in actuals:
            if other.get("track_id") != activity.get("track_id") or not _same_patient(actual, plan):
                continue
            if not actual.get("organization_id") or actual.get("organization_id") != plan.get("organization_id"):
                continue
            a_episodes, b_episodes = set(activity.get("episode_ids", [])), set(other.get("episode_ids", []))
            if a_episodes and b_episodes and not a_episodes.intersection(b_episodes):
                continue
            occurred = _instant(actual.get("performed_start") or actual.get("occurred_at"))
            if not occurred or not start <= occurred <= end:
                continue
            actual_purpose = _purpose(actual.get("activity_name"))
            if _conflicting_purpose(actual_purpose, purpose):
                continue
            if not actual_purpose:
                actual_purpose = _purpose(documents.get(actual.get("source_key"), {}).get("documentType"))
            if not actual_purpose or not actual_purpose.intersection(purpose):
                continue
            if _conflicting_purpose(actual_purpose, purpose):
                continue
            planned_roles, actual_roles = _roles(bookings), _roles([actual])
            if planned_roles and actual_roles and not planned_roles.intersection(actual_roles):
                continue
            if confirmed_contact_completion(actual, plan, documents, [fact for _, fact in actuals]):
                continue
            matches.append((other, actual))
        if not matches:
            continue
        refs = [*bookings, *(fact for _, fact in matches)]
        label = "A telephone assessment is recorded. Whether it completed the earlier planned call is not confirmed here."
        result[activity["id"]] = {
            "state": "completion_unconfirmed", "status_label": "Completion not confirmed", "notice": label,
            "historical": False, "is_current_arrangement": False,
            "related_activity_ids": sorted({other["id"] for other, _ in matches}),
            "evidence_fact_ids": sorted({fact["fact_id"] for fact in refs}),
            "source_keys": sorted({fact["source_key"] for fact in refs}),
        }
    return result
