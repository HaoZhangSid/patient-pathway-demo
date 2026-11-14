"""Related care for an existing report, selected from published facts only.

This describes the report's care episode, not a treatment derived from its
result. The global home focus is deliberately not used as a care decision.
"""
from copy import deepcopy
from datetime import datetime
import re
from zoneinfo import ZoneInfo

from .overview import _transition
from .patient_copy import patient_text, patient_title


_DONE = {"completed", "performed", "final", "stopped", "cancelled", "refuted", "entered-in-error"}
_ACTIVE = {"active", "ongoing", "planned", "booked", "ordered", "requested", "in-progress", "waiting", "scheduled"}


def _time(item):
    value = item.get("occurred_at") or item.get("clinical_time") or item.get("authored_at")
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=ZoneInfo("Europe/Helsinki"))
        return parsed.timestamp()
    except (ValueError, TypeError):
        return float("-inf")


def _live(fact):
    return not fact.get("is_historical") and not fact.get("is_negated")


def _episodes(fact, activity):
    # A mixed activity's episode list never assigns an episode to one fact.
    if fact.get("episode_id"):
        return {fact["episode_id"]}
    episodes = set(activity.get("episode_ids") or [])
    return episodes if len(episodes) == 1 else set()


def _references(facts):
    return {"fact_ids": sorted({f["fact_id"] for f in facts if f.get("fact_id")}),
            "source_keys": sorted({f["source_key"] for f in facts if f.get("source_key")})}


def _pool(summary):
    for bucket in ("now", "ongoing", "scheduled", "conditional"):
        for item in summary.get("sections", {}).get(bucket, []):
            yield item, bucket
    for item in summary.get("today", []):
        yield item, item.get("bucket") or "now"
    for key in ("next_arrangement", "primary_next_action"):
        item = summary.get(key)
        if item:
            yield item, item.get("bucket") or "scheduled"


def _care_actions(summary, activities, track_id, episode_ids, allow_unassigned, closure):
    actions, seen = [], set()
    for raw, bucket in _pool(summary):
        if raw.get("track_id") != track_id or raw.get("status") in _DONE:
            continue
        if raw.get("context_only") or raw.get("kind") == "earlier_plan":
            continue
        identifiers = list(dict.fromkeys([raw.get("activity_id"), *(raw.get("activity_ids") or [])]))
        members = [activities[i] for i in identifiers if i in activities and activities[i].get("track_id") == track_id]
        if not members or any(a.get("status") in _DONE for a in members):
            continue
        wanted = set(raw.get("fact_ids") or ([raw["fact_id"]] if raw.get("fact_id") else []))
        candidates = [(a, f) for a in members for f in a.get("facts", [])
                      if _live(f) and (not wanted or f.get("fact_id") in wanted)]
        conditional = bucket == "conditional" or raw.get("conditional")
        facts = [(a, f) for a, f in candidates if f.get("status") not in _DONE
                 and (f.get("status") == "conditional" if conditional else f.get("status") in _ACTIVE)
                 and a.get("instruction_applicability", {}).get(f.get("fact_id"), {}).get("state") not in {"ended", "upcoming"}
                 and (not f.get("instruction_scope") or conditional
                      or a.get("instruction_applicability", {}).get(f.get("fact_id"), {}).get("state") == "current")
                 and (bool(_episodes(f, a) & episode_ids) if episode_ids else allow_unassigned)]
        if closure:
            # Earlier home-care instructions do not survive a recorded end.
            # An outstanding booking still needs its own completion/cancel.
            # An existing conditional reminder may still apply after recovery.
            facts = [(a, f) for a, f in facts if conditional or _time(f) >= _time(closure)
                     or f.get("fact_type") == "appointment"]
        if not facts:
            continue
        arrangement = not conditional and any(f.get("fact_type") == "appointment" for _, f in facts)
        if arrangement and any(f.get("fact_type") == "appointment" and _live(f)
                               and episode_ids and not _episodes(f, a) & episode_ids
                               for a in members for f in a.get("facts", [])):
            continue
        refs = _references([f for _, f in facts])
        key = tuple(refs["fact_ids"])
        if not key or key in seen:
            continue
        seen.add(key)
        copy = {f["fact_id"]: (a.get("patient_display") or {}).get("fact_copy", {}).get(f["fact_id"]) or patient_text(f.get("text", ""))
                for a, f in facts if f.get("fact_id")}
        lines = list(dict.fromkeys(text for text in copy.values() if text))
        if not lines:
            continue
        scoped = set(refs["fact_ids"]) == {f.get("fact_id") for _, f in candidates}
        item = {"kind": "conditional" if conditional else "arrangement" if arrangement else "care",
                "activity_id": raw.get("activity_id") or members[0]["id"],
                "activity_ids": list(dict.fromkeys(a["id"] for a, _ in facts)),
                "track_id": track_id, "episode_ids": sorted(episode_ids), **refs,
                "patient_title": patient_title(raw.get("patient_title") or raw.get("title") or "Care instructions"),
                "patient_text": patient_text(raw.get("patient_text") or raw.get("text") or lines[0]) if scoped else lines[0],
                "instruction_lines": lines, "status": "conditional" if conditional else raw.get("status"),
                "clinical_time": max((f.get("clinical_time") or "" for _, f in facts), default=None)}
        if arrangement:
            # Logistics are already source-backed in the current booking card.
            for field in ("scheduled_start", "scheduled_end", "arrival_time", "location", "preparation", "contact"):
                if raw.get(field):
                    item[field] = deepcopy(raw[field])
        actions.append(item)
    return sorted(actions, key=lambda a: ({"care": 0, "arrangement": 1, "conditional": 2}[a["kind"]],
                                          a.get("scheduled_start") or "", a["patient_title"]))


def add_report_care_context(view, summary):
    """Attach scoped display context without changing any clinical records."""
    tracks = {t["id"]: t for t in view.get("tracks", [])}
    activities = {a["id"]: {**a, "track_id": t["id"]} for t in tracks.values() for a in t.get("activities", [])}
    for report in summary.get("results", []):
        track_id = report.get("track_id")
        track = tracks.get(track_id, {})
        context = {"kind": "unknown", "track_id": track_id, "track_title": track.get("title"),
                   "text": "A current care arrangement is not recorded here for this report.",
                   "fact_ids": [], "source_keys": [], "actions": []}
        report["care_context"] = context
        if not track:
            continue
        members = track.get("activities", [])
        known = {episode for a in members for f in a.get("facts", []) if _live(f)
                 for episode in _episodes(f, a)} | set(track.get("episode_ids") or [])
        episode_ids = set(report.get("episode_ids") or [])
        if not episode_ids:
            report_ids = set(report.get("fact_ids") or [])
            episode_ids = {episode for a in members for f in a.get("facts", []) if f.get("fact_id") in report_ids
                           for episode in _episodes(f, a)}
        # A grouped report spanning episodes, or an unassigned report inside
        # several episodes, cannot safely select one care plan or ending.
        if len(episode_ids) > 1 or not episode_ids and len(known) > 1:
            continue
        allow_unassigned = not episode_ids and not known
        scoped = [(a, f) for a in members for f in a.get("facts", []) if _live(f)
                  and (bool(_episodes(f, a) & episode_ids) if episode_ids else allow_unassigned)]
        report_time = max(_time(report), _time({"clinical_time": report.get("corrected_at")}))
        closures = [f for a, f in scoped if _transition(f) == "closed"
                    and not re.search(r"\b(?:not|never|no)\b.{0,24}\b(?:resolved|closed|ended|completed)\b", f.get("text", ""), re.I)
                    and (episode_ids or not known)
                    and _time(f) >= report_time]
        closure = max(closures, key=_time, default=None)
        actions = _care_actions(summary, activities, track_id, episode_ids, allow_unassigned, closure)
        active_actions = [a for a in actions if a["kind"] != "conditional"]
        if closure and not active_actions:
            context.update(kind="complete", text="This care episode is complete. No further arrangement is recorded for this episode.",
                           **_references([closure]))
        elif active_actions:
            context.update(kind="continuing", text="These are the recorded arrangements for this part of your care.",
                           **_references([f for a, f in scoped if f.get("fact_id") in {i for action in active_actions for i in action["fact_ids"]}]))
        context["actions"] = actions
    return summary
