"""Source-backed instruction scope, separate from a recorded order's status.

Only the facts in the supplied (proposed or published) view are considered.
There is deliberately no disease, procedure-name or age-of-record heuristic.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
import re
from zoneinfo import ZoneInfo
from .temporal_instructions import annotate_temporal, temporal_fact_lines, unique_instant
from .patient_organization import source_role, source_position, fact_order, care_note_schedule
from .instruction_completion import annotate_instruction_completion
from .instruction_replacement import annotate_instruction_replacements
from .appointment_preparation import annotate_appointment_preparation, annotate_appointment_summaries


VERSION = "instruction-applicability-1.10"
_DONE = {"completed", "performed", "final", "stopped", "cancelled", "refuted", "entered-in-error"}
_INVALID = {"cancelled", "refuted", "entered-in-error"}
_INSTRUCTIONS = {"instruction", "order", "work_plan"}
_INSTRUCTION_CLOSURE_RELATION = "ends-instruction"
_FINNISH = ZoneInfo("Europe/Helsinki")


def _pending_arrangement(fact):
    """A booked patient contact is valid before its event has taken place.

    Its source encounter is where it was arranged, not a scope that cancels the
    later appointment when that encounter ends. The existing lifecycle still
    resolves actual completion, cancellation and replacement separately.
    """
    scope = _dict(fact.get("instruction_scope"))
    return bool(fact.get("fact_type") == "appointment" and fact.get("patient_action")
                and fact.get("status") in {"booked", "planned", "ordered", "active"}
                and scope.get("kind") != "condition" and not scope.get("condition"))


def _dict(value):
    return value.model_dump() if hasattr(value, "model_dump") else value if isinstance(value, dict) else {}


def _is_patient_action_fact(fact, applicability=None):
    """Respect the explicit audience decision on structured preparation clauses."""
    party = (applicability or {}).get("responsible_party", fact.get("responsible_party"))
    patient_use = fact.get("patient_use")
    if patient_use is not None:
        return patient_use == "action" and party == "patient"
    return bool(fact.get("patient_action") or
                party == "patient" and fact.get("fact_type") in _INSTRUCTIONS)


def is_patient_action_fact(fact, applicability=None):
    """Public presentation predicate for an explicit or legacy patient task."""
    return _is_patient_action_fact(fact, applicability)


def _time(fact):
    return fact.get("occurred_at") or fact.get("clinical_time") or fact.get("authored_at") or ""


def _instant(value):
    return unique_instant(value)


def _local_date(value):
    stamp = _instant(value)
    return stamp.astimezone(_FINNISH).date().isoformat() if stamp else str(value or "")


def _before(value, other):
    """Compare only recorded precision; a date's end is not invented midnight."""
    if not value or not other:
        return False
    first, second = _instant(value), _instant(other)
    if first and second:
        return first < second
    a, b = _local_date(value), _local_date(other)
    if not re.fullmatch(r"\d{4}(?:-\d{2}(?:-\d{2})?)?", a):
        return False
    return a < b[:len(a)]


def _live(fact, as_of):
    return (not fact.get("is_historical") and not fact.get("is_negated")
            and fact.get("status") not in _INVALID
            and not _before(as_of, _time(fact)))


def _normal(value):
    return " ".join(re.findall(r"\w+", str(value or "").casefold()))


def _explicitly_ends_instruction(fact, ending, event, pool):
    """Require a source link to the exact instruction before ending it."""
    if (event.get("kind") != "scope_ended" or event.get("scope_kind") != "episode"
            or not fact.get("episode_id") or event.get("reference_id") != fact.get("episode_id")
            or ending.get("episode_id") != fact.get("episode_id")):
        return False
    evidence = [fact.get("text"), fact.get("activity_name"),
                *fact.get("evidence_quotes", []),
                *_dict(fact.get("instruction_scope")).get("evidence_quotes", [])]
    evidence = [_normal(value) for value in evidence if value]
    for link in ending.get("source_links", []):
        if (link.get("relation") != _INSTRUCTION_CLOSURE_RELATION
                or (link.get("recordKey") or link.get("sourceKey") or link.get("targetKey")) != fact.get("source_key")):
            continue
        target_text = _normal(link.get("targetText"))
        if not target_text or not any(target_text in quote for quote in evidence):
            continue
        matches = []
        for candidate in pool:
            if (candidate.get("source_key") != fact.get("source_key")
                    or candidate.get("episode_id") != fact.get("episode_id")
                    or candidate.get("fact_type") != "instruction"
                    or candidate.get("activity_type") != "care"):
                continue
            candidate_evidence = [candidate.get("text"), candidate.get("activity_name"),
                                  *candidate.get("evidence_quotes", []),
                                  *_dict(candidate.get("instruction_scope")).get("evidence_quotes", [])]
            if any(target_text in _normal(value) for value in candidate_evidence if value):
                matches.append(candidate.get("fact_id"))
        if matches == [fact.get("fact_id")]:
            return True
    return False


def _same_context(fact, scope, other, transition):
    """An encounter ID is a parent, never a fabricated operation identifier."""
    kind, ending_kind = scope.get("kind"), transition.get("scope_kind")
    reference, ending_reference = scope.get("reference_id"), transition.get("reference_id")
    encounter, episode = fact.get("encounter_id"), fact.get("episode_id")
    other_encounter, other_episode = other.get("encounter_id"), other.get("episode_id")
    if ending_kind == "episode" and kind == "episode":
        # One episode can include several distinct visits. Its explicit end
        # is matched by episode identity, never by a single visit's identity.
        anchor = reference or episode
        return bool(anchor and ending_reference == anchor
                    and (not episode or episode == anchor)
                    and (not other_episode or other_episode == anchor))
    if encounter and other_encounter and encounter != other_encounter:
        return False
    if episode and other_episode and episode != other_episode:
        return False
    # A documented end of this entire stay also ends a plan explicitly limited
    # to an event within it, but cannot stop a continuing home-care instruction.
    if ending_kind == "encounter" and kind in {"encounter", "event"}:
        anchor = reference if kind == "encounter" else encounter
        return bool(anchor and ending_reference == anchor
                    and (not other_encounter or other_encounter == anchor))
    if ending_kind != kind:
        return False
    if reference and ending_reference:
        if reference != ending_reference:
            return False
    stage, other_stage = _normal(scope.get("stage")), _normal(transition.get("stage"))
    if stage and other_stage and stage != other_stage:
        return False
    if (reference and reference == ending_reference
            and reference in {fact.get("explicit_id"), other.get("explicit_id")}):
        return True
    # 事件名称和同一次住院不足以区分两次同名操作。没有准确事件
    # 身份时可保留待确认；整次住院结束的有据边界由上方单独处理。
    return bool(reference and reference == ending_reference
                and reference not in {encounter, episode, other_encounter, other_episode}
                and (not stage or not other_stage or stage == other_stage))


def _scope_transitions(pool, as_of):
    """同一快照只筛一次真实阶段事件；其它事实不能结束或启动说明。"""
    return [(other, event) for other in pool
            if (event := _dict(other.get("scope_transition"))).get("kind") in {"scope_ended", "stage_reached"}
            and _live(other, as_of) and other.get("status") in {"reported", "confirmed", "performed", "completed", "final"}]


def _resolve_context(fact, pool, as_of, *, scope_transitions=None):
    scope = _dict(fact.get("instruction_scope"))
    result = {"state": "unknown", "reason": "scope_not_recorded",
              "fact_ids": [], "source_keys": [], "scope_text": scope.get("text"),
              "evidence_quotes": list(scope.get("evidence_quotes") or [])}
    if not _live(fact, as_of):
        result.update(state="upcoming" if _before(as_of, _time(fact)) else "ended",
                      reason="not_current_source_fact")
        return result
    if _pending_arrangement(fact):
        result.update(state="current", reason="recorded_pending_arrangement")
        return result
    if not scope:
        return result
    kind = scope.get("kind", "unknown")
    if _before(as_of, scope.get("starts_at")):
        result.update(state="upcoming", reason="recorded_scope_not_started")
        return result
    if _before(scope.get("ends_at"), as_of):
        result.update(state="ended", reason="recorded_scope_end",
                      resolved_at=scope.get("ends_at"),
                      fact_ids=[fact["fact_id"]] if fact.get("fact_id") else [],
                      source_keys=[fact["source_key"]] if fact.get("source_key") else [])
        return result
    candidates = _scope_transitions(pool, as_of) if scope_transitions is None else scope_transitions
    transitions = [(other, event) for other, event in candidates if not _before(_time(other), _time(fact))]
    endings = [(other, event) for other, event in transitions
               if event.get("kind") == "scope_ended" and _same_context(fact, scope, other, event)]
    if endings:
        other, event = max(endings, key=lambda pair: (_time(pair[0]), pair[0].get("fact_id", "")))
        result.update(state="ended", reason="recorded_context_ended",
                      fact_ids=[other["fact_id"]] if other.get("fact_id") else [],
                      resolved_at=_time(other),
                      source_keys=[other["source_key"]] if other.get("source_key") else [],
                      evidence_quotes=list(dict.fromkeys(result["evidence_quotes"] + list(event.get("evidence_quotes") or []))))
        return result
    # A whole episode ending does not prove every instruction in that episode
    # stopped. Any patient instruction can end only through an explicit,
    # quote-targeted link to that one instruction.
    linked_endings = [(other, event) for other, event in transitions
                      if fact.get("fact_type") == "instruction"
                      and fact.get("activity_type") == "care" and fact.get("status") != "conditional"
                      and _explicitly_ends_instruction(fact, other, event, pool)]
    if linked_endings:
        other, event = max(linked_endings, key=lambda pair: (_time(pair[0]), pair[0].get("fact_id", "")))
        result.update(state="ended", reason="recorded_instruction_ended",
                      fact_ids=[other["fact_id"]] if other.get("fact_id") else [],
                      resolved_at=_time(other),
                      source_keys=[other["source_key"]] if other.get("source_key") else [],
                      evidence_quotes=list(dict.fromkeys(result["evidence_quotes"] + list(event.get("evidence_quotes") or []))))
        return result
    if kind == "ongoing":
        result.update(state="current", reason="recorded_continuing_instruction")
        return result
    if kind == "condition":
        if scope.get("context_basis") == "standalone_condition" and scope.get("context_evidence"):
            result.update(state="current", reason="reviewed_standalone_condition")
        else:
            result["reason"] = "instruction_context_needs_review"
    elif kind == "unknown":
        result["reason"] = "recorded_scope_uncertain"
    elif kind in {"encounter", "episode"}:
        # A plan recorded within its named stay/episode is applicable there.
        # This says nothing about which person performs it.
        anchor = scope.get("reference_id") or fact.get("encounter_id" if kind == "encounter" else "episode_id")
        bound_context = fact.get("encounter_id" if kind == "encounter" else "episode_id")
        if anchor and bound_context and anchor == bound_context:
            result.update(state="current", reason="recorded_context_plan")
        else:
            result["reason"] = "referenced_context_not_established"
    elif kind == "time_window":
        if scope.get("context_basis") == "bounded" and not scope.get("ends_at"):
            # 起点不证明永久当前；有限父事件必须保留为主范围。
            result["reason"] = "bounded_window_end_not_established"
        elif scope.get("starts_at") or scope.get("ends_at"):
            result.update(state="current", reason="within_recorded_scope_window")
    elif kind == "event":
        starts = [(other, event) for other, event in transitions
                  if event.get("kind") == "stage_reached" and _same_context(fact, scope, other, event)]
        if starts:
            other, event = max(starts, key=lambda pair: (_time(pair[0]), pair[0].get("fact_id", "")))
            result.update(state="current", reason="recorded_stage_reached",
                          fact_ids=[other["fact_id"]] if other.get("fact_id") else [],
                          source_keys=[other["source_key"]] if other.get("source_key") else [])
        elif (scope.get("context_basis") is None
              and fact.get("patient_action") and fact.get("fact_type") in _INSTRUCTIONS
              and fact.get("status") in {"ordered", "planned", "booked", "active", "conditional"}
              and fact.get("responsible_party") not in {"care_team", "caregiver"}
              and (not scope.get("reference_id") or scope.get("reference_id") in {
                  fact.get("explicit_id"), fact.get("encounter_id")})):
            # 旧范围仍保留原待办兼容。新复核范围必须证明当前阶段或经后续
            # 准备关系核验；patient_action和事件ID都不能单独证明“现在适用”。
            # A recorded pending preparation instruction applies before the
            # event itself starts. This establishes the instruction's intent,
            # never that the operation/transfer has already happened.
            result.update(state="current", reason="recorded_pending_patient_instruction")
        else:
            result["reason"] = "event_scope_not_established"
    return result


def _resolve(fact, pool, as_of, *, scope_transitions=None):
    """先证明所属背景，再显示触发条件；条件从不授权未知背景。"""
    scope = _dict(fact.get("instruction_scope"))
    result = _resolve_context(fact, pool, as_of, scope_transitions=scope_transitions)
    if (result["state"] == "current" and scope.get("context_basis") == "unresolved"):
        result.update(state="unknown", reason="instruction_context_needs_review")
    result["context_state"] = result["state"]
    result["condition_text"] = scope.get("condition")
    if result["state"] == "current" and (scope.get("condition") or fact.get("status") == "conditional"):
        result.update(state="conditional", reason="recorded_condition")
    return result


def annotate_applicability(activities, as_of, source_documents=None):
    """Rebuild derived scope from current view facts without rewriting any fact."""
    pool = [fact for activity in activities for fact in activity.get("facts", [])]
    scope_transitions = _scope_transitions(pool, as_of)
    for activity in activities:
        schedule = care_note_schedule(activity, source_documents)
        activity["schedule_role"] = "care_note_date" if schedule else None
        activity["schedule_role_basis"] = schedule
        activity["record_roles"] = {fact["fact_id"]: source_role(fact, source_documents)
                                    for fact in activity.get("facts", []) if fact.get("fact_id")}
        activity["source_positions"] = {fact["fact_id"]: source_position(fact, source_documents)
                                        for fact in activity.get("facts", []) if fact.get("fact_id")}
        activity["instruction_applicability"] = {
            fact["fact_id"]: _resolve(fact, pool, as_of, scope_transitions=scope_transitions)
            for fact in activity.get("facts", []) if fact.get("fact_id")
            and (fact.get("fact_type") in _INSTRUCTIONS or fact.get("instruction_scope"))}
        for identifier, value in activity["instruction_applicability"].items():
            value["record_role"] = activity["record_roles"][identifier]["record_role"]
            value["responsible_party"] = activity["record_roles"][identifier]["responsible_party"]
    annotate_appointment_preparation(activities, as_of, source_documents or {})
    annotate_temporal(activities, pool, as_of, source_documents)
    annotate_instruction_replacements(activities, pool, as_of, source_documents or {})
    annotate_instruction_completion(activities, pool, as_of, source_documents or {})
    for activity in activities:
        for identifier, value in activity["instruction_applicability"].items():
            role = activity["record_roles"][identifier]
            value["context_state"] = "current" if value.get("state") == "conditional" else value.get("state", "unknown")
            if (value.get("state") != "ended" and role["responsible_party"] == "care_team"
                    and role["record_role"] in {"implementation_receipt", "care_team_plan"}):
                value["reason"] = "care_team_implementation_record" if role["record_role"] == "implementation_receipt" else "care_team_plan"
    annotate_appointment_summaries(activities, as_of, source_documents or {})


def fact_is_current_patient_task(fact, applicability=None):
    if ((applicability or {}).get("display_role") == "recorded_arrangement_summary"
            or fact.get("is_historical") or fact.get("is_negated")
            or fact.get("status") in _DONE | {"conditional"}):
        return False
    if _pending_arrangement(fact):
        return (applicability or {}).get("state") not in {"ended", "upcoming"}
    if (applicability or {}).get("responsible_party", fact.get("responsible_party")) in {"care_team", "caregiver"}:
        return False
    if not _is_patient_action_fact(fact, applicability):
        return False
    scope = _dict(fact.get("instruction_scope"))
    if (scope.get("kind") == "condition" or scope.get("condition")
            or scope.get("kind") == "unknown" and not ((applicability or {}).get("state") == "current"
                and (applicability or {}).get("reason") in {"within_same_prescription_course", "verified_appointment_preparation"})):
        return False
    state = (applicability or {}).get("state")
    if state in {"ended", "upcoming", "conditional"}:
        return False
    if state == "unknown" and (fact.get("instruction_scope")
                              or (applicability or {}).get("reason") == "appointment_preparation_unverified"):
        return False
    # A legacy *explicit* pending patient action keeps its recorded intent,
    # while its scope remains unknown. It is not upgraded to a perpetual plan;
    # normal re-generation supplies reviewed, versioned scope metadata.
    return True


def fact_is_conditional_patient_task(fact, applicability=None):
    if ((applicability or {}).get("display_role") == "recorded_arrangement_summary"
            or fact.get("is_historical") or fact.get("is_negated")
            or fact.get("status") in _DONE
            or (applicability or {}).get("responsible_party", fact.get("responsible_party")) in {"care_team", "caregiver"}
            or (applicability or {}).get("state") != "conditional"):
        return False
    return _is_patient_action_fact(fact, applicability)


def _members(item, activities):
    mapping = activities if isinstance(activities, dict) else {a["id"]: a for a in activities}
    identifiers = list(dict.fromkeys([item.get("activity_id"), *(item.get("activity_ids") or [])]))
    wanted = set(item.get("fact_ids") or ([item["fact_id"]] if item.get("fact_id") else []))
    return [(activity, fact) for identifier in identifiers if (activity := mapping.get(identifier))
            for fact in activity.get("facts", []) if not wanted or fact.get("fact_id") in wanted]


def item_applicability(item, activities):
    rows = [(fact, activity.get("instruction_applicability", {}).get(fact.get("fact_id")))
            for activity, fact in _members(item, activities)
            if not fact.get("is_historical") and not fact.get("is_negated")]
    values = [value for _, value in rows if value]
    if not values:
        return {"state": "unknown", "reason": "scope_not_recorded", "fact_ids": [], "source_keys": [], "scope_text": None}
    order = {"current": 0, "conditional": 1, "upcoming": 2, "unknown": 3, "ended": 4}
    state = min(values, key=lambda value: order.get(value["state"], 3))["state"]
    selected = [value for value in values if value["state"] == state]
    return {"state": state, "reason": selected[0]["reason"],
            "context_state": "current" if state == "conditional" else state,
            "condition_text": " ".join(dict.fromkeys(value["condition_text"] for value in selected if value.get("condition_text"))) or None,
            **({"temporal_item_ids": list(dict.fromkeys(i for value in selected for i in value.get("temporal_item_ids", [])))}
               if any(value.get("temporal_item_ids") for value in selected) else {}),
            "resolved_at": next((value.get("resolved_at") for value in selected if value.get("resolved_at")), None),
            "scope_text": " ".join(dict.fromkeys(value["scope_text"] for value in selected if value.get("scope_text"))) or None,
            "fact_ids": sorted({i for value in selected for i in value.get("fact_ids", [])}),
            "source_keys": sorted({i for value in selected for i in value.get("source_keys", [])})}


def current_patient_item(item, activities):
    """Keep only eligible source facts; a mixed card cannot lend its owner."""
    members = _members(item, activities)
    eligible = [(a, f) for a, f in members
                if fact_is_current_patient_task(f, a.get("instruction_applicability", {}).get(f.get("fact_id")))]
    if not eligible:
        return None
    result = deepcopy(item)
    result["applicability"] = item_applicability(result, activities)
    if len(eligible) == len(members) and not any(temporal_fact_lines(a, f) is not None for a, f in eligible):
        return result
    result = _with_members(result, eligible)
    result.update(responsibility_label="You", responsibility_text=None,
                  patient_action=True, responsible_party="patient")
    result["applicability"] = item_applicability(result, activities)
    return result


def item_has_current_patient_task(item, activities):
    return any(fact_is_current_patient_task(fact, activity.get("instruction_applicability", {}).get(fact.get("fact_id")))
               for activity, fact in _members(item, activities))


def conditional_patient_item(item, activities):
    """条件卡只呈现被选中的条件事实，不能借整张卡的旧准备或其它行动。"""
    members = [(activity, fact) for activity, fact in _members(item, activities)
               if fact_is_conditional_patient_task(
                   fact, activity.get("instruction_applicability", {}).get(fact.get("fact_id")))]
    if not members:
        return None
    result = _with_members(item, members)
    result.update(bucket="conditional", conditional=True,
                  status="conditional", status_label="Only if needed")
    result["applicability"] = item_applicability(result, activities)
    return result


def recorded_patient_item(item, activities):
    """Keep patient instructions, including limits that still need clarification.

    Staff-only monitoring belongs in dated care history. It cannot become an
    ongoing patient-care card just because it is a repeated measurement.
    """
    members = _members(item, activities)
    retained = [(a, f) for a, f in members if not f.get("is_historical") and not f.get("is_negated")
                and not a.get("recorded_arrangement_summaries", {}).get(f.get("fact_id"), {}).get("verified")
                and f.get("status") not in _DONE
                and a.get("record_roles", {}).get(f.get("fact_id"), {}).get("responsible_party", f.get("responsible_party")) not in {"care_team", "caregiver"}
                and _is_patient_action_fact(f, a.get("instruction_applicability", {}).get(f.get("fact_id")))]
    if not retained:
        return None
    result = (deepcopy(item) if len(retained) == len(members) and len(retained) < 2
              and not any(temporal_fact_lines(a, f) is not None for a, f in retained)
              else _with_members(deepcopy(item), retained))
    result["applicability"] = item_applicability(result, activities)
    return result


def uncertain_patient_item(item, activities):
    result = recorded_patient_item(item, activities)
    if result is None:
        return None
    members = [(a, f) for a, f in _members(result, activities)
               if f.get("fact_type") in _INSTRUCTIONS and f.get("instruction_scope")
               and _is_patient_action_fact(f, a.get("instruction_applicability", {}).get(f.get("fact_id")))
               and a.get("instruction_applicability", {}).get(f.get("fact_id"), {}).get("state") == "unknown"]
    if not members:
        return None
    result = _with_members(result, members)
    result["applicability"] = item_applicability(result, activities)
    result.update(responsibility_label=None, responsibility_text=None, patient_action=False)
    return result


def patient_information_item(item, activities):
    """Keep non-staff facts in the legacy information entrance as well."""
    members = _members(item, activities)
    retained = [(a, f) for a, f in members if a.get("record_roles", {}).get(f.get("fact_id"), {}).get(
        "responsible_party", f.get("responsible_party")) not in {"care_team", "caregiver"}]
    if members and not retained:
        return None
    result = _with_members(item, retained) if len(retained) != len(members) else deepcopy(item)
    result["applicability"] = item_applicability(result, activities)
    return result


def context_item(item, activities):
    """Exclude ended fact scopes from a current-care card, preserving history."""
    members = _members(item, activities)
    remaining = [(a, f) for a, f in members if not f.get("is_historical") and not f.get("is_negated")
                 and a.get("instruction_applicability", {}).get(f.get("fact_id"), {}).get("state") not in {"ended", "upcoming"}]
    if members and not remaining:
        return None
    result = deepcopy(item)
    result["applicability"] = item_applicability(result, activities)
    if len(remaining) != len(members) or any(temporal_fact_lines(a, f) is not None for a, f in remaining):
        result = _with_members(result, remaining)
        result["applicability"] = item_applicability(result, activities)
    return result


def _with_members(item, members):
    """Rebuild every derived clinical field after changing card membership."""
    result = deepcopy(item)
    members = sorted(members, key=lambda pair: (pair[1].get("authored_at") or "",
                     pair[0].get("source_positions", {}).get(pair[1].get("fact_id"), 10**9), fact_order(pair[1])))
    result["fact_ids"] = sorted({f["fact_id"] for _, f in members if f.get("fact_id")})
    if len(result["fact_ids"]) == 1:
        result["fact_id"] = result["fact_ids"][0]
    else:
        result.pop("fact_id", None)
    result["source_keys"] = sorted({f["source_key"] for _, f in members if f.get("source_key")})
    result["activity_ids"] = list(dict.fromkeys(a["id"] for a, _ in members))
    result["activity_id"] = result["activity_ids"][0]
    result["record_roles"] = {f["fact_id"]: deepcopy(a.get("record_roles", {}).get(f["fact_id"], {}))
                              for a, f in members if f.get("fact_id")}
    lines = []
    for a, f in members:
        # 条件说明仍须完整可读；是否属于现在必须做的任务由成员资格判断，
        # 不能靠清空文字来区分。未来和结束的部分仍不进入当前卡片。
        derived = temporal_fact_lines(a, f, ("current", "conditional", "unknown"))
        lines.extend(derived if derived is not None else [
            (a.get("patient_display") or {}).get("fact_copy", {}).get(f.get("fact_id"))
            or f.get("patient_text") or f.get("text", "")])
    lines = list(dict.fromkeys(lines))
    titles = list(dict.fromkeys(f.get("patient_title") or f.get("activity_name") for _, f in members
                               if f.get("patient_title") or f.get("activity_name")))
    title = titles[0] if len(titles) == 1 else "Care instructions"
    result.update(title=title, patient_title=title, patient_text=lines[0] if lines else "Recorded instructions", text=lines[0] if lines else "Recorded instructions",
                  detail=None, texts=lines, instruction_lines=lines, facts_text=lines,
                  preparation=[], location=None, contact={}, display_kind="instructions",
                  concept_keys=sorted({key for _, fact in members for key in fact.get("concept_keys", [])}))
    for key in ("medicine_summary", "medicine_items", "care_team_instruction_lines", "dressing_summary",
                "responsibility", "responsibility_label", "responsibility_text", "local_start_time",
                "local_end_time", "local_arrival_time", "arrival_time", "scheduled_start", "scheduled_end"):
        result.pop(key, None)
    return result
