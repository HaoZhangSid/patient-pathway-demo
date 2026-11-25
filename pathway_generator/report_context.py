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
from .report_association import _report_names, _source_groups, _subject, _tokens
from .report_events import source_events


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


def _arrangement_display_context(raw, activity):
    # The activity holds the current shared decision; a legacy summary may
    # carry the same decision only on its card.
    return activity.get("arrangement_context") or raw.get("arrangement_context") or {}


def _care_actions(summary, activities, track_id, episode_ids, allow_unassigned, closure, pending_report_contact_ids=()):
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
        schedule_role = raw.get("schedule_role")
        if not schedule_role and len(members) == 1:
            schedule_role = (members[0].get("patient_display") or {}).get("schedule_role")
        care_note_date = schedule_role == "care_note_date"
        if any(_arrangement_display_context(raw, a).get("is_current_arrangement") is False for a in members):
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
                     or f.get("fact_type") == "appointment" and not care_note_date
                     or f.get("fact_id") in pending_report_contact_ids]
        if not facts:
            continue
        # 已确定只是病历里提到的日期，不能再按底层事实类型升级成独立预约。
        arrangement = not conditional and not care_note_date and any(f.get("fact_type") == "appointment" for _, f in facts)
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
        if care_note_date:
            display = (members[0].get("patient_display") or {}) if len(members) == 1 else {}
            item["schedule_role"] = schedule_role
            for field in ("schedule_role_basis", "status_label", "patient_action"):
                if field in raw:
                    item[field] = deepcopy(raw[field])
                elif field in display:
                    item[field] = deepcopy(display[field])
        if arrangement or not conditional and any(f.get("fact_type") == "communication" for _, f in facts):
            # 沟通计划可以尚未约定时刻；仍保留原记录中的方式、负责方和求助说明。
            for field in ("scheduled_start", "scheduled_end", "arrival_time", "location", "preparation", "contact",
                          "responsibility_label", "responsibility_text", "responsible_party", "patient_action",
                          "patient_missed_call_text", "current_contact_text"):
                if field in raw and raw[field] is not None:
                    item[field] = deepcopy(raw[field])
        actions.append(item)
    return sorted(actions, key=lambda a: ({"care": 0, "arrangement": 1, "conditional": 2}[a["kind"]],
                                          a.get("scheduled_start") or "", a["patient_title"]))


def _arrangement_notes(summary, activities, track_id, episode_ids, allow_unassigned):
    """保留安排与实际电话尚未确定的关系，不把它变成再次等待的任务。"""
    raw_by_id = {raw.get("activity_id"): raw for raw, _ in _pool(summary) if raw.get("arrangement_context")}
    for raw in summary.get("follow_up_information", []):
        if raw.get("arrangement_context"):
            raw_by_id.setdefault(raw.get("activity_id"), raw)
    scoped = [(a, f) for a in activities.values() if a.get("track_id") == track_id
              for f in a.get("facts", []) if _live(f)
              and (bool(_episodes(f, a) & episode_ids) if episode_ids else allow_unassigned)]
    by_fact_id = {f["fact_id"]: (a, f) for a, f in scoped if f.get("fact_id")}
    notes = []
    for activity in activities.values():
        if activity.get("track_id") != track_id or activity.get("status") in _DONE:
            continue
        arrangement = _arrangement_display_context(raw_by_id.get(activity["id"], {}), activity)
        if arrangement.get("state") != "completion_unconfirmed" or not arrangement.get("notice"):
            continue
        own = [f for a, f in scoped if a["id"] == activity["id"] and f.get("fact_type") == "appointment"]
        evidence = [by_fact_id[identifier] for identifier in arrangement.get("evidence_fact_ids", [])
                    if identifier in by_fact_id]
        if not own or not evidence:
            continue
        related = set(arrangement.get("related_activity_ids") or [])
        related_ids = sorted({a["id"] for a, _ in evidence if a["id"] in related})
        notes.append({"notice": arrangement["notice"], "activity_id": activity["id"],
                      "related_activity_ids": related_ids,
                      **_references([*own, *(f for _, f in evidence)])})
    return sorted(notes, key=lambda note: note["activity_id"])


def _care_setting(view, scoped):
    """只说明已发布资料截止时的照护场所，不替报告推断解释责任。"""
    unknown = {"kind": "unknown", "text": "", "fact_ids": [], "source_keys": []}
    cutoff = _time({"clinical_time": view.get("as_of")})
    if cutoff == float("-inf"):
        return unknown
    transitions = []
    for _, fact in scoped:
        kind = _transition(fact)
        when = _time(fact)
        if (kind not in {"hospital", "home", "closed"} or when == float("-inf") or when > cutoff
                or re.search(r"\b(?:not|never|no)\b.{0,24}\b(?:admitted|discharged|resolved|closed|ended|completed)\b",
                             fact.get("text", ""), re.I)):
            continue
        transitions.append((when, {"hospital": 0, "home": 1, "closed": 2}[kind], kind, fact))
    if not transitions:
        return unknown
    _, _, kind, fact = max(transitions, key=lambda row: row[:2])
    return {"kind": {"hospital": "hospital", "home": "home", "closed": "complete"}[kind],
            "text": {"hospital": "Your care is in hospital, according to the latest record shared here.",
                     "home": "You have been discharged home.",
                     "closed": "This care episode is recorded as complete."}[kind],
            **_references([fact])}


def _report_events(report):
    """使用已经确定对象及版本的事件，不重新猜测它说的是哪份报告。"""
    revision = report.get("report_revision") or report.get("revision")
    if not report.get("report_id") or not revision:
        return []
    events, seen = [], set()
    current_ids = set(report.get("report_fact_ids") or report.get("fact_ids") or [])
    report_episodes = set(report.get("episode_ids") or [])
    values = [*(report.get("report_events") or []), report.get("patient_discussion"),
              report.get("result_contact"), *(report.get("result_contacts") or []),
              *(report.get("partial_discussions") or [])]
    for event in values:
        planned_patient_message = (event and event.get("status") == "planned"
                                   and event.get("action") == "contact"
                                   and event.get("contact_mode") == "message"
                                   and event.get("association_basis") == "unique_report_in_same_episode")
        if (not event or event.get("report_id") != report["report_id"]
                or event.get("report_revision") != revision
                or event.get("action") not in {"contact", "discussion"}
                or (event.get("recipient") not in {"patient", "caregiver"} and not planned_patient_message)
                or event.get("scope") not in {"report", "findings"}):
            continue
        subject_ids = set(event.get("subject_fact_ids") or event.get("matched_subject_fact_ids") or [])
        event_episodes = set(event.get("episode_ids") or [])
        if (subject_ids and current_ids and not subject_ids <= current_ids
                or event_episodes and report_episodes and not event_episodes & report_episodes):
            continue
        key = (event.get("event_id"), event.get("action"), event.get("status"),
               tuple(sorted(event.get("fact_ids") or [])))
        if key not in seen:
            seen.add(key)
            events.append(event)
    return events


def _test_request_signature(fact, paragraph):
    """复用报告对象分词，核对原文已列出的完整检查对象及标本／方法。"""
    targets, method = [], set()
    for detail in fact.get("details", []):
        if not detail.get("evidence_quote") or detail["evidence_quote"] not in paragraph:
            continue
        name = str(detail.get("name") or "").casefold()
        value = str(detail.get("value") or "")
        quote = str(detail["evidence_quote"])
        if not value or not set(_tokens(value)) <= set(_tokens(quote)):
            continue
        if name in {"targets", "test targets", "requested tests"}:
            targets.extend(_subject({"activity_name": part.strip()})
                           for part in re.split(r",\s*(?:and\s+)?|\s+and\s+|;", quote) if part.strip())
        elif "method" in name or "specimen" in name:
            method.update(set(_tokens(quote)) - {"laboratory", "lab", "specimen", "sample", "secretion", "and", "method"})
    return (frozenset(target for target in targets if target), frozenset(method)) if targets and method else None


def _patient_contact_paragraph(text):
    """只解析同一原文段落的明确患者对象，不把文档作者当联系人。"""
    if not re.search(r"\b(?:reports?|results?)\b", text, re.I):
        return False
    if re.search(r"\b(?:not|never)\b[^.;!?\n]{0,25}\b(?:call|contact|phone|telephone)\b"
                 r"|\bno\s+(?:(?:further|result|planned|scheduled)\s+)*(?:call|contact|phone|telephone)\b"
                 r"[^.;!?\n]{0,20}\b(?:planned|scheduled|arranged|needed|required)\b", text, re.I):
        return False
    object_end = r"(?=$|\s*[.,;!?]|\s+(?:about|regarding|with|to|at|between|after|before)\b)"
    return bool(re.search(r"\b(?:call|contact|phone|telephone)\s+(?:the patient|you)\b" + object_end, text, re.I)
                or re.search(r"\bthe patient\b.*\b(?:call|contact|phone|telephone)\s+(?:her|him)\b" + object_end, text, re.I)
                or re.search(r"\b(?:told|informed|advised)\s+(?:the patient|you)\b.*\b(?:will|would)\s+(?:call|phone|telephone)"
                             r"(?=$|[.,;!?]|\s+(?:between|at|on|later|after|before)\b)", text, re.I))


def _prospective_contacts(view, report, actions, activities):
    """明确申请→结果联系计划→正式报告；唯一性只作歧义保护，不作关联证据。"""
    if not actions or report.get("corrected") or report.get("source_kind") != "formal_report":
        return []
    groups = _source_groups(list(activities.values()), view.get("source_documents") or {})
    report_keys = set(report.get("report_source_keys") or report.get("source_keys") or [])
    current = [group for group in groups if group["kind"] == "formal_report" and report_keys & set(group["source_keys"])]
    if len(current) != 1 or current[0]["meta"].get("operation") in {"correct", "amend", "retract", "delete"}:
        return []
    current = current[0]
    revision = report.get("report_revision") or report.get("revision")
    if not revision or revision != current["revision"]:
        return []
    episodes = set(report.get("episode_ids") or [])
    if len(episodes) != 1:
        return []
    requests = []
    for group in groups:
        for activity, fact in group["rows"]:
            if (not _live(fact) or fact.get("fact_type") != "order" or fact.get("activity_type") != "test"
                    or fact.get("status") not in _ACTIVE or not _episodes(fact, activity) & episodes):
                continue
            for paragraph in str(group["meta"].get("content") or "").splitlines():
                if not any(q and q in paragraph for q in fact.get("evidence_quotes", [])):
                    continue
                signature = _test_request_signature(fact, paragraph)
                if signature:
                    requests.append((group, activity, fact, paragraph, signature))
    contacts = []
    for group, _, request, paragraph, signature in requests:
        if not _patient_contact_paragraph(paragraph):
            continue
        # “the report”不能越过同段第二个检查申请；重复同检查也不能猜是哪一次。
        paragraph_orders = [f for _, f in group["rows"] if _live(f) and f.get("fact_type") == "order"
                            and f.get("activity_type") == "test"
                            and any(q and q in paragraph for q in f.get("evidence_quotes", []))]
        repeated = {f.get("fact_id") for _, _, f, _, test in requests if test == signature}
        if len({f.get("fact_id") for f in paragraph_orders}) != 1 or len(repeated) != 1:
            continue
        targets, method = signature
        matching = [candidate for candidate in groups if candidate["kind"] == "formal_report"
                    and {f.get("episode_id") for f in candidate["result_facts"]} & episodes
                    and float("-inf") < _time(request) <= _time({"clinical_time": candidate["time"]})
                    and frozenset(_subject(f) for f in candidate["result_facts"]) == targets
                    and any(method <= set(_tokens(name)) for name in _report_names(candidate))]
        if len(matching) != 1 or matching[0] is not current:
            continue
        bookings = {}
        for activity in activities.values():
            for fact in activity.get("facts", []):
                if not _live(fact) or fact.get("fact_type") != "appointment" or not _episodes(fact, activity) & episodes:
                    continue
                key = fact.get("source_key")
                meta = (view.get("source_documents") or {}).get(key, {})
                linked = key in group["source_keys"] or any(
                    link.get("relation") == "corroborates-same-arrangement" and link.get("recordKey") in group["source_keys"]
                    for link in [*(fact.get("source_links") or []), *(meta.get("links") or [])])
                if linked:
                    quotes = [line for line in str(meta.get("content") or "").splitlines()
                              if any(q and q in line for q in fact.get("evidence_quotes", []))
                              and _patient_contact_paragraph(line)]
                    if quotes:
                        bookings[fact["fact_id"]] = quotes
        events = [event for event in source_events(group) if event.get("action") == "contact"
                  and event.get("status") == "planned" and event.get("recipient") in {"patient", "unspecified"}
                  and event.get("evidence_quote") in paragraph]
        for event in events:
            bound = []
            for item in actions:
                if item.get("kind") == "conditional" or item.get("schedule_role") == "care_note_date":
                    continue
                item_facts = set(item.get("fact_ids") or [])
                rows = [(a, f) for a in activities.values() for f in a.get("facts", [])
                        if f.get("fact_id") in item_facts and _live(f) and f.get("status") in _ACTIVE]
                evidence = [line for _, fact in rows for line in bookings.get(fact.get("fact_id"), [])]
                # 这条前瞻链只承接有效具体预约，不把旧工作说明恢复成等待任务。
                if not evidence:
                    continue
                refs = _references([request, *(f for _, f in event["rows"]), *(f for _, f in rows)])
                bound.append({"event_id": event["event_id"], "action": "contact", "status": "planned",
                    "recipient": "patient", "report_id": report["report_id"], "report_revision": revision,
                    "scope": "report", "activity_id": item["activity_id"], **refs,
                    "evidence_fact_ids": refs["fact_ids"], "subject_fact_ids": sorted(report.get("report_fact_ids") or []),
                    "evidence_quotes": list(dict.fromkeys([paragraph, *evidence])),
                    "association_basis": "explicit_test_request_contact_plan", "occurred_at": event.get("occurred_at")})
            # 多个独立时段不能猜选。
            if len({contact["activity_id"] for contact in bound}) == 1:
                contacts.extend(bound)
    return contacts


def _report_follow_up(view, report, actions, activities):
    """报告专属沟通与一般复诊分开；完成电话不等于已经解释。"""
    result = {"state": "not_recorded", "text": "A plan for explaining this report to you is not recorded here.",
              "arrangements": [], "fact_ids": [], "source_keys": []}
    cutoff = _time({"clinical_time": view.get("as_of")})
    prospective = _prospective_contacts(view, report, actions, activities)
    events = [*_report_events(report), *prospective]
    completed, planned = [], []
    for event in events:
        if event.get("status") == "completed" and float("-inf") < _time(event) <= cutoff:
            completed.append(event)
        elif event.get("status") == "planned":
            planned.append(event)
    evidence = []
    for item in actions:
        item["scope"] = "other_care"
        if item.get("kind") == "conditional":
            continue
        identifiers = set(item.get("activity_ids") or [item.get("activity_id")])
        item_facts = set(item.get("fact_ids") or [])
        matches = [event for event in planned if (
            event.get("activity_id") in identifiers if event.get("association_basis") == "explicit_test_request_contact_plan"
            else item_facts.intersection(event.get("evidence_fact_ids") or event.get("fact_ids") or [])
            or item.get("kind") == "arrangement" and event.get("activity_id") in identifiers)]
        if not matches:
            continue
        # 同一事项已有已完成沟通时，旧计划不能重新成为等待任务。
        matches = [event for event in matches if not any(
            done.get("activity_id") == event.get("activity_id") and _time(done) >= _time(event)
            for done in completed)]
        if not matches:
            continue
        whole = any(event.get("scope") == "report" for event in matches)
        item["scope"] = "report_follow_up"
        item["scope_text"] = ("This contact is about this report." if whole
                              else "This contact is about part of this report. Arrangements for the remaining results are not recorded here.")
        dedicated = deepcopy(item)
        dedicated["report_event_ids"] = sorted({e["event_id"] for e in matches if e.get("event_id")})
        dedicated["contact_evidence"] = deepcopy([event for event in matches
                                                 if event.get("association_basis") == "explicit_test_request_contact_plan"])
        result["arrangements"].append(dedicated)
        evidence.extend(matches)
    if result["arrangements"]:
        whole = any(item["scope_text"] == "This contact is about this report." for item in result["arrangements"])
        result.update(state="arranged" if whole else "partial", text=(
            "Your care team has arranged contact about this report. The recorded arrangements are below." if whole
            else "Contact is arranged about part of this report. A plan for explaining the remaining results is not recorded here."))
    elif (report.get("result_contact", {}).get("state") == "scheduled"
          and report["result_contact"].get("contact_mode") == "message"):
        contact = report["result_contact"]
        result.update(state="arranged", text=(
            (contact.get("patient_text") or "Your doctor plans to send a secure message about this result.")
            + " The message is not recorded as sent yet."),
            fact_ids=contact.get("fact_ids", []), source_keys=contact.get("source_keys", []))
        evidence.append(contact)
    elif (report.get("result_contact", {}).get("state") == "recorded"
          and report["result_contact"].get("contact_mode") == "message"):
        contact = report["result_contact"]
        result.update(state="completed", text=(
            (contact.get("patient_text") or "A message about this result was sent to you.")
            + " Whether you have read or discussed it is not recorded here."),
            fact_ids=contact.get("fact_ids", []), source_keys=contact.get("source_keys", []))
        evidence.append(contact)
    elif completed:
        evidence.extend(completed)
        whole_discussions = [e for e in completed if e.get("action") == "discussion" and e.get("scope") == "report"]
        whole_contacts = [e for e in completed if e.get("action") == "contact" and e.get("scope") == "report"]
        if whole_discussions:
            result.update(state="completed", text="No further contact about this report is recorded here.")
        elif whole_contacts:
            result.update(state="completed", text="A further contact plan about this report is not recorded here.")
        else:
            result.update(state="partial", text="A plan for explaining the remaining results is not recorded here.")
    evidence_ids = {identifier for event in evidence
                    for identifier in event.get("evidence_fact_ids") or event.get("fact_ids") or []}
    facts = [fact for activity in activities.values() for fact in activity.get("facts", [])
             if fact.get("fact_id") in evidence_ids]
    refs = _references(facts)
    for field in ("fact_ids", "source_keys"):
        result[field] = sorted(set(refs[field]) | {value for item in result["arrangements"] for value in item.get(field, [])})
    return result


def add_report_care_context(view, summary):
    """Attach scoped display context without changing any clinical records."""
    tracks = {t["id"]: t for t in view.get("tracks", [])}
    activities = {a["id"]: {**a, "track_id": t["id"]} for t in tracks.values() for a in t.get("activities", [])}
    for report in summary.get("results", []):
        track_id = report.get("track_id")
        track = tracks.get(track_id, {})
        context = {"kind": "unknown", "track_id": track_id, "track_title": track.get("title"),
                   "text": "Other care arrangements for this part of your care are not recorded here.",
                   "fact_ids": [], "source_keys": [], "actions": [], "arrangement_notes": [],
                   "care_setting": {"kind": "unknown", "text": "", "fact_ids": [], "source_keys": []}}
        report["care_context"] = context
        report["report_follow_up"] = _report_follow_up(view, report, [], activities)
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
        context["care_setting"] = _care_setting(view, scoped)
        report_time = max(_time(report), _time({"clinical_time": report.get("corrected_at")}))
        closures = [f for a, f in scoped if _transition(f) == "closed"
                    and not re.search(r"\b(?:not|never|no)\b.{0,24}\b(?:resolved|closed|ended|completed)\b", f.get("text", ""), re.I)
                    and (episode_ids or not known)
                    and _time(f) >= report_time]
        closure = max(closures, key=_time, default=None)
        # 护理结束不自动取消另一项明确的报告沟通，未定时刻的联系也一样。
        pending_contact_ids = {identifier for event in _report_events(report) if event.get("status") == "planned"
                               for identifier in event.get("evidence_fact_ids") or event.get("fact_ids") or []}
        actions = _care_actions(summary, activities, track_id, episode_ids, allow_unassigned, closure, pending_contact_ids)
        report["report_follow_up"] = _report_follow_up(view, report, actions, activities)
        notes = _arrangement_notes(summary, activities, track_id, episode_ids, allow_unassigned)
        active_actions = [a for a in actions if a["kind"] != "conditional" and a.get("scope") != "report_follow_up"]
        if closure and not active_actions and not notes:
            text = ("This care episode is complete. No other care arrangement is recorded for this episode."
                    if report["report_follow_up"]["arrangements"]
                    else "This care episode is complete. No further arrangement is recorded for this episode.")
            context.update(kind="complete", text=text,
                           **_references([closure]))
        elif active_actions:
            follow_up_recorded = report["report_follow_up"]["state"] in {"arranged", "partial", "completed"}
            context_text = ("These are other arrangements for this part of your care."
                            if follow_up_recorded else
                            "These are general arrangements for this part of your care. They do not confirm a separate plan for explaining this report.")
            context.update(kind="continuing", text=context_text,
                           **_references([f for a, f in scoped if f.get("fact_id") in {i for action in active_actions for i in action["fact_ids"]}]))
        elif notes:
            context.update(kind="unconfirmed", text=(
                "This care episode is recorded as complete. An earlier arrangement still has no confirmed completion."
                if closure else "The completion of an earlier arrangement has not been confirmed."),
                **(_references([closure]) if closure else {}))
        context["actions"] = actions
        context["arrangement_notes"] = notes
        for field in ("fact_ids", "source_keys"):
            context[field] = sorted(set(context[field]) | {value for note in notes for value in note[field]})
    return summary
