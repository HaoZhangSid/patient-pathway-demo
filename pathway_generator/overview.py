"""Choose the patient overview from recorded activity states, across conditions.

This module selects and labels existing facts. It does not infer a diagnosis,
treatment, responsible service, or an unrecorded future contact. The selection
explanation is intended for internal inspection, not patient copy.
"""
from copy import deepcopy
from datetime import datetime, timezone
import re

from .patient_copy import patient_text, patient_title
from .instruction_applicability import item_has_current_patient_task, is_patient_action_fact
from .patient_organization import arrangement_key
from .episode_state import annotate_episode_state, episode_recorded_complete, item_care_is_current, refresh_episode_state
from .scheduling_responsibility import resolve_scheduling_responsibility, scoped_scheduling_source
from .result_availability import ResultAvailability, same_test_request_subject


_DONE = {"performed", "final", "completed"}
_INACTIVE = {"cancelled", "refuted", "stopped", "unknown", "conditional"}
_PLANNED = {"ordered", "planned", "booked"}


def _stamp(value):
    if not value:
        return float("-inf")
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    except (ValueError, TypeError):
        return float("-inf")


def _time(item):
    own = _stamp(item.get("performed_end") or item.get("performed_start") or
                 item.get("occurred_at") or item.get("clinical_time"))
    return max([own] + [_time(f) for f in item.get("facts", []) if not f.get("is_historical")])


def _refs(item):
    return {"report_id": item.get("report_id"),
            "activity_id": item.get("activity_id") or item.get("id"),
            "track_id": item.get("track_id") or item.get("care_track"),
            "fact_ids": list(dict.fromkeys(item.get("fact_ids") or
                         ([item["fact_id"]] if item.get("fact_id") else
                          [f["fact_id"] for f in item.get("facts", []) if f.get("fact_id")]))),
            "source_keys": list(dict.fromkeys(item.get("source_keys") or
                            ([item["source_key"]] if item.get("source_key") else [])))}


def _text(item):
    return patient_text(item.get("patient_text") or item.get("text") or item.get("description") or "")


def _title(item):
    return patient_title(item.get("patient_title") or item.get("title") or item.get("activity_name") or "Recorded care")


def _facts(activity):
    return [f for f in activity.get("facts", []) if not f.get("is_historical")]


def _has_current_care_context(activity):
    care = activity.get("episode_care", {}).get("facts", {})
    facts = [fact for fact in _facts(activity)
             if care.get(fact.get("fact_id"), {}).get("state") not in {"completed", "historical"}]
    current_facts = [fact for fact in facts
                     if fact.get("status") not in _DONE | _INACTIVE and not fact.get("is_negated")]
    if not current_facts:
        return False
    instructions = [fact for fact in current_facts
                    if fact.get("fact_type") in {"instruction", "order", "work_plan"}]
    if not instructions or len(instructions) != len(current_facts):
        return True
    applicability = activity.get("instruction_applicability", {})
    return any(applicability.get(fact.get("fact_id"), {}).get("state") == "current"
               for fact in current_facts if fact.get("fact_type") in {"instruction", "order", "work_plan"})


def _item(activity):
    result = {**deepcopy(activity), **deepcopy(activity.get("patient_display") or {})}
    result["activity_id"] = activity.get("id") or activity.get("activity_id")
    result.setdefault("fact_ids", [f["fact_id"] for f in _facts(activity) if f.get("fact_id")])
    result.setdefault("scheduled_start", activity.get("planned_start"))
    result.setdefault("scheduled_end", activity.get("planned_end"))
    return result


def _assessment_context(assessment, activities, focus, available):
    """Expose the recorded reason and explicit test purpose from the same visit."""
    if not assessment:
        return None
    _, diagnosis = assessment
    encounter_id = diagnosis.get("encounter_id")
    if not encounter_id:
        return None

    same_visit = [(activity, fact) for activity in activities.values()
                  if activity.get("track_id") == focus and available(activity)
                  for fact in _facts(activity)
                  if fact.get("encounter_id") == encounter_id
                  and not fact.get("is_negated") and not fact.get("is_historical")
                  and fact.get("status") not in _INACTIVE]
    reasons = [(activity, fact) for activity, fact in same_visit
               if fact.get("fact_type") == "symptom"]
    test_purposes = [(activity, fact) for activity, fact in same_visit
                     if fact.get("fact_type") == "order"
                     and fact.get("activity_type") == "test"
                     and fact.get("status") in _PLANNED | _DONE
                     and re.search(r"\bto\s+(?:confirm|check|find out|identify|determine)\b",
                                   fact.get("text", ""), re.I)]
    if not reasons and not test_purposes:
        return None

    def patient_copy(activity, fact):
        copies = activity.get("patient_display", {}).get("fact_copy", {})
        return patient_text(copies.get(fact.get("fact_id") or "")
                            or fact.get("patient_text") or fact.get("text") or "")

    parts, used = [], [diagnosis]
    reason_copies = list(dict.fromkeys(copy for activity, fact in reasons
                                       if (copy := patient_copy(activity, fact))))
    if reason_copies:
        parts.append("Why you were assessed: " + " ".join(reason_copies))
        used.extend(fact for _, fact in reasons)
    if len(test_purposes) == 1:
        activity, fact = test_purposes[0]
        purpose_copy = patient_copy(activity, fact)
        if purpose_copy:
            parts.append("Why the test was ordered: " + purpose_copy)
            used.append(fact)
    if not parts:
        return None
    used_ids = {fact.get("fact_id") for fact in used if fact.get("fact_id")}
    return {
        "text": " ".join(parts),
        "fact_ids": list(dict.fromkeys(fact["fact_id"] for fact in used if fact.get("fact_id"))),
        "source_keys": list(dict.fromkeys(fact["source_key"] for fact in used if fact.get("source_key"))),
        "activity_ids": list(dict.fromkeys(activity["id"] for activity, fact in same_visit
                                           if fact.get("fact_id") in used_ids and activity.get("id"))),
    }


def _transition(fact):
    """Recognize explicit care setting/end statements, never a disease name."""
    if fact.get("is_negated") or fact.get("is_historical"):
        return None
    if fact.get("fact_type") not in {"care_transition", "outcome"}:
        return None
    if fact.get("status") not in _DONE | {"confirmed"}:
        return None
    concepts = set(fact.get("concept_keys") or [])
    words = fact.get("text", "").casefold()
    if concepts & {"episode_resolved", "episode_completed", "care_episode_closed"} or re.search(
            r"\bepisode\b.{0,50}\b(?:resolved|complete[d]?|closed)\b", words):
        return "closed"
    if concepts & {"discharge_home", "discharged_home"} or re.search(r"\bdischarged (?:to |back )?home\b", words):
        return "home"
    if concepts & {"hospital_admission", "inpatient_admission"} or re.search(r"\b(?:was |is |has been )?admitted (?:to |for |as )", words):
        return "hospital"
    return None


def _is_patient_arrangement(item, activities):
    activity = activities.get(item.get("activity_id"), {})
    arrangement = activity.get("arrangement_context") or item.get("arrangement_context") or {}
    # The recorded booking status is not a fresh instruction when its current
    # applicability is explicitly unconfirmed or historical. Missing metadata
    # remains compatible with older published cards.
    if arrangement.get("is_current_arrangement") is False:
        return False
    facts = _facts(activity)
    # A staff task with a date is not a patient booking.
    if facts and all(f.get("fact_type") == "work_plan" for f in facts):
        return False
    if item.get("bucket") in {"now", "ongoing", "waiting", "conditional", "information"}:
        return False
    has_appointment = any(f.get("fact_type") == "appointment" and not f.get("is_negated") for f in facts)
    contact = item.get("contact") or {}
    planned_contact = item.get("activity_type") in {"contact", "communication"} and (
        contact.get("mode") is not None or item.get("scheduled_start") or item.get("planned_start"))
    return (item.get("status") not in _INACTIVE | _DONE and not item.get("conditional") and
            (has_appointment or planned_contact or item.get("bucket") == "scheduled"))


def _is_collection(activity):
    words = " ".join([activity.get("title", "")] + [f.get("activity_name", "") for f in _facts(activity)])
    return bool(re.search(r"\b(?:sample|specimen|blood|urine)\b.{0,25}\b(?:collect|collection|sampling)|\b(?:sample|specimen) collection\b", words, re.I))


def _is_test_event(activity):
    if activity.get("phase") != "investigation":
        return False
    return activity.get("activity_type") == "test" or _is_collection(activity)


def _same_test_context(first, first_activity, second, second_activity):
    first_encounter = first.get("encounter_id")
    second_encounter = second.get("encounter_id")
    if not first_encounter or first_encounter != second_encounter:
        return False
    first_episode = first.get("episode_id") or next(iter(first_activity.get("episode_ids", [])), None)
    second_episode = second.get("episode_id") or next(iter(second_activity.get("episode_ids", [])), None)
    return not (first_episode and second_episode and first_episode != second_episode)


def _order_collection_referenced(order_activity, activities):
    """采血或检查记录原文回指“已申请／已开的检查”，且与订单出自同一份记录时，这项订单已有对应的采血。

    名称常对不上（订单写 HbA1c、肾功能，预约写“血液和尿液采样”）；只认原文的明确回指，不按时间猜。
    同一病程线上能对上的采血必须只有一项。
    """
    order_keys = {fact.get("source_key") for fact in _facts(order_activity)
                  if fact.get("fact_type") == "order" and fact.get("status") in _PLANNED}
    if not order_keys:
        return False
    referring = []
    for candidate in activities.values():
        if candidate.get("id") == order_activity.get("id") or candidate.get("track_id") != order_activity.get("track_id"):
            continue
        if candidate.get("activity_type") != "test":
            continue
        for fact in _facts(candidate):
            if (fact.get("fact_type") in {"appointment", "procedure", "observation"}
                    and not fact.get("is_negated") and fact.get("source_key") in order_keys
                    and re.search(r"\b(?:the|these|this) (?:requested|ordered)\b|\b(?:requested|ordered) (?:tests?|samples?|collection)\b",
                                  fact.get("text") or "", re.I)):
                referring.append(candidate.get("id"))
                break
    return len(set(referring)) == 1


def _booked_test_arrangement_matches(order_activity, arrangement, activities):
    """Match a booked sample to one order only when its encounter is unique."""
    appointment_activity = activities.get(arrangement.get("activity_id"))
    if (not appointment_activity or appointment_activity.get("activity_type") != "test"
            or appointment_activity.get("status") not in _PLANNED
            or not (arrangement.get("scheduled_start") or arrangement.get("planned_start"))
            or arrangement.get("track_id") != order_activity.get("track_id")):
        return False

    order_facts = [fact for fact in _facts(order_activity)
                   if fact.get("fact_type") == "order" and fact.get("status") in _PLANNED]
    appointment_facts = [fact for fact in _facts(appointment_activity)
                         if fact.get("fact_type") == "appointment" and fact.get("status") in _PLANNED]
    if not order_facts or not appointment_facts:
        return False

    matching_orders = []
    matching_appointments = []
    for candidate in activities.values():
        if candidate.get("track_id") != order_activity.get("track_id"):
            continue
        for fact in _facts(candidate):
            if fact.get("is_negated") or fact.get("status") not in _PLANNED:
                continue
            if fact.get("fact_type") == "order" and any(
                    same_test_request_subject(fact, appointment_fact)
                    and _same_test_context(fact, candidate, appointment_fact, appointment_activity)
                    for appointment_fact in appointment_facts):
                matching_orders.append((candidate, fact))
            if fact.get("fact_type") == "appointment" and any(
                    same_test_request_subject(order_fact, fact)
                    and _same_test_context(order_fact, order_activity, fact, candidate)
                    for order_fact in order_facts):
                matching_appointments.append((candidate, fact))

    return (len(matching_orders) == 1 and matching_orders[0][0].get("id") == order_activity.get("id")
            and len(matching_appointments) == 1
            and matching_appointments[0][0].get("id") == appointment_activity.get("id"))


def _explicit_result_wait(item):
    text = " ".join(str(item.get(key, "")) for key in ("patient_title", "patient_text", "text", "title"))
    return bool(re.search(r"\b(?:sample|specimen)\b.{0,80}\b(?:collected|taken)\b", text, re.I)
                and re.search(r"\b(?:result|report)\b.{0,80}\b(?:not|wait|pending|await)", text, re.I))


def _test_subject(activity):
    """Name the recorded test, never a waiting/result-status card."""
    readable = _item(activity)
    test_facts = [f for f in _facts(activity) if f.get("fact_type") in {"order", "procedure"}]
    names = [readable.get("patient_title"), *[f.get("patient_title") for f in test_facts],
             activity.get("title"), *[f.get("activity_name") for f in test_facts]]
    for name in names:
        if not name or re.match(r"^(?:waiting|awaiting)\b", name, re.I):
            continue
        name = patient_title(re.sub(r"\s+(?:results?|reports?)$", "", name, flags=re.I)).strip()
        # Titles can already include the order state. The caller supplies that
        # state in a sentence, so use the test name as its subject only.
        if not re.search(r"\b(?:not|never)\b", name, re.I):
            name = re.sub(r"\s+(?:(?:has|have)\s+been\s+|(?:was|were|is|are)\s+)?(?:requested|ordered)\.?$",
                          "", name, flags=re.I).strip()
            # 完成状态同理（“A sample from the back of the nose collected”）：句子另说 “has been collected”。
            name = re.sub(r"\s+(?:(?:has|have)\s+been\s+|(?:was|were|is|are)\s+)?(?:collected|taken|completed|performed|done)\.?$",
                          "", name, flags=re.I).strip()
        if name.casefold() not in {"your test", "test", "your", "the", "result", "report", "recorded care"}:
            return name
    return "The test"


def _is_patient_action(item, activities):
    activity = activities.get(item.get("activity_id"), {})
    facts = _facts(activity)
    label = (item.get("responsibility_label") or "").casefold()
    text = _text(item).casefold()
    # A vague symptom-relief note is information, not a new prescription or
    # an instruction the patient can safely execute.
    if "no specific product or dose" in text or "only as discussed with" in text:
        return False
    # A planned inbound call is something the patient waits for. Conditional
    # callback wording must not turn the call itself into a task on the home
    # card; the callback route remains visible in the appointment details.
    mode = (item.get("contact") or {}).get("mode")
    if mode == "phone" and item.get("activity_type") in {"contact", "communication"}:
        return False
    explicitly_classified = [fact for fact in facts if fact.get("patient_use") is not None]
    if explicitly_classified:
        # Audience is assigned per fact, not per event. A structured booking
        # fact may still be a patient action even when its sibling preparation
        # facts are explicitly marked as staff details.
        return any(is_patient_action_fact(
            fact, activity.get("instruction_applicability", {}).get(fact.get("fact_id")))
            for fact in facts)
    if item.get("patient_use") is not None:
        return item.get("patient_use") == "action" and item.get("responsible_party") == "patient"
    return (label in {"you", "patient"} or item.get("patient_action") is True or
            item.get("responsible_party") == "patient" or
            any(is_patient_action_fact(f, activity.get("instruction_applicability", {}).get(f.get("fact_id")))
                for f in facts))


def _action_priority(item):
    """Put a usable instruction ahead of a note that only points elsewhere."""
    if item.get("preparation_kind") == "eating_drinking":
        return 4
    if _is_patient_action(item, {}):
        return 3
    if (item.get("instruction_lines") or item.get("preparation") or item.get("medicine_summary")
            or item.get("responsibility_text")):
        return 2
    text = " ".join([_text(item), *item.get("texts", [])]).strip()
    if text and not re.search(r"\b(?:recorded|included|attached|available)\b.{0,50}\b(?:plan|document|instructions|record)\b", text, re.I):
        return 1
    return 0


def _show_preparation_instructions(items, activities):
    """Keep finite food and drink requirements together in visible instructions.

    One source may contribute several instruction facts to a single card. Its
    short preview must not hide the other requirements; no new timing or rule
    is derived here, and the item's original evidence references stay intact.
    """
    for item in items:
        if item.get("medicine_summary"):
            continue
        identifiers = item.get("activity_ids") or [item.get("activity_id")]
        fact_ids = set(item.get("fact_ids") or [])
        fact_rows = [(activities.get(identifier, {}), fact)
                     for identifier in identifiers
                     for fact in _facts(activities.get(identifier, {}))
                     if not fact_ids or fact.get("fact_id") in fact_ids]
        preparation = []
        for activity, fact in fact_rows:
            if (fact.get("fact_type") != "instruction" or fact.get("status") not in _PLANNED | {"active"}
                    or fact.get("is_negated") or not is_patient_action_fact(
                        fact, activity.get("instruction_applicability", {}).get(fact.get("fact_id")))):
                continue
            text = " ".join(str(fact.get(key) or "") for key in ("activity_name", "patient_title", "text"))
            food_drink = re.search(r"\b(?:food|eat|eating|drink|drinking|water|fast|fasting)\b", text, re.I)
            finite_preparation = re.search(
                r"preoperativ|prepar|\bfasting\b|before.{0,50}\b(?:procedure|operation|surgery|test|scan|appointment)\b|"
                r"\b(?:food|water|drink).{0,60}\b(?:from|until|after|before)\b", text, re.I)
            if food_drink and finite_preparation:
                preparation.append((activity, fact))
        if not preparation:
            continue
        # A grouped card may carry text from several clauses. Rebuild this
        # patient-action preview from only the source facts whose owner/use
        # passed the check above; do not reuse the event-wide text list, which
        # may also contain staff preparation details.
        lines = []
        for activity, fact in preparation:
            fact_id = fact.get("fact_id")
            copy = ((activity.get("patient_display") or {}).get("fact_copy") or {}).get(fact_id)
            copy = copy or fact.get("patient_text") or fact.get("text")
            if copy:
                lines.append(patient_text(copy))
        lines = list(dict.fromkeys(lines))
        # Keep the restriction and permission distinct, preserving their full
        # dates and times. Other instructions on the same card remain visible.
        lines.sort(key=lambda text: 0 if re.search(r"no solid food|do not eat|don't eat|stop eating", text, re.I)
                   else 1 if re.search(r"\b(?:water|drink|drinking)\b", text, re.I) else 2)
        item.update(preparation_kind="eating_drinking", patient_title="Eating and drinking instructions",
                    patient_text=lines[0], texts=lines, instruction_lines=lines)
    return items


def _subject_terms(activity):
    names = [activity.get("title", ""), activity.get("patient_title", "")]
    names += [f.get("activity_name", "") for f in _facts(activity)]
    words = set(re.findall(r"[a-z]{3,}", " ".join(name for name in names if name).casefold()))
    return words - {"the", "and", "for", "your", "care", "test", "result", "plan", "planned",
                    "staff", "nurse", "team", "patient", "recorded", "confirmation", "management"}


def _responsibility_stage_matches(kind, fact, wording):
    """责任必须服务于正在等待的动作，不能只与同一检查有关。"""
    if kind == "result":
        # A report mentioned in a preparation sentence (for example, bringing
        # it to the scan) is not a plan to handle or explain that report.
        action = (r"\b(?:(?:review|explain|discuss|interpret|read|check|communicat|"
                  r"contact|call|phone|send|share|release|issue|finali[sz]|prepare|process)\w*"
                  r"|follow(?:ed)?[ -]+up)\b")
        result = r"\b(?:results?|reports?)\b"
        clause = r"[^.!?;\n]{0,120}"
        if re.search(action + clause + result + "|" + result + clause + action, wording, re.I):
            return True
        # Older phone facts may name the purpose in their title, with the
        # sentence only stating who calls whom. Both pieces are recorded.
        name = str(fact.get("activity_name") or fact.get("patient_title") or "")
        return bool(re.search(result + clause + r"\b(?:call|contact|review|discussion)\b", name, re.I)
                    and re.search(r"\b(?:call|phone|contact)\w*\b", wording, re.I))
    if kind == "booking":
        return bool(re.search(
            r"\b(?:arrange|book|schedule|organis|organiz)\w*\b[^.!?;\n]{0,100}"
            r"\b(?:appointment|date|time|slot|test|scan|examination)\b", wording, re.I)
            and not re.search(r"\b(?:transfer|transport|escort|wheelchair)\b", wording, re.I))
    return True


def _test_name_score(activity, wording):
    """匹配检查名称；只有共享部位不能证明是同一项检查。"""
    def normal(value):
        value = str(value or "").casefold()
        for pattern, replacement in ((r"\bmagnetic resonance(?: imaging)?\b", "mri"),
                                     (r"\bradiograph(?:y)?\b|\bx[ -]ray\b", "xray")):
            value = re.sub(pattern, replacement, value)
        return " ".join(re.findall(r"[a-z0-9]+", value))

    names = [activity.get("title"), activity.get("patient_title")]
    names += [f.get("activity_name") for f in _facts(activity)
              if f.get("fact_type") in {"order", "procedure", "appointment"}]
    target = " " + normal(wording) + " "
    score = 0
    for name in names:
        words = normal(name).split()
        words = [word for word in words if word not in {
            "the", "your", "a", "an", "test", "sample", "specimen", "collection",
            "result", "results", "report", "reports", "requested", "ordered",
            "appointment", "recorded", "care",
        }]
        if words and " " + " ".join(words) + " " in target:
            score = max(score, len(words))
        # A recorded "Left-foot MRI" can be called "MRI" in its plan.
        # A short name must still identify one target among eligible tests.
        if (words and words[-1] in {"mri", "ct", "xray", "ultrasound", "biopsy", "ecg", "eeg", "pcr"}
                and " " + words[-1] + " " in target):
            score = max(score, 1)
    return score


def _test_assignment_target(activity, fact, activities, *, allow_generic=False):
    episodes = {f.get("episode_id") for f in _facts(activity) if f.get("episode_id")}
    tests = [a for a in activities.values()
             if a.get("track_id") == activity.get("track_id") and _is_test_event(a)
             and a.get("status") not in _INACTIVE
             and not (episodes and (other := {f.get("episode_id") for f in _facts(a) if f.get("episode_id")})
                      and episodes.isdisjoint(other))]
    # Evaluate the selected responsibility sentence, not a mixed card title.
    wording = fact.get("responsibility_text") or fact.get("text") or ""
    scores = {a["id"]: _test_name_score(a, wording) for a in tests}
    best = max(scores.values(), default=0)
    if best:
        return {key for key, score in scores.items() if score == best} == {activity.get("id")}
    if not allow_generic:
        return False
    # Only an explicitly generic result-contact title can use the single-test
    # fallback. A call naming another test is not made generic by omission.
    name = str(fact.get("activity_name") or fact.get("patient_title") or "").casefold()
    generic = set(re.findall(r"[a-z]+", name)) - {
        "the", "your", "a", "an", "doctor", "physician", "nurse", "planned", "scheduled",
        "test", "result", "results", "report", "reports", "review", "discussion", "contact", "call",
    }
    pending = [a for a in tests if not any(f.get("fact_type") == "result" for f in _facts(a))]
    # Collection and its booking are steps of obtaining a sample, not extra
    # diagnostic questions alongside the recorded test order.
    investigations = [a for a in pending if not _is_collection(a)]
    if investigations:
        pending = investigations
    return not generic and {a["id"] for a in pending} == {activity.get("id")}


def _waiting_responsibility(item, activity, activities, kind, source_documents=None):
    """Use an active assignment for this object AND this waiting stage."""
    source_keys = set(_refs(item)["source_keys"])
    episodes = {f.get("episode_id") for f in _facts(activity) if f.get("episode_id")}
    terms = _subject_terms(activity)
    candidates = []
    for related in activities.values():
        same_activity = related["id"] == activity.get("id")
        if related.get("track_id") != activity.get("track_id"):
            continue
        if related.get("status") in _INACTIVE or related.get("status") in _DONE and not same_activity:
            continue
        for fact in _facts(related):
            # 专用排期关系必须通过准确版本、身份和逐句证据校验；被新入口
            # 拒绝的关系不能再被旧的文档键匹配捡回，也不能变成报告责任。
            if scoped_scheduling_source(fact, source_documents):
                continue
            if (fact.get("is_negated") or fact.get("status") in _INACTIVE
                    or fact.get("status") in _DONE
                    or (fact.get("instruction_scope") or {}).get("context_basis") == "unresolved"):
                continue
            applicability = related.get("instruction_applicability", {}).get(fact.get("fact_id"), {})
            if applicability.get("state") in {"ended", "upcoming"}:
                continue
            same_source = fact.get("source_key") in source_keys
            same_episode = bool(episodes and fact.get("episode_id") in episodes)
            linked = any(link.get("recordKey") in source_keys for link in fact.get("source_links", []))
            if (episodes and fact.get("episode_id") and not same_episode) or not (
                    same_activity or same_source or same_episode and linked):
                continue
            owner = fact.get("responsible_party", "unknown")
            wording = fact.get("responsibility_text")
            if owner == "unknown" or not wording:
                # Older cached facts may retain an explicit staff assignment
                # only in their work-plan sentence. Copy it; do not name a
                # service or contact arrangement that the sentence does not.
                wording = _text(fact)
                if fact.get("fact_type") != "work_plan" or not re.match(
                        r"^(?:the )?(?:(?:[\w-]+(?: and)?\s+){0,4})?"
                        r"(?:staff|teams?|nurses?|physicians?|doctors?|clinic|service|therapist|surgeon)"
                        r"\s+(?:will|is assigned|are assigned)\b", wording, re.I):
                    continue
                owner = "care_team"
            if not _responsibility_stage_matches(kind, fact, wording):
                continue
            related_by_name = (_test_assignment_target(activity, fact, activities, allow_generic=same_activity)
                               if kind in {"result", "booking"}
                               else bool(terms & _subject_terms({"facts": [fact]})))
            transfer = fact.get("fact_type") == "work_plan" and re.search(
                r"\b(?:escort|take|bring|transfer|transport)\b.{0,60}"
                r"\b(?:theatre|procedure|surgery|operating room)\b", wording, re.I)
            if not related_by_name and (not same_activity or kind in {"result", "booking"}):
                # An escort belongs to a procedure only when this source and
                # episode contain one pending procedure, not several choices.
                pending = {a["id"] for a in activities.values() if any(
                    f.get("fact_type") == "procedure" and f.get("status") in _PLANNED
                    and not f.get("is_negated") and f.get("source_key") in source_keys
                    and (not episodes or f.get("episode_id") in episodes) for f in _facts(a))
                    and a.get("status") not in _DONE | _INACTIVE}
                if not (kind == "recorded" and transfer and same_source and same_episode
                        and pending == {activity.get("id")}):
                    continue
            candidates.append((same_activity, bool(transfer), _time(fact), owner, patient_text(wording), related, fact))
    return max(candidates, key=lambda row: row[:3], default=None)


def _result_phone_responsibility(arrangement, activity, activities):
    """下一通电话只有明确用于该检查结果时，才解释当前等待。"""
    if not arrangement or arrangement.get("track_id") != activity.get("track_id"):
        return None
    contact = arrangement.get("contact") or {}
    if contact.get("mode") != "phone" or not contact.get("who_contacts_whom"):
        return None
    related = activities.get(arrangement.get("activity_id"), {})
    selected_ids = set(arrangement.get("fact_ids") or [])
    plans = [f for f in _facts(related) if not selected_ids or f.get("fact_id") in selected_ids] if related else [{
        **arrangement, "activity_name": arrangement.get("patient_title"),
        "text": arrangement.get("patient_text"),
    }]
    episodes = {f.get("episode_id") for f in _facts(activity) if f.get("episode_id")}
    accepted = []
    for fact in plans:
        if (fact.get("status") in _DONE | _INACTIVE or fact.get("is_negated")
                or fact.get("is_historical")
                or episodes and fact.get("episode_id") and fact["episode_id"] not in episodes):
            continue
        wording = _text(fact) or contact["who_contacts_whom"]
        if not _responsibility_stage_matches("result", fact, wording):
            continue
        if fact.get("fact_type") not in {"appointment", "communication", None}:
            continue
        if not _test_assignment_target(activity, fact, activities, allow_generic=True):
            continue
        accepted.append(fact)
    if not accepted:
        return None
    return {
        "responsible_party": "care_team",
        "responsibility_text": f"{contact['who_contacts_whom']} This call is arranged for the time shown below.",
        "responsibility_activity_id": arrangement.get("activity_id"),
        "responsibility_fact_ids": list(dict.fromkeys(f["fact_id"] for f in accepted if f.get("fact_id")))
                                   or list(arrangement.get("fact_ids", [])),
        "source_keys": list(dict.fromkeys(f["source_key"] for f in accepted if f.get("source_key")))
                       or list(arrangement.get("source_keys", [])),
    }


def build_overview(view: dict, summary: dict, *, result_availability=None) -> dict:
    """Return one evidence-backed focus plus independent action/wait/booking.

    Inputs are not mutated. Existing display cards retain their complete date,
    location, preparation and contact fields in ``next_arrangement``.
    """
    # 来源、事实和历史只读共享；仅复制本次会改写的派生容器，避免
    # 每次首页选择都复制整份长病历和其历史快照。
    local = {**view, "summary": dict(view.get("summary") or {}),
             "tracks": [{**track, "activities": [dict(a) for a in track.get("activities", [])]}
                        for track in view.get("tracks", [])]}
    if local.get("source_documents"):
        refresh_episode_state(local)
    tracks = {t["id"]: t for t in local.get("tracks", [])}
    activities = {a["id"]: {**a, "track_id": t["id"]}
                  for t in tracks.values() for a in t.get("activities", [])}
    annotate_episode_state(list(activities.values()), view.get("as_of"), view.get("source_documents"))
    facts = [(a, f) for a in activities.values() for f in _facts(a)]
    states, closures = {}, {}
    for activity, fact in sorted(facts, key=lambda pair: _time(pair[1])):
        transition = _transition(fact)
        if transition and _time(fact) <= _stamp(view.get("as_of")):
            if transition == "closed":
                care = activity.get("episode_care", {}).get("facts", {}).get(fact.get("fact_id"), {})
                legacy = not fact.get("episode_id") and not view.get("source_documents")
                if care.get("state") != "completed" and not legacy:
                    continue
            states[activity["track_id"]] = (transition, activity, fact)
            if transition == "closed":
                closures[activity["track_id"]] = _time(fact)
    # 病程已明确结束、只剩独立适用的个人说明的分类，首页也按已结束处理；那些说明仍逐条可用。
    closed_tracks = {key for key, t in tracks.items() if t.get("status") == "completed" or episode_recorded_complete(
        [activity for activity in activities.values() if activity["track_id"] == key])}
    # 没有病程元数据的旧显示仍兼容本分类明确结束；新数据不能让
    # 一个病程的结束封掉整类里的其它病程或独立持续护理。
    if not view.get("source_documents"):
        closed_tracks |= set(closures)

    def available(item):
        key = item.get("track_id")
        current = item_care_is_current(item, activities)
        return (current is not False and (key not in closed_tracks or current is True)
                and item.get("status") not in _INACTIVE
                and not item.get("conditional"))

    # Recorded admission/discharge keeps acute care in focus while an unrelated
    # long-term record arrives. A later explicit closure releases this focus.
    settings = [s for key, s in states.items() if key not in closed_tracks and s[0] in {"home", "hospital"}
                and available({"activity_id": s[1]["id"], "track_id": key,
                               "fact_ids": [s[2].get("fact_id")]})]
    if settings:
        setting, setting_activity, setting_fact = max(settings, key=lambda s: _time(s[2]))
        focus = setting_activity["track_id"]
    else:
        setting = setting_activity = setting_fact = None
        candidates = [a for a in activities.values() if available(a) and
                      a.get("activity_type") not in {"background", "administrative"} and
                      any(not f.get("is_negated") for f in _facts(a))]
        known_current = [a for a in candidates if a.get("episode_care", {}).get("state") == "current"]
        if view.get("source_documents"):
            candidates = known_current or candidates
        acute = [a for a in candidates if tracks.get(a["track_id"], {}).get("current_stage") != "ongoing"
                 and a.get("phase") != "ongoing"]
        chosen = max(acute or candidates, key=_time, default={})
        focus = chosen.get("track_id")
        if focus == "general":
            # 页面分类是模型的整理标签。同一明确病程的新说明可能仍标成
            # general；不能因此丢掉该病程已经确认的评估或改看其它疾病。
            episodes = {fact.get("episode_id") for fact in _facts(chosen)
                        if fact.get("episode_id")}
            related_tracks = {activity["track_id"] for activity in activities.values()
                              if activity["track_id"] not in closed_tracks | {"general"}
                              and any(fact.get("episode_id") in episodes
                                      for fact in _facts(activity))} if len(episodes) == 1 else set()
            if len(related_tracks) == 1:
                focus = related_tracks.pop()

    today = _show_preparation_instructions(
        [deepcopy(i) for i in summary.get("today", [])
         if available(i) and item_has_current_patient_task(i, activities)], activities)
    # Shared medical activity kinds choose priority; no disease-specific rules.
    today.sort(key=lambda i: (i.get("track_id") == focus, _action_priority(i),
                            i.get("activity_type") in {"medication", "care"}, _time(i)), reverse=True)
    arrangements = list(summary.get("arrangements", [])) + [summary.get("next_arrangement")]
    arrangements += summary.get("sections", {}).get("scheduled", [])
    if primary := summary.get("primary_next_action"):
        if _is_patient_arrangement(primary, activities):
            arrangements.append(primary)
    arrangements = [deepcopy(i) for i in arrangements if i and available(i) and
                    _is_patient_arrangement(i, activities) and i.get("bucket") != "waiting"]
    scheduled_activity_ids = {item.get("activity_id") for item in arrangements}
    for activity in activities.values():
        if activity.get("id") in scheduled_activity_ids or activity.get("status") not in _PLANNED:
            continue
        item = _item(activity)
        if (not available(activity) or not (item.get("scheduled_start") or item.get("planned_start"))
                or item.get("schedule_role") == "care_note_date"
                or not _is_patient_arrangement(item, activities)):
            continue
        arrangements.append(item)
        scheduled_activity_ids.add(item.get("activity_id"))
    arrangements = list({item.get("activity_id"): item for item in arrangements}.values())
    arrangements.sort(key=lambda i: (i.get("track_id") != focus, arrangement_key(i)))
    next_arrangement = next((item for item in arrangements if item.get("schedule_role") != "care_note_date"), None)

    primary = summary.get("primary_next_action")
    waiting_items = list(summary.get("sections", {}).get("waiting", []))
    if primary and primary.get("bucket") == "waiting":
        waiting_items.append(primary)
    results = summary.get("results", [])
    if result_availability is None:
        result_availability = ResultAvailability(results, list(activities.values()), view.get("source_documents"),
                                                 as_of=view.get("as_of"), report_history=view.get("report_history", ()))

    def report_time(report):
        # A related message/review has its own clock. Mixed activities cannot
        # move the original report's clinical event to the message send time.
        return _stamp(report.get("report_time") or report.get("clinical_time"))

    def care_context_follows_report(fact, report):
        # An occurred-at date does not mean midnight. A discharge or current
        # assessment in the same source provides the current care context even
        # when that note repeats an earlier result with its own charting time.
        return (_time(fact) > report_time(report) or
                fact.get("source_key") in report.get("source_keys", []) and
                _stamp(fact.get("clinical_time") or fact.get("authored_at")) >= report_time(report))

    # Old request facts may survive under a different activity from the sample
    # or report. Never turn every such fact into a fresh waiting card. The raw
    # fallback considers only the latest diagnostic event in the current track;
    # an explicit pending card remains authoritative for another distinct test.
    test_events = [a for a in activities.values() if available(a) and a["track_id"] == focus and
                   _is_test_event(a) and a.get("status") in _PLANNED | _DONE]
    latest_test = max(test_events, key=_time, default=None)
    if latest_test and not result_availability.has_result(latest_test):
        item = _item(result_availability.pending_activity(latest_test))
        # Prefer a completed collection when the request is dated at the same
        # contact; a collection is not a second request for an appointment.
        completed = [a for a in test_events if a.get("status") in _DONE and _time(a) >= _time(latest_test)]
        if completed:
            item = _item(result_availability.pending_activity(max(completed, key=_time)))
        waiting_items.append(item)
    waiting = None
    for item in sorted(waiting_items, key=lambda i: (i.get("track_id") == focus, _time(i)), reverse=True):
        activity = activities.get(item.get("activity_id"), {})
        fs = _facts(activity)
        if (not available(item) or item.get("track_id") != focus
                or result_availability.has_result(activity)):
            continue
        activity = result_availability.pending_activity(activity)
        partial = activity.get("partial_results_available")
        if partial or _explicit_result_wait(item) or (_is_test_event(activity or item) and item.get("status") in _DONE):
            description = _text(item)
            if partial:
                description = f"Some results for {_test_subject(activity or item)} are available. The remaining results have not been recorded yet."
            elif not _explicit_result_wait({"patient_text": description}):
                subject = _test_subject(activity or item)
                completion = "has been collected" if re.search(r"\b(?:sample|specimen)\b", subject, re.I) else "is complete"
                description = f"{subject} {completion}. The result has not been recorded yet."
            waiting = {**_refs(item), "kind": "result", "text": description,
                       "responsible_party": "unknown", "responsibility_text": "The record does not say who will contact you about the result."}
        elif _is_test_event(activity or item) and not (item.get("scheduled_start") or item.get("planned_start")):
            # A real booked sample/test in the same care episode is already a
            # more useful source-backed next step than this old order.
            if any(_booked_test_arrangement_matches(activity, arrangement, activities)
                   for arrangement in arrangements if arrangement.get("track_id") == focus):
                continue
            if activity and _order_collection_referenced(activity, activities):
                continue
            subject = _test_subject(activity or item)
            verb = "have" if re.search(r"\b(?:tests|samples|results|and)\b", subject, re.I) else "has"
            waiting = {**_refs(item), "kind": "booking", "text": f"{subject} {verb} been requested. No date or time has been booked yet.",
                       "responsible_party": "unknown", "responsibility_text": "The record does not say who will arrange the appointment."}
        elif item.get("bucket") == "waiting":
            waiting = {**_refs(item), "kind": "recorded", "text": _text(item),
                       "responsible_party": item.get("responsible_party", "unknown"),
                       "responsibility_text": item.get("responsibility_text") or "The record does not say who is responsible for the next step."}
        if waiting:
            assignment = _waiting_responsibility(item, activity, activities, waiting["kind"], view.get("source_documents"))
            responsibility = None
            if assignment:
                _, _, _, owner, wording, related, fact = assignment
                responsibility = dict(responsible_party=owner, responsibility_text=wording,
                                      responsibility_activity_id=related["id"],
                                      responsibility_fact_ids=[fact["fact_id"]], source_keys=[fact["source_key"]])
            if waiting["kind"] == "result":
                responsibility = _result_phone_responsibility(next_arrangement, activity, activities) or responsibility
            elif waiting["kind"] == "booking":
                responsibility = resolve_scheduling_responsibility(
                    item, activity, activities, view.get("source_documents"), view.get("as_of")) or responsibility
            if responsibility:
                # Select first, then attach evidence once. An overridden
                # candidate must not leave its unrelated references behind.
                waiting["source_keys"] = list(dict.fromkeys([*waiting["source_keys"], *responsibility.pop("source_keys")]))
                waiting.update(responsibility)
                waiting["fact_ids"] = list(dict.fromkeys([*waiting["fact_ids"], *waiting["responsibility_fact_ids"]]))
            break

    pending_report_messages = [report for report in results
                               if report.get("track_id") == focus
                               and report.get("result_contact", {}).get("state") == "scheduled"
                               and report.get("result_contact", {}).get("contact_mode") == "message"]
    if len(pending_report_messages) == 1:
        report = pending_report_messages[0]
        contact = report["result_contact"]
        waiting = {**_refs(contact), "track_id": focus, "kind": "contact",
                   "text": ((contact.get("patient_text") or "Your doctor plans to send a secure message about this result.")
                            + " The message has not been sent yet."),
                   "contact_mode": "message",
                   "responsible_party": "care_team"}

    def home(kind, headline, description, item, reason):
        return {"kind": kind, "headline": headline, "description": description, **_refs(item),
                "stage_label": item.get("stage_label"),
                "responsibility_label": item.get("responsibility_label"),
                "responsibility_text": item.get("responsibility_text"),
                "selection": {"reason": reason, **_refs(item)}}

    alerts = summary.get("assessment_alerts", [])
    corrected = next((a for a in alerts if a.get("corrected") or str(a.get("kind", "")).startswith("corrected")), None)
    # A result repeated in a narrative care note is not, by itself, evidence
    # that a test report has arrived. Keep that note in the record, but reserve
    # the "test result is available" home state for a report or message.
    relevant_results = [r for r in results
                        if r.get("track_id") == focus
                        and r.get("source_kind") != "clinical_recap"]
    latest_result = max(relevant_results, key=report_time, default=None)
    focus_activities = [a for a in activities.values() if a["track_id"] == focus and available(a)]
    latest_time = max((_time(f) for a in focus_activities for f in _facts(a) if not f.get("is_historical")), default=float("-inf"))
    procedures = [a for a in focus_activities if a.get("activity_type") == "procedure" and available(a)
                  and not _is_collection(a)
                  and any(f.get("fact_type") == "procedure" and not f.get("is_negated") for f in _facts(a))]
    day = str(view.get("as_of", ""))[:10]
    completed_procedure = next((a for a in sorted(procedures, key=_time, reverse=True)
                                if a.get("status") in _DONE and
                                min((str(f.get("occurred_at") or f.get("clinical_time", ""))[:10]
                                     for f in _facts(a) if f.get("fact_type") == "procedure" and
                                     f.get("status") in {"performed", "completed"} and
                                     (f.get("occurred_at") or f.get("clinical_time"))), default="") == day), None)
    # 没有将来时间的计划手术，若之后同一病程线已有更晚的已完成记录（数月后的复诊等），
    # 就不能再证明它“现在待做”，不作首页的准备重点。
    latest_done = max((_time(f) for a in focus_activities if a.get("status") in _DONE
                       for f in _facts(a) if not f.get("is_historical")), default=float("-inf"))

    def still_pending(activity):
        if activity.get("planned_start") and str(activity["planned_start"])[:10] >= day:
            return True
        recorded = max((_time(f) for f in _facts(activity)), default=float("-inf"))
        return recorded >= latest_done

    planned_procedure = next((a for a in sorted(procedures, key=_time, reverse=True)
                              if a.get("status") in _PLANNED and still_pending(a) and
                              (not a.get("planned_start") or str(a["planned_start"])[:10] <= day)), None)
    diagnoses = [(a, f) for a, f in facts if a["track_id"] == focus and f.get("fact_type") == "diagnosis"
                 and available({"activity_id": a["id"], "track_id": a["track_id"], "fact_ids": [f.get("fact_id")]})
                 and f.get("status") in {"reported", "suspected", "confirmed"} and not f.get("is_negated")]
    current_diagnoses = {d.get("activity_id") for d in view.get("summary", {}).get("current_diagnoses", [])}
    current = [pair for pair in diagnoses if pair[0]["id"] in current_diagnoses]
    assessment = max(current or diagnoses, key=lambda pair: (_time(pair[1]), pair[1].get("status") == "confirmed"), default=None)
    assessment_description = _text(assessment[1]) if assessment else "Your recorded care instructions are below."
    assessment_context = _assessment_context(assessment, activities, focus, available) if assessment and not latest_result else None
    assessment_follows_result = latest_result and assessment and care_context_follows_report(assessment[1], latest_result)
    setting_follows_result = latest_result and setting_fact and care_context_follows_report(setting_fact, latest_result)
    report_current = latest_result and latest_result.get("review_status") not in {"discussed", "reviewed"} \
        and not (assessment_follows_result or setting_follows_result) and (
        report_time(latest_result) >= latest_time or latest_result.get("review_status") in {"awaiting_discussion", "awaiting_contact"})

    if corrected:
        current_result = corrected.get("current_result")
        corrected_description = (
            "The earlier care instructions are still shown below."
            if current_result else
            "A test report was corrected. The earlier care instructions are still shown below."
        )
        result = home("corrected", "Waiting for your doctor's review", corrected_description, corrected, "explicit_assessment_correction")
    elif assessment_follows_result and not setting:
        context = {**assessment[1], "activity_id": assessment[0]["id"], "track_id": focus}
        result = home("assessment", "What your doctor recorded", assessment_description, context, "current_assessment_after_result")
    elif report_current:
        result = home("result", "Your test result is available", _text(latest_result), latest_result, "latest_result_in_current_care")
    elif completed_procedure:
        result = home("procedure_complete", "Your procedure is complete", _text(_item(completed_procedure)), completed_procedure, "procedure_recorded_complete_today")
    elif planned_procedure:
        result = home("preparation", "Preparing for your procedure", "Follow the recorded preparation instructions below.", planned_procedure, "recorded_procedure_is_pending")
    elif setting == "home":
        result = home("home_care", "Your care at home", "You have been discharged from hospital.",
                      {**setting_fact, "activity_id": setting_activity["id"], "track_id": focus}, "recorded_discharge_not_episode_end")
    elif setting == "hospital":
        result = home("care", "Your hospital care is continuing", "You have been admitted for hospital care. Your recorded care and next steps are below.",
                      {**setting_fact, "activity_id": setting_activity["id"], "track_id": focus}, "recorded_admission_still_current")
    elif today:
        context = {**assessment[1], "activity_id": assessment[0]["id"], "track_id": focus} if assessment else today[0]
        result = home("care", "Your care for now", assessment_description, context, "current_recorded_patient_care")
    elif waiting and not next_arrangement:
        result = home("waiting", "Waiting for your test result" if waiting["kind"] == "result" else "Waiting for the next step",
                      waiting["text"], waiting, "explicit_pending_activity")
    elif next_arrangement:
        scheduled = str(next_arrangement.get("scheduled_start") or "")
        planned_headline = "Your next appointment is planned" if re.fullmatch(r"\d{4}-\d{2}", scheduled) else "Your next appointment"
        result = home("arranged", planned_headline,
                      _text(next_arrangement), next_arrangement, "recorded_patient_arrangement")
    elif focus and focus not in closed_tracks:
        current_care = [activity for activity in focus_activities if _has_current_care_context(activity)]
        if current_care:
            item = max(current_care, key=_time)
            context = {**assessment[1], "activity_id": assessment[0]["id"], "track_id": focus} if assessment else item
            result = home("continuing", "What your doctor recorded" if assessment else "Your care is continuing",
                          assessment_description if assessment else _text(_item(item)), context, "latest_active_recorded_care")
        else:
            result = home("continuing", "Your current plan is not recorded",
                          "The record does not say whether the earlier instructions still apply. Ask your care team before following them.",
                          {"track_id": focus}, "no_current_applicable_care_recorded")
    elif closed_tracks:
        state = max((s for s in states.values() if s[0] == "closed"), key=lambda s: _time(s[2]), default=None)
        item = {**state[2], "activity_id": state[1]["id"], "track_id": state[1]["track_id"]} if state else {}
        result = home("complete", "This care episode is complete", "Your records show no further appointments for this care episode.", item, "recorded_episode_completion")
        # 结束时间取记录里写明结束的那条事实的时间；首页据此区分“刚结束”（30 天内）和“没有进行中的路径”。
        ended = (state[2].get("occurred_at") or state[2].get("clinical_time") or state[2].get("authored_at")) if state else None
        result["ended_at"] = ended or None
    elif not activities:
        # 一条护理记录都没有：患者从来没有过就诊路径（设计稿“没有进行中的路径”）。
        result = home("none", "You have no active care pathways", "", {}, "no_care_pathway_recorded")
    else:
        result = home("assessment", "Your care record has started", "Your next steps have not been recorded yet.", {}, "no_current_plan_recorded")

    patient_actions = [i for i in today if _is_patient_action(i, activities)]
    if patient_actions:
        chosen_action = patient_actions[0]
        action = {"kind": "recorded", "text": _text(chosen_action), **_refs(chosen_action)}
    elif next_arrangement and _is_patient_action(next_arrangement, activities):
        action = {"kind": "arrangement", "text": next_arrangement.get("responsibility_text") or _text(next_arrangement), **_refs(next_arrangement)}
    else:
        action = {"kind": "not_recorded", "text": "There is nothing new for you to do after this update.",
                  **{k: result[k] for k in ["activity_id", "track_id", "fact_ids", "source_keys"]}}
    updates = summary.get("updates", [])
    recent_change = deepcopy(updates[0]) if updates else None
    # Ordinary source events and true changes share the patient-update
    # contract. Do not construct a second, generic "New update" account here.
    result.update(action=action, actions=today, waiting=waiting,
                  next_arrangement=deepcopy(next_arrangement),
                  arrangements=deepcopy(arrangements),
                  recent_change=recent_change,
                  current_stage={"track_id": result.get("track_id"),
                                 "stage": tracks.get(result.get("track_id"), {}).get("current_stage"),
                                 "status": tracks.get(result.get("track_id"), {}).get("status")},
                  continuing_tracks=[{"track_id": key, "title": t.get("title"), "stage": t.get("current_stage")}
                                     for key, t in tracks.items() if key != result.get("track_id") and key not in closed_tracks
                                     and t.get("current_stage") == "ongoing"])
    # The secure-message plan already states who is expected to act. Do not
    # attach the entire physician note as a second owner sentence.
    if (isinstance(result.get("waiting"), dict)
            and result["waiting"].get("kind") == "contact"
            and result["waiting"].get("contact_mode") == "message"):
        # Keep an explicit empty field so the patient-copy pass does not infer
        # an owner sentence from the full physician note.
        result["waiting"]["responsibility_text"] = ""
    if assessment_context:
        result["assessment_context"] = assessment_context
    return result
