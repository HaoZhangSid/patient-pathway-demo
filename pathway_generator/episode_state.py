"""按明确病程派生当前护理阶段，不改写事实或单条说明的适用性。

页面分类只组织显示；同一病程可以跨分类。病程结束不等于每条医嘱
停用，持续说明和条件说明仍按自身的、已有来源支持的适用范围展示。
"""
import re

from .temporal_instructions import unique_instant, local_day


VERSION = "episode-care-state-1.0"
_PENDING = {"ordered", "planned", "booked", "active", "conditional"}
_TERMINAL = {"completed", "stopped", "cancelled", "refuted", "entered-in-error"}
_CLOSURE = re.compile(
    r"\b(?:episode|illness)\b.{0,50}\b(?:resolved|closed|ended|complete[d]?|is over)\b"
    r"|\bwound\b.{0,50}\b(?:healed|epitheliali[sz]ed)\b", re.I)
_UNCERTAIN_END = re.compile(r"\b(?:not|never|no|if|unless|when|will|would|should|may|might|could|expected|awaiting)\b", re.I)


def _stamp(value):
    instant = unique_instant(value)
    return instant.timestamp() if instant else None


def _not_future(value, as_of):
    if not value or not as_of:
        return False
    first, second = _stamp(value), _stamp(as_of)
    if first is not None and second is not None:
        return first <= second
    day, today = local_day(value), local_day(as_of)
    return bool(day and today and day <= today)


def _event_time(fact):
    return (fact.get("occurred_at") or fact.get("performed_end")
            or fact.get("performed_start") or fact.get("clinical_time")
            or fact.get("authored_at"))


def _later(first, second):
    a, b = _stamp(first), _stamp(second)
    if a is not None and b is not None:
        return a > b
    day_a, day_b = local_day(first), local_day(second)
    # 只有日期时不制造当天先后顺序。
    return bool(day_a and day_b and day_a > day_b)


def _same_day_order_unknown(first, second):
    return bool(local_day(first) and local_day(first) == local_day(second)
                and (_stamp(first) is None or _stamp(second) is None))


def explicit_closure_fact(fact):
    """只认这一条明确结局，不能把同卡其它事实借作结束依据。"""
    if (fact.get("fact_type") not in {"outcome", "care_transition"}
            or fact.get("status") not in {"confirmed", "completed", "stopped", "final"}
            or fact.get("is_historical") or fact.get("is_negated")):
        return False
    text = fact.get("text") or ""
    match = _CLOSURE.search(text)
    if not match:
        return False
    # 只检查结束句本身；后面的“如果症状再出现”不否定已经结束。
    before = text[:match.end()]
    clause = re.split(r"[.;!?\n]", before)[-1]
    return not _UNCERTAIN_END.search(clause)


def _bound_source(fact, documents, as_of):
    if (fact.get("is_historical") or fact.get("is_negated")
            or fact.get("status") in {"cancelled", "refuted", "entered-in-error"}
            or fact.get("authored_at") and not _not_future(fact["authored_at"], as_of)
            or fact.get("received_at") and not _not_future(fact["received_at"], as_of)):
        return False
    if documents is None:
        # 旧快照没有来源元数据时只允许本分类的旧兼容规则；不跨分类结束。
        return False
    source = documents.get(fact.get("source_key"), {})
    return bool(source and source.get("operation") not in {"retract", "cancel", "stop"}
                and source.get("source_revision") == fact.get("source_revision")
                and tuple(source.get("source_identity") or ()) == tuple(fact.get("source_identity") or ())
                and len(fact.get("source_identity") or ()) == 3)


def _episode(fact, documents):
    source = (documents or {}).get(fact.get("source_key"), {})
    roots = {source.get(key) for key in ("conditionEpisodeId", "episodeId") if source.get(key)}
    own = fact.get("episode_id")
    # 一份来源可以包含多个病程；逐事实明确的编号优先。来源没有单一
    # 病程时，不能把整张卡的 episode_ids 借给缺少编号的事实。
    if own:
        return own if not roots or roots == {own} else None
    return next(iter(roots)) if len(roots) == 1 else None


def _independent_instruction(fact, applicability):
    scope = fact.get("instruction_scope") or {}
    owner = applicability.get("responsible_party", fact.get("responsible_party"))
    own_action = bool((fact.get("patient_action") or owner in {"patient", "caregiver"})
                      and owner != "care_team")
    continuing_scope = (scope.get("kind") == "ongoing"
                        or scope.get("kind") == "time_window" and bool(scope.get("ends_at")))
    return bool(fact.get("fact_type") in {"instruction", "order"}
                and fact.get("status") not in _TERMINAL | {"conditional"}
                and own_action and continuing_scope
                and not scope.get("condition")
                and applicability.get("state") == "current")


def _new_action(fact, closure):
    if (fact.get("fact_type") not in {"appointment", "order", "work_plan", "care_transition", "instruction"}
            or fact.get("status") not in _PENDING - {"conditional"}
            or fact.get("instruction_scope", {}) and (fact.get("instruction_scope") or {}).get("condition")):
        return False
    # 录入得晚不等于重新开始护理。新的行动决定和它的事件时间都必须
    # 晚于结束；旧预约的未来就诊时刻不能借来成为新的决定时间。
    return (_later(_event_time(fact), closure["time"])
            and _later(fact.get("authored_at"), closure["time"]))


def _closure_quote_verified(fact, documents):
    source = (documents or {}).get(fact.get("source_key"), {})
    content = str(source.get("content") or "")
    own = fact.get("text") or ""
    if own and own in content:
        return True
    # 允许事实对原句作忠实改写；必须核对同一个结束对象，整段共享
    # 引文里其它疾病的结束不能借来关闭本病程。
    def subjects(text):
        match = _CLOSURE.search(text)
        if not match:
            return set()
        clause = re.split(r"[.;!?\n:]", text[:match.end()])[-1]
        words = re.findall(r"[a-z0-9-]+", clause.casefold())
        return set(words) - set("the a an this that acute chronic care medical episode illness wound is as has been was now fully completely resolved closed ended complete completed healed epithelialized epithelialised over physician doctor clinician patient patient-s records recorded states stated reports reported confirms confirmed declares declared".split())
    subject = subjects(own)
    for quote in fact.get("evidence_quotes") or []:
        if not quote or quote not in content:
            continue
        for sentence in re.split(r"[.;!?\n]", quote):
            if (explicit_closure_fact({**fact, "text": sentence})
                    and subjects(sentence) == subject):
                return True
    return False


def _arrangement_episode_bindings(activities, as_of, documents):
    """正式安排的明确同一预约关系只派生阶段归属，不补写病例编号。"""
    result = {}
    for activity in activities:
        rows = activity.get("facts", [])
        known = {_episode(f, documents) for f in rows if _episode(f, documents)}
        if len(known) != 1:
            continue
        anchors = []
        for fact in rows:
            source = (documents or {}).get(fact.get("source_key"), {})
            identifier = source.get("arrangementId")
            if (fact.get("fact_type") == "appointment" and not fact.get("episode_id")
                    and identifier and fact.get("explicit_id") == identifier
                    and source.get("recordType") == "HospitalArrangement" and source.get("kind") == "appointment"
                    and _bound_source(fact, documents, as_of)
                    and all(unique_instant(source.get(field)) is not None
                            and unique_instant(source[field]) == unique_instant(fact.get(target))
                            for field, target in (("scheduledStart", "scheduled_start"), ("scheduledEnd", "scheduled_end")))):
                anchors.append(fact)
        if len(anchors) != 1:
            continue
        anchor = anchors[0]
        source = documents[anchor["source_key"]]
        supports = []
        for link in source.get("links", []):
            if link.get("relation") != "corroborates-same-arrangement":
                continue
            targets = [f for f in rows if f.get("fact_type") == "appointment"
                       and f.get("source_key") == link.get("recordKey")]
            # 无逐事实目标的来源链接只在目标来源恰有一项预约时成立。
            if len(targets) != 1:
                continue
            target = targets[0]
            target_source = documents.get(target.get("source_key"), {})
            target_identity = target.get("source_identity") or []
            if (not _episode(target, documents) or not _bound_source(target, documents, as_of)
                    or tuple(target.get("source_identity") or ())[:2] != tuple(anchor.get("source_identity") or ())[:2]
                    or link.get("revisionId") and link["revisionId"] != target.get("source_revision")
                    or any(unique_instant(target.get(field)) != unique_instant(anchor.get(field))
                           for field in ("scheduled_start", "scheduled_end"))):
                continue
            if any(link.get(field) and link[field] != value for field, value in zip(
                    ("targetSystemId", "targetSourcePatientId", "targetRecordId"), target_identity)):
                continue
            if any(field in link for field in ("ownQuote", "targetText")):
                if not link.get("revisionId"):
                    continue
                if not all(quote and quote in document.get("content", "")
                           and any(quote in q or q in quote for q in row.get("evidence_quotes", []) if q)
                           for row, document, quote in ((anchor, source, link.get("ownQuote")),
                                                        (target, target_source, link.get("targetText")))):
                    continue
            shared = [q for q in target.get("evidence_quotes", []) if len(q) >= 25
                      and q in target_source.get("content", "")
                      and q in (source.get("preparation") or source.get("content", ""))]
            if not shared:
                continue
            supports.append(target)
        if not supports or {_episode(f, documents) for f in supports} != known:
            continue
        for fact in rows:
            if (fact.get("episode_id") or fact.get("source_key") != anchor["source_key"]
                    or fact.get("explicit_id") != anchor.get("explicit_id")
                    or fact.get("fact_type") not in {"appointment", "instruction"}
                    or not _bound_source(fact, documents, as_of)):
                continue
            if fact.get("fact_type") == "instruction" and not any(
                    q and q == source.get("preparation") for q in fact.get("evidence_quotes", [])):
                continue
            result[fact["fact_id"]] = {"episode_id": next(iter(known)),
                "reason": "same_recorded_arrangement_episode",
                "fact_ids": [anchor["fact_id"], *[f["fact_id"] for f in supports]],
                "source_keys": list(dict.fromkeys([anchor["source_key"], *[f["source_key"] for f in supports]]))}
    return result


def annotate_episode_state(activities, as_of, source_documents=None):
    """附加逐事实阶段；不触碰原事实、状态、适用性或历史。"""
    closures = {}
    legacy = {}
    arrangement_bindings = _arrangement_episode_bindings(activities, as_of, source_documents)
    for activity in activities:
        for fact in activity.get("facts", []):
            episode = _episode(fact, source_documents)
            if (not explicit_closure_fact(fact)
                    or not _bound_source(fact, source_documents, as_of)
                    or not _closure_quote_verified(fact, source_documents)
                    or not _not_future(_event_time(fact), as_of)):
                continue
            transition = fact.get("scope_transition") or {}
            if (transition.get("scope_kind") == "episode" and transition.get("reference_id")
                    and transition["reference_id"] != episode):
                continue
            if not episode:
                # 缺编号仍只在原分类内兼容；矛盾编号不能降级成无编号结束。
                if not fact.get("episode_id") and not transition.get("reference_id"):
                    legacy.setdefault(activity.get("track_id"), []).append({
                        "fact_id": fact.get("fact_id"), "time": _event_time(fact),
                        "source_key": fact.get("source_key")})
                continue
            # 调用边界是一名已绑定患者的页面；不同机构的本地患者号
            # 可以不同，但明确的内部病程编号仍然是同一个病程。
            key = episode
            value = {"episode_id": episode, "time": _event_time(fact),
                     "fact_id": fact.get("fact_id"), "source_key": fact.get("source_key"),
                     "activity_id": activity.get("id")}
            old = closures.get(key)
            precise_same_day = (old and local_day(value["time"]) == local_day(old["time"])
                                and _stamp(value["time"]) is not None and _stamp(old["time"]) is None)
            if old is None or _later(value["time"], old["time"]) or precise_same_day:
                closures[key] = value
    for activity in activities:
        states = {}
        for fact in activity.get("facts", []):
            identifier = fact.get("fact_id")
            if not identifier:
                continue
            binding = arrangement_bindings.get(identifier, {})
            episode = _episode(fact, source_documents) or binding.get("episode_id")
            state = {"state": "current" if episode else "unknown", "episode_id": episode,
                     "reason": "episode_not_closed" if episode else "episode_not_recorded"}
            if binding:
                state["episode_basis"] = binding
            closure = closures.get(episode)
            if fact.get("is_historical") or fact.get("is_negated"):
                state.update(state="historical", reason="noncurrent_fact")
            elif closure and _bound_source(fact, source_documents, as_of):
                applicability = activity.get("instruction_applicability", {}).get(identifier, {})
                if _independent_instruction(fact, applicability):
                    state.update(reason="independently_applicable_instruction")
                elif _new_action(fact, closure):
                    state.update(reason="new_recorded_action_after_closure")
                elif (fact.get("source_key") != closure["source_key"]
                      and fact.get("fact_type") in {"instruction", "order", "work_plan", "appointment", "diagnosis", "symptom", "procedure"}
                      and (_later(_event_time(fact), closure["time"])
                           or _same_day_order_unknown(_event_time(fact), closure["time"]))):
                    state.update(state="unknown", reason="later_or_unordered_clinical_fact")
                else:
                    state.update(state="completed", reason="recorded_episode_completion",
                                 closure_fact_ids=[closure["fact_id"]],
                                 closure_source_keys=[closure["source_key"]], closed_at=closure["time"])
            elif closure:
                state.update(state="unknown", reason="source_binding_not_verified")
            states[identifier] = state
        live = [value for value in states.values() if value["state"] != "historical"]
        state = ("completed" if live and all(value["state"] == "completed" for value in live)
                 else "current" if any(value["state"] == "current" for value in live) else "unknown")
        activity["episode_care"] = {"version": VERSION, "state": state, "facts": states,
                                    "legacy_closures": legacy.get(activity.get("track_id"), [])}
    return closures


def item_care_is_current(item, activities):
    """按这张显示卡实际选择的事实判断，不借同分类其它病程的状态。"""
    identifiers = set(item.get("fact_ids") or ([item["fact_id"]] if item.get("fact_id") else []))
    own_ids = set(item.get("activity_ids") or [])
    if key := item.get("activity_id") or item.get("id"):
        own_ids.add(key)
    selected = [a for key, a in activities.items() if key in own_ids]
    if identifiers:
        selected = [a for a in activities.values() if any(f.get("fact_id") in identifiers for f in a.get("facts", []))]
    if not selected:
        return None
    states = [value for a in selected for identifier, value in a.get("episode_care", {}).get("facts", {}).items()
              if not identifiers or identifier in identifiers]
    if not states:
        return None
    if any(value["state"] == "current" or value["state"] == "unknown" and value.get("episode_id") for value in states):
        return True
    if all(value["state"] in {"completed", "historical"} for value in states):
        return False
    return None


def _sort_time(activity):
    return max((_stamp(_event_time(f)) or float("-inf") for f in activity.get("facts", [])
                if not f.get("is_historical")), default=float("-inf"))


def _episode_care_values(activities, *, outlived_instructions=True):
    return [value for a in activities for f in a.get("facts", [])
            if (value := a.get("episode_care", {}).get("facts", {}).get(f.get("fact_id")))
            and value["state"] != "historical"
            and (outlived_instructions or value.get("reason") != "independently_applicable_instruction")
            and (value["state"] == "completed" or f.get("status") not in _TERMINAL | {"performed", "final"})]


def episode_recorded_complete(activities) -> bool:
    """这类护理里有明确病程的记录都已结束，剩下的只是病程结束后仍独立适用的个人说明（如休息、按说明用药）。

    病程分类本身仍算进行中（那些说明照样有效、照样显示）；首页据此说这次就诊过程已结束，
    而不是把早已出结果的取样当成还在等。"""
    values = _episode_care_values(activities, outlived_instructions=False)
    return bool(values and any(value.get("episode_id") for value in values)
                and all(value["state"] == "completed" for value in values))


def track_state(activities, as_of):
    live = [a for a in activities if a.get("status") not in _TERMINAL
            and any(not f.get("is_historical") for f in a.get("facts", []))]
    derived = _episode_care_values(activities)
    explicit_episodes = any(value.get("episode_id") for value in derived)
    if explicit_episodes:
        complete = bool(derived and all(value["state"] == "completed" for value in derived))
    else:
        # 无病程编号的旧数据只沿本分类保持兼容，不能跨分类猜归属。
        endings = [value for a in activities for value in a.get("episode_care", {}).get("legacy_closures", [])]
        latest = max(endings, key=lambda v: _stamp(v["time"]) or float("-inf"), default=None)
        later = bool(latest and any(a.get("status") in _PENDING - {"conditional"}
                     and any(f.get("fact_type") not in {"instruction", "symptom", "context"} for f in a.get("facts", []))
                     and any(_later(_event_time(f), latest["time"]) for f in a.get("facts", [])) for a in live))
        complete = bool(latest and not later)
    context_only = all(a.get("display_kind") == "context" or all(f.get("fact_type") in {"symptom", "context"}
                       for f in a.get("facts", [])) for a in activities)
    status = "completed" if complete else "reported" if context_only else "active"
    remaining = [a for a in live if a.get("episode_care", {}).get("state") != "completed"]
    known_current = [a for a in remaining if a.get("episode_care", {}).get("state") == "current"]
    # 归属未知的旧预约仍可查，但不能压过已有准确依据的当前长期护理。
    current = known_current or remaining
    def future(activity):
        planned = activity.get("planned_start")
        return bool(planned and str(planned)[:10] > str(as_of)[:10])
    immediate = [a for a in current if a.get("status") in _PENDING - {"conditional"} and not future(a)]
    focus = immediate or [a for a in current if not (a.get("status") in _PENDING and future(a))] or current or activities
    latest = max(focus, key=lambda a: (_sort_time(a), a.get("id", "")), default={})
    return status, "recovery" if complete else latest.get("phase", "other")


def refresh_episode_state(view):
    """新生成和旧发布展示共用；仅重算派生阶段，不保存或重写事实。"""
    activities = [a for track in view.get("tracks", []) for a in track.get("activities", [])]
    for track in view.get("tracks", []):
        for activity in track.get("activities", []):
            activity.setdefault("track_id", track["id"])
    annotate_episode_state(activities, view.get("as_of"), view.get("source_documents"))
    for track in view.get("tracks", []):
        if not track.get("activities"):
            continue
        track["status"], track["current_stage"] = track_state(track["activities"], view.get("as_of"))
        track["episode_ids"] = sorted({value["episode_id"] for a in track["activities"]
                                       for value in a.get("episode_care", {}).get("facts", {}).values()
                                       if value.get("episode_id")})
    view.setdefault("summary", {})["active_tracks"] = [t["id"] for t in view.get("tracks", []) if t.get("status") == "active"]
    return view
