"""患者可见内容的 source_only 边界。"""
from __future__ import annotations

from copy import deepcopy
from typing import Iterable


_VALID_STRUCTURED_USE = {
    ("action", "patient"),
    ("waiting", "care_team"),
    ("detail", "patient"),
    ("detail", "care_team"),
    ("detail", "caregiver"),
    ("detail", "unknown"),
    ("source_only", "patient"),
    ("source_only", "care_team"),
    ("source_only", "caregiver"),
    ("source_only", "unknown"),
}


def _value(item, key: str, default=None):
    return item.get(key, default) if isinstance(item, dict) else getattr(item, key, default)


def _is_derived_source_only(fact) -> bool:
    patient_use = _value(fact, "patient_use")
    fact_type = _value(fact, "fact_type")
    if patient_use == "source_only" or fact_type == "context":
        # Generic context facts belong in the source or a separate, explicitly
        # allowlisted profile. A model's `detail` label cannot promote them to
        # event narrative.
        return True
    if patient_use is not None:
        role = _value(fact, "responsible_party") or "unknown"
        return (patient_use, role) not in _VALID_STRUCTURED_USE
    return (
        _value(fact, "activity_type") == "background"
        and _value(fact, "phase") == "ongoing"
        and fact_type not in {
            "symptom", "diagnosis", "measurement", "order", "appointment",
            "procedure", "administration", "dispensing", "instruction",
            "result", "outcome", "care_transition", "work_plan",
        }
    )


def source_only_fact_ids(facts: Iterable, fact_uses: Iterable = (), *, event_id: str | None = None) -> set[str]:
    """Return source-only facts, including context facts mislabelled for display."""
    use_by_fact: dict[str, set[str]] = {}
    for use in fact_uses:
        use_event = _value(use, "event_id")
        if event_id is not None and use_event != event_id:
            continue
        fact_id = _value(use, "fact_id")
        if fact_id:
            use_by_fact.setdefault(fact_id, set()).update(_value(use, "uses", []) or [])

    hidden = {fact_id for fact_id, uses in use_by_fact.items() if "source_only" in uses}
    for fact in facts:
        fact_id = _value(fact, "fact_id")
        if not fact_id:
            continue
        # The fact-level exclusion is the stronger contract. A stale or
        # contradictory event-use row must not make a source_only fact visible.
        if _is_derived_source_only(fact):
            hidden.add(fact_id)
    return hidden


def source_only_ids_in_view(view: dict) -> set[str]:
    facts = [fact for track in view.get("tracks", [])
             for activity in track.get("activities", [])
             for fact in activity.get("facts", [])]
    patient_content = view.get("patient_content")
    fact_uses = patient_content.get("fact_uses", []) if isinstance(patient_content, dict) else []
    return source_only_fact_ids(facts, fact_uses)


def _safe_activity_fact(facts: list[dict]) -> dict:
    preferred = [fact for fact in facts
                 if fact.get("fact_type") not in {"context"}
                 and fact.get("activity_type") != "background"]
    return (preferred or facts)[0]


def remove_source_only_track_facts(view: dict, hidden_ids: set[str]) -> bool:
    """Remove event-background facts and rebuild the detached patient display."""
    if not hidden_ids:
        return False
    changed = False
    safe_tracks = []
    for track in view.get("tracks", []):
        activities = []
        track_changed = False
        for activity in track.get("activities", []):
            facts = activity.get("facts", [])
            if not isinstance(facts, list):
                activities.append(activity)
                continue
            hidden = [fact for fact in facts if fact.get("fact_id") in hidden_ids]
            if not hidden:
                activities.append(activity)
                continue
            changed = track_changed = True
            visible = [fact for fact in facts if fact.get("fact_id") not in hidden_ids]
            if not visible:
                continue

            activity["facts"] = visible
            primary = _safe_activity_fact(visible)
            activity["title"] = primary.get("activity_name") or "Recorded care"
            activity["patient_title"] = primary.get("patient_title") or primary.get("activity_name")
            activity["patient_text"] = primary.get("patient_text") or primary.get("text")
            activity["text"] = primary.get("text") or activity["patient_text"]
            activity["responsible_party"] = primary.get("responsible_party", "unknown")
            activity["responsibility_text"] = primary.get("responsibility_text")
            activity["source_keys"] = list(dict.fromkeys(
                fact.get("source_key") for fact in visible if fact.get("source_key")))
            visible_ids = {fact.get("fact_id") for fact in visible}
            visible_sources = set(activity["source_keys"])
            if isinstance(activity.get("source_operations"), dict):
                activity["source_operations"] = {
                    key: value for key, value in activity["source_operations"].items()
                    if key in visible_sources
                }
            activity["concept_keys"] = sorted({key for fact in visible for key in fact.get("concept_keys", [])})
            activity["episode_ids"] = sorted({fact.get("episode_id") for fact in visible if fact.get("episode_id")})
            activity["status_source_keys"] = [key for key in activity.get("status_source_keys", [])
                                              if key in visible_sources]
            if activity.get("planning_fact_id") not in visible_ids:
                activity["planning_fact_id"] = None
                activity["planning_source_key"] = None
                activity["planned_start"] = None
                activity["planned_end"] = None
                activity["arrival_time"] = None
            for key in (
                "patient_display", "patient_item", "patient_wording_overrides",
                "patient_explanation", "arrangement_context", "instruction_applicability",
                "recorded_arrangement_summaries", "report_history", "medicine_summary",
                "history", "identity_aliases", "knowledge", "location", "preparation", "contact",
            ):
                activity.pop(key, None)
            activities.append(activity)
        if activities:
            track["activities"] = activities
            if track_changed:
                track.pop("steps", None)
                track.pop("journey", None)
                if track.get("id") == "general":
                    track["title"] = "Recorded care"
            safe_tracks.append(track)
    if changed:
        view["tracks"] = safe_tracks
    return changed


_DROP = object()


def _without_hidden_references(value, hidden_ids: set[str], removed_activity_ids: set[str],
                               removed_track_ids: set[str]):
    if isinstance(value, list):
        return [item for child in value
                if (item := _without_hidden_references(child, hidden_ids,
                    removed_activity_ids, removed_track_ids)) is not _DROP]
    if not isinstance(value, dict):
        return value
    if set(value.get("fact_ids") or []) & hidden_ids:
        return _DROP
    if value.get("fact_id") in hidden_ids:
        return _DROP
    if (value.get("activity_id") in removed_activity_ids
            or value.get("id") in removed_activity_ids
            or value.get("track_id") in removed_track_ids):
        return _DROP
    if set(value.get("activity_ids") or []) & removed_activity_ids:
        return _DROP
    return {
        key: cleaned
        for key, child in value.items()
        if key != "profile_items"
        and (cleaned := _without_hidden_references(child, hidden_ids,
            removed_activity_ids, removed_track_ids)) is not _DROP
    }


def remove_source_only_projection_references(view: dict, hidden_ids: set[str],
                                             removed_activity_ids: set[str],
                                             removed_track_ids: set[str]) -> None:
    """Drop cached patient cards that refer to facts removed from the tracks."""
    for key in ("patient_summary", "next_actions", "last_update"):
        if key not in view:
            continue
        cleaned = _without_hidden_references(view[key], hidden_ids,
                                             removed_activity_ids, removed_track_ids)
        view[key] = {} if cleaned is _DROP and key == "patient_summary" else [] if cleaned is _DROP else cleaned


def patient_safe_activity_copy(view: dict, activity: dict) -> dict | None:
    """Return one detached activity without source_only facts or stale display text."""
    hidden_ids = source_only_ids_in_view(view)
    if not hidden_ids:
        return deepcopy(activity)
    safe_view = {
        "patient_content": deepcopy(view.get("patient_content")),
        "tracks": [{"id": "notification", "activities": [deepcopy(activity)]}],
    }
    if not remove_source_only_track_facts(safe_view, hidden_ids):
        return deepcopy(activity)
    activities = [item for track in safe_view["tracks"] for item in track.get("activities", [])]
    return activities[0] if activities else None
