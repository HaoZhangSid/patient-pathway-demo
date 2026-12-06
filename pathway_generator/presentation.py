"""Presentation groups preserve every medical activity's independent identity."""
from collections import defaultdict
from functools import lru_cache
from copy import deepcopy
from hashlib import sha256
from datetime import datetime, timezone
import re
from zoneinfo import ZoneInfo
from .patient_copy import (
    patient_title as _copy_title, patient_text as _copy_text,
    source_responsibility,
    reuse_patient_text,
)
from .extraction import validated_patient_wording, reuse_wording_validation
from .plain_language import LANGUAGE_VERSION, language_issues, term_explanations
from .patient_explanations import load_patient_explanations
from .knowledge_matching import EXPLANATION_AUDIENCES, match_explanations, match_explanations_by_audience, activity_concepts
from .overview import build_overview
from .report_association import associate_reports, retained_report_versions, unresolved_report_events
from .report_context import add_report_care_context
from .result_availability import ResultAvailability
from .arrangement_resolution import unconfirmed_contact_contexts
from .temporal_instructions import temporal_fact_lines, temporal_context
from .instruction_context import build_instruction_contexts
from .episode_state import refresh_episode_state
from .projection import refresh_next_actions
from .patient_organization import information_groups, current_gaps, unresolved_medication_gaps, fact_order, arrangement_key, preparation_binding, explicit_plan_parent
from .instruction_applicability import (
    annotate_applicability, current_patient_item, context_item,
    item_applicability, item_has_current_patient_task, recorded_patient_item, uncertain_patient_item, patient_information_item,
    conditional_patient_item, is_patient_action_fact,
)

# Bump the derived-display contract when patient-facing fields change. This
# makes already saved demo views rebuild their summary on the next read, so a
# newly added patient action cannot remain hidden in an older snapshot.
PRESENTATION_VERSION = "generic-patient-overview-2.16.23"
FINNISH_TIME = ZoneInfo("Europe/Helsinki")


def recorded_date(value: str | None) -> str:
    if not value: return ""
    if "T" in value:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(FINNISH_TIME).date().isoformat()
    return value


@reuse_patient_text
@reuse_wording_validation
def add_care_steps(view: dict, knowledge_snapshot: dict | None = None) -> dict:
    # Saved views may contain an earlier display contract. Recompute derived
    # cards from facts before the summary reuses them; clinical fields stay.
    # Very old saved views may not have the phase field at all. A knowledge
    # publication must still be readable for them, but should not rewrite
    # their existing patient summary just because a newer display contract is
    # unavailable. New projections always include phase and take the full
    # recomputation path below.
    activities = [activity for track in view.get("tracks", [])
                  for activity in track.get("activities", [])]
    if activities and any("phase" not in activity for activity in activities):
        if knowledge_snapshot is not None:
            catalog = knowledge_snapshot["explanations"]
            for activity in activities:
                by_audience = match_explanations_by_audience(activity, catalog)
                activity["explanation_ids_by_audience"] = by_audience
                activity["explanation_ids"] = list(by_audience["patient"])
            view.setdefault("summary", {})["knowledge_snapshot_id"] = knowledge_snapshot["snapshot_id"]
        view.setdefault("patient_summary", {})["profile_items"] = build_profile_items(view)
        return view
    annotate_applicability(activities, view.get("as_of"), view.get("source_documents"))
    refresh_episode_state(view)
    if view.get("source_documents"):
        refresh_next_actions(view)
    for track in view["tracks"]:
        for activity in track["activities"]:
            activity.pop("patient_display", None)
            activity.pop("patient_item", None)
    for track in view["tracks"]:
        buckets = defaultdict(list)
        for activity in track["activities"]:
            date = recorded_date(activity.get("clinical_time"))
            encounters = sorted({f["encounter_id"] for f in activity["facts"] if f.get("encounter_id")})
            # A display group says these items were recorded in the same visit
            # and date. It never asserts that two tests/procedures are one action.
            key = ("visit", encounters[0], date) if len(encounters) == 1 else ("recorded-date", date)
            buckets[key].append(activity)
        steps = []
        for key, activities in buckets.items():
            sources = sorted({k for a in activities for k in a["source_keys"]})
            phase_counts = defaultdict(int)
            for a in activities: phase_counts[a["phase"]] += 1
            phase = max(phase_counts, key=phase_counts.get)
            label = {"assessment":"Assessment and recorded findings", "investigation":"Tests and results", "treatment":"Treatment and care", "recovery":"Recovery and follow-up", "ongoing":"Ongoing care", "other":"Recorded care"}[phase]
            date = key[-1]
            steps.append({"id": "step-"+sha256(repr((view["patient_id"], track["id"], key)).encode()).hexdigest()[:20],
                "title": label, "clinical_date": date or None, "grouping": "same_recorded_visit_and_date" if key[0]=="visit" else "same_recorded_date",
                "encounter_id": key[1] if key[0]=="visit" else None, "activity_ids": [a["id"] for a in activities],
                "activity_count": len(activities), "source_keys": sources,
                **_step_patient_fields(activities, track["activities"])})
        track["steps"] = sorted(steps, key=lambda s: (s["clinical_date"] or "", s["clinical_time"] or "", s["latest_clinical_time"] or "", s["id"]))
    view["summary"]["care_step_count"] = sum(len(t["steps"]) for t in view["tracks"])
    view["summary"]["presentation_version"] = PRESENTATION_VERSION
    display_context = {}
    view["patient_summary"] = build_patient_summary(view, _display_context=display_context)
    view["patient_summary"]["profile_items"] = build_profile_items(view)
    for track in view["tracks"]:
        track["journey"] = _journey_cards(track, view)
    _apply_patient_copy(view, knowledge_snapshot)
    # Select from the readable, source-backed cards. The browser receives one
    # choice of current situation and responsibility, rather than guessing it.
    _attach_overview(view, view["patient_summary"], result_availability=display_context["result_availability"])
    add_report_care_context(view, view["patient_summary"])
    # 报告护理说明在首页之后才生成；这些是明确的显示副本，使用同一
    # 表达规则，不递归触及报告事件、来源或证据。
    activities = _activity_map(view)
    for report in view["patient_summary"].get("results", []):
        context = report.get("care_context") or {}
        _copy_patient_item(context, activities)
        for action in context.get("actions", []):
            _copy_patient_item(action, activities)
        for action in (report.get("report_follow_up") or {}).get("arrangements", []):
            _copy_patient_item(action, activities)
    _attach_instruction_contexts(view, activities)
    return view


def _attach_instruction_contexts(view: dict, activities: dict) -> None:
    """把有准确依据的安全和询问说明带到同一入口，不借给它任务状态。"""
    contexts = build_instruction_contexts(list(activities.values()), view.get("source_documents") or {}, view.get("as_of"))
    facts = {fact.get("fact_id"): fact for activity in activities.values() for fact in activity.get("facts", [])}

    def attach(item):
        if not isinstance(item, dict):
            return
        selected = [contexts[identifier] for identifier in item.get("fact_ids", []) if identifier in contexts]
        if len(selected) != 1:
            item.pop("instruction_context", None)
            return
        context = deepcopy(selected[0])
        for row in context["context_items"]:
            row["patient_text"] = _fact_patient_text(facts[row["fact_id"]])
        item["instruction_context"] = context

    for activity in activities.values():
        attach(activity.get("patient_display"))
    summary = view["patient_summary"]
    for name in ("today", "upcoming_instructions", "ended_instructions", "follow_up_information"):
        for item in summary.get(name, []):
            attach(item)
    for items in summary.get("sections", {}).values():
        for item in items:
            attach(item)
    for result in summary.get("results", []):
        for item in result.get("care_context", {}).get("actions", []):
            attach(item)


def _attach_overview(view: dict, summary: dict, *, result_availability=None) -> dict:
    overview = build_overview(view, summary, result_availability=result_availability)
    overview["arrangement_notes"] = deepcopy(summary.get("arrangement_notes", []))
    activities = _activity_map(view)
    _copy_patient_item(overview, activities)
    _attach_explanation_ids(overview, activities)
    for key in ("action", "waiting", "next_arrangement", "recent_change"):
        _copy_patient_item(overview.get(key), activities)
        _attach_explanation_ids(overview.get(key), activities)
    for item in overview.get("actions", []):
        _copy_patient_item(item, activities)
        _attach_explanation_ids(item, activities)
    summary["overview"] = overview
    summary["home"] = overview
    summary["next_arrangement"] = overview["next_arrangement"]
    summary["arrangements"] = overview.get("arrangements", summary.get("arrangements", []))
    summary["today"] = overview["actions"]
    stage = overview.get("current_stage") or {}
    if stage.get("track_id"):
        track = next((t for t in view.get("tracks", []) if t.get("id") == stage["track_id"]), {})
        summary["current_stage"] = dict(stage, track_title=track.get("title"))
    return summary


_ACTUAL_STATUSES = {"performed", "final", "completed"}
# A recorded result is visible before a report is marked final. This does not
# make a reported diagnosis or a merely planned procedure completed.
_RESULT_STATUSES = _ACTUAL_STATUSES | {"reported"}
_TERMINAL_STATUSES = {"completed", "performed", "final", "stopped", "cancelled", "refuted"}


def _patient_text(value: str) -> str:
    """Remove record labels, never rewrite a medical assertion or instruction."""
    return re.sub(r"^(?:Preparation|Follow-up instructions|Follow-up booking|Home-care handover|Collection instructions|Result contact plan|Booking and arrival):\s*", "", value or "", flags=re.I).strip()


def _fact_patient_text(fact: dict) -> str:
    """Use a checked source rewrite without replacing the source assertion."""
    candidate = validated_patient_wording(fact).get("patient_text")
    # A cached wording candidate has already passed the conservative checks,
    # but it still uses the same clinical terms as the source. Apply the small,
    # deterministic patient-language rules to that candidate too; the source
    # fact and its evidence remain unchanged.
    return _copy_text(candidate) if candidate else _copy_text(_patient_text(fact.get("text", "")))


def _source_excerpt_patient_text(text: str, pairs: list[tuple[dict, dict]]) -> str:
    """完整引文唯一对应某项事实时，复用该事实已核对的患者表达。"""
    def normal(value):
        # 来源中的栏目名不是医疗断言。只移除开头独立的栏目标签，
        # 不做子串或模糊匹配，以免把长引文误当成其中一条事实。
        value = re.sub(r"^[A-Za-z][A-Za-z -]{1,40}:\s*", "", value.strip())
        return " ".join(value.split())

    wanted = normal(text)
    matches = {}
    for _, fact in pairs:
        if normal(fact.get("text", "")) != wanted:
            continue
        matches[fact.get("fact_id") or id(fact)] = fact
    if len(matches) == 1:
        candidate = validated_patient_wording(next(iter(matches.values()))).get("patient_text")
        if candidate:
            return _copy_text(candidate)
    return _copy_text(_patient_text(text))


def _current_fact_lines(activity: dict, fact: dict) -> list[str]:
    # 按需说明在有效期内保持可读，但不会因此变成无条件的患者任务。
    # 任务归类仍依据原始条件和适用状态；未来与结束文字仍留在各自入口。
    derived = temporal_fact_lines(activity, fact, ("current", "conditional"))
    if derived is not None:
        return [_copy_text(line) for line in derived]
    relative = activity.get("relative_fact_copy", {}).get(fact.get("fact_id"))
    return [_copy_text(relative["display_text"])] if relative else [_fact_patient_text(fact)]


def _activity_patient_title(activity: dict) -> str | None:
    # A title for one fact must not describe a whole bundled note as that fact.
    if activity.get("display_kind") in {"context", "instructions"}:
        return None
    facts = activity.get("facts", [])
    controlling = [fact for fact in facts if fact.get("text") == activity.get("text")]
    candidates = controlling or sorted(facts, key=lambda fact: fact.get("authored_at") or "", reverse=True)
    for fact in candidates:
        title = validated_patient_wording(fact).get("patient_title")
        if title:
            return title
    return None


def _medical_item_type(activity: dict) -> str:
    """Shared display modules describe recorded matters, independently of disease."""
    kind = activity.get("activity_type") or "care"
    facts = activity.get("facts", [])
    if kind == "test" and any(fact.get("fact_type") == "result" for fact in facts):
        return "test_result"
    if kind == "contact":
        return "appointment" if activity.get("status") not in _ACTUAL_STATUSES and any(
            fact.get("fact_type") == "appointment" for fact in facts) else "encounter"
    return {"care": "care_plan", "measurement": "observation"}.get(kind, kind)


def _detail_name(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.casefold())


def _detail_values(activity: dict) -> dict[str, str]:
    result = {}
    for fact in sorted(activity.get("facts", []), key=lambda row: row.get("authored_at") or ""):
        for detail in fact.get("details", []):
            if detail.get("value"):
                result[_detail_name(detail.get("name", ""))] = str(detail["value"])
    return result


def _preparation_targets(candidate: dict, activities: list[dict]) -> list[str]:
    """An explicitly named preparation note can accompany one recorded booking.

    Model extraction may give it a normal care card. Resolve the association
    conservatively; a shared document by itself is not an appointment identity.
    """
    notes = [fact for fact in candidate.get("facts", [])
             if fact.get("fact_type") == "instruction" and not fact.get("is_historical")
             and fact.get("status") not in {"cancelled", "stopped", "refuted"}
             and re.search(r"prepar|arrival|bring|check.?in", fact.get("activity_name", ""), re.I)]
    if not notes:
        return []
    words = lambda value: set(re.findall(r"[a-z0-9]+", value.casefold())) - {
        "your", "the", "a", "an", "for", "to", "and", "preparation", "arrival", "instructions", "appointment"}
    scored = []
    for target in activities:
        if target.get("id") == candidate.get("id") or target.get("track_id") != candidate.get("track_id"):
            continue
        if not set(target.get("source_keys", [])).intersection(candidate.get("source_keys", [])):
            continue
        target_facts = [fact for fact in target.get("facts", []) if fact.get("fact_type") == "appointment"
                        and fact.get("status") in {"booked", "planned", "ordered"}]
        if not target_facts:
            continue
        scopes = set(target.get("episode_ids", [])); note_scopes = set(candidate.get("episode_ids", []))
        if scopes and note_scopes and scopes.isdisjoint(note_scopes):
            continue
        score = max((len(words(note.get("activity_name", "")) & words(fact.get("activity_name", "")))
                     for note in notes for fact in target_facts), default=0)
        if score:
            scored.append((score, target["id"]))
    if not scored:
        return []
    best = max(score for score, _ in scored)
    return [identifier for score, identifier in scored if score == best]


def _is_date_only_discharge_follow_up(activity: dict, activities: list[dict]) -> bool:
    """Recognize a narrative mention, without asserting a booking identity.

    A patient wording title is optional and must not turn an imprecise mention
    in a discharge note into a second, fully specified appointment.
    """
    start = activity.get("planned_start") or ""
    if (len(start) != 10 or activity.get("activity_type") != "contact"
            or any(fact.get("explicit_id") for fact in activity.get("facts", []))
            or _detail_values(activity).get("arrangementid")):
        return False
    discharge_source = any(
        fact.get("source_key") in activity.get("source_keys", []) and fact.get("fact_type") in {"care_transition", "outcome"}
        and re.search(r"discharg.{0,60}home|discharge home", fact.get("text", ""), re.I)
        for candidate in activities for fact in candidate.get("facts", [])
    )
    return discharge_source


def _appointment_subjects(activity: dict) -> set[str]:
    """Only named original appointment subjects can corroborate display context."""
    generic = {"a", "an", "the", "your", "appointment", "review", "follow", "up",
               "visit", "call", "planned", "arranged", "booked", "clinic"}
    subjects = set()
    for fact in activity.get("facts", []):
        if fact.get("fact_type") != "appointment" or fact.get("is_historical") or fact.get("is_negated"):
            continue
        words = re.findall(r"[a-z0-9]+", fact.get("activity_name", "").casefold())
        if set(words) - generic:
            subjects.add(" ".join(words))
    return subjects


def _plain_title(activity: dict, activities: list[dict] | None = None) -> str:
    if activity.get("recorded_assessment_references"):
        diagnoses = [fact for fact in activity.get("facts", []) if fact.get("fact_type") == "diagnosis"]
        if diagnoses and all(fact.get("fact_id") in activity["recorded_assessment_references"] for fact in diagnoses):
            return "Earlier assessment withdrawn by your doctor"
    approved = activity.get("patient_wording_overrides") or {}
    if approved.get("title"):
        return approved["title"]
    title = activity.get("title") or "Care information"
    patient_title = _activity_patient_title(activity)
    # A rescheduling fact can carry a generic patient title such as
    # "Appointment moved". That describes the change, not the care activity
    # the patient is being asked to find in the next-arrangement card. Keep
    # the subject of a booked nurse call when the same activity still has the
    # original appointment evidence attached to it.
    activity_text = " ".join([
        title, patient_title or "",
        *(str(fact.get("activity_name") or "") for fact in activity.get("facts", [])),
        *(str(fact.get("patient_title") or "") for fact in activity.get("facts", [])),
        *(str(fact.get("text") or "") for fact in activity.get("facts", [])),
    ])
    if (activity.get("activity_type") == "contact"
            and any(fact.get("fact_type") == "appointment" for fact in activity.get("facts", []))
            and re.search(r"\bnurse follow-up (?:telephone )?call\b", activity_text, re.I)):
        return "Nurse follow-up call"
    if patient_title:
        earlier = activity.get("assessment_currency") == "historical" or all(
            fact.get("is_historical") for fact in activity.get("facts", []) if fact.get("fact_type") == "diagnosis"
        ) and any(fact.get("fact_type") == "diagnosis" for fact in activity.get("facts", []))
        return "Earlier assessment: " + patient_title if earlier and activity.get("activity_type") == "diagnosis" else patient_title
    if re.fullmatch(r"Rest and fluid intake", title, re.I):
        return "Rest and drink fluids"
    if re.fullmatch(r"Symptom.relief medication instructions", title, re.I):
        return "Symptom relief"
    # This record is advice, not a named prescription. Keep the patient
    # heading honest even when the source system used a generic medication
    # title for the instruction.
    if (re.search(r"symptom.?relief", activity_text, re.I)
            and re.search(r"no specific (?:medicine|product).{0,30}(?:dose|recorded|listed)", activity_text, re.I)):
        return "Symptom relief"
    if activity.get("activity_type") == "contact" and re.search(
        r"\bnurse follow-up (?:telephone )?call\b",
        " ".join([title, *(fact.get("text", "") for fact in activity.get("facts", []))]),
        re.I,
    ):
        return "Nurse follow-up call"
    plain_names = {
        "in-person assessment disposition": "Same-day visit arranged",
        "removable forefoot off-loading device provision": "Protective shoe provided",
        "off-loading shoe and crutch fitting": "Shoe and crutches fitted",
        "left plantar wound drainage and operative debridement": "Foot wound surgery",
        "peripheral intravenous line insertion": "Drip inserted",
        "hospital discharge home": "Discharged home",
        "hospital admission for foot infection": "Admission for the foot infection",
        "discharge wound-plan handover": "Your wound-care plan",
        "off-loading device use and weight-bearing instructions": "Walking with your protective shoe",
        "post-anaesthesia recovery assessment": "Recovery after anaesthesia",
        "diabetes self-management competency review": "Review of your diabetes care skills",
        "insulin backup safety review": "Review of your backup insulin plan",
        "fever resolution": "Fever settled",
        "stable glucose monitoring schedule": "Blood glucose checks in hospital",
        "mri insulin pump suspension": "Insulin pump pause for MRI",
    }
    if title.casefold() in plain_names:
        return plain_names[title.casefold()]
    # Names are shortened, without adding an explanation from outside the
    # maintained knowledge library or changing the recorded result.
    if re.search(r"nasopharyngeal.*(?:sample|specimen).*collection", title, re.I):
        return "Nose sample collection"
    if re.search(r"respiratory.*(?:pcr|virus).*panel|(?:pcr|virus).*respiratory.*panel", title, re.I):
        return "Respiratory virus test"
    if re.search(r"influenza", title, re.I) and re.search(r"pcr.*panel|panel.*pcr", title, re.I):
        return "Respiratory virus test"
    if activity.get("display_kind") == "instructions" and any(
        fact.get("activity_name") == "Off-loading and walking restrictions"
        for fact in activity.get("facts", [])
    ):
        return "Walking with your protective shoe"
    if activity.get("display_kind") == "instructions":
        return "Care instructions"
    if re.search(r"pneumonia assessment", title, re.I) and not any(fact.get("fact_type") == "diagnosis" for fact in activity.get("facts", [])):
        return "Chest assessment findings"
    if activity.get("display_kind") == "context":
        return "Reported symptoms and findings" if any(fact.get("fact_type") == "symptom" for fact in activity.get("facts", [])) else "Health background and findings"
    if activity.get("status") == "suspected" and activities:
        name = set(re.findall(r"[a-z0-9]+", title.casefold())) - {"suspected", "possible", "assessment", "diagnosis", "confirmed"}
        for candidate in activities:
            if candidate.get("track_id") != activity.get("track_id") or (candidate.get("clinical_time") or "") <= (activity.get("clinical_time") or ""):
                continue
            other = set(re.findall(r"[a-z0-9]+", candidate.get("title", "").casefold()))
            if name and name.issubset(other) and any(fact.get("fact_type") == "diagnosis" and fact.get("status") == "confirmed" and not fact.get("is_negated") for fact in candidate.get("facts", [])):
                title = "Earlier assessment: " + title
                break
    title = re.sub(r"\bPhysician\b", "Doctor", title, flags=re.I)
    title = re.sub(r"\btelephone\b", "phone", title, flags=re.I)
    return title


def _patient_status_label(activity: dict) -> str | None:
    arrangement = activity.get("arrangement_context") or {}
    if arrangement.get("state") in {"past_unconfirmed", "completion_unconfirmed"}:
        return arrangement["status_label"]
    status = activity.get("status")
    diagnoses = [fact for fact in activity.get("facts", []) if fact.get("fact_type") == "diagnosis"]
    if diagnoses and (activity.get("assessment_currency") in {"historical", "earlier"}
                      or all(fact.get("is_historical") for fact in diagnoses)):
        return "Earlier clinician assessment"
    if status == "confirmed":
        current_diagnoses = [fact for fact in diagnoses if not fact.get("is_negated")]
        if activity.get("activity_type") == "diagnosis" and current_diagnoses:
            if any(re.search(r"\bassessment\b", fact.get("activity_name", ""), re.I) for fact in current_diagnoses):
                return "Clinician's assessment"
            return "Confirmed diagnosis"
        return "Recorded by your care team"
    if status == "suspected":
        return "Possible diagnosis"
    if activity.get("activity_type") == "test" and any(
            fact.get("fact_type") == "result" and fact.get("status") in _RESULT_STATUSES
            for fact in activity.get("facts", [])):
        return "Report available" if status == "final" else "Result recorded"
    if status == "refuted":
        return "Not confirmed" if activity.get("activity_type") == "diagnosis" else "Recorded decision"
    return {"booked": "Booked", "planned": "Planned", "ordered": "Requested", "completed": "Completed", "performed": "Completed", "active": "Ongoing", "conditional": "Only if needed", "stopped": "Earlier plan ended", "cancelled": "Cancelled", "reported": "Recorded"}.get(status)


def _source_ref(activity: dict, facts: list[dict] | None = None) -> dict:
    facts = activity.get("facts", []) if facts is None else facts
    return {
        "activity_id": activity.get("id"),
        "track_id": activity.get("track_id"),
        "fact_ids": sorted({fact["fact_id"] for fact in facts if fact.get("fact_id")}),
        "source_keys": sorted({fact["source_key"] for fact in facts if fact.get("source_key")} or set(activity.get("source_keys", []))),
    }


def _compact_preparation(rows: list[str]) -> list[str]:
    # Source records may repeat the same instruction once with a trailing
    # full stop and once without it. Treat that as one patient-facing line,
    # while keeping differences in times, conditions, or wording intact.
    rows = list(dict.fromkeys(rows))
    seen_normalized = set()
    normalized_rows = []
    for row in rows:
        key = re.sub(r"[.!?]+$", "", " ".join(str(row).casefold().split()))
        if key and key in seen_normalized:
            continue
        if key:
            seen_normalized.add(key)
        normalized_rows.append(row)
    rows = normalized_rows
    # Structured arrangements sometimes repeat an entire preparation paragraph
    # alongside the original short instructions. Prefer the short instructions
    # only when together they contain its substantive words, numbers and
    # negations; never truncate or rewrite a dose or a fasting restriction.
    result = []
    scaffolding = {"the", "a", "an", "and", "to", "of", "for", "was", "were", "is", "are", "patient", "nurse", "asked", "told", "physician", "preparation", "instructions", "requested", "her", "his"}
    for row in sorted(rows, key=len):
        tokens = set(re.findall(r"[a-z0-9]+", row.casefold())) - scaffolding
        covered = set(re.findall(r"[a-z0-9]+", " ".join(result).casefold())) - scaffolding
        protected = {token for token in tokens if any(char.isdigit() for char in token) or token in {"no", "not", "never", "without", "before", "after", "until"}}
        if len(row) > 100 and tokens and len(tokens & covered) / len(tokens) >= .8 and protected.issubset(covered):
            continue
        result.append(row)
    return result


def _practical_preparation(rows: list[str], activity: dict, location: str | None) -> list[str]:
    """Remove repeated booking logistics, keeping actions, restrictions and conditions."""
    result = []
    for row in rows:
        for sentence in re.split(r"(?<=[.!?])\s+(?=[A-Z])|\n+", _patient_text(row)):
            sentence = sentence.strip()
            if not sentence:
                continue
            # These administrative sentences do not ask the patient to prepare.
            if re.fullmatch(r"The (?:district|community) nurse will receive the discharge wound plan\.?", sentence, re.I):
                continue
            for clause in re.split(r";\s*", sentence):
                clause = clause.strip()
                # The triage note records three separate things the patient
                # must do on arrival. Split that one long sentence so a
                # tired reader can scan it without losing any instruction.
                if (re.search(r"bring identification", clause, re.I)
                        and re.search(r"(?:follow|use) (?:the )?respiratory entrance signs", clause, re.I)
                        and re.search(r"tell reception", clause, re.I)):
                    result.extend([
                        "Bring identification and your medicine list.",
                        "Follow the respiratory entrance signs.",
                        "Tell reception you have fever and cough when you arrive.",
                    ])
                    continue
                patient_action = re.search(r"\b(?:bring|wear|leave|keep|avoid|do not|don't|no|not|unless|if|before|after|until|fasting|fast|food|water|drink|eat|take|dose|medicine|insulin|metal|implant|wheelchair|check in|arrive|tell|use the|call)\b", clause, re.I)
                booking_logistics = re.search(r"\b(?:booked|booking|accepted the referral|appointment is at|visit is at)\b", clause, re.I)
                if booking_logistics and (activity.get("planned_start") or location) and not patient_action:
                    continue
                if (activity.get("activity_type") in {"contact", "care", "communication"}
                        and re.search(r"\bno fasting\b.{0,50}\b(?:these|ordered) tests\b", clause, re.I)):
                    continue
                if re.fullmatch(r"the nurse will call (?:the confirmed contact|you) before arrival\.?", clause, re.I):
                    continue
                if clause:
                    result.append(clause[0].upper() + clause[1:])
    result = _compact_preparation(result)
    # A longer booking paragraph can repeat a short instruction that was also
    # extracted from a related appointment record. Keep the long paragraph's
    # distinct details (for example an earlier sample-collection time), but
    # remove only the repeated clause when it is already shown separately.
    short_rows = [row for row in result if len(row) <= 150]
    for index, row in enumerate(result):
        if len(row) <= 150:
            continue
        cleaned = row
        for short in short_rows:
            body = re.sub(r"[.!?]+$", "", " ".join(short.split())).strip()
            if not body or len(body) >= len(cleaned):
                continue
            pattern = re.compile(
                rf"(?i)(?P<prefix>[.;])?\s*{re.escape(body)}[.!?]?(?=\s|$)"
            )
            if pattern.search(cleaned):
                cleaned = pattern.sub(
                    lambda match: match.group("prefix") if match.group("prefix") == "." else "",
                    cleaned,
                )
        cleaned = re.sub(r"\s+", " ", cleaned).strip(" ;")
        if cleaned:
            result[index] = cleaned
    short_no_fasting = any(re.fullmatch(r"No fasting (?:was|is) requested(?: for sample collection| for this (?:wound )?review)?\.?", row, re.I) for row in result)
    if short_no_fasting:
        # A semicolon may have separated a duplicated booking paragraph into
        # a long slot-and-fasting clause after the earlier compacting pass.
        result = [row for row in result if not (
            re.search(r"(?:sample.collection slot|appointment|visit).{0,40}booked", row, re.I)
            and re.search(r"no fasting (?:was|is) requested", row, re.I)
            and not re.search(r"bring|wear|metal|implant|food|water|medicine|dose|wheelchair|sedation|contrast|do not walk|unless|\bif\b", row, re.I))]
    if any(re.fullmatch(r"No fasting is requested\.?", row, re.I) for row in result):
        result = [row for row in result if not re.fullmatch(r"No fasting is requested for this (?:wound )?review\.?", row, re.I)]
    return result


LOCAL_TIME_FIELDS = ("local_start_time", "local_end_time", "local_arrival_time",
                     "local_time_note", "local_time_fact_id", "local_time_source_key")


def _recorded_local_appointment_times(activity: dict) -> dict:
    """Preserve evidenced Finnish clock times when no UTC offset is written.

    The product uses Europe/Helsinki by default. Keep source dates intact and
    never borrow times from a different appointment or an earlier revision.
    """
    result = dict.fromkeys(LOCAL_TIME_FIELDS)
    date = activity.get("planned_start") or ""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        return result
    candidates = [fact for fact in activity.get("facts", [])
                  if fact.get("fact_type") == "appointment"
                  and not fact.get("is_historical") and not fact.get("is_negated")
                  and fact.get("status") not in {"cancelled", "stopped", "refuted", "entered-in-error"}
                  and fact.get("scheduled_start") == date]
    planning_id = activity.get("planning_fact_id")
    if planning_id:
        candidates = [fact for fact in candidates if fact.get("fact_id") == planning_id]
    if len(candidates) != 1:
        return result
    fact = candidates[0]
    evidence = [quote for quote in fact.get("evidence_quotes", []) if isinstance(quote, str) and quote.strip()]
    if not evidence:
        return result
    names = {"scheduled local start time": "local_start_time",
             "scheduled local end time": "local_end_time",
             "arrival local time": "local_arrival_time"}
    values = defaultdict(set)
    for detail in fact.get("details", []):
        key = names.get(str(detail.get("name", "")).strip().casefold())
        value = str(detail.get("value", "")).strip()
        quote = detail.get("evidence_quote")
        if (not key or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", value)
                or not isinstance(quote, str) or not quote.strip()
                or not any(quote in source for source in evidence)
                or not re.search(r"(?<!\d)" + re.escape(value) + r"(?!\d)", quote)):
            continue
        values[key].add(value)
    for key, options in values.items():
        if len(options) == 1:
            result[key] = next(iter(options))
    if any(result[key] for key in names.values()):
        result.update(local_time_note="Finnish local time", local_time_fact_id=fact.get("fact_id"),
                      local_time_source_key=fact.get("source_key"))
    return result


def _finnish_display_time(value: str | None, local_clock: str | None) -> str | None:
    """Resolve a display-only Finnish clock using that date's UTC offset."""
    if not value or not local_clock or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return value
    local = datetime.fromisoformat(value + "T" + local_clock)
    candidates = {}
    for fold in (0, 1):
        aware = local.replace(tzinfo=FINNISH_TIME, fold=fold)
        utc = aware.astimezone(timezone.utc)
        if utc.astimezone(FINNISH_TIME).replace(tzinfo=None) == local:
            candidates[utc] = aware
    # A skipped/repeated daylight-saving clock has no unique instant.
    return next(iter(candidates.values())).isoformat() if len(candidates) == 1 else value


def _arrangement_display_times(activity: dict, local_times: dict) -> tuple[str | None, str | None]:
    start = _finnish_display_time(activity.get("planned_start"), local_times.get("local_start_time"))
    end = _finnish_display_time(activity.get("planned_end"), local_times.get("local_end_time"))
    # Some sources retain their date in scheduled_start and both exact clocks
    # in evidenced details. The recorded end of that same-day window must be
    # considered before calling its start an earlier arrangement.
    date = activity.get("planned_start") or ""
    local_end = local_times.get("local_end_time")
    if not end and re.fullmatch(r"\d{4}-\d{2}-\d{2}", date) and local_end:
        local_start = local_times.get("local_start_time")
        if not local_start or local_end >= local_start:
            end = _finnish_display_time(date, local_end)
    return start, end


def patient_display(activity: dict, activities: list[dict] | None = None) -> dict:
    """Source-bound display fields shared by home cards and step details.

    This is deliberately a small whitelist. Raw extractor fields, internal
    identifiers and revision metadata do not become patient-facing details.
    """
    activities = activities or []
    facts = activity.get("facts", [])
    details = _detail_values(activity)
    text = " ".join(fact.get("text", "") for fact in facts)
    source_facts = list(facts)
    location = details.get("location") or details.get("place") or None
    if location:
        for key in ("building", "reception", "floor", "room", "address"):
            part = details.get(key)
            if part and part.casefold() not in location.casefold():
                location += ", " + part
    home_visit = bool(location and re.search(r"^(?:patient(?:'s)? home|home)(?:\s*[;,]|$)", location, re.I))
    modality_unknown = bool(location and re.search(r"modality unknown", location, re.I))
    if home_visit:
        location = "At your home"
    elif modality_unknown:
        location = re.sub(r"\s*[;,]?\s*modality unknown\.?", "", location, flags=re.I).strip()
    if location and re.search(r"same building", location, re.I):
        # Resolve an explicit relative location only if the preceding same-day
        # care has exactly one named location. Preserve its supporting facts.
        named = []
        for candidate in activities:
            if candidate.get("id") == activity.get("id") or candidate.get("track_id") != activity.get("track_id"):
                continue
            if recorded_date(candidate.get("clinical_time")) != recorded_date(activity.get("clinical_time")):
                continue
            if (candidate.get("clinical_time") or "") > (activity.get("clinical_time") or ""):
                continue
            place = _detail_values(candidate).get("location", "")
            if place and not re.search(r"same building|telephone|phone|home|not recorded", place, re.I):
                named.append((place.split(",")[0].strip(), candidate))
        names = {place for place, _ in named}
        if len(names) == 1:
            location = re.sub(r"same building(?:'s)?[ ,]*", next(iter(names)) + ", ", location, flags=re.I)
            source_facts.extend(fact for _, candidate in named for fact in candidate.get("facts", []))

    preparation = []
    preparation_items = []
    future_preparation_items = []
    preparation_scope_checked = False
    has_booking = any(fact.get("fact_type") == "appointment" for fact in facts)
    candidates = [activity]
    for candidate in activities:
        if candidate.get("id") == activity.get("id"):
            continue
        if candidate.get("track_id") != activity.get("track_id") or candidate.get("phase") != activity.get("phase"):
            continue
        if not set(candidate.get("source_keys", [])) & set(activity.get("source_keys", [])):
            continue
        if candidate.get("display_kind") == "instructions" or _preparation_targets(candidate, activities) == [activity.get("id")]:
            candidates.append(candidate)
    for candidate in candidates:
        named_booking_preparation = (candidate.get("id") != activity.get("id")
                                     and _preparation_targets(candidate, activities) == [activity.get("id")])
        for fact in candidate.get("facts", []):
            if candidate.get("recorded_arrangement_summaries", {}).get(fact.get("fact_id"), {}).get("verified"):
                # 混合安排摘要不是出行准备或一条当前任务，日时待定也
                # 不能因为存进了preparation字段就成为“如何准备”。
                preparation_scope_checked = True
                source_facts.append(fact)
                continue
            if fact.get("patient_use") is not None and fact.get("patient_use") != "action":
                # Structured preparation was already split by actor. Keep a
                # staff/caregiver task or unassigned clause out of the
                # patient's own visit-preparation checklist.
                source_facts.append(fact)
                continue
            instruction = fact.get("text", "")
            if fact.get("fact_type") == "instruction" and re.search(r"fasting|fast\b|no solid food|clear water|bring|identification|reception|arriv|travel|prepare|preparation|metal|implant|transfer|walk on|wear|clothing", instruction, re.I):
                # 只有整条说明都只是“无需空腹／无需特别准备”这类告知时才算非行动说明；
                # 混有“带上药物清单”等要求的说明仍按原有核实规则处理，不能借此变成当前准备。
                non_action_pattern = (r"\b(?:no|without|not)\s+fast(?:ing)?\b|\bfasting\s+(?:was|is)\s+not\s+requested\b|"
                                      r"\bno\s+special\s+preparation\b")
                sentences = [part.strip() for part in re.split(r"(?<=[.!?;])\s+", instruction) if part.strip()]
                non_action_preparation = bool(sentences) and all(re.search(non_action_pattern, part, re.I) for part in sentences)
                # Conditional contact instructions are a different component,
                # not preparation for attending the appointment.
                if not re.search(r"if no call|if .*call.*(?:miss|arriv)|callback", instruction, re.I):
                    derived = temporal_fact_lines(candidate, fact)
                    applicability = candidate.get("instruction_applicability", {}).get(fact.get("fact_id"), {})
                    if (has_booking and applicability.get("state") == "unknown"
                            and not named_booking_preparation and not non_action_preparation):
                        # 个别准备未能核对时留在其记录旁说明，不能借预约
                        # Booked状态把它升级为当前准备，也不能再由details复活。
                        preparation_scope_checked = True
                        source_facts.append(fact)
                        continue
                    # A separate preparation card may be shown with its single
                    # explicitly named booking; it does not change the fact's
                    # underlying unknown applicability or task status.
                    if derived is not None:
                        preparation.extend(derived)
                        preparation_items.extend(deepcopy(item) for item in candidate["temporal_instructions"][fact["fact_id"]]["items"] if item["state"] == "current")
                        # A future requirement stays visible on its own named
                        # booking, without becoming a task to perform now.
                        reference = (fact.get("instruction_scope") or {}).get("reference_id")
                        same_event = reference and any(row.get("explicit_id") == reference for row in facts)
                        if same_event and activity.get("planned_start") and activity.get("status") in {"planned", "ordered", "booked"}:
                            future_items = [deepcopy(item) for item in candidate["temporal_instructions"][fact["fact_id"]]["items"] if item["state"] == "upcoming"]
                            future_preparation_items.extend(future_items)
                            preparation.extend(item["display_text"] for item in future_items)
                    elif applicability.get("state") not in {"ended", "upcoming"} or non_action_preparation:
                        preparation.append(_patient_text(instruction))
                    source_facts.append(fact)
    preparation_resolved = preparation_scope_checked or any(candidate.get("temporal_instructions") for candidate in candidates)
    if not preparation and details.get("preparation") and not preparation_resolved:
        raw = _patient_text(details["preparation"])
        # A preparation paragraph may also contain an unsupported callback
        # promise. Keep only its non-contact sentences in this compact card.
        preparation.extend(sentence.strip() for sentence in re.split(r"(?<=[.!?])\s+", raw) if sentence.strip() and not re.search(r"callback|through this care record|if no call", sentence, re.I))
    preparation = _practical_preparation(preparation, activity, location)
    if location:
        # Directions already have a dedicated, fully qualified location row.
        # Do not repeat them as preparation unless the sentence also contains
        # something the patient must bring or do before the visit.
        preparation = [row for row in preparation if not re.search(r"^(?:proceed|go) to", row, re.I) or re.search(r"bring|fast|wear|metal|implant|food|water|medicine|dose|wheelchair|do not walk", row, re.I)]
    short_fasting = any(len(row) < 100 and re.search(r"fasting", row, re.I) for row in preparation)
    if short_fasting:
        preparation = [row for row in preparation if not (
            len(row) > 100 and re.search(r"(?:slot|appointment).{0,30}booked|sample.collection slot", row, re.I)
            and not re.search(r"bring|wear|metal|implant|food|water|medicine|dose|wheelchair|sedation|contrast|do not walk", row, re.I)
        )]

    is_phone = bool(re.search(r"telephone|phone", location or "", re.I) or re.search(r"\b(?:telephone|phone)\b|\bcall\b", activity.get("title", ""), re.I))
    who = None
    if home_visit and re.search(r"nurse will call.{0,60}before arrival", text, re.I):
        who = "The nurse will call before visiting you at home."
    if is_phone and (activity.get("planned_start") or activity.get("status") in {"booked", "planned"}):
        if re.search(r"(?:physician|doctor).{0,70}(?:will|would|planned to|plans to).{0,20}call", text, re.I):
            who = "The doctor called you." if activity.get("status") in _ACTUAL_STATUSES else "The doctor will call you."
        elif re.search(r"nurse follow-up (?:telephone )?call|nurse.{0,30}(?:will|would).{0,15}call", text, re.I):
            who = "The nurse called you." if activity.get("status") in _ACTUAL_STATUSES else "The nurse will call you."
    kind = details.get("kind", "")
    meaning = details.get("periodmeaning", "")
    period_label = "Expected call window" if kind == "expected_contact_window" else "Call window" if is_phone and activity.get("planned_end") else "Start time" if is_phone and activity.get("planned_start") else "Appointment time"
    if activity.get("planned_start") and len(activity["planned_start"]) < 10:
        period_label = "Planned review month" if len(activity["planned_start"]) == 7 else "Planned review year"
    if "contact_window" in meaning and not is_phone:
        period_label = "Arrival window"
    selected = [fact for fact in facts if fact.get("fact_type") not in {"context", "symptom", "measurement"}]
    selected.sort(key=lambda fact: (fact.get("authored_at") or "", fact.get("fact_type") in {"appointment", "communication"}), reverse=True)
    if activity.get("status") in _ACTUAL_STATUSES:
        # A completed booking may retain its original plan plus a completion
        # annotation. The actual procedure is the useful current description.
        selected.sort(key=lambda fact: (
            not (fact.get("fact_type") == "procedure" and fact.get("status") in _ACTUAL_STATUSES
                 and not fact.get("is_negated") and not fact.get("is_historical")),
            fact.get("activity_name") != activity.get("title")))
    selected_fact = next((fact for fact in selected if fact.get("text") and len(fact.get("text", "")) < 500), None)
    patient_lines = _current_fact_lines(activity, selected_fact) if selected_fact else []
    patient_text = " ".join(patient_lines) if selected_fact else _patient_text(activity.get("text", ""))
    local_times = _recorded_local_appointment_times(activity)
    scheduled_start, scheduled_end = _arrangement_display_times(activity, local_times)
    arrangement = deepcopy(activity.get("arrangement_context"))
    historical_preparation = []
    historical_contact_text = None
    if arrangement and not arrangement["is_current_arrangement"]:
        # A passed start/window does not prove the appointment happened. Its
        # old logistics remain readable as history, never as fresh directions.
        historical_preparation, preparation = preparation, []
        preparation_resolved = True
        preparation_items, future_preparation_items = [], []
        if arrangement["state"] in {"past_unconfirmed", "completion_unconfirmed", "cancelled", "stopped"}:
            historical_contact_text, who = who, None
        if arrangement["state"] in {"past_unconfirmed", "completion_unconfirmed"}:
            patient_text = arrangement["notice"]
    return {
        **_source_ref(activity, source_facts),
        "item_type": _medical_item_type(activity),
        "applicability": item_applicability({"activity_id": activity.get("id")}, {activity.get("id"): activity}),
        "record_roles": deepcopy(activity.get("record_roles", {})),
        "schedule_role": activity.get("schedule_role"),
        "schedule_role_basis": deepcopy(activity.get("schedule_role_basis")),
        "concept_keys": list(activity.get("concept_keys", [])),
        "episode_ids": list(activity.get("episode_ids", [])),
        "patient_title": _plain_title(activity, activities),
        "patient_text": (activity.get("patient_wording_overrides") or {}).get("patient_explanation") or patient_text,
        "patient_wording_overrides": deepcopy(activity.get("patient_wording_overrides") or {}),
        "status_label": _patient_status_label(activity),
        "arrangement_context": arrangement,
        "location": location,
        "preparation": preparation,
        "historical_preparation": historical_preparation,
        "historical_contact_text": historical_contact_text,
        "preparation_resolved": preparation_resolved,
        "preparation_items": preparation_items,
        "future_preparation_items": future_preparation_items,
        "temporal_context_items": [item for candidate in candidates for item in temporal_context(candidate)],
        "contact": {"mode": "home_visit" if home_visit else "phone" if is_phone else None if modality_unknown else "in_person" if location else None,
                    "who_contacts_whom": who, "period_label": period_label,
                    "modality_note": "How this review takes place is not yet recorded." if modality_unknown else None},
        "scheduled_start": scheduled_start,
        "scheduled_end": scheduled_end,
        "arrival_time": _finnish_display_time(activity.get("arrival_time"), local_times.get("local_arrival_time")),
        **local_times,
        "clinical_time": activity.get("clinical_time"),
        "activity_type": activity.get("activity_type"),
        "phase": activity.get("phase"),
        "facts_text": list(dict.fromkeys(line for fact in facts if fact.get("text") for line in _current_fact_lines(activity, fact))),
        "medicine_summary": _medicine_summary(activity, [activity]) if activity.get("activity_type") == "medication" else None,
    }


def _activity_map(view: dict) -> dict:
    return {
        activity["id"]: activity
        for track in view.get("tracks", [])
        for activity in track.get("activities", [])
    }


def _summary_action(action: dict, activity: dict | None, bucket: str, related: list[dict] | None = None) -> dict:
    """Keep the source wording, while giving the patient one useful label."""
    item = dict(action)
    item["bucket"] = bucket
    item["title"] = activity.get("title") if activity else action.get("text")
    item["detail"] = action.get("text") if activity and activity.get("title") != action.get("text") else None
    item["display_kind"] = activity.get("display_kind") if activity else None
    related = related or [action]
    item["fact_ids"] = sorted({fact_id for row in related for fact_id in row.get("fact_ids", [row.get("fact_id")]) if fact_id})
    item["source_keys"] = sorted({key for row in related for key in row.get("source_keys", [])})
    item["texts"] = list(dict.fromkeys(row.get("text", "") for row in related if row.get("text")))
    if activity:
        display = activity.get("patient_display") or patient_display(activity)
        item.update({key: value for key, value in display.items() if key not in {"fact_ids", "source_keys", "facts_text"}})
        if bucket != "conditional":
            item["fact_ids"] = sorted(set(item["fact_ids"]) | set(display.get("fact_ids", [])))
            item["source_keys"] = sorted(set(item["source_keys"]) | set(display.get("source_keys", [])))
        item["patient_text"] = _patient_text(action.get("text", ""))
        item["clinical_time"] = activity.get("clinical_time")
        if bucket == "conditional":
            scoped = conditional_patient_item(item, {activity["id"]: activity})
            if scoped:
                item = scoped
        if bucket == "information":
            item["patient_title"] = "Symptom relief"
            item["patient_text"] = "This record does not name a medicine or dose. If you do not remember what the clinician told you, ask a nurse before using a medicine."
            item["needs_medication_confirmation"] = True
            item["responsibility_label"] = None
            item["responsibility_text"] = None
        if item.get("contact", {}).get("mode") == "phone":
            source_text = " ".join([action.get("text", ""), *(fact.get("text", "") for fact in activity.get("facts", []))])
            missed_call = re.search(
                r"if\s+(?:no call (?:arrived|comes|has come)|you have not received the call)\s+by\s+(\d{1,2}:\d{2}).{0,100}?request\s+(?:a\s+)?nurse callback",
                source_text, re.I,
            )
            if missed_call:
                item["patient_missed_call_text"] = (
                    f"If you have not received the call by {missed_call.group(1)}, ask for a nurse to call you back."
                )
        # A symptom-relief instruction can be classified as a current action
        # rather than an information item. It still must not look like a
        # prescription when the source has no product or dose.
        combined = " ".join([item.get("title", ""), item.get("patient_text", ""), *item.get("texts", [])])
        selected_facts = [fact for fact in activity.get("facts", [])
                          if bucket != "conditional" or fact.get("fact_id") in item["fact_ids"]]
        source_text = " ".join([combined, activity.get("text", "") if bucket != "conditional" else "",
                                 *(fact.get("text", "") for fact in selected_facts)])
        # A source may say only “use symptom relief as discussed” without
        # containing the explicit phrase “no medicine or dose”. Treat that as
        # an incomplete medication reference only when the activity itself has
        # no named medicine or dose. This keeps the patient-facing warning and
        # the direct callback entry point available after a saved view is rebuilt.
        details = _detail_values(activity)
        missing_medication_details = not details.get("medication") and not details.get("dose")
        if (re.search(r"symptom.?relief", source_text, re.I)
                and missing_medication_details
                and (re.search(r"no specific (?:medicine|product|medication).{0,40}(?:dose|recorded|listed)", source_text, re.I)
                     or re.search(r"use symptom relief|symptom relief as discussed", source_text, re.I))):
            item["patient_title"] = "Symptom relief"
            item["patient_text"] = "This record does not name a medicine or dose. If you do not remember what the clinician told you, ask a nurse before using a medicine."
            item["needs_medication_confirmation"] = True
            item["responsibility_label"] = None
            item["responsibility_text"] = None
    if (item.get("arrangement_context") or {}).get("state") in {"past_unconfirmed", "completion_unconfirmed"}:
        item["patient_text"] = item["text"] = item["arrangement_context"]["notice"]
        item["texts"] = [item["patient_text"]]
        item.pop("patient_missed_call_text", None)
        item.update(patient_action=False, responsibility_label=None, responsibility_text=None)
    return item


def _completed_specimen_sources(activity: dict, activities: list[dict]) -> list[dict]:
    if _test_concept(activity) != "respiratory-pcr":
        return []
    sources = []
    for candidate in activities:
        if candidate.get("id") == activity.get("id") or candidate.get("track_id") != activity.get("track_id"):
            continue
        if candidate.get("status") not in _ACTUAL_STATUSES or candidate.get("activity_type") not in {"test", "procedure"}:
            continue
        text = " ".join([candidate.get("title", ""), *(fact.get("activity_name", "") + " " + fact.get("text", "") for fact in candidate.get("facts", []))])
        if not re.search(r"\b(?:specimen|sample)\b", text, re.I):
            continue
        if set(activity.get("source_keys", [])) & set(candidate.get("source_keys", [])):
            sources.append(candidate)
    return sources


def _summary_activity(activity: dict, bucket: str = "waiting", completed_specimens: list[dict] | None = None) -> dict:
    facts = activity.get("facts", [])
    item = {
        "activity_id": activity.get("id"),
        "track_id": activity.get("track_id"),
        "title": activity.get("title"),
        "text": activity.get("text"),
        "status": activity.get("status"),
        "phase": activity.get("phase"),
        "activity_type": activity.get("activity_type"),
        "bucket": bucket,
        "planned_start": activity.get("planned_start"),
        "planned_end": activity.get("planned_end"),
        "arrival_time": activity.get("arrival_time"),
        "source_keys": list(activity.get("source_keys", [])),
        "fact_ids": [fact.get("fact_id") for fact in facts if fact.get("fact_id")],
    }
    if completed_specimens:
        item.update({
            "title": "PCR test result",
            "text": "The sample was collected and sent to the laboratory. The result has not arrived yet.",
            "status": "waiting",
            "source_keys": sorted(set(item["source_keys"]) | {key for sample in completed_specimens for key in sample.get("source_keys", [])}),
            "fact_ids": sorted(set(item["fact_ids"]) | {fact.get("fact_id") for sample in completed_specimens for fact in sample.get("facts", []) if fact.get("fact_id")}),
        })
    display = activity.get("patient_display") or patient_display(activity)
    item.update({key: value for key, value in display.items() if key not in {"fact_ids", "source_keys", "facts_text"}})
    if completed_specimens:
        item["patient_title"] = "Waiting for your test result"
        item["patient_text"] = item["text"]
    return item


def _ended_patient_instruction_items(activities: list[dict]) -> list[dict]:
    """Keep explicitly ended patient instructions reachable in care history."""
    items = []
    for activity in activities:
        for fact in activity.get("facts", []):
            identifier = fact.get("fact_id")
            applicability = activity.get("instruction_applicability", {}).get(identifier, {})
            replaced = applicability.get("reason") == "recorded_instruction_replaced"
            role = activity.get("record_roles", {}).get(identifier, {})
            if (fact.get("fact_type") not in ({"instruction", "order"} if replaced else {"instruction"}) or not identifier
                    or fact.get("is_historical") or fact.get("is_negated")
                    or applicability.get("state") != "ended"
                    or applicability.get("reason") not in {
                        "recorded_scope_end", "recorded_context_ended", "recorded_instruction_ended",
                        "recorded_instruction_completion", "recorded_instruction_replaced",
                        "recorded_contact_arrangement_completed", "recorded_scheduling_stage_ended",
                        "recorded_waiting_event_ended"
                    }
                    or role.get("responsible_party", fact.get("responsible_party")) in {"care_team", "caregiver"}
                    or not (replaced or is_patient_action_fact(fact, applicability))):
                continue
            wording = _fact_patient_text(fact)
            single = {**activity, "facts": [fact]}
            items.append({
                "activity_id": activity["id"], "activity_ids": [activity["id"]],
                "track_id": activity.get("track_id"), "title": fact.get("activity_name") or activity.get("title"),
                "patient_title": fact.get("patient_title") or _plain_title(single, activities),
                "patient_text": wording, "text": fact.get("text"), "texts": [wording],
                "facts_text": [wording], "instruction_lines": [wording],
                "fact_id": identifier, "fact_ids": [identifier],
                "source_keys": list(dict.fromkeys([fact["source_key"], *applicability.get("source_keys", [])])),
                "applicability": deepcopy(applicability), "bucket": "information",
                "history_only": True, "display_kind": "instructions",
                "status": fact.get("status"), "phase": activity.get("phase"),
                "clinical_time": fact.get("clinical_time"),
                "recorded_at": fact.get("authored_at") or fact.get("clinical_time"),
            })
    return items


def _upcoming_patient_instruction_items(activities: list[dict]) -> list[dict]:
    """未来说明单独可见，不能借整卡内容变成现在必须做的任务。"""
    items = []
    for activity in activities:
        for fact in activity.get("facts", []):
            identifier = fact.get("fact_id")
            applicability = activity.get("instruction_applicability", {}).get(identifier, {})
            role = activity.get("record_roles", {}).get(identifier, {})
            if (not identifier or fact.get("fact_type") not in {"instruction", "order"}
                    or fact.get("is_historical") or fact.get("is_negated")
                    or fact.get("status") in _TERMINAL_STATUSES
                    or applicability.get("state") != "upcoming"
                    or role.get("responsible_party", fact.get("responsible_party")) in {"care_team", "caregiver"}
                    or not is_patient_action_fact(fact, applicability)):
                continue
            lines = temporal_fact_lines(activity, fact, ("upcoming",))
            if lines is None:
                lines = [_fact_patient_text(fact)]
            lines = list(dict.fromkeys(line for line in lines if line))
            if not lines:
                continue
            single = {**activity, "facts": [fact], "patient_display": None}
            item = _summary_activity(single, bucket="upcoming")
            scope = fact.get("instruction_scope") or {}
            item.update(
                activity_ids=[activity["id"]], fact_id=identifier, fact_ids=[identifier],
                source_keys=[fact["source_key"]],
                patient_title=fact.get("patient_title") or _plain_title(single),
                patient_text=lines[0], text=lines[0], texts=lines,
                facts_text=lines, instruction_lines=lines,
                applicability=deepcopy(applicability),
                starts_at=scope.get("starts_at"), ends_at=scope.get("ends_at"),
                status_label="Starts later", display_kind="instructions",
                future_instruction=True, hide_activity_time=True,
                patient_action=False, responsibility_label=None, responsibility_text=None,
                preparation=[], contact={}, location=None,
                scheduled_start=None, scheduled_end=None, arrival_time=None,
                local_start_time=None, local_end_time=None, local_arrival_time=None,
            )
            items.append(item)
    return sorted(items, key=lambda item: (item.get("starts_at") or "", item.get("fact_id") or ""))


def _is_repeated_monitoring_plan(activity: dict) -> bool:
    """Repeated observations are a care plan, not one outstanding lab report.

    This changes only the patient's grouping. The recorded order stays an
    order; no scheduled check is claimed to have happened.
    """
    if (activity.get("activity_type") not in {"test", "measurement"}
            or activity.get("status") in _TERMINAL_STATUSES | {"conditional"}):
        return False
    facts = [fact for fact in activity.get("facts", [])
             if not fact.get("is_historical") and not fact.get("is_negated")]
    if any(fact.get("fact_type") in {"result", "appointment"} for fact in facts):
        return False
    for fact in facts:
        if (fact.get("fact_type") not in {"order", "instruction", "work_plan"}
                or fact.get("status") in _TERMINAL_STATUSES | {"conditional"}):
            continue
        text = " ".join([fact.get("activity_name", ""), fact.get("text", ""),
                         *(detail.get("value", "") for detail in fact.get("details", []))])
        repeated = re.search(
            r"\b(?:hourly|daily|every\s+(?:(?:\d+|one|two|three|four|five|six|eight|twelve)\s+)?(?:hours?|minutes?))\b"
            r"|\bbefore meals\b.{0,35}\bbedtime\b", text, re.I)
        monitoring = re.search(r"\bmonitor(?:ing)?\b|\bchecks?\b|\bmeasur(?:e|ed|ement|ements)\b", text, re.I)
        if repeated and monitoring:
            return True
    return False


def _is_waiting_activity(activity: dict, activities: list[dict]) -> bool:
    """An order is waiting only when no performed/final fact fulfils it."""
    facts = activity.get("facts", [])
    if activity.get("status") not in {"ordered", "unknown", "in-progress", "waiting"}:
        return False
    if _is_repeated_monitoring_plan(activity):
        return False
    current = [fact for fact in facts if not fact.get("is_historical") and not fact.get("is_negated")]
    # 住院某阶段的护理监测已结束适用，不能继续成为“正在等待”的任务。
    # 复用已核对来源的适用性，不据此声称监测已执行或诊断报告已经到达；
    # 正式检查的结果等待仍由检查→报告关系独立判断。
    if current and all(
            fact.get("fact_type") in {"order", "instruction", "work_plan"}
            and ((fact.get("phase") or activity.get("phase")) in {"treatment", "recovery"}
                 or activity.get("instruction_applicability", {}).get(fact.get("fact_id"), {}).get("reason")
                    == "recorded_instruction_completion")
            and (fact.get("instruction_scope") or {}).get("kind") in {"event", "encounter", "time_window"}
            and activity.get("instruction_applicability", {}).get(fact.get("fact_id"), {}).get("state") == "ended"
            for fact in current):
        return False
    # Waiting is useful to a patient for a test/report or a care contact. An
    # internal medication order, pump setting, or ward instruction belongs in
    # the care story and should not appear as a separate home-screen task.
    if activity.get("activity_type") not in {"test", "report", "appointment", "contact", "procedure"} and activity.get("phase") != "investigation":
        return False
    if activity.get("planned_start") and activity.get("status") not in {"ordered", "unknown", "in-progress", "waiting"}:
        return False
    if any((fact.get("status") in _ACTUAL_STATUSES or fact.get("fact_type") == "result" and fact.get("status") in _RESULT_STATUSES)
           and not fact.get("is_negated") for fact in facts):
        return False
    if _test_concept(activity) == "respiratory-pcr" and not _completed_specimen_sources(activity, activities):
        return False
    return any(fact.get("status") in {"ordered", "unknown", "in-progress", "waiting"} for fact in facts)


def _test_concept(activity: dict) -> str | None:
    facts = activity.get("facts", [])
    text = " ".join([activity.get("title", ""), *(fact.get("activity_name", "") for fact in facts)]).casefold()
    if re.search(r"\bhba1c\b|glycated haemoglobin|glycated hemoglobin", text):
        return "hba1c"
    if re.search(r"urine albumin.*creatinine|albumin.*creatinine ratio", text):
        return "urine-albumin-creatinine-ratio"
    if re.search(r"kidney function|renal function|glomerular filtration|\begfr\b|serum creatinine", text):
        return "kidney-function"
    if re.search(r"\bpcr\b|polymerase chain reaction|influenza [ab] (?:rna|virus)", text):
        return "respiratory-pcr"
    if re.search(r"\bglucose\b", text):
        return "glucose-monitoring"
    return None


def _activity_instant(value: str | None) -> datetime | None:
    if not value or "T" not in value:
        return None
    try:
        instant = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return instant.astimezone(timezone.utc) if instant.tzinfo else instant


def _corrected_report_alert(view: dict, activities: list[dict], reports: list[dict] | None = None) -> list[dict]:
    """Explain a corrected result while an older clinician assessment remains current.

    A negative laboratory value is still a real result, so it can clear an order's
    waiting state. It must not, however, silently rewrite a clinician's diagnosis.
    This alert is shown only when the current projection contains both a corrected
    respiratory report and a current influenza assessment; an explicit later
    reassessment removes the current diagnosis and therefore removes this alert.
    """
    diagnoses = view.get("summary", {}).get("current_diagnoses", [])
    if not any(
        diagnosis.get("status") in {"confirmed", "suspected", "active"}
        and re.search(r"\binfluenza\b|\bflu\b", diagnosis.get("text", ""), re.I)
        for diagnosis in diagnoses
    ):
        return []
    # Report identity and revision are resolved once by the report model. A
    # result repeated in an amended telephone note is not a corrected report.
    # Do not infer a second, broader correction from mixed activity operations.
    if reports is None:
        reports = _result_cards(activities, (view.get("last_update") or {}).get("change_details", []),
                                view.get("source_documents"), view.get("report_history"))
    corrected_reports = [report for report in reports
                         if report.get("source_kind") == "formal_report" and report.get("corrected")
                         and report.get("track_id") == "respiratory"]
    report_fact_ids = {identifier for report in corrected_reports for identifier in report.get("report_fact_ids", [])}
    corrected = [activity for activity in activities if any(
        fact.get("fact_id") in report_fact_ids and fact.get("fact_type") == "result"
        and fact.get("status") in _ACTUAL_STATUSES
        and re.search(r"not detected|negative", fact.get("text", ""), re.I)
        for fact in activity.get("facts", []))]
    if not corrected:
        return []
    corrected_time = max(
        (_activity_instant(fact.get("authored_at")) for activity in corrected for fact in activity.get("facts", [])
         if fact.get("fact_id") in report_fact_ids and fact.get("authored_at")),
        default=None,
    )
    current_influenza_ids = {
        diagnosis.get("activity_id")
        for diagnosis in diagnoses
        if re.search(r"\binfluenza\b|\bflu\b", diagnosis.get("text", ""), re.I)
    }
    if corrected_time:
        for activity in activities:
            if activity.get("id") not in current_influenza_ids or activity.get("track_id") != "respiratory":
                continue
            for fact in activity.get("facts", []):
                if fact.get("fact_type") != "diagnosis" or not re.search(r"physician|practitioner|doctor|surgeon|consultant|endocrinologist|medical officer", fact.get("author_role", ""), re.I):
                    continue
                assessment_time = _activity_instant(fact.get("authored_at"))
                if assessment_time and assessment_time > corrected_time:
                    return []
    fact_ids = sorted({fact.get("fact_id") for activity in corrected for fact in activity.get("facts", [])
                       if fact.get("fact_id") in report_fact_ids})
    matching_reports = [report for report in corrected_reports if set(report.get("report_fact_ids", [])) & set(fact_ids)]
    source_keys = sorted({key for report in matching_reports for key in report.get("report_source_keys", [])})
    activity_ids = sorted({activity.get("id") for activity in corrected if activity.get("id")})
    report = max(matching_reports, key=lambda row: row.get("corrected_at") or row.get("clinical_time") or "")
    return [{
        "kind": "corrected_report_pending_clinician_assessment",
        "title": "The test report was corrected",
        "message": "The responsible clinical team has been notified. The earlier clinician assessment is still recorded; no newer clinician assessment is recorded in this pathway yet.",
        "report_id": report.get("report_id"),
        "current_result": report.get("patient_text"),
        "result_changes": report.get("result_changes", []),
        "track_id": report.get("track_id") or corrected[0].get("track_id"),
        "stage_label": "Waiting for your doctor's review",
        "activity_id": activity_ids[0] if activity_ids else None,
        "source_keys": source_keys,
        "fact_ids": fact_ids,
    }]


def _action_bucket(action: dict, activity: dict | None) -> str:
    if action.get("conditional") or action.get("status") == "conditional":
        return "conditional"
    if activity and _is_repeated_monitoring_plan(activity):
        return "ongoing"
    if action.get("status") == "booked" or action.get("scheduled_start") and action.get("status") != "planned":
        return "scheduled"
    if action.get("status") == "planned" and action.get("scheduled_start"):
        return "scheduled"
    if activity and activity.get("activity_type") == "medication":
        details = _detail_values(activity)
        text = " ".join([action.get("text", ""), *(fact.get("text", "") for fact in activity.get("facts", []))])
        if not details.get("medication") and not details.get("dose") and re.search(r"no specific (?:product|medicine|medication).{0,30}(?:dose|recorded|listed)", text, re.I):
            return "information"
    if action.get("status") in {"ordered", "unknown", "planned"} and activity and (activity.get("activity_type") in {"test", "report", "appointment", "contact", "procedure"} or activity.get("phase") == "investigation"):
        return "waiting"
    # Medication settings and ongoing-care instructions are important, but
    # should not displace today's task on the patient home view.
    if activity and (activity.get("phase") == "ongoing" or activity.get("activity_type") == "medication"):
        return "ongoing"
    return "now"


def _event_display_time(activity: dict) -> str:
    return activity.get("performed_start") or _detail_values(activity).get("completionevidenceclinicaltime") or activity.get("clinical_time") or ""


def _step_title(activities: list[dict]) -> str:
    """Name an existing group from its recorded events, without a future route."""
    actual = [activity for activity in activities if activity.get("status") in _ACTUAL_STATUSES and activity.get("display_kind") not in {"context", "instructions"}]
    has_report = any(fact.get("fact_type") == "result" and fact.get("status") in _RESULT_STATUSES for activity in activities if activity.get("activity_type") == "test" for fact in activity.get("facts", []))
    has_sample = any(re.search(r"(?:sample|specimen).*collection", activity.get("title", ""), re.I) for activity in actual)
    if has_report:
        return "Sample collected and test results" if has_sample else "Test results received"
    contacts = [activity for activity in actual if activity.get("activity_type") == "contact"]
    if contacts:
        return _plain_title(max(contacts, key=_event_display_time))
    procedures = [activity for activity in actual if activity.get("activity_type") == "procedure"]
    if procedures:
        return _plain_title(max(procedures, key=_event_display_time))
    if any(re.search(r"specimen transport", activity.get("title", ""), re.I) for activity in actual):
        return "Sample sent to the laboratory"
    if any(activity.get("activity_type") == "diagnosis" for activity in activities):
        return "Assessment and care plan"
    if any(activity.get("activity_type") == "medication" for activity in activities):
        return "Medicines and care instructions"
    events = [activity for activity in activities if activity.get("display_kind") not in {"context", "instructions"}]
    if events:
        return _plain_title(max(events, key=_event_display_time))
    if any(activity.get("display_kind") == "instructions" for activity in activities):
        return "Care instructions"
    return "Reported symptoms and findings" if any(fact.get("fact_type") == "symptom" for activity in activities for fact in activity.get("facts", [])) else "Health background"


def _completion_record_is_represented_by_procedure(activity: dict, activities: list[dict]) -> bool:
    """Hide a completed arrangement when its exact completion source is listed separately."""
    completion_sources = {
        str(detail["value"])
        for fact in activity.get("facts", [])
        if fact.get("fact_type") == "appointment" and fact.get("status") in _ACTUAL_STATUSES
        for detail in fact.get("details", [])
        if _detail_name(detail.get("name", "")) == "completionsourceid" and detail.get("value")
    }
    if not completion_sources:
        return False
    return any(candidate.get("id") != activity.get("id")
               and candidate.get("status") in _ACTUAL_STATUSES
               and candidate.get("activity_type") == "procedure"
               and completion_sources.intersection(candidate.get("source_keys", []))
               for candidate in activities)


def _step_patient_fields(activities: list[dict], all_activities: list[dict]) -> dict:
    actual = [activity for activity in activities if activity.get("status") in _ACTUAL_STATUSES and activity.get("display_kind") not in {"context", "instructions"} and activity.get("activity_type") not in {"diagnosis", "background", "administrative", "measurement"}]
    primary = []
    for activity in actual:
        # A fulfilled booking and its actual sample record are two pieces of
        # evidence for one event, not two samples taken from the patient.
        if _completion_record_is_represented_by_procedure(activity, all_activities):
            continue
        primary.append(activity)
    report_headers = [activity for activity in primary if activity.get("activity_type") == "test" and any(fact.get("fact_type") == "procedure" and fact.get("status") in _ACTUAL_STATUSES for fact in activity.get("facts", []))]
    if report_headers:
        report_sources = {key for activity in report_headers for key in activity.get("source_keys", [])}
        primary = [activity for activity in primary if activity in report_headers or not (activity.get("activity_type") == "test" and set(activity.get("source_keys", [])).intersection(report_sources))]
    if not primary:
        primary = [activity for activity in activities if activity.get("status") in {"booked", "planned", "ordered", "active"} and activity.get("display_kind") not in {"context", "instructions"} and activity.get("activity_type") in {"contact", "procedure", "test", "care"}]
    has_report = any(activity.get("activity_type") == "test" and any(fact.get("fact_type") == "result" and fact.get("status") in _RESULT_STATUSES for fact in activity.get("facts", [])) for activity in activities)
    if has_report:
        title = _step_title(activities)
    elif any(activity.get("activity_type") == "diagnosis" for activity in activities) and not primary:
        title = "Doctor's assessment and care plan"
    else:
        title = _step_title(primary or activities)
    observation_times = [_event_display_time(activity) for activity in activities if activity.get("status") in _ACTUAL_STATUSES | {"confirmed", "suspected", "reported"} and activity.get("display_kind") != "context"]
    times = [value for value in observation_times if value] or [_event_display_time(activity) for activity in activities if _event_display_time(activity)]
    primary_ids = [activity["id"] for activity in primary]
    return {"patient_title": title, "patient_summary": None,
            "primary_activity_ids": primary_ids,
            "detail_activity_ids": [activity["id"] for activity in activities if activity["id"] not in primary_ids],
            "clinical_time": min(times, default="") or None,
            "latest_clinical_time": max(times, default="") or None}


def _result_change_evidence(activity: dict) -> list[dict]:
    """Compare only source-identified result facts retained in actual history."""
    def result_meaning(text: str) -> str:
        # Signed reports are often rewritten as ordinary sentences during a
        # correction ("not detected" -> "was not detected", or "did not
        # detect" -> "not detected"). Compare the stated finding, not the
        # grammar around it, while retaining the original wording for the
        # patient-facing before/after view.
        value = str(text or "").casefold()
        value = re.sub(r"\bdid\s+not\s+detect(?:ed)?\b", "not detected", value)
        value = re.sub(r"\b(?:negative\s+for|no)\b", "not detected", value)
        value = re.sub(r"\b(?:was|is|were|are|has|have|had)\b", " ", value)
        value = re.sub(r"\b(?:in|from)\s+(?:your|the)\s+(?:sample|specimen)\b", " ", value)
        value = re.sub(r"\b(?:report|result|analysis|corrected|current|earlier)\b", " ", value)
        value = re.sub(r"[^a-z0-9<>=≤≥%/]+", " ", value)
        return re.sub(r"\s+", " ", value).strip()

    changes = []
    for fact in activity.get("facts", []):
        if fact.get("fact_type") != "result" or not fact.get("source_identity"):
            continue
        for revision in reversed(activity.get("history", [])):
            candidates = [old for old in revision.get("activity", {}).get("facts", [])
                          if old.get("fact_type") == "result" and old.get("status") in _RESULT_STATUSES
                          and old.get("source_identity") == fact["source_identity"]
                          and old.get("fact_id") and old.get("source_key") and old.get("evidence_quotes")]
            if fact.get("explicit_id"):
                candidates = [old for old in candidates if old.get("explicit_id") == fact["explicit_id"]]
            elif fact.get("activity_name") and len(candidates) > 1:
                candidates = [old for old in candidates if old.get("activity_name") == fact["activity_name"]]
            if len(candidates) > 1:
                unchanged = [old for old in candidates if result_meaning(old.get("text", "")) == result_meaning(fact.get("text", ""))]
                candidates = unchanged if len(unchanged) == 1 else []
            if len(candidates) != 1:
                continue
            old = candidates[0]
            # Adding the auxiliary "was" is not a changed analytical result.
            # Keep every substantive word, negation, number, and unit intact.
            if result_meaning(old.get("text", "")) != result_meaning(fact.get("text", "")):
                changes.append({"previous_text": _patient_text(old.get("text", "")),
                    "current_text": _patient_text(fact.get("text", "")),
                    "previous_fact_id": old["fact_id"], "previous_source_key": old["source_key"],
                    "fact_id": fact.get("fact_id"), "source_key": fact.get("source_key")})
            break
    return changes


def _report_correction_text(report: dict) -> str:
    changes = report.get("result_changes", [])
    if report.get("correction_kind") == "amendment" and not changes:
        text = "The report information was updated. The current report is shown below."
    elif changes:
        text = " ".join(f"Earlier report: {row['previous_text']} Current report: {row['current_text']}" for row in changes)
    else:
        text = "The earlier report was corrected. Current report: " + report.get("patient_text", "")
    if report.get("correction_does_not_change_plan"):
        text += " This report correction does not by itself change your diagnosis, medicines, or appointments."
    return text


def _revision_result_changes(change_details: list[dict] | None, activity_ids: set[str]) -> list[dict]:
    """Pair replaced result rows when a correction creates new activity ids."""
    def result_meaning(text: str) -> str:
        # Source systems often rewrite an unchanged result as a sentence
        # ("not detected" -> "was not detected"). Compare the clinical
        # meaning, while keeping the original wording for patient display.
        value = str(text or "").casefold()
        value = re.sub(r"\bdid\s+not\s+detect(?:ed)?\b", "not detected", value)
        value = re.sub(r"\b(?:negative\s+for|no)\b", "not detected", value)
        value = re.sub(r"\b(?:was|is|were|are|has|have|had)\b", " ", value)
        value = re.sub(r"\b(?:in|from)\s+(?:your|the)\s+(?:sample|specimen)\b", " ", value)
        value = re.sub(r"\b(?:report|result|analysis|corrected|current|earlier)\b", " ", value)
        value = re.sub(r"[^a-z0-9<>=≤≥%/]+", " ", value)
        return re.sub(r"\s+", " ", value).strip()

    removed = {}
    added = {}
    for row in change_details or []:
        row_type = row.get("type")
        if row_type == "removed":
            payloads = [("removed", row.get("previous"))]
        elif row_type == "updated":
            # A source correction normally keeps the activity identity. Its
            # before/after pair therefore lives in one `updated` row rather
            # than as separate removed and added rows.
            payloads = [("removed", row.get("previous")), ("added", row.get("current"))]
        else:
            payloads = [("added", row.get("current"))]
        if row.get("id") not in activity_ids and row_type != "removed":
            continue
        for kind, payload in payloads:
            if not payload:
                continue
            title = str(payload.get("title") or "").casefold()
            if not title:
                continue
            text = _patient_text(payload.get("text", ""))
            source_keys = payload.get("source_keys") or row.get("source_keys") or [None]
            target = removed if kind == "removed" else added
            target.setdefault(title, []).append((text, source_keys[0] if source_keys else None))
    changes = []
    for title, current_rows in added.items():
        old_rows = removed.get(title, [])
        for current_text, current_source in current_rows:
            if not old_rows:
                continue
            previous_text, previous_source = old_rows.pop(0)
            if previous_text and current_text and result_meaning(previous_text) != result_meaning(current_text):
                changes.append({"previous_text": previous_text, "current_text": current_text,
                                "previous_source_key": previous_source, "source_key": current_source})
    return changes


def _patient_result_detail_lines(lines: list[str]) -> list[str]:
    """Turn report rows into short patient-facing findings.

    The source report remains available through the evidence disclosure. The
    patient view should not make someone interpret laboratory abbreviations or
    repeat a generic "final report" line that is already expressed by the
    result status.
    """
    # 一行原文常把几项结果写在一起（“A 检出；B 和 C 未检出”）。按分句拆开逐项保留，
    # 每项只做通用的术语通俗化，不按检查项名称改写整行；改写后的“有/无”与原分句
    # 不一致时退回原分句。旧做法只要整行出现“not detected”就把 A 写成未检出。
    from .meaning_guard import keeps_result_polarity, result_subject
    details: list[str] = []
    seen: set[str] = set()
    for raw in lines:
        for clause in re.split(r";\s+|(?<=[.!?])\s+", _patient_text(raw).strip()):
            clause = clause.strip().rstrip(".;").strip()
            if not clause:
                continue
            # 报告状态为最终的这一句由结果状态表达，不再单列。
            if re.fullmatch(r"(?:report\s+status:?\s*final|(?:final\s+)?(?:[\w-]+\s+){0,3}report(?:\s+(?:is\s+)?(?:final|available|complete|completed))?)",
                            clause.casefold()):
                continue
            # “检查名称: 结果”只保留冒号后的结果；名称不含结果动词时才视为标题。
            heading = re.match(r"^([^:]{3,120}):\s+(.+)$", clause)
            # 冒号后的结果自己写明了是哪一项（“Influenza A RNA detected”）才去掉标题；
            # “Blood culture: no growth”去掉标题就不知道是什么没长菌，保留整句。
            if (heading and not re.search(r"\b(?:detected|found|showed|seen|positive|negative|normal)\b", heading.group(1), re.I)
                    and result_subject(heading.group(2))):
                clause = heading.group(2)
            # 表格式“名称: Detected / Not detected / Positive / Negative”写成完整短句。
            tabular = re.fullmatch(r"(.{2,120}?):\s*(not\s+detected|detected|positive|negative)", clause, re.I)
            if tabular:
                negative = re.match(r"not|negative", tabular.group(2), re.I)
                clause = tabular.group(1) + (" was not detected" if negative else " was detected")
            # 报告里的省略句“X detected / X and Y not detected”补上 was / were。
            bare = re.fullmatch(r"(.{2,120}?)\s+(not\s+)?(detected|found|isolated)", clause, re.I)
            if bare and not re.search(r"\b(?:was|were|is|are|been|has|have)\s*$", bare.group(1), re.I):
                verb = "were" if re.search(r"\band\b", bare.group(1), re.I) else "was"
                clause = f"{bare.group(1)} {verb} {bare.group(2) or ''}{bare.group(3)}"
            # 结果行只换检查名称的说法（RNA、PCR、SARS-CoV-2 等），不套用整句改写表，
            # 这样同一份报告里每一项的句式一致。
            from .patient_copy import _plain_test_words
            sentence = clause[0].upper() + clause[1:] + "."
            plain = _plain_test_words(sentence)
            plain = plain[0].upper() + plain[1:]
            value = plain if keeps_result_polarity(sentence, plain) else sentence
            if value not in seen:
                details.append(value)
                seen.add(value)
    return details


def _result_cards(activities: list[dict], change_details: list[dict] | None = None,
                  source_documents: dict | None = None, retained_versions: list[dict] | None = None) -> list[dict]:
    """Format the centralized report contract without merging related records."""
    cards = []
    by_id = {activity["id"]: activity for activity in activities}
    for report in associate_reports(activities, source_documents, retained_versions):
        rows = report["rows"]
        rows.sort(key=lambda pair: (bool(pair[1].get("is_negated")), pair[0].get("title", ""), pair[1].get("fact_id", "")))
        activity, fact = rows[0]
        corrected = report["corrected"]
        title = "Respiratory virus test results" if all(_test_concept(row[0]) == "respiratory-pcr" for row in rows) else _plain_title(activity)
        source_title = report["meta"].get("documentType") or report["meta"].get("recordType")
        if report["meta"].get("recordType") == "ClinicalDiagnosisReview":
            source_title = "doctor's updated assessment"
        subject_title = title
        if report["kind"] != "formal_report":
            title = ("Result mentioned in your message" if report["kind"] == "patient_message" else
                     "Result in your " + source_title.lower() if source_title else "Result in your care record")
        elif title != "Respiratory virus test results" and len({f.get("activity_name") for _, f in rows}) > 1 and source_title:
            title = source_title
        lines = list(dict.fromkeys(_patient_text(row[1].get("text", "")) for row in rows if row[1].get("text")))
        text = lines[0] if lines else "Your test report is available."
        if re.fullmatch(r"(?:Laboratory PCR detected )?Influenza A (?:RNA )?(?:was )?detected\.?", text, re.I):
            text = "Influenza A was detected in your sample."
        changes = []
        report_fact_ids = {f["fact_id"] for _, f in rows if f.get("fact_id")}
        if corrected:
            # Mixed activities can contain several reports. Correction evidence
            # must be restricted to this source identity and its result facts.
            for row in {a["id"]: a for a, _ in rows}.values():
                own = {**row, "facts": [f for f in row.get("facts", []) if f.get("fact_id") in report_fact_ids]}
                own["history"] = [{**h, "activity": {**h.get("activity", {}), "facts": [
                    f for f in h.get("activity", {}).get("facts", []) if f.get("fact_type") == "result"
                    and (list(f.get("source_identity") or []) == list(report["identity"]) or f.get("source_key") in report["source_keys"])]}}
                    for h in row.get("history", [])]
                changes.extend(_result_change_evidence(own))
            # Snapshot-level diffs are a fallback only for activities containing
            # this report alone; a mixed activity cannot identify a result row.
            exclusive_ids = {a["id"] for a, _ in rows if all(
                f.get("fact_type") != "result" or f.get("source_key") in report["source_keys"] for f in a.get("facts", []))}
            changes.extend(_revision_result_changes(change_details, exclusive_ids))
        if corrected:
            for entry in retained_versions or []:
                if list(entry.get("identity") or []) != list(report["identity"]) or set(entry.get("source_keys", [])) & set(report["source_keys"]):
                    continue
                for _, current in rows:
                    candidates = [old for old in entry.get("facts", []) if old.get("activity_name") == current.get("activity_name")]
                    if len(candidates) != 1:
                        continue
                    old = candidates[0]
                    normalization = lambda value: re.sub(r"\b(?:was|were|is|are)\b|[^a-z0-9<>=≤≥%/]+", " ", value.casefold())
                    if normalization(old.get("text", "")).split() != normalization(current.get("text", "")).split():
                        changes.append({"previous_text": _patient_text(old.get("text", "")), "current_text": _patient_text(current.get("text", "")),
                                        "previous_fact_id": old.get("fact_id"), "previous_source_key": old.get("source_key"),
                                        "fact_id": current.get("fact_id"), "source_key": current.get("source_key")})
        unique = {(c.get("previous_text"), c.get("current_text")): c for c in changes}
        sources = set(report["source_keys"])
        scope_note = any(re.search(r"does not (?:itself )?(?:amend|change).{0,60}(?:diagnosis|medicine|planned care|appointment)",
                                   f.get("text", ""), re.I)
                         for a in activities for f in a.get("facts", []) if f.get("source_key") in sources)
        discussion = report["patient_discussion"]
        discussion_context = by_id.get(discussion.get("activity_id"), {}).get("arrangement_context") or {}
        review_text = report["review_summary_text"]
        # 已发生的查看、联系和解释统一由报告事件摘要表达。未来联系及
        # 旧安排的适用性在报告后续背景中处理，不能在这里重新承诺来电。
        cards.append({
            **_source_ref(activity, [f for _, f in rows]),
            "report_id": report["report_id"], "report_revision": report["revision"], "revision": report["revision"],
            "report_fact_ids": sorted(report_fact_ids), "report_source_keys": report["source_keys"],
            "activity_ids": sorted({a["id"] for a, _ in rows}), "source_keys": report["source_keys"],
            "title": title, "patient_title": title, "result_subject_title": subject_title,
            "source_document_title": source_title, "patient_text": text, "result_lines": lines,
            "clinical_time": report["time"], "report_time": report["time"],
            "report_time_meaning": report["meta"].get("clinical_time_meaning"),
            "report_time_label": ("Sample time" if re.search(r"specimen.*collect|sample.*collect|sampling", report["meta"].get("clinical_time_meaning") or "", re.I)
                                  else "Report issued" if re.search(r"report.*issu|issu.*report|finali[sz]", report["meta"].get("clinical_time_meaning") or "", re.I)
                                  else "Record date"),
            "authored_at": report["meta"].get("authored_at"),
            "status": fact.get("status"), "status_label": "Report available" if report["kind"] == "formal_report" else "Result recorded",
            "source_kind": report["kind"], "source_label": report["label"], "source_labels": [report["label"]],
            "clinical_review": report["clinical_review"], "patient_discussion": report["patient_discussion"],
            "result_contact": report["result_contact"], "result_contacts": report.get("result_contacts", []),
            "partial_discussions": report["partial_discussions"], "partial_reviews": report["partial_reviews"],
            "references": report.get("references", []), "report_events": report.get("report_events", []),
            "earlier_report_events": report.get("earlier_report_events", []),
            "review_summary_text": review_text,
            "discussion_arrangement_context": deepcopy(discussion_context) or None,
            "review_status": report["review_status"], "review_activity_id": report["patient_discussion"].get("activity_id")
                or report["clinical_review"].get("activity_id"), "related_messages": report["related_messages"],
            "has_message_copy": any(m["source_kind"] == "patient_message" for m in report["related_messages"]),
            "corrected": corrected, "correction_kind": report["correction_kind"] if corrected else None,
            "corrected_at": report["meta"].get("authored_at") or max((f.get("authored_at") or "" for _, f in rows), default="") if corrected else None,
            "correction_does_not_change_plan": corrected and scope_note,
            "result_changes": list(unique.values()),
            "episode_ids": sorted({f["episode_id"] for _, f in rows if f.get("episode_id")}),
            "encounter_ids": sorted({f["encounter_id"] for _, f in rows if f.get("encounter_id")}),
            "patient_detail_lines": _patient_result_detail_lines(lines),
        })
    return sorted(cards, key=lambda card: (card.get("clinical_time") or "", card["report_id"]), reverse=True)


def _recent_completed(activities: list[dict], results: list[dict]) -> list[dict]:
    result_ids = {activity_id for result in results for activity_id in result["activity_ids"]}
    result_sources = {key for result in results for key in result.get("source_keys", [])}
    completed = []
    for activity in activities:
        if activity.get("status") not in _ACTUAL_STATUSES or activity.get("id") in result_ids:
            continue
        if _completion_record_is_represented_by_procedure(activity, activities):
            continue
        if activity.get("activity_type") not in {"contact", "test", "procedure", "care", "communication"}:
            continue
        if activity.get("display_kind") in {"context", "instructions"}:
            continue
        if activity.get("activity_type") == "test" and activity.get("status") == "final" and set(activity.get("source_keys", [])).intersection(result_sources):
            continue
        if re.search(r"confirmation|specimen transport|prior plan review|recovery discussion", activity.get("title", ""), re.I):
            continue
        item = _summary_activity(activity, "completed")
        item["clinical_time"] = _event_display_time(activity)
        if re.search(r"(?:sample|specimen).*collection|laboratory collection", activity.get("title", ""), re.I):
            item["patient_title"] = "Sample collected"
        completed.append(item)
    for result in results:
        if result.get("source_kind") != "formal_report":
            continue
        completed.append({**result, "bucket": "completed", "patient_title": "Test report received"})
    completed.sort(key=lambda item: (item.get("clinical_time") or "", item.get("activity_type") == "contact"), reverse=True)
    unique = []
    seen = set()
    for item in completed:
        key = (item.get("activity_id"), tuple(sorted(item.get("fact_ids", []))),
               tuple(sorted(item.get("source_keys", []))))
        if key not in seen:
            unique.append(item)
            seen.add(key)
    return unique[:4]


def _home_status(view: dict, current_track: dict | None, today: list[dict], next_arrangement: dict | None,
                 waiting: list[dict], results: list[dict], recent: list[dict], alerts: list[dict]) -> dict:
    base = {"kind": "continuing", "headline": "Your care is continuing", "description": "Your care information and recorded next steps are below.", "activity_id": None,
            "track_id": (current_track or {}).get("id"), "fact_ids": [], "source_keys": []}
    if alerts:
        alert = alerts[0]
        description = ("Current report: " + alert["current_result"] + " ") if alert.get("current_result") else "The earlier report was corrected. "
        description += "A doctor's review of this corrected result is not yet recorded. The earlier assessment is still shown below."
        return {**base, **{key: alert.get(key) for key in ("activity_id", "track_id", "source_keys", "fact_ids", "stage_label")}, "kind": "corrected", "headline": "Waiting for your doctor's review", "description": description}
    if current_track and current_track.get("status") in {"completed", "resolved"} and not today and not next_arrangement and not waiting:
        facts = [fact for activity in current_track.get("activities", []) for fact in activity.get("facts", [])]
        ending = [fact for fact in facts if re.search(r"no (?:further|new|additional).{0,30}appointment|no further follow.up", fact.get("text", ""), re.I)]
        return {**base, "kind": "complete", "headline": "This follow-up is complete", "description": "No further appointment is arranged." if ending else "You can still view your completed care below.",
                "fact_ids": [fact["fact_id"] for fact in ending if fact.get("fact_id")], "source_keys": sorted({fact["source_key"] for fact in ending if fact.get("source_key")})}
    current_results = [result for result in results if result.get("track_id") == (current_track or {}).get("id")]
    track_activities = (current_track or {}).get("activities", [])
    discharge = [(activity, fact) for activity in track_activities for fact in activity.get("facts", [])
                 if fact.get("fact_type") in {"care_transition", "outcome"} and fact.get("status") in _ACTUAL_STATUSES
                 and re.search(r"discharg.{0,60}home|discharge home", fact.get("text", ""), re.I)
                 and (_activity_instant(fact.get("occurred_at")) or _activity_instant(fact.get("clinical_time"))) ]
    admissions = [fact for activity in track_activities for fact in activity.get("facts", [])
                  if fact.get("fact_type") in {"care_transition", "outcome"} and fact.get("status") in _ACTUAL_STATUSES
                  and re.search(r"admitted.{0,40}hospital|admission to hospital", fact.get("text", ""), re.I)
                  and (_activity_instant(fact.get("occurred_at")) or _activity_instant(fact.get("clinical_time")))]
    latest_discharge = max(discharge, key=lambda row: _activity_instant(row[1].get("occurred_at")) or _activity_instant(row[1].get("clinical_time")), default=None)
    latest_admission = max(admissions, key=lambda fact: _activity_instant(fact.get("occurred_at")) or _activity_instant(fact.get("clinical_time")), default=None)
    if latest_discharge:
        activity, fact = latest_discharge
        discharge_time = _activity_instant(fact.get("occurred_at")) or _activity_instant(fact.get("clinical_time"))
        admission_time = _activity_instant((latest_admission or {}).get("occurred_at")) or _activity_instant((latest_admission or {}).get("clinical_time"))
        as_of_time = _activity_instant(view.get("as_of"))
        # A discharge summary can repeat a result that was produced earlier in
        # the same document. Treat that result as part of the discharge
        # context, even when its charting time is later than the discharge
        # sentence. Only a genuinely separate result after discharge should
        # replace the home-care focus.
        discharge_source_keys = {
            key for key in [fact.get("source_key"), *activity.get("source_keys", [])]
            if key
        }
        latest_report = max(
            current_results,
            key=lambda item: _activity_instant(item.get("clinical_time")) or datetime.min.replace(tzinfo=timezone.utc),
            default=None,
        )
        report_time = _activity_instant(latest_report.get("clinical_time")) if latest_report else None
        report_is_discharge_recap = bool(
            latest_report and discharge_source_keys.intersection(latest_report.get("source_keys", []))
        )
        if as_of_time and discharge_time <= as_of_time and (not admission_time or admission_time <= discharge_time) and (not report_time or report_time <= discharge_time or report_is_discharge_recap):
            return {**base, **_source_ref(activity, [fact]), "kind": "home_care", "headline": "Your care at home", "description": "You have been discharged from hospital."}
    if current_results:
        report = current_results[0]
        latest_time = max((_event_display_time(activity) for activity in (current_track or {}).get("activities", []) if activity.get("status") not in {"stopped", "cancelled", "refuted"} and activity.get("display_kind") != "context"), default="")
        if report["review_status"] in {"awaiting_discussion", "awaiting_contact"} or (
                report.get("review_status") != "discussed" and report.get("clinical_time") == latest_time):
            description = ("The report is available. Your doctor plans to send a secure message about the result."
                           if report["review_status"] == "awaiting_contact"
                           else "The report is available. Your doctor has not discussed it with you yet."
                           if report["review_status"] == "awaiting_discussion"
                           else "Open the report to see the recorded result.")
            return {**base, **{key: report.get(key) for key in ("activity_id", "track_id", "source_keys", "fact_ids")}, "kind": "result", "headline": "Your test result is available", "description": description}
    update = view.get("last_update") or {}
    latest_source_keys = set(update.get("source_keys", [])) | {document.get("key") for document in update.get("documents", []) if document.get("key")}
    procedure = [(activity, fact) for activity in (current_track or {}).get("activities", [])
                 if activity.get("activity_type") == "procedure" and activity.get("status") in _ACTUAL_STATUSES
                 and recorded_date(_event_display_time(activity)) == recorded_date(view.get("as_of"))
                 for fact in activity.get("facts", []) if fact.get("fact_type") == "procedure" and fact.get("status") in _ACTUAL_STATUSES
                 and not fact.get("is_negated") and re.search(r"surgery|operative|debridement|incision", fact.get("text", ""), re.I)
                 and (not latest_source_keys or fact.get("source_key") in latest_source_keys)
                 and recorded_date(fact.get("occurred_at") or fact.get("clinical_time")) == recorded_date(view.get("as_of"))]
    if procedure:
        activity, fact = procedure[0]
        return {**base, **_source_ref(activity, [fact]), "kind": "procedure_complete",
                "headline": "Your procedure is complete", "description": _patient_text(fact.get("text", ""))}
    planned_procedure = next((activity for activity in (current_track or {}).get("activities", [])
                              if activity.get("activity_type") == "procedure" and activity.get("status") in {"planned", "ordered"}
                              and recorded_date(activity.get("planned_start")) == recorded_date(view.get("as_of"))
                              and re.search(r"surgery|operative|debridement|incision", activity.get("title", ""), re.I)), None)
    if planned_procedure:
        return {**base, **_source_ref(planned_procedure), "kind": "preparation",
                "headline": "Preparing for your procedure",
                "description": "Your care team has planned your procedure. Follow the preparation instructions below."}
    if today:
        # Current clinician assessment is quoted, rather than reconstructed
        # from a positive test result or promoted from a suspected diagnosis.
        diagnoses = [diagnosis for diagnosis in view.get("summary", {}).get("current_diagnoses", []) if diagnosis.get("activity_id") in {activity.get("id") for activity in (current_track or {}).get("activities", [])}]
        if diagnoses:
            diagnosis = diagnoses[-1]
            return {**base, "kind": "care", "headline": "Your care plan", "description": _patient_text(diagnosis.get("text", "")), "activity_id": diagnosis.get("activity_id"), "source_keys": diagnosis.get("source_keys", [])}
        return {**base, "kind": "care", "headline": "Your care for now", "description": "Follow the care instructions below."}
    if waiting:
        item = waiting[0]
        return {**base, **{key: item.get(key) for key in ("activity_id", "track_id", "source_keys", "fact_ids")}, "kind": "waiting", "headline": item.get("patient_title") or "Waiting for the next care step", "description": item.get("patient_text") or item.get("text")}
    if next_arrangement:
        item = next_arrangement
        if item.get("scheduled_start") and len(item["scheduled_start"]) < 10:
            return {**base, **{key: item.get(key) for key in ("activity_id", "track_id", "source_keys", "fact_ids")}, "kind": "planned", "headline": "Your next review is planned", "description": next((row for row in item.get("preparation", []) if re.search(r"day and time|date and time|not yet agreed", row, re.I)), "A day and time have not been recorded.")}
        return {**base, **{key: item.get(key) for key in ("activity_id", "track_id", "source_keys", "fact_ids")}, "kind": "arranged", "headline": "Your next call is arranged" if item.get("contact", {}).get("mode") == "phone" else "Your next appointment is arranged", "description": item.get("contact", {}).get("who_contacts_whom") or item.get("patient_title") or item.get("title")}
    if recent:
        item = recent[0]
        return {**base, **{key: item.get(key) for key in ("activity_id", "track_id", "source_keys", "fact_ids")}, "headline": item.get("patient_title") or item.get("title"), "description": "Your recent care and any next steps are below."}
    return base


def _patient_field_changes(row: dict) -> list[dict]:
    before, after = row.get("previous") or {}, row.get("current") or {}
    if not before or not after:
        return []
    changed = [{"field": key, "previous": before[key], "current": after[key]}
               for key in ("status", "planned_start", "planned_end", "scheduled_start", "scheduled_end", "arrival_time")
               if before.get(key) is not None and after.get(key) is not None and before[key] != after[key]]
    if not (before.get("facts") and after.get("facts")) and before.get("text") and after.get("text") and _patient_text(before["text"]) != _patient_text(after["text"]):
        changed.append({"field": "text", "previous": before["text"], "current": after["text"]})
    def facts(snapshot):
        grouped = defaultdict(list)
        for fact in snapshot.get("facts", []):
            key = (tuple(fact.get("source_identity") or ()),
                   fact.get("explicit_id") or (fact.get("fact_type"), fact.get("activity_name")))
            grouped[key].append(fact)
        # Identical names can describe independent doses. Neither insertion
        # order nor list order identifies which one a later revision replaces.
        return {key: values[0] for key, values in grouped.items() if len(values) == 1}
    old_facts, new_facts = facts(before), facts(after)
    for key in old_facts.keys() & new_facts.keys():
        old_text, new_text = old_facts[key].get("text"), new_facts[key].get("text")
        if old_text and new_text and _patient_text(old_text) != _patient_text(new_text):
            changed.append({"field": "text", "previous": old_text, "current": new_text})
        for field in ("scheduled_start", "scheduled_end", "arrival_time", "responsible_party", "responsibility_text"):
            if old_facts[key].get(field) not in (None, "", "unknown") and new_facts[key].get(field) not in (None, "", "unknown") and old_facts[key][field] != new_facts[key][field]:
                changed.append({"field": field, "previous": old_facts[key][field], "current": new_facts[key][field]})
        old_details = _detail_values({"facts": [old_facts[key]]})
        new_details = _detail_values({"facts": [new_facts[key]]})
        for name in old_details.keys() & new_details.keys():
            if re.search(r"source|record|document|reason|evidence|origin", name):
                continue
            if re.search(r"dose|frequency|quantity|medic|location|prepar|responsib|provider|counsell|arrival|route|timing|duration|course|treatment", name) and old_details[name] != new_details[name]:
                changed.append({"field": "detail:" + name, "previous": old_details[name], "current": new_details[name]})
    return changed


def _patient_changed_fields(row: dict) -> list[str]:
    return list(dict.fromkeys(change["field"] for change in _patient_field_changes(row)))


def _update_refs(pairs: list[tuple[dict, dict]], primary: tuple[dict, dict]) -> dict:
    activity, fact = primary
    return {**_source_ref(activity, [fact]),
            "activity_ids": sorted({a["id"] for a, _ in pairs}),
            "fact_ids": sorted({f["fact_id"] for _, f in pairs if f.get("fact_id")}),
            "source_keys": sorted({f["source_key"] for _, f in pairs if f.get("source_key")})}


def _ordinary_update(pairs: list[tuple[dict, dict]], document: dict) -> tuple[tuple[dict, dict], str, str, str]:
    # Select an actual event before repeated findings or instructions. Supply
    # and communication remain their recorded events, never administration or
    # a new prescribing/diagnostic decision inferred from document arrival.
    sent = next((p for p in pairs if p[1].get("fact_type") == "communication"
                 and p[1].get("status") in _ACTUAL_STATUSES
                 and re.search(r"message.{0,35}(?:sent|delivered)|sent.{0,35}message", p[1].get("text", ""), re.I)), None)
    if sent:
        text = re.sub(r"\bto the patient\b", "to you", _fact_patient_text(sent[1]), flags=re.I)
        evidence = " ".join([document.get("content", ""), *[f.get("text", "") for _, f in pairs]])
        if re.search(r"message (?:summarizes|repeats)|as discussed with (?:the |your )?clinician", evidence, re.I):
            subjects = []
            if any(f.get("fact_type") == "result" for _, f in pairs):
                subjects.append("the recorded test results")
            if re.search(r"message summarizes.{0,45}(?:plan|care)|as discussed with (?:the |your )?clinician", evidence, re.I):
                subjects.append("your doctor's care advice")
            if subjects:
                text += " It includes " + " and ".join(subjects) + "."
        instruction = next((f for activity, f in pairs if f.get("fact_type") in {"instruction", "order"}
                            and is_patient_action_fact(f, activity.get("instruction_applicability", {}).get(f.get("fact_id")))
                            and f.get("status") in {"active", "ordered", "planned"}
                            and not re.search(r"as discussed|message (?:repeats|summarizes)|existing|already", f.get("text", ""), re.I)), None)
        if instruction:
            text += " The message includes this instruction: " + _fact_patient_text(instruction)
        return sent, "message", "A message from your care team", text
    supplied = next((p for p in pairs if p[1].get("fact_type") == "dispensing"
                     and p[1].get("status") in _ACTUAL_STATUSES
                     and not p[1].get("is_negated") and not p[1].get("is_historical")
                     and p[0].get("activity_type") == "medication"), None)
    if supplied:
        sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z])", _fact_patient_text(supplied[1]))
        text = next((sentence for sentence in sentences if re.search(r"\b(?:supplied|dispensed|handed over)\b", sentence, re.I)), _fact_patient_text(supplied[1]))
        return supplied, "supplied", "Your medicine supply", re.sub(r"\bto the patient\b", "to you", text, flags=re.I)
    implemented = next((p for p in pairs if _detail_values({"facts": [p[1]]}).get("implementationevidencesourceid")
                        and _detail_values({"facts": [p[1]]}).get("status") in {"completed", "implemented"}), None)
    fulfilled = next((p for p in pairs if _detail_values({"facts": [p[1]]}).get("completionsourceid")
                     and _detail_values({"facts": [p[1]]}).get("status") == "fulfilled"), None)
    if implemented:
        evidence = document.get("implementation_evidence") or _detail_values({"facts": [implemented[1]]}).get("implementationevidence")
        if not evidence and "Implementation reported in community nursing handover:" in implemented[1].get("text", ""):
            evidence = implemented[1]["text"].split("Implementation reported in community nursing handover:", 1)[1]
        if evidence:
            lines = [line.strip() for line in evidence.splitlines() if line.strip() and not line.startswith("Document:")]
            line = next((line for line in lines if re.search(r"(?:records|provided|completed|carried out|applied|reduced)", line, re.I)), lines[0] if lines else "")
            text = re.split(r"(?<=[.!?])\s+(?=[A-Z])", line)[0]
            text = re.sub(r"^[\w -]+:\s*", "", text)
        else:
            # Without a dedicated implementation excerpt, only a specific
            # completed fact can supply the wording. Never reprint its plan.
            text = next((_fact_patient_text(f) for _, f in pairs
                         if f.get("status") in _ACTUAL_STATUSES and not re.search(r"Implementation reported|Completion record:", f.get("text", ""))), "The nursing record reports that the recorded care was provided.")
        return implemented, "recorded", "Your nursing care", _source_excerpt_patient_text(text, pairs)
    if fulfilled:
        quote = document.get("completion_quote") or _detail_values({"facts": [fulfilled[1]]}).get("completionquote")
        if not quote and "Completion record:" in fulfilled[1].get("text", ""):
            quote = fulfilled[1]["text"].split("Completion record:", 1)[1].strip()
        if quote:
            return fulfilled, "completed", _plain_title(fulfilled[0]), _source_excerpt_patient_text(quote, pairs)
        return fulfilled, "completed", _plain_title(fulfilled[0]), "This care step was completed."
    primary = implemented or fulfilled or min(pairs, key=lambda p: (
        0 if p[1].get("fact_type") == "communication" and p[1].get("status") in _ACTUAL_STATUSES else
        1 if p[1].get("fact_type") in {"procedure", "care_transition", "outcome"} and p[1].get("status") in _ACTUAL_STATUSES else
        2 if is_patient_action_fact(p[1], p[0].get("instruction_applicability", {}).get(p[1].get("fact_id")))
        and p[1].get("fact_type") in {"instruction", "order", "appointment"} else
        3 if p[1].get("fact_type") == "appointment" else
        4 if p[1].get("fact_type") == "diagnosis" else 5,
        p[0].get("id", ""), p[1].get("fact_id", "")))
    return primary, "recorded", _plain_title(primary[0]), _fact_patient_text(primary[1])


def _replacement_instruction_update(pairs: list[tuple[dict, dict]], activities: dict):
    """只使用已核验的逐事实替代关系，不把到达新文档当作改医嘱。"""
    verified = set()
    for activity in activities.values():
        for value in activity.get("instruction_applicability", {}).values():
            if value.get("state") == "ended" and value.get("reason") == "recorded_instruction_replaced":
                verified.update(value.get("replacement_fact_ids", []))
    replacements = [(activity, fact) for activity, fact in pairs
                    if fact.get("fact_id") in verified
                    and fact.get("fact_type") in {"instruction", "order"}
                    and not fact.get("is_historical") and not fact.get("is_negated")
                    and fact.get("status") not in _TERMINAL_STATUSES]
    if not replacements:
        return None
    replacements.sort(key=lambda pair: fact_order(pair[1]))
    medicine = all(activity.get("activity_type") == "medication" for activity, _ in replacements)
    title = "Your medicine instructions were clarified" if medicine else "Your care instructions were updated"
    text = "Earlier instructions were replaced by these recorded instructions. " + " ".join(dict.fromkeys(
        _fact_patient_text(fact) for _, fact in replacements))
    return replacements, "updated", title, text


def _assessment_update(pairs: list[tuple[dict, dict]], activities: dict, view: dict):
    """准确医生撤回关系优先于同份记录中的泛化告知，不从阴性报告推断。"""
    possible = [(activity, fact) for activity, fact in pairs
                if fact.get("fact_type") == "diagnosis" and fact.get("status") == "refuted"
                and not fact.get("is_historical")]
    verified = set()
    for activity in {owner["id"]: owner for owner, _ in possible}.values():
        references = _journey_assessment_references(activity, activity.get("facts", []), view)
        verified.update(identifier for reference in references.values()
                        for identifier in reference.get("current_fact_ids", []))
    withdrawn = [(activity, fact) for activity, fact in possible if fact.get("fact_id") in verified]
    sources = {fact.get("source_key") for _, fact in withdrawn}
    if len(sources) != 1:
        return None
    source_key = next(iter(sources))
    document = (view.get("source_documents") or {}).get(source_key, {})
    tracks = {activity.get("track_id") for activity, _ in withdrawn}
    episodes = {fact.get("episode_id") for activity, _ in withdrawn
                for fact in activity.get("facts", []) if fact.get("episode_id")}
    current_ids = {item.get("activity_id") for item in view.get("summary", {}).get("current_diagnoses", [])}
    cutoff = _activity_instant(view.get("as_of"))

    def same_review(pair):
        activity, fact = pair
        when = _activity_instant(fact.get("authored_at"))
        return (fact.get("source_key") == source_key and activity.get("track_id") in tracks
                and not fact.get("is_historical") and not fact.get("is_negated")
                and len(fact.get("source_identity") or []) == 3 and fact.get("source_revision")
                and list(fact["source_identity"]) == document.get("source_identity")
                and fact["source_revision"] == document.get("source_revision")
                and (not fact.get("episode_id") or not episodes or fact["episode_id"] in episodes)
                and when and (not cutoff or when <= cutoff)
                and re.search(r"physician|practitioner|doctor|surgeon|consultant|endocrinologist|medical officer",
                              fact.get("author_role", ""), re.I)
                and any(quote and quote in document.get("content", "") for quote in fact.get("evidence_quotes", [])))

    current = [(activity, fact) for activity, fact in pairs
               if activity.get("id") in current_ids and fact.get("fact_type") == "diagnosis"
               and fact.get("status") in {"confirmed", "suspected", "active"}
               and same_review((activity, fact))]
    informed = [(activity, fact) for activity, fact in pairs
                if fact.get("fact_type") == "communication" and fact.get("status") in _ACTUAL_STATUSES
                and same_review((activity, fact))]
    withdrawn.sort(key=lambda pair: fact_order(pair[1]))
    current.sort(key=lambda pair: fact_order(pair[1]))
    informed.sort(key=lambda pair: fact_order(pair[1]))
    # 正文先说判断变化，再保留当前评估中的未知；同源告知只作补充。
    text = " ".join(dict.fromkeys(_fact_patient_text(fact) for _, fact in [*withdrawn, *current, *informed]))
    return (current or withdrawn)[0], "updated", "Your doctor's assessment changed", text


def _patient_updates(view: dict, activities: dict) -> list[dict]:
    delivery = view.get("last_update") or {}
    update = delivery.get("patient_delta", delivery)
    if delivery.get("mode") == "historical_import" and update.get("baseline_version") is None and not any(
            row.get("previous") for row in update.get("change_details", [])):
        return []
    received_keys = set(update.get("source_keys", [])) | {d.get("key") for d in update.get("documents", []) if d.get("key")}
    documents = {d["key"]: d for d in update.get("documents", []) if d.get("key")}
    initial_history_keys = {key for key, document in documents.items()
                            if document.get("mode") == "historical_import" and update.get("baseline_version") is None}
    received_operations = {key: doc.get("operation") for key, doc in documents.items()}
    changes = []
    corrected_report_sources = set()
    received_corrections = {key for key in received_keys - initial_history_keys if (
        received_operations.get(key) in {"correct", "amend"}
        or key not in received_operations and any(
            (activity.get("source_operations") or {}).get(key) in {"correct", "amend"}
            for activity in activities.values()))}
    for report in _result_cards(list(activities.values()), update.get("change_details", []), view.get("source_documents"), view.get("report_history")):
        if not report.get("corrected") or not set(report.get("source_keys", [])).intersection(received_corrections):
            continue
        corrected_report_sources.update(report.get("source_keys", []))
        text = _report_correction_text(report)
        if report.get("clinical_review", {}).get("state") != "recorded":
            text += " A clinical review of this corrected result is not recorded here."
        changes.append({**report, "kind": "corrected", "patient_title": "Test report corrected", "patient_text": text})
    # Older saved summaries have smaller snapshots. Current source values can
    # complete their "after" side; absent earlier values stay unknown.
    rows = [{**row, "current": row.get("current") or activities.get(row.get("id"), {})}
            for row in update.get("change_details", [])]
    source_groups = defaultdict(list)
    for key in received_keys - initial_history_keys - corrected_report_sources:
        event_key = documents.get(key, {}).get("event_source_key")
        if not event_key:
            event_key = next((_detail_values({"facts": [fact]}).get("implementationevidencesourceid")
                              or _detail_values({"facts": [fact]}).get("completionsourceid")
                              for activity in activities.values() for fact in activity.get("facts", [])
                              if fact.get("source_key") == key and (_detail_values({"facts": [fact]}).get("implementationevidencesourceid")
                              or _detail_values({"facts": [fact]}).get("completionsourceid"))), None)
        source_groups[event_key or key].append(key)
    for event_key, keys in sorted(source_groups.items(), key=lambda pair: (
            min((documents.get(key, {}).get("received_at") or "" for key in pair[1]), default=""), pair[0])):
        key = event_key if event_key in keys else sorted(keys)[0]
        pairs = [(activity, fact) for activity in activities.values() for fact in activity.get("facts", [])
                 if fact.get("source_key") in keys or fact.get("source_key") == event_key]
        if not pairs:
            continue
        document = dict(documents.get(key, {}))
        for field in ("completion_quote", "implementation_evidence"):
            document[field] = document.get(field) or next((documents[k][field] for k in sorted(keys)
                                                          if documents.get(k, {}).get(field)), None)
        operation = document.get("operation") or next(((a.get("source_operations") or {}).get(key) for a, _ in pairs
                                                       if (a.get("source_operations") or {}).get(key)), None)
        relevant = [row for row in rows if row.get("id") in {a["id"] for a, _ in pairs}]
        changed = [row for row in relevant if _patient_changed_fields(row)]
        instruction_update = _replacement_instruction_update(pairs, activities)
        assessment_update = _assessment_update(pairs, activities, view)
        update_pairs = pairs
        if instruction_update:
            update_pairs, kind, title, text = instruction_update
            primary = update_pairs[0]
        elif assessment_update:
            primary, kind, title, text = assessment_update
        else:
            primary, kind, title, text = _ordinary_update(pairs, document)
        progressed = any((row.get("previous") or {}).get("status")
                         and row["previous"]["status"] not in _ACTUAL_STATUSES
                         and (row.get("current") or {}).get("status") in _ACTUAL_STATUSES
                         for row in relevant)
        has_implementation = any(
            _detail_values({"facts": [fact]}).get("implementationevidencesourceid") for _, fact in pairs)
        implementation = kind == "completed" or progressed or has_implementation
        if progressed and not has_implementation and not instruction_update and not assessment_update:
            kind = "completed"
        source_document = (view.get("source_documents") or {}).get(key, {})
        reason = (document.get("change_reason") or source_document.get("correctionReason")
                  or source_document.get("changeReason") or source_document.get("amendmentReason")) or next((_detail_values({"facts": [f]}).get("correctionreason")
                                                       or _detail_values({"facts": [f]}).get("changereason") for _, f in pairs
                                                       if _detail_values({"facts": [f]}).get("correctionreason")
                                                       or _detail_values({"facts": [f]}).get("changereason")), None)
        explicit_error_reason = bool(document.get("correction_reason") or any(
            _detail_values({"facts": [f]}).get("correctionreason") for _, f in pairs)
            or reason and re.search(r"incorrect|transcription error|correct(?:ion|ed)|erroneous", reason, re.I))
        scoped_reason = False
        candidates = changed
        cancellations = [r for r in changed if "status" in _patient_changed_fields(r)
                         and activities[r["id"]].get("status") == "cancelled"]
        moved_appointments = [r for r in changed if any(field in _patient_changed_fields(r)
                          for field in ("planned_start", "planned_end", "scheduled_start", "scheduled_end"))
                          and activities[r["id"]].get("status") not in {"cancelled", "stopped", "refuted"}
                          and any(f.get("fact_type") == "appointment" for f in activities[r["id"]].get("facts", []))]
        if cancellations:
            candidates = cancellations
            kind, title, text = "cancelled", "Arrangement cancelled", "This arrangement has been cancelled."
        elif moved_appointments and operation != "correct" and not explicit_error_reason:
            candidates = moved_appointments
            kind, title, text = "rescheduled", "Appointment moved", "The earlier appointment time is no longer active. Use the new time shown below."
        elif operation in {"correct", "amend"} and (not implementation or explicit_error_reason) and (reason or changed):
            kind = "corrected" if operation == "correct" or explicit_error_reason else "updated"
            title = "Care record corrected" if kind == "corrected" else "Your care information was updated"
            # A source's explicit correction reason limits the claim. The same
            # document may restate an entire unchanged prescription.
            if reason:
                # The source reason is written by staff for staff ("after
                # source reconciliation"). It stays traceable as the
                # hospital's own note, never as the patient's explanation.
                text = ("The hospital corrected an earlier record. This page now shows the corrected version."
                        if kind == "corrected" else
                        "The hospital updated an earlier record. This page now shows the current version.")
                scoped_reason = True
            else:
                row = changed[0]
                before, after = row.get("previous", {}), row.get("current", {})
                text_change = next((field for field in _patient_field_changes(row) if field["field"] == "text"), None)
                if text_change:
                    after_label = "Corrected record" if kind == "corrected" else "Current plan"
                    text = f"Earlier record: {_copy_text(_patient_text(text_change['previous']))} {after_label}: {_copy_text(_patient_text(text_change['current']))}"
                else:
                    fields = _patient_field_changes(row)
                    detail = next((field for field in fields if field["field"].startswith("detail:")), None)
                    if detail:
                        text = f"Earlier record: {detail['previous']}. Current record: {detail['current']}."
                    else:
                        text = "The details in this care record were corrected." if kind == "corrected" else "Your recorded care plan was updated."
        appointment_corrections = [row for row in changed if any(field in _patient_changed_fields(row)
                                   for field in ("planned_start", "planned_end", "scheduled_start", "scheduled_end", "arrival_time"))
                                   and any(fact.get("fact_type") == "appointment"
                                           for fact in activities[row["id"]].get("facts", []))]
        if scoped_reason and kind in {"corrected", "updated"} and len(appointment_corrections) == 1:
            # An explicit correction reason limits the clinical claim, but
            # must not hide a uniquely evidenced booking-time correction.
            # Other repeated prescription/care wording stays out of this pair.
            selected = appointment_corrections[0]
            primary = next((pair for pair in pairs if pair[0]["id"] == selected["id"]), primary)
        elif (kind in {"rescheduled", "cancelled", "corrected", "updated"} and candidates and not scoped_reason
              and not instruction_update and not (assessment_update and kind == "updated" and title == assessment_update[2])):
            selected = next((r for r in candidates if activities[r["id"]].get("activity_type") == "contact"
                             and any(f.get("fact_type") == "appointment" for f in activities[r["id"]].get("facts", []))), candidates[0])
            primary = next((p for p in pairs if p[0]["id"] == selected["id"]), primary)
        else:
            selected = {}
        before, after = selected.get("previous", {}), selected.get("current", {})
        selected_changes = _patient_field_changes(selected)
        if scoped_reason:
            selected_changes = [field for field in selected_changes if field["field"] in {
                "planned_start", "planned_end", "scheduled_start", "scheduled_end", "arrival_time"}]
        text_change = next((field for field in selected_changes if field["field"] == "text"), None)
        changes.append({**_update_refs(update_pairs, primary), "kind": kind,
            "patient_title": title, "patient_text": text,
            "hospital_note": str(reason).strip() if scoped_reason else None,
            "previous_text": _copy_text(_patient_text(text_change["previous"])) if text_change else None,
            "current_text": _copy_text(_patient_text(text_change["current"])) if text_change else None,
            "previous_source_keys": sorted({source for row in relevant for source in (row.get("previous") or {}).get("source_keys", [])}) if scoped_reason else before.get("source_keys", []),
            "current_source_keys": sorted(keys),
            "previous_start": before.get("planned_start") or before.get("scheduled_start"),
            "previous_end": before.get("planned_end") or before.get("scheduled_end"),
            "previous_arrival_time": before.get("arrival_time"),
            "scheduled_start": (after.get("planned_start") or after.get("scheduled_start")) if kind in {"rescheduled", "corrected", "updated"} else None,
            "scheduled_end": (after.get("planned_end") or after.get("scheduled_end")) if kind in {"rescheduled", "corrected", "updated"} else None,
            "arrival_time": after.get("arrival_time") if kind in {"rescheduled", "corrected", "updated"} else None,
            "changed_fields": sorted({field["field"] for field in selected_changes}) if scoped_reason else sorted({field for row in changed for field in _patient_changed_fields(row)}),
            "field_changes": selected_changes if scoped_reason else [field for row in changed for field in _patient_field_changes(row)],
            "change_count": 1 if scoped_reason else len(changed)})
    return changes


def _finished_preparation(item: dict, activities: list[dict]) -> bool:
    """Keep one-off instructions in history once their recorded context ended.

    Merely passing a date does not prove completion. These narrow matches also
    require a later source-supported performance of the destination visit or
    procedure, and never stop a medicine or ongoing care instruction.
    """
    text = " ".join([item.get("title", ""), item.get("patient_text", ""), *item.get("texts", [])])
    event_time = item.get("clinical_time") or ""
    origin = next((activity for activity in activities if activity.get("id") == item.get("activity_id")), {})
    encounters = {fact.get("encounter_id") for fact in origin.get("facts", []) if fact.get("encounter_id")}
    source_keys = set(origin.get("source_keys", []))

    def same_context(activity: dict) -> bool:
        other_encounters = {fact.get("encounter_id") for fact in activity.get("facts", []) if fact.get("encounter_id")}
        if encounters and encounters.intersection(other_encounters):
            return True
        linked_sources = {link.get("recordKey") for fact in activity.get("facts", []) for link in fact.get("source_links", []) if link.get("relation") in {"fulfills-order", "advances-beyond-preparation-context", "performance-of"}}
        return bool(source_keys.intersection(linked_sources))

    later = [activity for activity in activities if activity.get("status") in _ACTUAL_STATUSES and _event_display_time(activity) >= event_time and same_context(activity)]
    if re.search(r"(?:drive|transport).{0,60}emergency department", text, re.I):
        return any(activity.get("activity_type") == "contact" and re.search(r"emergency assessment|emergency.department", activity.get("title", ""), re.I) for activity in later)
    if re.search(r"preoperative|pre.transfer|theatre transfer|theater transfer|staff.{0,35}escort.{0,30}theatre|clear water.{0,30}(?:until|allowed)|no solid food from midnight|while fasting", text, re.I):
        return any(activity.get("activity_type") == "procedure" and any(fact.get("fact_type") == "procedure" and fact.get("status") in _ACTUAL_STATUSES and not fact.get("is_negated") and re.search(r"surgery|operative|debridement|incision|anaesthesia|anesthesia", fact.get("text", ""), re.I) for fact in activity.get("facts", [])) for activity in later)
    return False


def _merge_repeated_symptom_relief(today: list[dict], information: list[dict]) -> list[dict]:
    """Keep one patient-facing instruction when two records repeat the same plan.

    A physician note and a later portal message can both contain symptom-relief
    advice. The second record remains linked to the visible item, but a patient
    should not have to decide whether two copies are different prescriptions.
    """
    # Similar words do not prove that two source instructions are one order.
    # Information gaps in particular must not overwrite real rest/fluid tasks.
    # Their shared reading entrance is built by information_groups instead.
    return information


def _is_unnamed_medicine_information(item: dict) -> bool:
    """Identify a source note that mentions symptom relief without a prescription.

    The record can tell us that symptom relief was discussed while omitting the
    product and dose. That is useful information, but it is not an executable
    patient task and must not be placed in ``What to do now``.
    """
    text = " ".join([
        item.get("patient_title", ""), item.get("patient_text", ""),
        *item.get("texts", []), *item.get("instruction_lines", []),
    ])
    return bool(
        re.search(r"symptom.?relief", text, re.I)
        and re.search(r"no specific (?:medicine|product|medication).{0,40}(?:dose|recorded|listed)", text, re.I)
    )


def _is_arrangement(item: dict, activity: dict | None) -> bool:
    if not activity:
        return False
    if any(fact.get("fact_type") == "appointment" for fact in activity.get("facts", [])):
        return True
    return _detail_values(activity).get("kind") in {"appointment", "expected_contact_window", "arrival_window", "admission_window", "procedure"}


def _is_earlier_plan(start: str | None, end: str | None, view: dict) -> bool:
    """Passing a recorded plan makes it historical, never proof of completion."""
    as_of = view.get("as_of")
    planned = end or start
    if not planned or not as_of:
        return False
    day, current_day = recorded_date(planned), recorded_date(as_of)
    # A month/year becomes earlier only after that entire recorded period.
    # Comparing the shared precision does not invent a day or midnight.
    if re.fullmatch(r"\d{4}(?:-\d{2})?", day):
        return day < current_day[:len(day)]
    if len(day) != 10 or len(current_day) < 10:
        return False
    if day != current_day:
        return day < current_day
    if "T" in planned and "T" in as_of:
        instant, current = _activity_instant(planned), _activity_instant(as_of)
        return bool(instant and current and instant < current)
    return False


def _only_restated_in_messages(activity: dict, view: dict) -> bool:
    """预约只出现在给患者的消息或信件里时，是对已有安排的转述，不是另一个预约。

    与步骤层 ``patient_events._is_message_source`` 同一规则：按原文档类型判断，
    预约记录（HospitalArrangement）本身不算消息。
    """
    documents = view.get("source_documents") or {}
    keys = {fact.get("source_key") for fact in activity.get("facts", []) if fact.get("fact_type") == "appointment"}
    if not keys:
        return False

    def is_message(key):
        heading = str((documents.get(key) or {}).get("documentType") or "")
        return bool(heading) and heading != "HospitalArrangement" and bool(re.search(r"\b(?:message|letter)\b", heading, re.I))

    return all(is_message(key) for key in keys)


def _arrangement_context(activity: dict, view: dict) -> dict | None:
    """One display decision for an arrangement's home, history and details.

    The source status stays unchanged. In particular, a passed start/window is
    not completion, cancellation, or evidence that no further action is needed.
    Other performed care cannot close this arrangement without an established
    identity link in the clinical projection.
    """
    if not _is_arrangement({}, activity) or activity.get("schedule_role") == "care_note_date":
        return None
    if _only_restated_in_messages(activity, view):
        return None
    status = activity.get("status")
    if status in _ACTUAL_STATUSES:
        state, label, historical = "completed", "Completed", True
        notice = "This step is recorded as completed. Earlier arrival and preparation instructions are kept only as a record."
    elif status in {"cancelled", "stopped"}:
        state, label, historical = status, "Cancelled" if status == "cancelled" else "Earlier plan ended", True
        notice = ("This arrangement was cancelled. The earlier time and preparation instructions are kept only as a record."
                  if status == "cancelled" else
                  "This arrangement is recorded as ended. The earlier time and preparation instructions are kept only as a record.")
    else:
        local_times = _recorded_local_appointment_times(activity)
        start, end = _arrangement_display_times(activity, local_times)
        # The start of expressly ongoing/conditional care is not its end.
        # Those source states and their applicability remain independent.
        historical = status not in {"active", "conditional"} and _is_earlier_plan(start, end, view)
        if historical:
            state, label = "past_unconfirmed", "Earlier plan"
            notice = ("This was an earlier arrangement. This record does not confirm whether it took place. "
                      "Ask your care team if you are unsure whether it still needs to happen.")
        else:
            state = "scheduled" if start or end else "unknown"
            label, notice = _patient_status_label(activity), None
    return {"state": state, "status_label": label, "notice": notice,
            "historical": historical, "is_current_arrangement": not historical}


def _merge_repeated_instructions(items: list[dict]) -> list[dict]:
    """Join a repeated portal reminder to its fuller existing instruction.

    Only complete lexical containment qualifies; the fuller wording (including
    restrictions such as no recorded dose) stays unchanged.
    """
    # Only the identical source-backed fact set is safe to collapse here.
    # Word containment loses negation, conditional limits and source identity.
    merged, seen = [], set()
    for item in items:
        key = (item.get("track_id"), tuple(sorted(item.get("fact_ids", []))),
               tuple(sorted(item.get("source_keys", []))))
        if not key[1] or key not in seen:
            merged.append(item)
            seen.add(key)
    return merged


def _medicine_summary(activity: dict, members: list[dict], include_schedules: bool = False) -> dict | None:
    """Extract exact display fragments; complex/conditional dosing stays verbatim."""
    details = _detail_values(activity)
    medicine = details.get("medication")
    if not medicine:
        return None
    pairs = [(member, fact) for member in members for fact in member.get("facts", [])
             if include_schedules or member.get("instruction_applicability", {}).get(fact.get("fact_id"), {}).get("state") not in {"ended", "upcoming"}]
    facts = [fact for _, fact in pairs]
    lines = []
    schedules = []
    for member, fact in pairs:
        state = member.get("instruction_applicability", {}).get(fact.get("fact_id"), {}).get("state", "unknown")
        derived = temporal_fact_lines(member, fact, ("current", "upcoming", "ended") if include_schedules else ("current",))
        values = [_copy_text(line) for line in derived] if derived is not None else [_fact_patient_text(fact)]
        lines.extend(values)
        if include_schedules and re.search(r"\b\d{1,2}:\d{2}\b", fact.get("text", "")):
            for line in values:
                schedules.append({"kind": "first_day" if re.search(r"first (?:oral )?dose", fact.get("text", ""), re.I) else "regular",
                                  "text": line, "times": re.findall(r"\b\d{1,2}:\d{2}\b", line), "state": state,
                                  "date_label": (fact.get("instruction_scope") or {}).get("starts_at"),
                                  "fact_ids": [fact["fact_id"]], "source_keys": [fact["source_key"]]})
    lines = list(dict.fromkeys(lines))
    first = next((line for line in lines if re.search(r"take the first (?:oral )?dose on .+? at \d{1,2}:\d{2}", line, re.I)), None)
    regular = next((line for line in lines if re.fullmatch(r"From .+?, take doses at [0-9:, and]+\.?", line, re.I)), None)
    course_text = next((line for line in lines if re.search(r"prescribed:.+? from .+? through the last doses on .+", line, re.I)), None)
    first_date = re.search(r"first (?:oral )?dose on (.+?) at \d", first, re.I) if first else None
    regular_date = re.search(r"^From (.+?), take doses", regular, re.I) if regular else None
    course_dates = re.search(r" from (.+?) through the last doses on (.+?)\.?$", course_text, re.I) if course_text else None
    # This small layout represents a sourced oral course only. It must never
    # condense pump settings, backup injections or conditional insulin rules.
    if not course_text or not re.search(r"\borally\b|\bby mouth\b", course_text, re.I) or any(re.search(r"\binsulin\b|\bpump\b", line, re.I) for line in lines):
        return None
    used = {line for line in [first, regular, course_text] if line}
    precautions = [line for line in lines if line not in used and re.search(r"take|do not|don't|before|after|with|unless|if|never|avoid", line, re.I)]
    return {
        "named_medicine": medicine,
        "strength": details.get("strengthandformulation") or details.get("strength"),
        "dose": details.get("doserouteandfrequency") or details.get("dose") or details.get("dosage"),
        "first_day": {"date_label": first_date.group(1), "times": re.findall(r"\b\d{1,2}:\d{2}\b", first), "text": first} if first_date else None,
        "regular": {"date_label": regular_date.group(1), "times": re.findall(r"\b\d{1,2}:\d{2}\b", regular), "text": regular} if regular_date else None,
        "course": {"start_label": course_dates.group(1), "end_label": course_dates.group(2).rstrip("."), "text": course_text} if course_dates else None,
        "precautions": precautions,
        "original_lines": lines,
        "schedules": schedules,
        "fact_ids": sorted({fact["fact_id"] for fact in facts if fact.get("fact_id")}),
        "source_keys": sorted({fact["source_key"] for fact in facts if fact.get("source_key")}),
    }


def _group_medicine_instructions(items: list[dict], activities: dict, related: list[dict] | None = None) -> list[dict]:
    """Show the complete schedule only for an explicitly bound prescription.

    The display may include a future schedule from that same order; eligibility
    remains restricted to current facts and is not lent to those future doses.
    """
    roots = {f["fact_id"]: (a, f) for a in activities.values() for f in a.get("facts", [])
             if (f.get("fact_type") == "order" or re.search(r"\bprescribed\b", f.get("text", ""), re.I))
             and _detail_values({"facts": [f]}).get("medication")}
    bindings = {}
    for a in activities.values():
        for f in a.get("facts", []):
            if f.get("fact_id") in roots:
                bindings[f["fact_id"]] = f["fact_id"]
            for child in a.get("temporal_instructions", {}).get(f.get("fact_id"), {}).get("items", []):
                parent = child.get("prescription_scope", {}).get("parent_order_fact_id")
                root = roots.get(parent)
                same_origin = root and (f.get("source_identity"), f.get("source_revision")) == (root[1].get("source_identity"), root[1].get("source_revision"))
                if parent in roots and same_origin:
                    bindings[f["fact_id"]] = parent
    groups, remaining = {}, []
    for item in items:
        parents = {bindings[key] for key in item.get("fact_ids", []) if key in bindings}
        if len(parents) != 1:
            remaining.append(item)
        else:
            groups.setdefault(next(iter(parents)), []).append(item)
    # Older authored fixtures may not carry the explicit temporal link yet.
    # When related medication cards are supplied, bind only cards from the
    # same track and source as the single named prescription.
    if related and len(roots) == 1:
        parent, (root_activity, root_fact) = next(iter(roots.items()))
        root_sources = set(root_activity.get("source_keys", [])) or {root_fact.get("source_key")}
        root_track = root_activity.get("track_id")
        for candidate in related:
            if any(identifier in bindings for identifier in candidate.get("fact_ids", [])):
                continue
            candidate_activity = activities.get(candidate.get("activity_id"), {})
            candidate_sources = set(candidate_activity.get("source_keys", [])) or set(candidate.get("source_keys", []))
            if candidate_activity.get("track_id") == root_track and root_sources.intersection(candidate_sources):
                for identifier in candidate.get("fact_ids", []):
                    bindings[identifier] = parent
                groups.setdefault(parent, []).append(candidate)
    for parent, cards in groups.items():
        root_activity, root_fact = roots[parent]
        members = []
        for a in activities.values():
            facts = [f for f in a.get("facts", []) if bindings.get(f.get("fact_id")) == parent]
            if facts:
                members.append({**a, "facts": facts})
        summary = _medicine_summary(root_activity, members, include_schedules=True)
        if not summary:
            remaining.extend(cards)
            continue
        summary["prescription_fact_id"] = parent
        root_activity.setdefault("patient_display", {})["medicine_summary"] = deepcopy(summary)
        base = next((card for card in cards if parent in card.get("fact_ids", [])), cards[0])
        current_ids = sorted({key for card in cards for key in card.get("fact_ids", [])})
        summary["display_fact_ids"] = summary["fact_ids"]
        remaining.append({**base, "patient_title": summary["named_medicine"], "title": summary["named_medicine"],
                          "display_kind": "medication", "item_type": "medication", "activity_type": "medication",
                          "patient_text": summary["course"]["text"] if summary.get("course") else summary["original_lines"][0],
                          "texts": summary["original_lines"], "instruction_lines": summary["original_lines"],
                          "medicine_summary": summary, "preparation": [], "fact_ids": current_ids,
                          "activity_ids": list(dict.fromkeys(a["id"] for a in members)),
                          "source_keys": summary["source_keys"]})
    return remaining


def _patient_dressing_instructions(items: list[dict], activities: dict, related: list[dict] | None = None) -> list[dict]:
    """Separate patient protection from the care service's technical dressing procedure."""
    continued_facts = [fact for row in (related or []) for fact in activities.get(row.get("activity_id"), {}).get("facts", [])
                       if re.search(r"continued one dressing change daily through", fact.get("text", ""), re.I)]
    for item in items:
        activity = activities.get(item.get("activity_id"), {})
        facts = activity.get("facts", [])
        care_facts = [fact for fact in facts if re.search(r"(?:district nurse|wound-care service) is to change the dressing daily", fact.get("text", ""), re.I)]
        if not care_facts:
            continue
        patient_facts = [fact for fact in facts if fact.get("fact_type") == "instruction"
                         and is_patient_action_fact(fact, activity.get("instruction_applicability", {}).get(fact.get("fact_id")))
                         and not re.search(r"district nurse|wound-care service|remove the old dressing|cleans.{0,20}saline|contact layer", fact.get("text", ""), re.I)]
        later_dressing_change = any(candidate.get("track_id") == activity.get("track_id")
                                    and fact.get("fact_type") == "procedure" and fact.get("status") in _ACTUAL_STATUSES
                                    and re.search(r"dressing (?:was )?changed", fact.get("text", ""), re.I)
                                    and (_activity_instant(fact.get("occurred_at") or fact.get("clinical_time") or candidate.get("clinical_time"))
                                         or datetime.min.replace(tzinfo=timezone.utc)) > (_activity_instant(care_facts[0].get("authored_at")) or datetime.min.replace(tzinfo=timezone.utc))
                                    for candidate in activities.values() for fact in candidate.get("facts", []))
        care_text = care_facts[0].get("text", "")
        until = re.search(r"Until (the .+?review), the (?P<service>district nurse|wound-care service) is to change the dressing daily", care_text, re.I)
        if not until:
            continue
        service = until.group("service")
        # A daily care order describes frequency, not a booked appointment slot.
        item["scheduled_start"] = item["scheduled_end"] = item["arrival_time"] = None
        if continued_facts and later_dressing_change:
            continued_text = continued_facts[0].get("text", "")
            through = re.search(r"through (\d{1,2} [A-Za-z]+(?: \d{4})?)", continued_text, re.I)
            care_summary = f"The {service} changes the dressing daily" + (f" through {through.group(1)}." if through else ".")
        else:
            care_summary = f"The {service} is to change the dressing daily until {until.group(1)}."
        lines = list(dict.fromkeys([care_summary,
                                   *(fact["text"] for fact in patient_facts)]))
        current_patient_preparation = item.get("preparation", [])
        current_care_instructions = list(dict.fromkeys(fact["text"] for fact in care_facts))
        if continued_facts and later_dressing_change:
            clinic_day = next((fact for fact in continued_facts
                               if re.search(r"wound-clinic dressing change counts", fact.get("text", ""), re.I)), None)
            lines = [care_summary]
            if clinic_day:
                lines.append("A wound-clinic dressing change counts as that day's change; a separate nursing change is not needed on clinic days.")
            lines.extend(fact["text"] for fact in patient_facts)
            current_patient_preparation = list(dict.fromkeys(fact["text"] for fact in patient_facts))
            current_care_instructions = []
            for fact in care_facts:
                procedure = fact.get("text", "")
                procedure = re.sub(r"^(?:Dressing plan:\s*)?(?:Until the .+? review,\s*)?(?:the (?:district nurse|wound-care service) is to change the dressing daily[:,]?\s*)?", "", procedure, flags=re.I)
                procedure = re.sub(r"\s*Do not soak the wound\.?\s*$", "", procedure, flags=re.I).strip()
                if procedure:
                    current_care_instructions = [f"Dressing-care steps: {procedure[0].upper() + procedure[1:]}"]
                    break
        item.update({"patient_title": "Protect your wound", "patient_text": lines[0], "texts": lines,
                     "instruction_lines": lines, "responsibility": "Patient: protect the dressing. Wound-care service: dressing changes.",
                     "responsibility_label": None, "hide_activity_time": True,
                     "preparation": current_patient_preparation,
                     "care_team_instruction_lines": current_care_instructions})
        if continued_facts and later_dressing_change:
            continued_ids = {fact.get("fact_id") for fact in continued_facts}
            item["fact_ids"] = sorted(set(item.get("fact_ids", [])) | continued_ids)
            for row in related or []:
                row_facts = activities.get(row.get("activity_id"), {}).get("facts", [])
                if not continued_ids.intersection(fact.get("fact_id") for fact in row_facts):
                    continue
                item["activity_ids"] = list(dict.fromkeys([*(item.get("activity_ids") or [item.get("activity_id")]), row.get("activity_id")]))
                item["fact_ids"] = sorted(set(item.get("fact_ids", [])) | {fact.get("fact_id") for fact in row_facts if fact.get("fact_id")})
                item["source_keys"] = sorted(set(item.get("source_keys", [])) | set(row.get("source_keys", [])))
    return items


def _merge_protective_shoe_instructions(items: list[dict], activities: dict) -> list[dict]:
    """Turn repeated discharge and review reminders into one usable action."""
    shoe = [item for item in items if re.search(r"protective shoe|off.loading device", item.get("patient_title", ""), re.I)]
    if len(shoe) < 2:
        return items
    lines = []
    for item in shoe:
        for line in item.get("texts") or [item.get("patient_text", "")]:
            if re.search(r"recorded in the attached discharge plan|(?:patient )?was reminded to use the prescribed off.loading device", line, re.I):
                continue
            if line and line not in lines:
                lines.append(line)
    if not lines:
        return items
    base = next((item for item in shoe if any(re.search(r"wear|standing|walking|barefoot", line, re.I) for line in item.get("texts", []))), shoe[0])
    merged = {**base, "patient_title": "Walking with your protective shoe", "patient_text": lines[0], "texts": lines,
              "instruction_lines": lines,
              "activity_ids": list(dict.fromkeys(identifier for item in shoe for identifier in (item.get("activity_ids") or [item.get("activity_id")]))) ,
              "fact_ids": sorted({fact_id for item in shoe for fact_id in item.get("fact_ids", [])}),
              "source_keys": sorted({key for item in shoe for key in item.get("source_keys", [])})}
    return [merged if item is base else item for item in items if item not in shoe or item is base]


def _merge_dressing_instructions(items: list[dict]) -> list[dict]:
    """Put the current nurse handover beside wound protection, only once."""
    wound = next((item for item in items if item.get("patient_title") == "Protect your wound"), None)
    plan = [item for item in items if item is not wound and re.search(r"dressing (?:care|changes)|daily wound", item.get("patient_title", ""), re.I)]
    if not wound or not plan:
        return items
    lines = list(wound.get("texts") or [wound.get("patient_text", "")])
    for item in plan:
        for line in item.get("texts") or [item.get("patient_text", "")]:
            if re.match(r"Dressing order and coordination:", line, re.I):
                continue
            if line and line not in lines:
                lines.append(line)
        wound["activity_ids"] = list(dict.fromkeys([*(wound.get("activity_ids") or [wound.get("activity_id")]), *(item.get("activity_ids") or [item.get("activity_id")])]))
        wound["fact_ids"] = sorted(set(wound.get("fact_ids", [])) | set(item.get("fact_ids", [])))
        wound["source_keys"] = sorted(set(wound.get("source_keys", [])) | set(item.get("source_keys", [])))
    wound["texts"] = wound["instruction_lines"] = lines
    return [item for item in items if item not in plan]


def _group_preoperative_eating_drinking(items: list[dict], activities: dict) -> list[dict]:
    """One entrance for preparation proven to belong to the same event."""
    groups, rest = {}, []
    for item in items:
        if item.get("activity_type") == "medication" or item.get("medicine_summary"):
            rest.append(item)
            continue
        wanted = set(item.get("fact_ids", []))
        facts = [f for key in item.get("activity_ids") or [item.get("activity_id")] for f in activities.get(key, {}).get("facts", []) if not wanted or f.get("fact_id") in wanted]
        bindings = {binding for f in facts if (binding := preparation_binding(f, activities))}
        if len(bindings) != 1:
            rest.append(item)
        else:
            state = (item.get("applicability") or {}).get("state", "unknown")
            groups.setdefault((next(iter(bindings)), state), []).append(item)
    for binding, members in groups.items():
        lines, seen = [], set()
        for item in members:
            for line in item.get("instruction_lines") or item.get("texts") or [item.get("patient_text", "")]:
                # Identity is already proven. Compare full independent limits,
                # keeping conditions and qualifiers in the equivalence key.
                key = " ".join(line.casefold().split())
                if key and key not in seen:
                    seen.add(key)
                    lines.append(line)
        first = members[0]
        rest.append({**first, "patient_title": "Preparation for your procedure", "preparation_kind": "eating_drinking",
                     "patient_text": lines[0] if lines else first.get("patient_text"), "texts": lines, "instruction_lines": lines,
                     "preparation": lines, "preparation_binding": repr(binding),
                     "activity_ids": list(dict.fromkeys(key for item in members for key in item.get("activity_ids") or [item.get("activity_id")])),
                     "fact_ids": sorted({key for item in members for key in item.get("fact_ids", [])}),
                     "source_keys": sorted({key for item in members for key in item.get("source_keys", [])})})
    return rest


def _today_priority(item: dict, activities: dict) -> int:
    if item.get("patient_title") == "Wait on the ward":
        return -1
    if item.get("activity_type") == "administrative":
        return 3
    activity = activities.get(item.get("activity_id"), {})
    details = _detail_values(activity)
    if item.get("activity_type") == "medication":
        # A named prescription stays prominent. An unspecified symptom-relief
        # reminder should not push rest and fluid instructions underneath it.
        return 0 if details.get("medication") or details.get("dose") or details.get("dosage") else 2
    return 1


def _separate_procedure_responsibilities(buckets: dict, activities: dict) -> None:
    """A planned operation belongs to the team, its preparation to the patient."""
    for item in list(buckets["now"]):
        activity = activities.get(item.get("activity_id"), {})
        facts = activity.get("facts", [])
        if activity.get("activity_type") != "procedure" or activity.get("status") not in {"planned", "ordered"}:
            continue
        if not re.search(r"surgery|operative|debridement|incision", activity.get("title", ""), re.I):
            continue
        decisions = [fact for fact in facts if fact.get("fact_type") in {"work_plan", "procedure", "order"}
                     and re.search(r"planned|surgeon|operative", fact.get("text", ""), re.I)]
        team_item = {**item, "bucket": "waiting", "patient_title": "Procedure planned by your care team",
                     "status_label": "Your care team is arranging this"}
        if decisions:
            team_item["patient_text"] = _patient_text(decisions[0]["text"])
            team_item["texts"] = list(dict.fromkeys(_patient_text(fact["text"]) for fact in decisions))
        if not any(row.get("activity_id") == item.get("activity_id") for row in buckets["waiting"]):
            buckets["waiting"].append(team_item)
        buckets["now"].remove(item)
        prep = [fact for fact in facts if fact.get("fact_type") == "instruction"
                and is_patient_action_fact(fact, activity.get("instruction_applicability", {}).get(fact.get("fact_id")))]
        existing = " ".join(text for row in buckets["now"] for text in row.get("texts", []))
        uncovered = []
        for fact in prep:
            text = " ".join(_current_fact_lines(activity, fact))
            # Existing explicit fasting instructions can cover a duplicated
            # booking paragraph, without carrying the surgeon's decision into
            # the patient's action list or altering the recorded restrictions.
            water_time = re.search(r"clear water.{0,35}(\d{1,2}:\d{2})", text, re.I)
            repeat_fast = re.search(r"no solid food.{0,35}midnight", text, re.I) and water_time
            covered_fast = bool(water_time and re.search(r"no solid food.{0,65}midnight", existing, re.I)
                                and re.search(r"clear water.{0,35}" + re.escape(water_time.group(1)), existing, re.I))
            if text and not (repeat_fast and covered_fast and not re.search(r"\bif\b|unless|medicine|dose|insulin", text, re.I)):
                uncovered.append(fact)
        if uncovered:
            texts = list(dict.fromkeys(line for fact in uncovered for line in _current_fact_lines(activity, fact)))
            if not texts:
                continue
            buckets["now"].append({**item, **_source_ref(activity, uncovered), "patient_title": "Before your procedure",
                                    "patient_text": texts[0], "texts": texts, "instruction_lines": texts,
                                    "display_kind": "instructions", "activity_type": "care"})
    for item in buckets["now"]:
        activity = activities.get(item.get("activity_id"), {})
        patient_facts = [fact for fact in activity.get("facts", []) if fact.get("fact_type") in {"instruction", "work_plan", "communication"}
                         and re.search(r"remain on the ward|staff will escort|independent travel and self.check.in", fact.get("text", ""), re.I)]
        if patient_facts:
            patient_facts.sort(key=lambda fact: not bool(re.search(r"remain on the ward", fact["text"], re.I)))
            texts = list(dict.fromkeys(line for fact in patient_facts for line in _current_fact_lines(activity, fact)))
            if not texts:
                continue
            item.update({**_source_ref(activity, patient_facts), "patient_title": "Wait on the ward", "patient_text": texts[0], "texts": texts, "instruction_lines": texts})


def _journey_source_labels(activities: list[dict], source_documents: dict | None = None) -> dict:
    labels = defaultdict(list)
    for key, document in (source_documents or {}).items():
        if document.get("recordType") == "ClinicalDiagnosisReview":
            labels[key].append("ClinicalDiagnosisReview")
    for activity in activities:
        for fact in activity.get("facts", []):
            for detail in fact.get("details", []):
                if _detail_name(detail.get("name", "")) in {"documenttype", "sourceheading"}:
                    labels[fact.get("source_key")].append(detail.get("value", ""))
    return {key: " ".join(dict.fromkeys(values)) for key, values in labels.items()}


def _journey_source_kind(label: str) -> tuple[str, str | None]:
    """Patient names for explicitly described source documents, not inferred care."""
    names = [
        (r"\bClinicalDiagnosisReview\b", "assessment_update", "Doctor's updated assessment"),
        (r"telephone triage", "triage", "Nurse phone assessment"),
        (r"patient portal message", "message", "Message from your care team"),
        (r"result review and telephone", "result_call", "Doctor's results call"),
        (r"follow.up telephone|interim telephone", "follow_up", "Follow-up call"),
        (r"specimen collection", "sample", "Sample collection"),
        (r"operative report", "surgery", "Foot wound surgery"),
        (r"discharge (?:summary|wound|electronic prescription)", "discharge", "Going home and your care plan"),
        (r"emergency.*laboratory report", "report", "Blood test results"),
        (r"(?:laboratory|radiology|ultrasound|MRI|microbiology|PCR) report|final .*PCR report", "report", "Test results"),
        (r"anaesthesia recovery", "recovery", "Recovery after anaesthesia"),
        (r"preoperative|perioperative.*fasting", "preparation", "Preparing for surgery"),
        (r"MRI appointment|MRI diabetes.device", "scan", "Preparing for your MRI scan"),
        (r"emergency department physician", "assessment", "Emergency department assessment"),
        (r"urgent health.centre physician", "assessment", "Health-centre assessment"),
        (r"same.day physician assessment", "assessment", "Doctor's assessment"),
        (r"foot.team surgical consultation", "assessment", "Foot team review"),
        (r"vascular assessment", "assessment", "Foot circulation review"),
        (r"postoperative ward progress", "ward", "Recovery on the ward"),
        (r"ward diabetes monitoring", "ward", "Diabetes care in hospital"),
        (r"reconciled diabetes medication and pump", "medicines", "Insulin and pump plan"),
        (r"intravenous antimicrobial order|medication administration", "medicines", "Medicines in hospital"),
        (r"diabetes.*annual review", "review", "Annual diabetes review"),
        (r"diabetes nurse follow.up", "review", "Diabetes nurse review"),
        (r"diabetes physician outpatient", "review", "Diabetes review"),
        (r"wound.clinic (?:review|outcome)", "review", "Wound-clinic review"),
        (r"community nursing wound.care", "nursing", "Nursing wound care"),
    ]
    return next(((kind, title) for pattern, kind, title in names if re.search(pattern, label, re.I)), ("care", None))


def _journey_event(activity: dict, all_activities: list[dict]) -> tuple[str, str | None, str | None]:
    """Use explicit fulfillment evidence before an old booking's recording time."""
    details = _detail_values(activity)
    source = details.get("completionsourceid") if activity.get("status") in _ACTUAL_STATUSES else None
    when = _event_display_time(activity)
    event_facts = [fact for candidate in all_activities for fact in candidate.get("facts", [])
                   if source and fact.get("source_key") == source]
    if not event_facts:
        event_facts = activity.get("facts", [])
    encounters = {fact["encounter_id"] for fact in event_facts if fact.get("encounter_id")}
    return when, next(iter(encounters)) if len(encounters) == 1 else None, source


def _journey_time_key(value: str | None) -> str:
    instant = _activity_instant(value)
    return instant.isoformat() if instant else value or ""


def _journey_identity(facts: list[dict], source: str) -> tuple | str:
    identities = {tuple(fact["source_identity"]) for fact in facts
                  if isinstance(fact.get("source_identity"), (list, tuple))}
    return next(iter(identities)) if len(identities) == 1 else source


def _journey_arrangement_references(activity: dict, facts: list[dict], view: dict) -> dict:
    """旧联系保留当时事实，同时说明同一预约后来发生的准确变化。

    只使用已经归入同一预约、且有准确正式来源支持的当前预约；不会根据
    同名、同时间寻找另一张卡，也不会把消息本身改成取消或完成。
    """
    documents = view.get("source_documents") or {}
    formal = []
    for candidate in activity.get("facts", []):
        document = documents.get(candidate.get("source_key")) or {}
        if (candidate.get("fact_type") == "appointment" and candidate.get("explicit_id")
                and not candidate.get("is_historical") and not candidate.get("is_negated")
                and document.get("recordType") == "HospitalArrangement"
                and document.get("arrangementId") == candidate["explicit_id"]
                and document.get("source_revision") == candidate.get("source_revision")
                and document.get("source_identity") == list(candidate.get("source_identity") or [])):
            formal.append((candidate, document))
    if len(formal) != 1:
        return {}
    current, document = formal[0]
    episodes = {candidate["episode_id"] for candidate in activity.get("facts", []) if candidate.get("episode_id")}
    if len(episodes) > 1:
        return {}
    current_time = _activity_instant(current.get("authored_at"))
    result = {}
    for fact in facts:
        prior_time = _activity_instant(fact.get("authored_at"))
        if (fact.get("fact_type") != "appointment" or fact.get("fact_id") == current.get("fact_id")
                or fact.get("is_negated") or fact.get("is_historical")
                or fact.get("explicit_id") and fact["explicit_id"] != current["explicit_id"]
                or tuple(fact.get("source_identity", []))[:2] != tuple(current.get("source_identity", []))[:2]
                or fact.get("episode_id") and episodes and fact["episode_id"] not in episodes
                or not current_time or not prior_time or current_time <= prior_time):
            continue
        state = current.get("status")
        if state == "cancelled":
            notice = "This contact recorded an earlier appointment. That appointment has since been cancelled. The earlier time is no longer active."
            label = "Earlier arrangement — now cancelled"
        elif state in {"completed", "performed", "final"}:
            notice = "This contact recorded an earlier appointment. That appointment is now recorded as completed. You do not need to wait for it again."
            label = "Earlier arrangement — now completed"
        elif state == "stopped":
            notice = "This contact recorded an earlier arrangement. That arrangement is now recorded as ended."
            label = "Earlier arrangement — now ended"
        elif (document.get("operation") in {"correct", "reschedule"}
              and (fact.get("scheduled_start"), fact.get("scheduled_end"))
                  != (current.get("scheduled_start"), current.get("scheduled_end"))):
            notice = ("The appointment details recorded at this contact were later corrected. Use the current appointment details."
                      if document["operation"] == "correct" else
                      "The appointment recorded at this contact was later moved. The earlier time is no longer active. Use the current appointment details.")
            label = "Earlier arrangement — details corrected" if document["operation"] == "correct" else "Earlier arrangement — replaced"
            state = "corrected" if document["operation"] == "correct" else "rescheduled"
        else:
            continue
        result[fact["fact_id"]] = {"state": state, "status_label": label, "notice": notice,
            "activity_id": activity["id"], "current_fact_ids": [current["fact_id"]],
            "current_source_keys": [current["source_key"]]}
    return result


def _journey_assessment_references(activity: dict, facts: list[dict], view: dict) -> dict:
    """只有同一诊断的明确医生更新才能把旧判断标为后来撤回。

    阴性检验、同名诊断或新收到的待审来源均不能自行撤回医生判断。
    这里不改旧事实的confirmed状态，只说明它与当前已发布医生更新的关系。
    """
    if activity.get("status") != "refuted":
        return {}
    documents = view.get("source_documents") or {}
    cutoff = _activity_instant(view.get("as_of"))
    episodes = {fact["episode_id"] for fact in activity.get("facts", []) if fact.get("episode_id")}
    if len(episodes) > 1:
        return {}
    result = {}
    for prior in facts:
        prior_document = documents.get(prior.get("source_key")) or {}
        prior_time = _activity_instant(prior.get("authored_at"))
        if (prior.get("fact_type") != "diagnosis" or prior.get("is_historical") or prior.get("is_negated")
                or prior.get("status") not in {"confirmed", "suspected", "active"}
                or not prior_time or not prior_document
                or len(prior.get("source_identity") or []) != 3 or not prior.get("source_revision")
                or prior_document.get("source_identity") != list(prior.get("source_identity") or [])
                or prior_document.get("source_revision") != prior.get("source_revision")
                or not any(quote and quote in prior_document.get("content", "") for quote in prior.get("evidence_quotes", []))):
            continue
        candidates = []
        for current in activity.get("facts", []):
            document = documents.get(current.get("source_key")) or {}
            current_time = _activity_instant(current.get("authored_at"))
            if (current.get("fact_type") != "diagnosis" or current.get("status") != "refuted"
                    or current.get("is_historical") or current.get("fact_id") == prior.get("fact_id")
                    or not re.search(r"physician|practitioner|doctor|surgeon|consultant|endocrinologist|medical officer",
                                     current.get("author_role", ""), re.I)
                    or not re.search(r"physician|practitioner|doctor|surgeon|consultant|endocrinologist|medical officer",
                                     document.get("author_role", ""), re.I)
                    or len(current.get("source_identity") or []) != 3 or not current.get("source_revision")
                    or tuple(current.get("source_identity", []))[:2] != tuple(prior.get("source_identity", []))[:2]
                    or current.get("episode_id") and episodes and current["episode_id"] not in episodes
                    or prior.get("episode_id") and episodes and prior["episode_id"] not in episodes
                    or not current_time or current_time <= prior_time or cutoff and current_time > cutoff
                    or document.get("operation") in {"retract", "cancel", "stop"}
                    or document.get("source_identity") != list(current.get("source_identity") or [])
                    or document.get("source_revision") != current.get("source_revision")
                    or not any(quote and quote in document.get("content", "") for quote in current.get("evidence_quotes", []))):
                continue
            # 准确当前来源的关系优先；旧fact副本不能绕过来源已撤掉的链接。
            links = document.get("links", [])
            if not any(link.get("relation") == "updates-current-diagnosis"
                       and link.get("recordKey") == prior.get("source_key")
                       and (not link.get("revisionId") or link["revisionId"] == prior.get("source_revision"))
                       for link in links):
                continue
            candidates.append(current)
        if len(candidates) != 1:
            continue
        current = candidates[0]
        result[prior["fact_id"]] = {
            "state": "withdrawn", "status_label": "Earlier assessment — later withdrawn",
            "notice": ("At this earlier contact, your doctor recorded: " + _patient_text(prior.get("text", ""))
                       + " Your doctor later withdrew this assessment. It is kept here as history."),
            "activity_id": activity["id"], "current_fact_ids": [current["fact_id"]],
            "current_source_keys": [current["source_key"]], "clinical_time": current.get("clinical_time"),
        }
    return result


def _journey_activity(activity: dict, facts: list[dict]) -> dict:
    """A display-only activity slice; another contact cannot supply its state.

    The stored activity may include corroboration from several contacts. Its
    current aggregate status and wording are not the state of each old contact.
    Keep the original activity ID for evidence links, and scope all display
    decisions to this event's facts.
    """
    scoped = {**activity, "facts": facts}
    scoped.pop("patient_display", None)
    scoped.pop("patient_item", None)
    scoped["recorded_arrangement_references"] = {
        fact["fact_id"]: deepcopy(activity["recorded_arrangement_references"][fact["fact_id"]])
        for fact in facts if fact.get("fact_id") in activity.get("recorded_arrangement_references", {})}
    scoped["recorded_assessment_references"] = {
        fact["fact_id"]: deepcopy(activity["recorded_assessment_references"][fact["fact_id"]])
        for fact in facts if fact.get("fact_id") in activity.get("recorded_assessment_references", {})}
    scoped["source_keys"] = sorted({fact["source_key"] for fact in facts if fact.get("source_key")})
    scoped["source_operations"] = {key: value for key, value in (activity.get("source_operations") or {}).items()
                                   if key in scoped["source_keys"]}
    if {fact.get("fact_id") for fact in facts} != {fact.get("fact_id") for fact in activity.get("facts", [])}:
        times = [fact.get("performed_start") or fact.get("clinical_time") for fact in facts
                 if fact.get("performed_start") or fact.get("clinical_time")]
        if times:
            scoped["clinical_time"] = min(times, key=_journey_time_key)
        for field in ("performed_start", "performed_end"):
            values = [fact[field] for fact in facts if fact.get(field)]
            scoped[field] = (min(values, key=_journey_time_key) if field == "performed_start"
                             else max(values, key=_journey_time_key)) if values else None
    states = {fact.get("status") for fact in facts if fact.get("status")}
    actual = states.intersection(_ACTUAL_STATUSES)
    if actual:
        scoped["status"] = next(state for state in ("performed", "completed", "final") if state in actual)
    elif activity.get("status") not in states:
        scoped["status"] = next((state for state in ("confirmed", "active", "suspected", "booked", "planned",
                                                      "ordered", "reported", "conditional", "cancelled", "stopped", "refuted")
                                  if state in states), "unknown")
    scoped["text"] = "\n".join(dict.fromkeys(fact.get("text", "") for fact in facts if fact.get("text")))
    return scoped


def _journey_fact_sort_key(fact: dict) -> tuple:
    """Stable care meaning and source content, independent of receipt order.

    A source does not currently expose text offsets. Its identity and recorded
    content therefore break ties; generated fact/activity IDs and received_at
    must not decide which patient instruction appears first.
    """
    meaning = {"care_transition": 0, "outcome": 0, "diagnosis": 1,
               "procedure": 2, "result": 3, "communication": 4,
               "appointment": 5, "order": 6, "symptom": 7,
               "instruction": 8, "work_plan": 8, "measurement": 9,
               "context": 10}.get(fact.get("fact_type"), 11)
    normalize = lambda value: re.sub(r"\s+", " ", str(value or "")).strip().casefold()
    return (
        meaning, fact.get("occurred_at") or fact.get("clinical_time") or "",
        tuple(str(part) for part in fact.get("source_identity", [])),
        fact.get("source_key") or "", fact.get("source_revision") or "",
        normalize(fact.get("activity_name")), normalize(fact.get("text")),
        fact.get("status") or "", bool(fact.get("is_negated")),
        tuple(sorted((normalize(detail.get("name")), normalize(detail.get("value")))
                     for detail in fact.get("details", []))),
        tuple(sorted(normalize(quote) for quote in fact.get("evidence_quotes", []))),
    )


def _journey_status_label(activity: dict) -> str | None:
    facts = activity.get("facts", [])
    summaries = activity.get("recorded_arrangement_summaries", {})
    if facts and all(summaries.get(fact.get("fact_id"), {}).get("verified") for fact in facts):
        return "Recorded arrangement summary"
    references = activity.get("recorded_arrangement_references", {})
    if facts and all(fact.get("fact_id") in references for fact in facts):
        labels = {references[fact["fact_id"]]["status_label"] for fact in facts}
        return next(iter(labels)) if len(labels) == 1 else "Earlier arrangement"
    if activity.get("recorded_assessment_references"):
        return "Earlier assessment — later withdrawn"
    instruction_facts = [fact for fact in facts if fact.get("instruction_scope")
                         or fact.get("fact_type") in {"instruction", "order", "work_plan"}]
    if instruction_facts and len(instruction_facts) == len(facts):
        states = [activity.get("instruction_applicability", {}).get(fact.get("fact_id"), {}).get("state")
                  for fact in instruction_facts]
        if states and all(state == "ended" for state in states):
            return "No longer current"
        if states and all(state in {"ended", "unknown"} for state in states):
            return "Timing unclear"
    if facts and all(fact.get("fact_type") == "care_transition"
                     and fact.get("status") in {"planned", "booked"} for fact in facts):
        return "Plan recorded at this contact"
    return _patient_status_label(activity)


def _journey_fact_status_label(activity: dict, fact: dict) -> str | None:
    if activity.get("recorded_arrangement_summaries", {}).get(fact.get("fact_id"), {}).get("verified"):
        return "Recorded arrangement summary"
    reference = activity.get("recorded_arrangement_references", {}).get(fact.get("fact_id"))
    if reference:
        return reference["status_label"]
    assessment = activity.get("recorded_assessment_references", {}).get(fact.get("fact_id"))
    if assessment:
        return assessment["status_label"]
    if fact.get("instruction_scope") or fact.get("fact_type") in {"instruction", "order", "work_plan"}:
        state = activity.get("instruction_applicability", {}).get(fact.get("fact_id"), {}).get("state")
        if state == "ended":
            return "No longer current"
        if state == "unknown":
            return "Timing unclear"
    return _patient_status_label({**activity, "status": fact.get("status") or activity.get("status"), "facts": [fact]})


def _journey_highlights(rows: list[dict], all_activities: list[dict], kind: str) -> list[dict]:
    rows = [{**row, "activity": _journey_activity(row["activity"], row["facts"])} for row in rows]
    candidates = []
    event_activities = [row["activity"] for row in rows]
    for row in rows:
        activity, facts = row["activity"], row["facts"]
        if not facts:
            continue
        booking_change_operations = {"reschedule", "correct"}
        booking_change_sources = {key for key, operation in (activity.get("source_operations") or {}).items()
                                  if operation in booking_change_operations}
        # A fulfilled booking carries old instructions as well as the actual
        # event. Prefer the actual event statement, never its old booking text.
        actual = [fact for fact in facts if fact.get("fact_type") in {"communication", "procedure", "care_transition", "outcome", "result"}
                  and fact.get("status") in _ACTUAL_STATUSES and not _detail_values({"facts": [fact]}).get("completionsourceid")]
        diagnoses = [fact for fact in facts if fact.get("fact_type") == "diagnosis"]
        replacement_appointments = [fact for fact in facts if booking_change_sources and fact.get("source_key") in booking_change_sources
                                    and fact.get("fact_type") == "appointment"]
        selected = replacement_appointments or actual or diagnoses or [fact for fact in facts if fact.get("text")]
        if kind == "message" and any(fact.get("fact_type") == "result" for fact in selected):
            # A patient message may repeat the laboratory values already shown
            # in the report node. Keep the message itself in the story, but do
            # not make the patient read the same result a second time.
            message_subjects = {
                subject for fact in selected if fact.get("fact_type") == "result"
                for subject in (re.findall(r"\binfluenza\s+[ab]\b|\bsars-cov-2\b", fact.get("text", ""), re.I))
            }
            has_matching_report = any(
                candidate.get("id") != activity.get("id")
                and candidate.get("track_id") == activity.get("track_id")
                and candidate.get("status") in _ACTUAL_STATUSES
                and any(
                    fact.get("fact_type") == "result"
                    and fact.get("status") in _ACTUAL_STATUSES
                    and any(subject.casefold() in fact.get("text", "").casefold() for subject in message_subjects)
                    for fact in candidate.get("facts", [])
                )
                for candidate in all_activities
            )
            if has_matching_report:
                selected = [fact for fact in selected if fact.get("fact_type") != "result"]
                if not selected:
                    selected = [fact for fact in facts if fact.get("fact_type") == "communication" and fact.get("text")]
        sample_completed = kind == "sample" and any(
            fact.get("fact_type") == "procedure" and fact.get("status") in _ACTUAL_STATUSES
            and re.search(r"(?:sample|specimen|secretion).{0,30}(?:collected|collection)", fact.get("text", ""), re.I)
            for candidate in event_activities for fact in candidate.get("facts", [])
        )
        if sample_completed:
            # The old instruction to go to sampling is historical once the
            # sample is recorded. Keep it in the details drawer, but do not
            # place it beside the completed collection as if it were current.
            selected = [fact for fact in selected if not (
                fact.get("fact_type") == "instruction" and fact.get("status") in {"planned", "requested"}
            )]
        selected.sort(key=lambda fact: (
            bool(activity.get("status") in _ACTUAL_STATUSES and fact.get("fact_type") == "appointment" and fact.get("status") not in _ACTUAL_STATUSES),
            not bool(fact.get("fact_type") == "procedure" and fact.get("status") in _ACTUAL_STATUSES and re.search(r"performed.{0,40}(?:incision|debridement)|underwent.{0,40}(?:drainage|debridement)", fact.get("text", ""), re.I)),
            0 if fact.get("fact_type") == "procedure" and fact.get("status") in _ACTUAL_STATUSES else
            1 if fact.get("fact_type") == "result" and not fact.get("is_negated") else
            2 if fact.get("fact_type") == "symptom" and not fact.get("is_negated") else 3,
            _journey_fact_sort_key(fact),
        ))
        instruction_states = {activity.get("instruction_applicability", {}).get(fact.get("fact_id"), {}).get("state")
                              for fact in facts if fact.get("fact_type") in {"instruction", "order", "work_plan"}}
        distinct_instruction_states = len(instruction_states) > 1 and "ended" in instruction_states
        display_limit = 3 if distinct_instruction_states else 2 if activity.get("display_kind") == "context" else 1
        for fact in selected[:display_limit]:
            text = _patient_text(fact.get("text", ""))
            reference = (activity.get("recorded_arrangement_references", {}).get(fact.get("fact_id"))
                         or activity.get("recorded_assessment_references", {}).get(fact.get("fact_id")))
            if reference:
                text = reference["notice"]
            if booking_change_sources and kind in {"planned", "earlier_plan"}:
                is_correction = any((activity.get("source_operations") or {}).get(key) == "correct"
                                    for key in booking_change_sources)
                text = ("The appointment record was corrected. Use the updated details shown here."
                        if is_correction else
                        "This appointment has moved. The earlier time is no longer active. Use the new time shown above.")
            if kind == "sample" and fact.get("fact_type") == "order" and fact.get("status") == "ordered":
                has_collection = any(
                    other.get("activity_type") in {"test", "procedure"}
                    and other.get("id") != activity.get("id")
                    and any(candidate.get("fact_type") == "procedure" and candidate.get("status") in _ACTUAL_STATUSES
                            and re.search(r"(?:sample|specimen|secretion).{0,30}(?:collected|collection)", candidate.get("text", ""), re.I)
                            for candidate in other.get("facts", []))
                    for other in event_activities
                )
                if has_collection:
                    continue
            if activity.get("status") in _ACTUAL_STATUSES and _detail_values({"facts": [fact]}).get("completionsourceid") and "\nCompletion record:" in text:
                text = text.split("\nCompletion record:", 1)[1].strip()
            if not text:
                continue
            status = _journey_fact_status_label(activity, fact)
            if fact.get("fact_type") == "care_transition" and fact.get("status") in {"planned", "booked"}:
                # This is what was arranged during the earlier contact. A
                # later visit's completion belongs to that visit, and cannot
                # replace this contact's historical statement or status.
                status = "Plan recorded at this contact"
            priority = 0 if fact.get("fact_type") in {"care_transition", "outcome"} or fact.get("fact_type") == "diagnosis" and not fact.get("is_negated") else 1 if fact.get("fact_type") in {"result", "communication", "procedure"} else 2 if fact.get("fact_type") == "symptom" else 3
            if activity.get("status") in _ACTUAL_STATUSES and fact.get("status") in {"booked", "planned", "ordered", "conditional"}:
                priority = 6
            if fact.get("fact_type") == "procedure" and fact.get("status") in _ACTUAL_STATUSES:
                priority = 0
            if kind == "report" and fact.get("fact_type") == "result":
                priority = -1 if not fact.get("is_negated") else 0
            elif kind == "report":
                priority = 3
            if kind == "assessment_update":
                priority = (-3 if fact.get("fact_type") == "diagnosis" and fact.get("status") == "refuted" and not fact.get("is_historical")
                            else -2 if fact.get("fact_type") == "diagnosis" and not fact.get("is_historical") and not fact.get("is_negated")
                            else 4 if fact.get("is_historical") else 3 if fact.get("fact_type") == "result" else priority)
            if kind == "follow_up" and fact.get("fact_type") == "diagnosis":
                priority = 0
            if kind == "assessment" and fact.get("fact_type") == "order" and activity.get("activity_type") == "test":
                priority = 0
            if kind == "assessment" and fact.get("fact_type") == "diagnosis" and fact.get("status") == "suspected":
                priority = -2
            if kind == "assessment" and re.search(r"stable for home while results", text, re.I):
                priority = -1
            if kind == "result_call" and fact.get("fact_type") == "diagnosis" and fact.get("status") == "confirmed" and not fact.get("is_negated"):
                priority = -1
            if kind == "surgery" and fact.get("fact_type") == "procedure" and fact.get("status") in _ACTUAL_STATUSES and re.search(r"performed.{0,40}(?:incision|debridement)|underwent.{0,40}(?:drainage|debridement)", text, re.I):
                priority = -2
            if kind == "sample" and fact.get("fact_type") == "procedure" and re.search(r"(?:sample|secretion|specimen).{0,20}(?:was )?collected", text, re.I):
                priority = -1
            if kind == "message" and re.search(r"influenza A.{0,20}detected", text, re.I) and not re.search(r"not detected", text, re.I):
                priority = -1
            if kind == "nursing" and re.search(r"daily .+?from|three times weekly|reduced .+?weekly review", text, re.I):
                priority = -1
            if activity.get("display_kind") == "instructions" or fact.get("status") == "conditional":
                priority = 5
            if kind in {"triage", "reported_history"} and fact.get("fact_type") == "symptom":
                priority = 0
            candidates.append({"title": _plain_title(activity, all_activities), "text": text,
                "status_label": status or "Recorded", "activity_id": activity["id"], "activity_ids": [activity["id"]],
                "fact_ids": [fact["fact_id"]] if fact.get("fact_id") else [],
                "source_keys": [fact["source_key"]] if fact.get("source_key") else list(activity.get("source_keys", [])),
                "kind": fact.get("fact_type"), "_priority": priority,
                "_source_order": _journey_fact_sort_key(fact)})
    candidates.sort(key=lambda item: (item["_priority"], item["_source_order"]))
    if kind == "recovery" and any(item.get("kind") != "measurement" for item in candidates):
        candidates = [item for item in candidates if item.get("kind") != "measurement"]
    if kind == "assessment" and any(re.search(r"influenza A.{0,45}suspected|suspected.{0,30}influenza A", item["text"], re.I) for item in candidates):
        # A recorded non-specific syndrome is not confirmation of influenza A.
        # Its full diagnosis fact remains in the card's source-backed details.
        candidates = [item for item in candidates if not (item.get("kind") == "diagnosis"
                      and re.search(r"influenza.like (?:respiratory )?illness", item["text"], re.I))]
    if kind == "reported_history":
        if any(re.search(r"\b(?:began|started) on\b", item["text"], re.I) and item.get("kind") == "symptom" for item in candidates):
            # The onset card tells the patient's symptom story. Exposure and
            # other same-day history remain reachable through the card facts.
            candidates = [item for item in candidates if item.get("kind") == "symptom"]
        candidates.sort(key=lambda item: (item["_priority"], -len(item["text"]), item["_source_order"]))
    unique = []
    for item in candidates:
        # Only equivalent text in this already-linked visit is compressed.
        # Different test values, negations, doses, conditions and statuses stay.
        words = [word for word in re.findall(r"[a-z0-9]+", item["text"].casefold()) if word not in {"the", "a", "an", "is", "was"}]
        match = next((old for old in unique if old["status_label"] == item["status_label"] and (old["_words"] == words
                     or kind == "reported_history" and re.fullmatch(r"Symptoms (?:began|started) on .+?\.?", item["text"], re.I)
                     and re.search(r"\b(?:began|started) on\b", old["text"], re.I))), None)
        if match:
            for key in ("activity_ids", "fact_ids", "source_keys"):
                match[key] = list(dict.fromkeys(match[key] + item[key]))
        else:
            unique.append({**item, "_words": words})
    return [{key: value for key, value in item.items() if not key.startswith("_")} for item in unique[:3]]


def _superseded_assessment_note(group_activities: list[dict], all_activities: list[dict]) -> dict | None:
    """Explain how a recorded suspicion relates to a later report or diagnosis.

    A laboratory result is never presented as a clinician-confirmed diagnosis.
    """
    def later_record(activity: dict, fact: dict) -> dict:
        scoped = _journey_activity(activity, [fact])
        return {
            "activity_id": activity["id"],
            "patient_title": _plain_title(scoped),
            "clinical_time": fact.get("clinical_time") or _event_display_time(scoped),
            "status": scoped.get("status"),
            "status_label": _patient_status_label(scoped),
            "fact_ids": [fact["fact_id"]] if fact.get("fact_id") else [],
            "source_keys": [fact["source_key"]] if fact.get("source_key") else [],
        }

    suspected = []
    for activity in group_activities:
        for fact in activity.get("facts", []):
            if fact.get("fact_type") == "diagnosis" and fact.get("status") == "suspected" and not fact.get("is_negated"):
                suspected.append((activity, fact))
    for old_activity, old_fact in suspected:
        old_time = _event_display_time(old_activity) or old_fact.get("clinical_time") or old_fact.get("authored_at") or ""
        old_text = f"{old_activity.get('title', '')} {old_fact.get('text', '')}"
        subject = next((match.group(0) for match in re.finditer(r"\binfluenza\s+[ab]\b|\btype\s+1\s+diabetes\b", old_text, re.I)), None)
        if not subject:
            continue
        confirmed_matches = []
        report_matches = []
        for new_activity in all_activities:
            if new_activity.get("track_id") != old_activity.get("track_id") or new_activity.get("id") == old_activity.get("id"):
                continue
            new_time = _event_display_time(new_activity) or new_activity.get("clinical_time") or ""
            if not new_time or (old_time and new_time <= old_time):
                continue
            for new_fact in new_activity.get("facts", []):
                new_text = f"{new_activity.get('title', '')} {new_fact.get('text', '')}"
                if not re.search(re.escape(subject), new_text, re.I):
                    continue
                if new_fact.get("fact_type") == "diagnosis" and new_fact.get("status") == "confirmed" and not new_fact.get("is_negated"):
                    confirmed_matches.append((new_time, new_activity, new_fact))
                elif (new_activity.get("activity_type") in {"test", "report"}
                      and new_fact.get("fact_type") == "result" and new_fact.get("status") in _RESULT_STATUSES
                      and re.search(r"\b(?:detected|not detected|negative|positive)\b", new_fact.get("text", ""), re.I)):
                    report_matches.append((new_fact.get("authored_at") or new_time, new_activity, new_fact))
        match = max(confirmed_matches, key=lambda row: row[0], default=None)
        if match:
            new_time, new_activity, new_fact = match
            return {
                "text": f"At this visit, your doctor suspected {subject}. A later assessment confirmed it.",
                "source_keys": list(dict.fromkeys(key for key in (old_fact.get("source_key"), new_fact.get("source_key")) if key)),
                "fact_ids": list(dict.fromkeys(identifier for identifier in (old_fact.get("fact_id"), new_fact.get("fact_id")) if identifier)),
                "activity_ids": list(dict.fromkeys([old_activity["id"], new_activity["id"]])),
                "related_records": [later_record(new_activity, new_fact)],
            }
        result_match = max(report_matches, key=lambda row: row[0], default=None)
        if result_match:
            _, new_activity, new_fact = result_match
            negative = new_fact.get("is_negated") or re.search(r"not detected|negative", new_fact.get("text", ""), re.I)
            result_text = f"A later test {'did not detect' if negative else 'detected'} {subject} in your sample."
            return {
                "text": f"At this visit, your doctor suspected {subject}. {result_text}",
                "source_keys": list(dict.fromkeys(key for key in (old_fact.get("source_key"), new_fact.get("source_key")) if key)),
                "fact_ids": list(dict.fromkeys(identifier for identifier in (old_fact.get("fact_id"), new_fact.get("fact_id")) if identifier)),
                "activity_ids": list(dict.fromkeys([old_activity["id"], new_activity["id"]])),
                "related_records": [later_record(new_activity, new_fact)],
            }
    return None


def _journey_cards(track: dict, view: dict) -> list[dict]:
    """A source-bound visit story; original steps, activities and facts are untouched."""
    activities = list(track.get("activities", []))
    all_activities = list(_activity_map(view).values())
    labels = _journey_source_labels(all_activities, view.get("source_documents"))
    context_ids = {item.get("activity_id") for item in view.get("patient_summary", {}).get("follow_up_information", [])
                   if item.get("kind") != "earlier_plan"}
    onset_sources = {(fact.get("source_key"), recorded_date(fact.get("occurred_at")))
                     for activity in activities for fact in activity.get("facts", [])
                     if fact.get("fact_type") == "symptom" and fact.get("occurred_at")
                     and re.search(r"began|started|onset", fact.get("text", ""), re.I)}
    groups = defaultdict(list)

    def add_row(key, activity, facts, when, encounter, title, kind):
        scoped = _journey_activity(activity, facts)
        scoped["recorded_arrangement_references"] = _journey_arrangement_references(activity, facts, view)
        scoped["recorded_assessment_references"] = _journey_assessment_references(activity, facts, view)
        groups[key].append({"activity": scoped, "facts": facts,
                            "time": when, "encounter": encounter, "title": title, "event_kind": kind})

    for activity in activities:
        when, encounter, completion_source = _journey_event(activity, all_activities)
        facts = activity.get("facts", [])
        actual = activity.get("status") in _ACTUAL_STATUSES
        planned = bool(not actual and activity.get("status") in {"booked", "planned"} and activity.get("planned_start")
                       and _is_arrangement({}, activity) and activity.get("id") not in context_ids)
        if planned:
            display = activity.get("patient_display") or patient_display(activity, all_activities)
            plan_kind = "earlier_plan" if (display.get("arrangement_context") or {}).get("is_current_arrangement") is False else "planned"
            key = (plan_kind, activity["id"], recorded_date(activity["planned_start"]))
            add_row(key, activity, facts, activity["planned_start"], None, _plain_title(activity, all_activities), plan_kind)
            continue
        if activity.get("display_kind") == "context":
            fragments = defaultdict(list)
            for fact in facts:
                recorded = fact.get("clinical_time") or when
                occurred = fact.get("occurred_at")
                earlier = bool(occurred and recorded and recorded_date(occurred) < recorded_date(recorded))
                event_time = occurred if earlier else recorded
                source = fact.get("source_key") or activity["id"]
                event_kind, title = _journey_source_kind(labels.get(source, ""))
                fact_encounter = fact.get("encounter_id")
                if earlier:
                    onset = fact.get("fact_type") == "symptom" and re.search(r"began|started|onset", fact.get("text", ""), re.I)
                    onset_context = fact.get("fact_type") == "context" and (source, recorded_date(event_time)) in onset_sources
                    key = ("reported_history", "symptom-onset" if onset or onset_context else source, recorded_date(event_time))
                    title = "Symptoms began" if onset else "Earlier health information"
                    event_kind = "reported_history"
                else:
                    # A report/source identity prevents unrelated records on
                    # the same day from becoming a claimed single visit.
                    identity = fact_encounter or _journey_identity([fact], source)
                    key = (event_kind, identity, _journey_time_key(event_time))
                fragments[(key, event_time, fact_encounter, title, event_kind)].append(fact)
            for (key, event_time, fact_encounter, title, event_kind), selected in fragments.items():
                add_row(key, activity, selected, event_time, fact_encounter, title, event_kind)
            continue
        # A reported earlier development is not a medical visit on that date.
        reported_earlier = [fact for fact in facts if fact.get("occurred_at") and fact.get("clinical_time")
                            and recorded_date(fact["occurred_at"]) < recorded_date(fact["clinical_time"])]
        if not actual and reported_earlier and len(reported_earlier) == len(facts):
            for fact in facts:
                source = fact.get("source_key") or activity["id"]
                key = ("reported_history", source, recorded_date(fact["occurred_at"]))
                add_row(key, activity, [fact], fact["occurred_at"], None, _plain_title(activity, all_activities), "reported_history")
            continue
        source = completion_source or next((fact.get("source_key") for fact in reversed(facts) if fact.get("source_key") in labels), None)
        source = source or (activity.get("source_keys") or [activity["id"]])[-1]
        event_kind, title = _journey_source_kind(labels.get(source, ""))
        performance_events = {(fact.get("source_key"), fact.get("performed_start") or fact.get("clinical_time"),
                               fact.get("encounter_id")) for fact in facts
                              if fact.get("fact_type") == "procedure" and fact.get("status") in _ACTUAL_STATUSES}
        explicit_period = bool(activity.get("performed_end") and event_kind in {"ward", "nursing", "medicines"})
        # A fulfilled appointment explicitly belongs to its performance note.
        # A single collection also retains its linked order as historical
        # evidence. Neither old recording time dates the actual performance.
        anchored = bool(completion_source or explicit_period or event_kind == "sample" and len(performance_events) == 1)
        if anchored or not facts:
            origin_facts = [fact for candidate in all_activities for fact in candidate.get("facts", [])
                            if fact.get("source_key") == source] or facts
            origin = _journey_identity(origin_facts, source)
            identity = origin if event_kind in {"report", "message", "sample"} else encounter or origin
            key = (event_kind, identity, _journey_time_key(when))
            add_row(key, activity, facts, when, encounter, title, event_kind)
            continue
        # One medical activity may be corroborated at several contacts. Use
        # each contact's own facts instead of placing the whole activity under
        # whichever document happens to be last in the stored list.
        fragments = defaultdict(list)
        for fact in facts:
            fact_source = fact.get("source_key") or source
            fact_kind, fact_title = _journey_source_kind(labels.get(fact_source, ""))
            fact_when = fact.get("performed_start") or fact.get("clinical_time") or when
            fact_encounter = fact.get("encounter_id")
            identity = _journey_identity([fact], fact_source) if fact_kind in {"report", "message", "sample"} else fact_encounter or _journey_identity([fact], fact_source)
            key = (fact_kind, identity, _journey_time_key(fact_when))
            fragments[(key, fact_when, fact_encounter, fact_title, fact_kind)].append(fact)
        for (key, fact_when, fact_encounter, fact_title, fact_kind), selected in fragments.items():
            add_row(key, activity, selected, fact_when, fact_encounter, fact_title, fact_kind)
    # This source explicitly summarizes a course of community nursing. Keep
    # its daily/weekly changes together as a period, never as a claimed visit.
    period_groups = defaultdict(list)
    for key in list(groups):
        rows = groups[key]
        sources = {fact.get("source_key") for row in rows for fact in row["facts"] if fact.get("source_key")}
        if key[0] in {"planned", "earlier_plan"} or len(sources) != 1:
            continue
        source = next(iter(sources))
        if not re.search(r"community nursing wound.care handover summary", labels.get(source, ""), re.I):
            continue
        for row in rows:
            period_groups[("nursing", source, "period")].append({**row, "event_kind": "nursing", "title": "Nursing wound care"})
        del groups[key]
    groups.update(period_groups)
    cards = []
    for key, rows in groups.items():
        rows.sort(key=lambda row: (
            min((_journey_fact_sort_key(fact) for fact in row["facts"]), default=()),
            row.get("time") or "", row.get("title") or ""))
        activity_facts = defaultdict(list)
        for row in rows:
            activity_facts[row["activity"]["id"]].extend(row["facts"])
        group_activities = [_journey_activity(next(row["activity"] for row in rows if row["activity"]["id"] == identifier),
                                               list({fact.get("fact_id", id(fact)): fact for fact in facts}.values()))
                            for identifier, facts in activity_facts.items()]
        times = sorted({row["time"] for row in rows if row["time"]})
        period_ends = sorted({activity.get("performed_end") for activity in group_activities if activity.get("performed_end")})
        first_time = times[0] if times else None
        if first_time and len(first_time) == 10:
            # A dated fact inside the same identified visit must not turn
            # that visit into a fictitious midnight event. An actual sourced
            # clock time in this very group supplies its display anchor.
            same_day_times = [value for value in times if value.startswith(first_time + "T")]
            if same_day_times:
                first_time = same_day_times[0]
        if key[0] == "recovery":
            recovery_times = [fact.get("occurred_at") for candidate in group_activities for fact in candidate.get("facts", [])
                              if fact.get("source_key") in {source for activity in group_activities for source in activity.get("source_keys", [])}
                              and fact.get("fact_type") == "outcome" and fact.get("occurred_at")
                              and re.search(r"awake|post.anaesthesia|post.anesthesia|recovery", fact.get("text", ""), re.I)]
            if recovery_times:
                # The same chart contains earlier intraoperative readings.
                # They remain in details and do not date postoperative recovery.
                first_time = min(recovery_times)
        last_time = max([*times, *period_ends], default=None)
        event_kind = key[0]
        titles = list(dict.fromkeys(row["title"] for row in rows if row["title"]))
        title = titles[0] if titles else _step_title(group_activities)
        if event_kind == "scan" and any(activity.get("activity_type") == "test" and activity.get("status") in _ACTUAL_STATUSES
                                         and re.search(r"\bMRI\b", activity.get("title", ""), re.I) for activity in group_activities):
            title = "MRI scan completed"
        if period_ends and event_kind == "ward" and any(re.search(r"\bcefuroxime\b", activity.get("title", ""), re.I) for activity in group_activities):
            title = "Antibiotics through a drip"
        if event_kind == "reported_history" and any(row["title"] == "Symptoms began" for row in rows):
            title = "Symptoms began"
        highlights = _journey_highlights(rows, all_activities, event_kind)
        # A card always says something useful without opening another layer.
        if not highlights:
            highlights = [{"title": title, "text": _patient_text(group_activities[0].get("text", "")) or title,
                           **_source_ref(group_activities[0]), "activity_ids": [group_activities[0]["id"]], "status_label": "Recorded", "kind": "record"}]
        primary_ids = list(dict.fromkeys(identifier for item in highlights for identifier in item["activity_ids"]))
        identifiers = [activity["id"] for activity in group_activities]
        states = {activity.get("status") for activity in group_activities}
        event_facts = [fact for row in rows for fact in row["facts"]]
        card_kind = "reported_history" if event_kind == "reported_history" else event_kind if event_kind in {"planned", "earlier_plan"} else "cancelled" if states == {"cancelled"} else "completed" if states and states.issubset(_ACTUAL_STATUSES) else "waiting" if states and states.issubset({"ordered", "waiting", "unknown", "in-progress"}) else "recorded_visit"
        instruction_facts = [fact for fact in event_facts if fact.get("instruction_scope")
                             or fact.get("fact_type") in {"instruction", "order", "work_plan"}]
        instruction_states = [row["activity"].get("instruction_applicability", {}).get(fact.get("fact_id"), {}).get("state")
                              for row in rows for fact in row["facts"]
                              if fact.get("instruction_scope") or fact.get("fact_type") in {"instruction", "order", "work_plan"}]
        if (instruction_facts and len(instruction_facts) == len(event_facts) and instruction_states
                and all(state in {"ended", "unknown"} for state in instruction_states)):
            card_kind = "recorded_visit"
        report_operations = {
            (row["activity"].get("source_operations") or {}).get(fact.get("source_key"))
            for row in rows for fact in row["facts"]
            if row.get("event_kind") == "report" and fact.get("fact_type") == "result"
        }
        if event_kind == "report" and report_operations.intersection({"correct", "amend"}):
            card_kind = "corrected"
        label = {"reported_history": "Reported history", "planned": "Planned", "earlier_plan": "Earlier plan", "completed": "Completed", "cancelled": "Cancelled", "corrected": "Corrected report", "recorded_visit": "Care recorded"}.get(card_kind, "Care recorded")
        if (instruction_facts and len(instruction_facts) == len(event_facts) and instruction_states
                and all(state in {"ended", "unknown"} for state in instruction_states)):
            label = "Earlier care record"
        if card_kind == "earlier_plan":
            for highlight in highlights:
                highlight["status_label"] = "Earlier plan"
        encounters = {row["encounter"] for row in rows if row["encounter"]}
        facts = event_facts
        # Passing the recorded time changes applicability, not the identity of
        # an arrangement. An already-open history drawer must resolve it again.
        card_identity = ("arrangement", *key[1:]) if key[0] in {"planned", "earlier_plan"} else key
        card = {"id": "journey-" + sha256(repr((track.get("id"), card_identity)).encode()).hexdigest()[:20],
                "title": title, "clinical_date": recorded_date(first_time),
                "clinical_time": first_time, "latest_clinical_time": last_time,
                "timing_note": "Time of day is not specified for this entry." if first_time and len(first_time) == 10 else None,
                "kind": card_kind, "status_label": label, "grouping": "same_source_care_period" if key[-1] == "period" else "reported_event" if card_kind == "reported_history" else "explicit_arrangement" if card_kind in {"planned", "earlier_plan"} else "same_encounter_and_event_date" if encounters else "same_source_event_date",
                "encounter_id": next(iter(encounters)) if len(encounters) == 1 else None,
                "activity_ids": identifiers, "primary_activity_ids": primary_ids,
                "detail_activity_ids": [identifier for identifier in identifiers if identifier not in primary_ids],
                "activity_states": {activity["id"]: {"status": activity.get("status"),
                    "status_label": _journey_status_label(activity), "patient_title": _plain_title(activity)}
                    for activity in group_activities},
                "fact_ids": sorted({fact["fact_id"] for fact in facts if fact.get("fact_id")}),
                "source_keys": sorted({fact["source_key"] for fact in facts if fact.get("source_key")}),
                "highlights": highlights}
        withdrawn = {reference["current_fact_ids"][0]: reference for activity in group_activities
                     for reference in activity.get("recorded_assessment_references", {}).values()}
        if withdrawn:
            card["status_label"] = "Earlier assessment"
            card["status_note"] = "Your doctor later withdrew an assessment recorded at this contact. The earlier judgment is kept as history."
            card["related_records"] = [{"activity_id": reference["activity_id"],
                "patient_title": "Doctor's updated assessment", "clinical_time": reference["clinical_time"],
                "status": "refuted", "status_label": "Assessment withdrawn",
                "fact_ids": reference["current_fact_ids"], "source_keys": reference["current_source_keys"]}
                for reference in withdrawn.values()]
        assessment_note = None if withdrawn else _superseded_assessment_note(group_activities, all_activities)
        if assessment_note:
            card["status_note"] = assessment_note["text"]
            if event_kind == "assessment":
                card["status_label"] = "Earlier assessment"
            # Later evidence explains the relationship without becoming part
            # of what was known or recorded during this earlier event.
            card["related_records"] = assessment_note["related_records"]
        sample_completed = any(
            fact.get("fact_type") == "procedure" and fact.get("status") in _ACTUAL_STATUSES
            and re.search(r"(?:sample|specimen|secretion).{0,30}(?:collected|collection)", fact.get("text", ""), re.I)
            for activity in group_activities for fact in activity.get("facts", [])
        )
        if sample_completed:
            sample_facts = [
                (activity, fact)
                for activity in group_activities for fact in activity.get("facts", [])
                if fact.get("fact_type") == "procedure" and fact.get("status") in _ACTUAL_STATUSES
                and re.search(r"\b(?:sample|specimen|secretion)\b", fact.get("text", ""), re.I)
                and re.search(r"collected|collection|sent to .{0,80}laboratory|transported", fact.get("text", ""), re.I)
            ]
            collection_activities = [activity["id"] for activity, fact in sample_facts]
            collection_facts = [fact for activity, fact in sample_facts]
            sent = any(re.search(r"sent to .{0,80}laboratory|transported", fact.get("text", ""), re.I) for fact in collection_facts)
            card.update({
                "title": "Sample collected",
                "kind": "completed",
                "status_label": "Completed",
                "status_note": None,
                "primary_activity_ids": list(dict.fromkeys(collection_activities)),
                "detail_activity_ids": [identifier for identifier in card["activity_ids"] if identifier not in collection_activities],
                "highlights": [{
                    "title": "Sample collected",
                    "text": "Your sample was collected and sent to the laboratory for testing." if sent else "Your sample was collected.",
                    "status_label": "Completed",
                    "activity_id": collection_activities[0] if collection_activities else group_activities[0]["id"],
                    "activity_ids": list(dict.fromkeys(collection_activities or [group_activities[0]["id"]])),
                    "fact_ids": list(dict.fromkeys(fact.get("fact_id") for fact in collection_facts if fact.get("fact_id"))),
                    "source_keys": list(dict.fromkeys(fact.get("source_key") for fact in collection_facts if fact.get("source_key"))),
                    "kind": "procedure",
                    "responsibility_label": None,
                    "responsibility_text": None,
                }],
            })
        if event_kind in {"planned", "earlier_plan"}:
            display = group_activities[0].get("patient_display") or patient_display(group_activities[0], all_activities)
            card.update({key: display.get(key) for key in ("scheduled_start", "scheduled_end", "arrival_time", "contact", "location", "preparation", "arrangement_context", *LOCAL_TIME_FIELDS)})
            if (display.get("arrangement_context") or {}).get("is_current_arrangement") is False:
                card["status_note"] = display["arrangement_context"]["notice"]
                # The exact old directions stay in the recorded facts drawer.
                # Do not repeat an imperative as the history card's headline.
                card["highlights"] = []
            if display.get("local_start_time"):
                card["timing_note"] = None
        cards.append(card)
    def sort_key(card):
        time = card.get("scheduled_start") or card.get("clinical_time") or ""
        day = recorded_date(time)
        instant = _activity_instant(time)
        return (day[:7], 1 if len(day) == 7 else 0, day, 0 if instant else 1,
                instant.timestamp() if instant else 0, time, card["id"])
    return sorted(cards, key=sort_key)


def _knowledge_attachments(activities: list[dict], catalog: dict, report_representatives: set,
                           audience: str = "patient") -> dict:
    """Select fixed explanations using their maintained matching/placement data."""
    entries = {entry["explanationId"]: entry for entry in catalog.get("entries", [])}
    context = set()
    for activity in activities:
        facts = [fact for fact in activity.get("facts", [])
                 if fact.get("fact_type") in {"diagnosis", "context"}
                 and not fact.get("is_negated") and not fact.get("is_historical")
                 and fact.get("status") in {"confirmed", "active", "reported"}]
        if facts:
            context.update(activity_concepts({"facts": facts}, catalog))
    candidates, matches = defaultdict(list), defaultdict(list)
    for activity in activities:
        decorated = {**activity, "context_concept_keys": sorted(context)}
        for identifier in match_explanations(decorated, catalog, audience):
            placement = entries.get(identifier, {}).get("matching", {}).get("placement", "activity")
            if placement == "report_representative" and activity.get("id") not in report_representatives:
                continue
            if placement in {"first", "first_per_status"}:
                scope = activity.get("status") if placement == "first_per_status" else "first"
                candidates[(identifier, scope)].append((activity.get("clinical_time") or "", activity["id"]))
            else:
                matches[activity["id"]].append(identifier)
    for (identifier, _), rows in candidates.items():
        matches[min(rows)[1]].append(identifier)
    return matches


def _is_laboratory_report(activity: dict) -> bool:
    results = [fact for fact in activity.get("facts", [])
               if fact.get("fact_type") == "result" and fact.get("status") in _RESULT_STATUSES]
    if not results or activity.get("activity_type") != "test":
        return False
    names = " ".join([activity.get("title", ""), *(fact.get("activity_name", "") for fact in results)])
    if re.search(r"\bMRI\b|magnetic resonance|radiograph|radiology|ultrasound|x.ray|\bCT\b", names, re.I):
        return False
    evidence = " ".join([names, *activity.get("source_keys", []),
        *(fact.get("text", "") for fact in results),
        *(detail.get("value", "") for fact in results for detail in fact.get("details", []))])
    return bool(re.search(r"laboratory|\blabs?\b|microbiolog|culture|specimen|\bPCR\b|\bRNA\b|blood|serum|urine|HbA1c|creatinine|glomerular filtration", evidence, re.I))


_PATIENT_COPY_FIELDS = (
    "patient_text", "text", "detail", "description", "message", "current_result",
    "previous_text", "current_text", "responsibility_text", "historical_contact_text",
    "patient_missed_call_text", "review_summary_text", "scope_text", "headline",
)
_PATIENT_COPY_LISTS = (
    "texts", "instruction_lines", "preparation", "result_lines", "patient_detail_lines", "facts_text",
    "historical_preparation", "care_team_instruction_lines",
)


@lru_cache(maxsize=8192)
def _language_details_for_text(text: str) -> tuple:
    # 同一事实会在首页、历史和详情重复出现；只缓存词义分析，
    # 不缓存患者状态、医疗判断或待审核内容。
    return (tuple(language_issues(text)),
            tuple(tuple(explanation.items()) for explanation in term_explanations(text)))


def _patient_language_details(texts: list[str]) -> dict:
    """仅标明机械检查与词语解释，不能当作患者理解或医疗审核通过。"""
    issues = []
    explanations = {}
    for text in texts:
        if not isinstance(text, str) or not text:
            continue
        text_issues, text_explanations = _language_details_for_text(text)
        issues.extend(text_issues)
        for encoded in text_explanations:
            explanation = dict(encoded)
            explanations.setdefault(explanation["term_id"], explanation)
    issues = list(dict.fromkeys(issues))
    return {
        "language_status": {"version": LANGUAGE_VERSION,
                            "status": "needs_review" if issues else "checked", "issues": issues},
        "language_explanations": list(explanations.values()),
    }


def _linked_record_patient_text(record: dict, activities: dict) -> str | None:
    """按事实身份及完整原文取关联记录的新表达，不借用主报告的事实。"""
    wanted_ids = set(record.get("fact_ids") or [])
    raw = record.get("text")
    if not wanted_ids or not isinstance(raw, str) or not raw:
        return None
    owner_ids = set(record.get("activity_ids") or [record.get("activity_id")]) - {None}
    source_keys = set(record.get("source_keys") or [])
    pairs = {}
    for identifier, activity in activities.items():
        if owner_ids and identifier not in owner_ids:
            continue
        for fact in activity.get("facts", []):
            fact_id = fact.get("fact_id")
            if fact_id not in wanted_ids or source_keys and fact.get("source_key") not in source_keys:
                continue
            if fact_id in pairs and pairs[fact_id][1] != fact:
                return None
            pairs[fact_id] = (activity, fact)
    if set(pairs) != wanted_ids:
        return None
    normal = lambda value: " ".join(re.sub(r"^[A-Za-z][A-Za-z -]{1,40}:\s*", "", value.strip()).split())
    if len(pairs) == 1:
        pair = next(iter(pairs.values()))
        return _source_excerpt_patient_text(raw, [pair]) if normal(raw) == normal(pair[1].get("text", "")) else None
    # 仅当完整引文正好覆盖这些完整事实，才按它们的已有顺序复用表达。
    # 不能因为几个事实在同一消息内就把未显示的内容添进来。
    if normal(raw) != normal(" ".join(fact.get("text", "") for _, fact in pairs.values())):
        return None
    return " ".join(dict.fromkeys(line for owner, fact in pairs.values() for line in _current_fact_lines(owner, fact)))


def _copy_patient_item(item: dict, activities: dict) -> None:
    if not isinstance(item, dict):
        return
    ids = item.get("activity_ids") or [item.get("activity_id")]
    fact_ids = set(item.get("fact_ids", []))
    facts = [fact for identifier in ids for fact in activities.get(identifier, {}).get("facts", [])
             if not fact_ids or fact.get("fact_id") in fact_ids]
    wording = {}
    for fact in facts:
        if fact.get("text"):
            owner = next((activities[identifier] for identifier in ids
                          if any(row.get("fact_id") == fact.get("fact_id") for row in activities.get(identifier, {}).get("facts", []))), {})
            derived = temporal_fact_lines(owner, fact)
            historical_instruction = (item.get("history_only") is True
                                      and item.get("applicability", {}).get("state") == "ended"
                                      and owner.get("instruction_applicability", {}).get(fact.get("fact_id"), {}).get("state") == "ended")
            future_instruction = (item.get("future_instruction") is True
                                  and item.get("applicability", {}).get("state") == "upcoming"
                                  and owner.get("instruction_applicability", {}).get(fact.get("fact_id"), {}).get("state") == "upcoming")
            if future_instruction:
                future_lines = temporal_fact_lines(owner, fact, ("upcoming",))
                copy = " ".join(future_lines) if future_lines is not None else _fact_patient_text(fact)
            else:
                copy = _fact_patient_text(fact) if historical_instruction else " ".join(_current_fact_lines(owner, fact))
            wording[fact["text"]] = copy
            wording[_patient_text(fact["text"])] = copy
            # Earlier summary passes may already have applied the simple copy
            # rules. That must not bypass the same source-time restrictions.
            if derived is not None or fact.get("fact_id") in owner.get("relative_fact_copy", {}):
                wording[_fact_patient_text(fact)] = copy
    approved = item.get("patient_wording_overrides") or {}
    approved_values = {str(value) for value in approved.values() if value}
    for identifier in ids:
        approved_values.update(str(value) for value in (activities.get(identifier, {}).get("patient_wording_overrides") or {}).values() if value)
    def readable(text):
        if text in approved_values:
            return text
        return wording[text] if text in wording else _copy_text(text)
    for key in ("patient_title", "title"):
        if item.get(key) and item[key] not in approved_values:
            item[key] = _copy_title(item[key])
    for key in _PATIENT_COPY_FIELDS:
        if item.get(key):
            item[key] = readable(item[key])
    for key in _PATIENT_COPY_LISTS:
        if item.get(key):
            item[key] = list(dict.fromkeys(value for text in item[key] if (value := readable(text))))
    # 只处理报告关联记录中实际显示的文字。另建显示副本，避免同一对象
    # 同时用作报告事件证据时，被显示转换改写；不遍历原始来源或证据。
    for group, fields in (("related_messages", ("patient_title", "patient_text")),
                          ("references", ("patient_text",))):
        if not item.get(group):
            continue
        records = []
        for original in item[group]:
            record = dict(original)
            linked_copy = _linked_record_patient_text(record, activities)
            if linked_copy is not None:
                record["patient_text"] = linked_copy
            if group == "related_messages" and not record.get("patient_text") and record.get("text"):
                record["patient_text"] = record["text"]
            for key in fields:
                if record.get(key):
                    record[key] = _copy_title(record[key]) if key == "patient_title" else readable(record[key])
            record.update(_patient_language_details([record.get(key, "") for key in fields]))
            records.append(record)
        item[group] = records
    if item.get("applicability"):
        item["applicability"] = dict(item["applicability"])
        if item["applicability"].get("scope_text"):
            item["applicability"]["scope_text"] = readable(item["applicability"]["scope_text"])
    if item.get("contact"):
        item["contact"] = dict(item["contact"])
    for key in ("who_contacts_whom", "modality_note"):
        if (item.get("contact") or {}).get(key):
            item["contact"][key] = readable(item["contact"][key])
    # Summary builders may explicitly clear responsibility when a source only
    # contains a vague, unnamed instruction (for example symptom relief with
    # no product or dose). Do not infer a patient task again from the same
    # underlying facts during the copy pass.
    if "responsibility_label" not in item and "responsibility_text" not in item:
        label, text = source_responsibility(facts)
        item["responsibility_label"], item["responsibility_text"] = label, text
    roles = [activities.get(key, {}).get("record_roles", {}).get(f.get("fact_id"), {})
             for key in ids for f in activities.get(key, {}).get("facts", [])
             if not fact_ids or f.get("fact_id") in fact_ids]
    if item.get("schedule_role") == "care_note_date":
        item.update(status_label="Recorded follow-up date", responsibility_label=None, responsibility_text=None, patient_action=False)
        item.setdefault("contact", {})["period_label"] = "Recorded follow-up date"
    if roles and all(role.get("responsible_party") == "care_team" for role in roles):
        item.update(responsibility_label="Your care team", patient_action=False, responsible_party="care_team")
        nursing = any(role.get("basis") == "structured_nursing_order" for role in roles)
        item["record_role"] = "implementation_receipt" if any(role.get("record_role") == "implementation_receipt" for role in roles) else "care_team_plan"
        item["recorded_at"] = max((f.get("authored_at") or "" for f in facts), default="") or None
        item["recorded_time_label"] = "Recorded"
        item["record_roles"] = {f["fact_id"]: next((activities.get(key, {}).get("record_roles", {}).get(f["fact_id"], {}) for key in ids
                                                    if f["fact_id"] in activities.get(key, {}).get("record_roles", {})), {}) for f in facts}
        if nursing:
            item["status_label"] = "Care record" if item["record_role"] == "implementation_receipt" else "Nursing plan"
            item["care_team_instruction_lines"] = list(dict.fromkeys([*item.get("care_team_instruction_lines", []), *item.get("preparation", [])]))
            item.update(preparation=[], scheduled_start=None, scheduled_end=None, arrival_time=None,
                        local_start_time=None, local_end_time=None, local_arrival_time=None)
            item["contact"] = {"mode": None, "period_label": None, "who_contacts_whom": None, "modality_note": None}
    if "result_changes" in item:
        item["result_changes"] = [dict(change) for change in item["result_changes"]]
    for change in item.get("result_changes", []):
        for key in ("previous_text", "current_text"):
            if change.get(key):
                change[key] = _copy_text(change[key])
    visible = [item.get("patient_title", ""), item.get("title", ""), *[item.get(key, "") for key in _PATIENT_COPY_FIELDS],
               *[text for key in _PATIENT_COPY_LISTS for text in item.get(key, [])],
               (item.get("applicability") or {}).get("scope_text", ""),
               *[(item.get("contact") or {}).get(key, "") for key in ("who_contacts_whom", "modality_note")]]
    item.update(_patient_language_details(visible))


def _attach_explanation_ids(item: dict | None, activities: dict, entries: dict | None = None,
                            *, journey: bool = False) -> None:
    """Copy the recorded matters' audience routing into their display groups.

    The legacy field remains patient-only. Additional audiences are available
    for an optional disclosure; attaching knowledge never adds a patient task.
    """
    if not isinstance(item, dict):
        return
    identifiers = list(dict.fromkeys([*item.get("primary_activity_ids", []),
        *item.get("activity_ids", []), item.get("activity_id")]))
    primary = set(item.get("primary_activity_ids", []))
    by_audience = {}
    for audience in EXPLANATION_AUDIENCES:
        routed = []
        for identifier in identifiers:
            activity = activities.get(identifier, {})
            mapping = activity.get("explanation_ids_by_audience") or {}
            for explanation_id in mapping.get(audience, []):
                if (journey and entries is not None
                        and entries.get(explanation_id, {}).get("matching", {}).get("placement") == "report_representative"
                        and identifier not in primary):
                    continue
                if explanation_id not in routed:
                    routed.append(explanation_id)
        by_audience[audience] = routed
    item["explanation_ids_by_audience"] = by_audience
    item["explanation_ids"] = list(by_audience["patient"])


def _copy_temporal_patient_fields(activity: dict, display: dict, approved: set[str]) -> None:
    """转换派生条目的显示副本，原文、条款身份和适用性保持不动。"""
    def readable(text):
        return text if text in approved else _copy_text(text)

    def copied_item(item):
        copied = dict(item)
        # 部分旧保存页只有引文；在副本中补显示文字，不能改引文本身。
        text = copied.get("display_text") or copied.get("exact_quote")
        if text:
            copied["display_text"] = readable(text)
        return copied

    if activity.get("temporal_instructions"):
        activity["temporal_instructions"] = {
            identifier: {**bundle,
                         "items": [copied_item(item) for item in bundle.get("items", [])],
                         "context_items": [copied_item(item) for item in bundle.get("context_items", [])],
                         "current_lines": [readable(text) for text in bundle.get("current_lines", [])]}
            for identifier, bundle in activity["temporal_instructions"].items()
        }
    if activity.get("recorded_arrangement_summaries"):
        activity["recorded_arrangement_summaries"] = {
            identifier: {**summary, "parts": [copied_item(part) for part in summary.get("parts", [])]}
            for identifier, summary in activity["recorded_arrangement_summaries"].items()
        }
    for name in ("preparation_items", "future_preparation_items", "temporal_context_items"):
        if name in display:
            display[name] = [copied_item(item) for item in display[name]]


def _apply_patient_copy(view: dict, knowledge_snapshot: dict | None = None) -> None:
    """Change only display fields; every clinical source field stays intact."""
    activities = _activity_map(view)
    if knowledge_snapshot is not None:
        catalog = deepcopy(knowledge_snapshot["explanations"])
        catalog["snapshotId"] = knowledge_snapshot["snapshot_id"]
    else:
        try:
            catalog = load_patient_explanations()
        except (ValueError, OSError):
            catalog = {"entries": [], "sources": []}
    entries = {entry["explanationId"]: entry for entry in catalog.get("entries", [])}
    summary = view.get("patient_summary") or {}
    report_representatives = {report.get("activity_id") for report in summary.get("results", [])
                              if _is_laboratory_report(activities.get(report.get("activity_id"), {}))}
    attachments = {audience: _knowledge_attachments(list(activities.values()), catalog, report_representatives, audience)
                   for audience in EXPLANATION_AUDIENCES}
    view["summary"]["patient_card_contract_version"] = "medical-item-1.0"
    view["summary"]["patient_explanations_version"] = catalog.get("version")
    if catalog.get("snapshotId"):
        view["summary"]["knowledge_snapshot_id"] = catalog["snapshotId"]
    for activity in activities.values():
        by_audience = {audience: list(dict.fromkeys(attachments[audience].get(activity["id"], [])))
                       for audience in EXPLANATION_AUDIENCES}
        activity["explanation_ids_by_audience"] = by_audience
        activity["explanation_ids"] = list(by_audience["patient"])
    approved_temporal_wording = {str(value) for activity in activities.values()
                                for value in (activity.get("patient_wording_overrides") or {}).values() if value}
    for activity in activities.values():
        display = activity.get("patient_display") or {}
        _copy_temporal_patient_fields(activity, display, approved_temporal_wording)
        _copy_patient_item(display, activities)
        # Every recorded fact gets a patient-safe fallback. Without this map,
        # detail and history views can fall back to raw source wording when a
        # fact was split from the sentence that normally provides its copy.
        display["fact_copy"] = {fact["fact_id"]: " ".join(_current_fact_lines(activity, fact))
                                for fact in activity.get("facts", []) if fact.get("fact_id") and fact.get("text")}
        display["fact_language"] = {identifier: _patient_language_details([text,
                                        *(item.get("display_text", "") for item in activity.get("temporal_instructions", {}).get(identifier, {}).get("items", []))])
                                    for identifier, text in display["fact_copy"].items()}
        _attach_explanation_ids(display, activities)
    for track in view.get("tracks", []):
        for step in track.get("steps", []):
            _attach_explanation_ids(step, activities)
        for card in track.get("journey", []):
            card["title"] = _copy_title(card.get("title", ""))
            copied = []
            for highlight in card.get("highlights", []):
                _copy_patient_item(highlight, activities)
                _attach_explanation_ids(highlight, activities)
                previous = next((old for old in copied if old["text"] == highlight["text"] and old.get("status_label") == highlight.get("status_label")), None)
                if previous:
                    for key in ("activity_ids", "fact_ids", "source_keys"):
                        previous[key] = list(dict.fromkeys(previous.get(key, []) + highlight.get(key, [])))
                else:
                    copied.append(highlight)
            card["highlights"] = copied
            _attach_explanation_ids(card, activities, entries, journey=True)
    if summary.get("home"):
        _copy_patient_item(summary["home"], activities)
        _attach_explanation_ids(summary["home"], activities)
    for key in ("today", "results", "recent_completed", "updates", "follow_up_information", "assessment_alerts", "arrangements", "care_team_records", "ended_instructions", "upcoming_instructions"):
        for item in summary.get(key, []):
            _copy_patient_item(item, activities)
            _attach_explanation_ids(item, activities)
    for key in ("next_arrangement", "primary_next_action"):
        if summary.get(key):
            _copy_patient_item(summary[key], activities)
            _attach_explanation_ids(summary[key], activities)
    for items in summary.get("sections", {}).values():
        for item in items:
            _copy_patient_item(item, activities)
            _attach_explanation_ids(item, activities)
    for group in summary.get("information_groups", []):
        for item in group.get("items", []):
            _copy_patient_item(item, activities)
            _attach_explanation_ids(item, activities)


def build_patient_summary(view: dict, *, _display_context=None) -> dict:
    """Create a calm, small first-screen summary from the full projection.

    This is a presentation grouping only. It does not infer a diagnosis,
    treatment, deadline, or clinical result that is absent from the sources.
    """
    activities = _activity_map(view)
    all_activities = list(activities.values())
    unconfirmed = unconfirmed_contact_contexts(all_activities, view.get("source_documents") or {})
    for activity in all_activities:
        activity.pop("arrangement_context", None)
        arrangement = unconfirmed.get(activity["id"]) or _arrangement_context(activity, view)
        if arrangement is not None:
            activity["arrangement_context"] = arrangement
        activity["patient_display"] = patient_display(activity, all_activities)
    # 报告只建立一次；等待列表和首页使用同一个准确检查→结果索引。
    # 此运行期对象不会写入患者快照或接口JSON。
    view["report_history"] = retained_report_versions(view)
    results = _result_cards(all_activities, source_documents=view.get("source_documents"), retained_versions=view["report_history"])
    result_availability = ResultAvailability(results, all_activities, view.get("source_documents"),
                                             as_of=view.get("as_of"), report_history=view["report_history"])
    if _display_context is not None:
        _display_context["result_availability"] = result_availability
    tracks = list(view.get("tracks", []))
    active = [track for track in tracks if track.get("status") == "active"]
    candidates = active or tracks
    specific_tracks = [track for track in candidates if track.get("id") != "general"]
    candidates = specific_tracks or candidates
    procedure_tracks = [track for track in candidates if any(
        activity.get("activity_type") == "procedure"
        and re.search(r"surgery|operative|debridement|incision", activity.get("title", ""), re.I)
        and ((activity.get("status") in {"planned", "ordered"} and recorded_date(activity.get("planned_start")) == recorded_date(view.get("as_of")))
             or (activity.get("status") in _ACTUAL_STATUSES and recorded_date(_event_display_time(activity)) == recorded_date(view.get("as_of"))))
        for activity in track.get("activities", []))]
    candidates = procedure_tracks or candidates
    recent_bookings = {}
    as_of = _activity_instant(view.get("as_of"))
    for action in view.get("next_actions", []):
        display = activities.get(action.get("activity_id"), {}).get("patient_display") or {}
        start = _activity_instant(display.get("scheduled_start") or action.get("scheduled_start"))
        track_id = action.get("track_id")
        if (track_id and start and as_of and action.get("status") in {"booked", "scheduled"}
                and 0 <= (start - as_of).total_seconds() <= 14 * 24 * 60 * 60):
            recent_bookings[track_id] = min(recent_bookings.get(track_id, start), start)
    current_track = max(
        candidates,
        key=lambda track: (
            max((activity.get("clinical_time") or activity.get("planned_start") or "" for activity in track.get("activities", [])), default=""),
            track.get("id") in recent_bookings,
            -recent_bookings[track.get("id")].timestamp() if track.get("id") in recent_bookings else 0,
        ),
    ) if candidates else None
    current_stage = None
    if current_track:
        stage = current_track.get("current_stage") or current_track.get("status")
        current_stage = {
            "track_id": current_track.get("id"),
            "track_title": current_track.get("title"),
            "stage": stage,
            "status": current_track.get("status"),
        }

    buckets = {"now": [], "waiting": [], "scheduled": [], "ongoing": [], "conditional": [], "information": []}
    raw_groups: dict[tuple[str, str], list[dict]] = {}
    for action in view.get("next_actions", []):
        activity = activities.get(action.get("activity_id"))
        bucket = _action_bucket(action, activity)
        key = (action.get("activity_id") or action.get("fact_id") or "", bucket)
        raw_groups.setdefault(key, []).append(action)
    for (activity_id, bucket), rows in raw_groups.items():
        activity = activities.get(activity_id)
        by_id = {fact["fact_id"]: fact for fact in (activity or {}).get("facts", [])}
        rows.sort(key=lambda row: fact_order(by_id.get(row.get("fact_id"), {}), view.get("source_documents")))
        appointment_rows = [row for row in rows if any(
            fact.get("fact_id") == row.get("fact_id") and fact.get("fact_type") == "appointment"
            for fact in (activity or {}).get("facts", [])
        )]
        primary_row = (appointment_rows or rows)[0]
        # Keep one card for a booked arrangement even if the source repeats its
        # logistics in a separate preparation fact. All evidence remains in the
        # opened activity and all relevant source keys remain attached here.
        item = _summary_action(primary_row, activity, bucket, rows)
        if bucket == "scheduled" and primary_row.get("status") == "planned":
            item["title"] = activity.get("title") if activity else primary_row.get("text")
            item["detail"] = primary_row.get("text")
        buckets[bucket].append(item)

    waiting = []
    for activity in all_activities:
        if _is_repeated_monitoring_plan(activity):
            if not any(item.get("activity_id") == activity.get("id") for item in buckets["ongoing"]):
                buckets["ongoing"].append(_summary_activity(activity, bucket="ongoing"))
            continue
        pending = result_availability.pending_activity(activity)
        if _is_waiting_activity(pending, all_activities) and not result_availability.has_result(activity):
            item = _summary_activity(pending, completed_specimens=_completed_specimen_sources(activity, all_activities))
            if pending.get("partial_results_available"):
                item.update(patient_text=f"Some results for {pending['patient_title']} are available. The remaining results have not been recorded yet.",
                            text=f"Some results for {pending['patient_title']} are available. The remaining results have not been recorded yet.")
            waiting.append(item)
    # The waiting list is activity-based, so multiple source facts for one
    # order cannot become several patient-facing tasks.
    buckets["waiting"] = waiting

    for items in buckets.values():
        items.sort(key=lambda item: (
            0 if item.get("status") == "booked" else 1,
            recorded_date(item.get("scheduled_start")) or "~",
            (_activity_instant(item.get("scheduled_start")).timestamp()
             if _activity_instant(item.get("scheduled_start")) else float("inf")),
            item.get("track_id") or "",
            item.get("activity_id") or "",
            item.get("fact_id") or "",
        ))

    # Finite preparation can have a date without being an appointment. A
    # midnight fasting instruction must not become the next appointment card.
    dated_instructions = [item for item in buckets["scheduled"] if not _is_arrangement(item, activities.get(item.get("activity_id")))]
    buckets["scheduled"] = [item for item in buckets["scheduled"] if item not in dated_instructions]
    for item in dated_instructions:
        activity = activities.get(item.get("activity_id"), {})
        if activity.get("activity_type") in {"test", "measurement"} and any(fact.get("fact_type") == "order" for fact in activity.get("facts", [])):
            if not any(row.get("activity_id") == item.get("activity_id") for row in buckets["waiting"]) and not result_availability.has_result(activity):
                pending = result_availability.pending_activity(activity)
                buckets["waiting"].append(_summary_activity(pending, bucket="waiting"))
        else:
            buckets["now"].append({**item, "bucket": "now"})
    for bucket in ("now", "scheduled", "ongoing"):
        buckets[bucket] = [item for item in buckets[bucket] if not _finished_preparation(item, all_activities)]
    _separate_procedure_responsibilities(buckets, activities)

    # Scope and ownership apply to source facts, before instruction grouping.
    # Team work remains informative, but cannot borrow a patient's task label.
    for bucket in ("now", "ongoing"):
        kept = []
        for raw in buckets[bucket]:
            if bucket == "ongoing":
                raw = recorded_patient_item(raw, activities)
                if not raw:
                    continue
            item = context_item(raw, activities)
            if not item:
                continue
            scope = item.get("applicability", {})
            if scope.get("state") == "conditional":
                buckets["conditional"].append({**item, "bucket": "conditional", "conditional": True})
            elif bucket == "now":
                task = current_patient_item(item, activities)
                if task:
                    kept.append(task)
                else:
                    buckets["information"].append({**item, "bucket": "information"})
            elif scope.get("state") == "unknown" and scope.get("reason") != "scope_not_recorded":
                buckets["information"].append({**item, "bucket": "information"})
            else:
                task = current_patient_item(item, activities)
                if task:
                    kept.append(task)
        buckets[bucket] = kept

    # A patient instruction with unclear limits must remain findable, with an
    # explicit uncertainty note, rather than disappearing or becoming a task.
    # Closed care and past preparation remain in their dated history instead.
    open_track_ids = {track.get("id") for track in tracks if track.get("status") != "completed"}
    information_ids = {identifier for item in buckets["information"] for identifier in item.get("fact_ids", [])}
    for activity in all_activities:
        if activity.get("track_id") not in open_track_ids:
            continue
        item = uncertain_patient_item(_summary_activity(activity, bucket="information"), activities)
        if not item or _finished_preparation(item, all_activities):
            continue
        if set(item.get("fact_ids", [])) <= information_ids:
            continue
        buckets["information"].append(item)
        information_ids.update(item.get("fact_ids", []))

    # A date-only mention in a discharge narrative is context, not an extra
    # confirmed appointment. A separate detailed booking on that date does
    # not prove identity: retain both sources without asserting a merge.
    follow_up_information = []
    for item in list(buckets["scheduled"]):
        planned_day = recorded_date(item.get("scheduled_start"))
        same_day_review_completed = (
            _is_date_only_discharge_follow_up(activities.get(item.get("activity_id"), {}), all_activities)
            and any(activity.get("track_id") == item.get("track_id") and activity.get("status") in _ACTUAL_STATUSES
                    and recorded_date(_event_display_time(activity)) == planned_day
                    and any(fact.get("status") in _ACTUAL_STATUSES and re.search(r"wound(?:.clinic)? review", fact.get("text", ""), re.I)
                            for fact in activity.get("facts", []))
                    for activity in all_activities)
        )
        if (item.get("arrangement_context") or {}).get("is_current_arrangement") is False or same_day_review_completed:
            context = item.get("arrangement_context") or {}
            follow_up_information.append({**item, "bucket": "context", "kind": "earlier_plan",
                                           "status_label": context.get("status_label") or "Earlier plan",
                                           "context_only": True, "is_appointment": False})
            buckets["scheduled"].remove(item)
    for item in list(buckets["scheduled"]):
        activity = activities.get(item.get("activity_id"), {})
        date = item.get("scheduled_start") or ""
        if not _is_date_only_discharge_follow_up(activity, all_activities):
            continue
        if any(fact.get("explicit_id") for fact in activity.get("facts", [])) or _detail_values(activity).get("arrangementid"):
            continue
        detailed = any(other.get("activity_id") != item.get("activity_id") and other.get("track_id") == item.get("track_id")
                       and len(other.get("scheduled_start") or "") > 10
                       and recorded_date(other.get("scheduled_start")) == date
                       and _appointment_subjects(activity).intersection(
                           _appointment_subjects(activities.get(other.get("activity_id"), {})))
                       for other in buckets["scheduled"])
        if detailed:
            follow_up_information.append({**item, "bucket": "context", "status_label": "Discharge follow-up information",
                                           "patient_title": "Review noted in your discharge summary",
                                           "context_only": True, "is_appointment": False})
            buckets["scheduled"].remove(item)

    # The patient home does not make a future appointment compete with today's
    # instructions. Preserve the old primary/sections contract for the clinician
    # view while adding a separate arrangement and current-care list.
    arranged = [item for item in sorted(buckets["scheduled"], key=arrangement_key) if item.get("schedule_role") != "care_note_date"]
    next_arrangement = arranged[0] if arranged else None
    # The first appointment is already the primary home card. Keep later
    # arrangements in the scheduled section, but do not make the patient read
    # the same appointment twice.
    if next_arrangement is not None:
        buckets["scheduled"] = [item for item in buckets["scheduled"] if item is not next_arrangement]
    today = list(buckets["now"])
    # Instructions tied to a named temporary condition stay accessible as
    # ongoing care, instead of becoming an unconditional task for today.
    contextual = [item for item in today if re.search(
        r"(?:during|throughout).{0,50}(?:sensor absence|sensor unavailable|warmup|sensor gap)|while fasting|sensor.{0,25}unavailable",
        " ".join([item.get("patient_title", ""), item.get("patient_text", ""), *item.get("texts", [])]), re.I)]
    today = [item for item in today if item not in contextual]
    for item in contextual:
        if item not in buckets["ongoing"]:
            buckets["ongoing"].append({**item, "bucket": "ongoing"})
    buckets["ongoing"] = [item for item in buckets["ongoing"] if not _finished_preparation(item, all_activities)]
    current_track_id = (current_track or {}).get("id")
    for item in buckets["ongoing"]:
        activity = activities.get(item.get("activity_id"), {})
        if activity.get("phase") == "treatment" and item.get("track_id") == current_track_id:
            if task := current_patient_item(item, activities):
                today.append(task)
    today = _merge_repeated_instructions(today)
    today = _group_medicine_instructions(today, activities, buckets["ongoing"])
    today = _patient_dressing_instructions(today, activities, [*today, *buckets["ongoing"], *buckets["conditional"]])
    combined_ids = {identifier for item in today for identifier in item.get("activity_ids", [])}
    buckets["conditional"] = [item for item in buckets["conditional"] if item.get("activity_id") not in combined_ids]
    today = _merge_protective_shoe_instructions(today, activities)
    today = _merge_dressing_instructions(today)
    today = _group_preoperative_eating_drinking(today, activities)
    # A vague symptom-relief note is evidence that advice was discussed, not a
    # prescription the patient can carry out from this page. Keep it visible in
    # the record information section and leave the current-action list for
    # source-backed tasks.
    # Only an activity explicitly classified as medication is moved here. A
    # communication or care-plan item may carry the same sentence alongside
    # real patient actions such as rest and fluids; the existing grouping keeps
    # that complete source-backed instruction together.
    # A mixed care card can contain both usable rest/fluid instructions and an
    # unnamed medication reference. Keep each fact's own role and eligibility.
    separated = []
    for item in today:
        if not item.get("needs_medication_confirmation"):
            separated.append(item)
            continue
        wanted = set(item.get("fact_ids", []))
        owner = activities.get(item.get("activity_id"), {})
        facts = [f for f in owner.get("facts", []) if f.get("fact_id") in wanted]
        medicine = [f for f in facts if re.search(r"symptom.?relief", f.get("text", ""), re.I)]
        other = [f for f in facts if f not in medicine]
        if not medicine or not other:
            separated.append(item)
            continue
        for subset, bucket in ((medicine, "information"), (other, "now")):
            part = {**owner, "facts": subset, "patient_display": None}
            rows = [{"activity_id": owner["id"], "track_id": item.get("track_id"), "text": f.get("text", ""),
                     "fact_id": f["fact_id"], "source_keys": [f["source_key"]], "status": f.get("status")} for f in subset]
            card = _summary_action(rows[0], part, bucket, rows)
            if bucket == "information":
                buckets["information"].append(card)
            else:
                separated.append(card)
    today = separated

    # A source explicitly describing itself as a recap of one physician plan
    # can share the existing entrance for the same instructions. Its exact
    # facts and source remain in details; new conditions are never discarded.
    pool = [f for item in today for key in item.get("activity_ids") or [item.get("activity_id")]
            for f in activities.get(key, {}).get("facts", []) if f.get("fact_id") in item.get("fact_ids", [])]
    for item in list(today):
        own = [f for f in pool if f.get("fact_id") in item.get("fact_ids", [])]
        parent = explicit_plan_parent(own, pool, view.get("source_documents"))
        if not parent or any(re.search(r"\d|\b(?:if|unless|not|never|only|before|after|until|avoid)\b", f.get("text", ""), re.I) for f in own):
            continue
        ignore = {"take", "use", "drink", "as", "discussed", "with", "the", "clinician", "and", "your", "you"}
        tokens = lambda text: set(re.findall(r"[a-z]+", text.casefold())) - ignore
        candidates = [candidate for candidate in today if candidate is not item and candidate.get("track_id") == item.get("track_id")
                      and any((tuple(f.get("source_identity") or [f.get("source_key")]), f.get("source_revision")) == parent
                              for f in pool if f.get("fact_id") in candidate.get("fact_ids", []))
                      and all(tokens(f.get("text", "")) and tokens(f.get("text", "")).issubset(tokens(" ".join(candidate.get("texts") or [candidate.get("patient_text", "")]))) for f in own)]
        if len(candidates) == 1:
            target = candidates[0]
            target.setdefault("repeated_source_items", []).append(deepcopy(item))
            for field in ("fact_ids", "source_keys", "activity_ids"):
                target[field] = list(dict.fromkeys((target.get(field) or [target.get("activity_id")] if field == "activity_ids" else target.get(field, []))
                                                  + (item.get(field) or [item.get("activity_id")] if field == "activity_ids" else item.get(field, []))))
            today.remove(item)
    unnamed_medicine = [item for item in today
                        if item.get("activity_type") == "medication"
                        and _is_unnamed_medicine_information(item)]
    if unnamed_medicine:
        today = [item for item in today if item not in unnamed_medicine]
        for item in unnamed_medicine:
            item["bucket"] = "information"
            if item not in buckets["information"]:
                buckets["information"].append(item)
    buckets["information"] = _merge_repeated_symptom_relief(today, buckets["information"])
    today = [task for item in today if (task := current_patient_item(item, activities))]
    # Membership filtering can rebuild a card; restore its complete, proven
    # prescription display afterwards without promoting future facts to tasks.
    today = _group_medicine_instructions(today, activities)
    buckets["conditional"] = [item for raw in buckets["conditional"]
                              if (item := conditional_patient_item(raw, activities))]
    today.sort(key=lambda item: (
        0 if item.get("patient_title") == "Protect your wound" else
        1 if item.get("medicine_summary") else
        2 if item.get("patient_title") == "Walking with your protective shoe" else 3,
        _today_priority(item, activities), item.get("track_id") != current_track_id, item.get("clinical_time") or ""))
    today_ids = {identifier for item in today for identifier in item.get("activity_ids") or [item.get("activity_id")]}
    # The home card already contains the complete prescription and its linked
    # precautions. Keep a second copy out of the separate ongoing-care list.
    buckets["ongoing"] = [item for item in buckets["ongoing"] if item.get("activity_id") not in today_ids]
    recent = _recent_completed(all_activities, results)
    alerts = _corrected_report_alert(view, all_activities, results)
    primary = None
    if arranged:
        buckets["scheduled"].sort(key=arrangement_key)
        primary = arranged[0]
    elif buckets["now"]:
        primary = buckets["now"].pop(0)
    elif buckets["waiting"]:
        primary = buckets["waiting"].pop(0)

    buckets["information"] = [kept for item in buckets["information"] if (kept := patient_information_item(item, activities))]
    eligibility = {key for item in buckets["information"]
                   if (eligible := current_patient_item(item, activities)) for key in eligible.get("fact_ids", [])}
    gaps = current_gaps(buckets["information"], today, activities, eligibility, view.get("source_documents"))
    unresolved_gaps = unresolved_medication_gaps(buckets["information"], activities, view.get("source_documents"))
    gap_ids = {key for gap in gaps for key in gap.get("fact_ids", [])}
    grouped_information = information_groups([item for item in buckets["information"] if not set(item.get("fact_ids", [])).issubset(gap_ids)], activities, view.get("source_documents"))
    care_team_records = []
    for activity in all_activities:
        for role in ("care_team_plan", "implementation_receipt"):
            staff = [f for f in activity.get("facts", []) if activity.get("record_roles", {}).get(f.get("fact_id"), {}).get("record_role") == role]
            if not staff:
                continue
            item = _summary_activity({**activity, "facts": staff, "patient_display": None}, bucket="care_team")
            item.update(responsibility_label="Your care team", responsible_party="care_team", patient_action=False,
                        record_role=role, source_keys=list(dict.fromkeys(f["source_key"] for f in staff)),
                        recorded_at=max(f.get("authored_at") or "" for f in staff) or None,
                        source_revision=staff[0].get("source_revision") if len({f.get("source_revision") for f in staff}) == 1 else None)
            item["applicability"] = item_applicability(item, activities)
            if item["applicability"].get("state") == "ended":
                notes = [activity.get("instruction_applicability", {}).get(f["fact_id"], {}) for f in staff]
                for field in ("history_label", "history_note", "scheduling_stage", "completion_claim"):
                    values = [note[field] for note in notes if field in note]
                    if values and all(value == values[0] for value in values):
                        item["applicability"][field] = values[0]
            care_team_records.append(item)
    completed_count = sum(1 for activity in activities.values() if activity.get("status") in _ACTUAL_STATUSES)
    return _attach_overview(view, {
        "current_stage": current_stage,
        "primary_next_action": primary,
        "sections": buckets,
        "assessment_alerts": alerts,
        "completed_count": completed_count,
        "has_current_action": bool(primary),
        "today": today,
        "next_arrangement": next_arrangement,
        "arrangements": list(buckets["scheduled"]),
        "arrangement_notes": [{"activity_id": activity["id"], "notice": activity["arrangement_context"]["notice"],
                               "related_activity_ids": activity["arrangement_context"].get("related_activity_ids", []),
                               "fact_ids": activity["arrangement_context"].get("evidence_fact_ids", []),
                               "source_keys": activity["arrangement_context"].get("source_keys", [])}
                              for activity in all_activities
                              if (activity.get("arrangement_context") or {}).get("state") == "completion_unconfirmed"],
        "care_note_dates": [item for item in buckets["scheduled"] if item.get("schedule_role") == "care_note_date"],
        "information_groups": grouped_information,
        "current_information_gaps": gaps,
        "unresolved_information_gaps": unresolved_gaps,
        "care_team_records": care_team_records,
        # A conversation remains a fact even when the note does not identify
        # its report. Do not certify a particular report to make it visible.
        "result_conversations": sorted([event for event in unresolved_report_events(
            all_activities, view.get("source_documents"), view.get("report_history"))
            if event.get("action") == "discussion" and event.get("status") == "completed"
            and event.get("recipient") in {"patient", "caregiver"}],
            key=lambda event: _activity_instant(event.get("occurred_at")) or datetime.min.replace(tzinfo=timezone.utc), reverse=True),
        "follow_up_information": follow_up_information,
        "ended_instructions": _ended_patient_instruction_items(all_activities),
        "upcoming_instructions": _upcoming_patient_instruction_items(all_activities),
        "results": results,
        "activity_report_ids": {key: sorted(r["report_id"] for r in results if key in r["activity_ids"])
                                for key in sorted({key for r in results for key in r["activity_ids"]})},
        "recent_completed": recent,
        "updates": _patient_updates(view, activities),
    }, result_availability=result_availability)


def build_profile_items(view: dict) -> list[dict]:
    """Create a conservative health-profile projection from recorded facts.

    The profile is intentionally separate from the general/background groups.
    It never calls a model, copies a full medication list, or turns private
    social details and acute measurements into a patient-facing profile card.
    """
    rows = []
    seen_fact_ids = set()
    for track in view.get("tracks", []):
        for activity in track.get("activities", []):
            for fact in activity.get("facts", []):
                fact_id = fact.get("fact_id")
                if fact_id and fact_id in seen_fact_ids:
                    continue
                if fact_id:
                    seen_fact_ids.add(fact_id)
                rows.append((track, activity, fact))

    def raw_text(fact):
        return str(fact.get("patient_text") or fact.get("text") or "").strip()

    def recorded_time(fact):
        return fact.get("occurred_at") or fact.get("clinical_time") or fact.get("authored_at")

    def make_item(category, title, copy, fact, status_label, *, historical=False, negated=False):
        source_key = fact.get("source_key")
        return {
            "item_id": f"profile-{category}-{fact.get('fact_id') or sha256(title.encode()).hexdigest()[:16]}",
            "category": category,
            "title": title,
            "patient_text": copy,
            "status_label": status_label,
            "effective_time": recorded_time(fact),
            "recorded_at": fact.get("authored_at") or fact.get("clinical_time"),
            "historical": historical,
            "is_negated": negated,
            "fact_ids": [fact["fact_id"]] if fact.get("fact_id") else [],
            "source_keys": [source_key] if source_key else [],
            "source_refs": ([{"source_key": source_key, "source_revision": fact.get("source_revision"),
                              "fact_id": fact.get("fact_id")}] if source_key else []),
        }

    items = []
    # Ongoing confirmed/active diagnoses are the only diagnoses eligible for a
    # health profile. Acute flu, wound and admission diagnoses remain in the
    # care history where their episode and date are visible.
    conditions = [(track, activity, fact) for track, activity, fact in rows
                  if fact.get("fact_type") == "diagnosis"
                  and fact.get("status") in {"confirmed", "active"}
                  and fact.get("phase") == "ongoing"
                  and not fact.get("is_negated")]
    conditions.sort(key=lambda row: (0 if row[2].get("status") == "active" else 1,
                                    row[2].get("fact_id") or ""))
    seen_conditions = set()
    for _track, _activity, fact in conditions:
        copy = raw_text(fact)
        title = fact.get("patient_title") or fact.get("activity_name") or "Long-term condition"
        if re.search(r"type\s*1\s*diabetes", copy, re.I):
            title = "Type 1 diabetes"
        key = re.sub(r"[^a-z0-9]+", " ", title.casefold()).strip()
        if not key or key in seen_conditions:
            continue
        seen_conditions.add(key)
        items.append(make_item("condition", title, copy, fact, "Current condition",
                               historical=bool(fact.get("is_historical"))))

    # Device entries must be current and explicit. MRI-specific suspension,
    # removal and one-off perioperative instructions are not profile facts.
    device_rows = [(track, activity, fact) for track, activity, fact in rows
                   if fact.get("status") in {"active", "confirmed"}
                   and fact.get("fact_type") == "context"
                   and fact.get("activity_type") in {"medication", "care", "background"}]
    seen_devices = set()
    for _track, _activity, fact in device_rows:
        copy = raw_text(fact)
        if re.search(r"\bMRI\b|scan|disconnect|suspend|remove .*sensor|outside the MRI", copy, re.I):
            continue
        if not re.search(r"(?:insulin|glucose|blood[- ]ketone).{0,70}(?:pump|monitor|meter|sensor|device|reader)|(?:pump|monitor|meter|sensor|reader).{0,70}(?:insulin|glucose|blood[- ]ketone)", copy, re.I):
            continue
        if re.search(r"insulin\s+pump|subcutaneous insulin infusion pump|manual pump", copy, re.I):
            title, patient_copy = "Insulin pump", "You use an insulin pump."
        elif re.search(r"continuous glucose monitor|\bCGM\b|Dexcom", copy, re.I):
            title, patient_copy = "Continuous glucose monitor", "You use a continuous glucose monitor."
        elif re.search(r"glucose meter|meter|reader", copy, re.I):
            title, patient_copy = "Glucose monitoring equipment", "You use glucose monitoring equipment."
        else:
            continue
        if title in seen_devices:
            continue
        seen_devices.add(title)
        items.append(make_item("device", title, patient_copy, fact, "Currently recorded"))

    # Show a recorded allergy answer, including a patient-reported negative;
    # absence of an allergy fact remains a separate, honest empty state.
    allergy_rows = [(track, activity, fact) for track, activity, fact in rows
                    if re.search(r"allerg", f"{activity.get('activity_name', '')} {raw_text(fact)}", re.I)
                    and fact.get("status") in {"reported", "confirmed", "active"}]
    allergy_rows.sort(key=lambda row: (row[2].get("occurred_at") or row[2].get("clinical_time") or "",
                                       row[2].get("fact_id") or ""), reverse=True)
    if allergy_rows:
        _track, _activity, fact = allergy_rows[0]
        copy = raw_text(fact)
        negative = bool(re.search(r"no known|no medication allergy|without (?:known )?allerg", copy, re.I)
                        or fact.get("is_negated"))
        items.append(make_item("allergy", "Medication allergies",
                               "No known medication allergies are recorded." if negative else copy,
                               fact, "Patient-reported record" if negative else "Recorded allergy information",
                               negated=negative))

    order = {"condition": 0, "device": 1, "allergy": 2, "care_relevant_note": 3}
    return sorted(items, key=lambda row: (order.get(row["category"], 9), row["title"].casefold()))
