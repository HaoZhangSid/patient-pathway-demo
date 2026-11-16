"""将完成通知视为原动作的佐证，保留动作身份、发生时间及每份来源。

只有准确来源、同一原句及明确完成引用均可核对时才归并；相似文字、
同日或预约背景不能证明是同一次沟通。原事实和来源均不改写。
"""
from copy import copy
import re

from .temporal_instructions import local_day, unique_instant


_ENDED = {"fulfilled", "completed", "performed", "final"}
_INVALID = {"retract", "cancel", "stop", "entered-in-error"}


def _sentence(value):
    value = re.sub(r"\s+", " ", str(value or "")).strip()
    # 通知可以给同一句原文加记录标签，标签不属于动作本身。
    return re.sub(r"^(?:(?:Completion record|Result review|Review)\s*:\s*)+", "", value, flags=re.I).strip()


def _time(event):
    if event.get("event_time_qualified"):
        return event.get("occurred_at")
    return event.get("occurred_at") or next((f.get("occurred_at") or f.get("performed_start")
        or f.get("clinical_time") for _, f in event["rows"]
        if f.get("occurred_at") or f.get("performed_start") or f.get("clinical_time")), None)


def _compatible_time(left, right):
    if not left or not right:
        return True
    a, b = unique_instant(left), unique_instant(right)
    return a == b if a and b else bool(local_day(left) and local_day(left) == local_day(right))


def _valid_source(event):
    source = event["source"]
    meta = source["meta"]
    if meta.get("operation") in _INVALID or meta.get("status") in _INVALID:
        return False
    identity = tuple(meta.get("source_identity") or ())
    return len(identity) == 3 and all(identity) and all(
        tuple(f.get("source_identity") or ()) == identity
        and f.get("source_revision") == meta.get("source_revision")
        for _, f in event["rows"])


def _completion(event):
    meta = event["source"]["meta"]
    quote = str(meta.get("completionQuote") or "")
    if (event.get("status") != "completed" or meta.get("status") not in _ENDED
            or not meta.get("completionSourceId") or not quote or not _valid_source(event)
            or quote not in str(meta.get("content") or "")
            or _sentence(event.get("evidence_quote")) != _sentence(quote)):
        return None
    return meta


def _same_action(notice, original, meta):
    if (original["status"] != "completed" or not _valid_source(original)
            or original["action"] != notice["action"]
            or original.get("recipient") != notice.get("recipient")
            or _sentence(original.get("evidence_quote")) != _sentence(meta["completionQuote"])):
        return False
    left, right = notice["source"]["identity"], original["source"]["identity"]
    if tuple(left[:2]) != tuple(right[:2]):
        return False
    # 完成通知保留预约背景；就诊编号可以不同，病程却不能明确相冲突。
    a, b = notice["source"]["meta"], original["source"]["meta"]
    if meta["completionQuote"] not in str(b.get("content") or ""):
        return False
    episodes = lambda event: {f.get("episode_id") for _, f in event["rows"] if f.get("episode_id")} | {
        value for value in (event["source"]["meta"].get("conditionEpisodeId"),
                            event["source"]["meta"].get("episodeId")) if value}
    left_episodes, right_episodes = episodes(notice), episodes(original)
    if len(left_episodes) > 1 or len(right_episodes) > 1 or left_episodes and right_episodes and left_episodes != right_episodes:
        return False
    role = lambda value: re.sub(r"^the\s+", "", str(value or "").casefold())
    if notice.get("performer_role") and original.get("performer_role") and role(notice["performer_role"]) != role(original["performer_role"]):
        return False
    revision = meta.get("completionSourceRevision") or meta.get("completionRevisionId")
    references = [link for link in a.get("links", []) if link.get("recordKey") == meta["completionSourceId"]]
    if revision and revision != original["source"]["revision"]:
        return False
    if any(link.get("revisionId") and link["revisionId"] != original["source"]["revision"] for link in references):
        return False
    return _compatible_time(meta.get("completionEvidenceClinicalTime"), _time(original))


def canonical_report_events(events):
    """同一次动作可有多份证据；报告对象只由原动作决定，不能借通知扩张。"""
    result = [copy(event) for event in events]
    by_source = {}
    for event in result:
        for key in event["source_keys"]:
            by_source.setdefault(key, []).append(event)
    parents = {}
    for event in result:
        meta = _completion(event)
        if not meta:
            continue
        # 无法核验发生时间时保留未知，绝不回填旧预约的临床日期。
        actual_time = meta.get("completionEvidenceClinicalTime")
        authored = meta.get("authored_at")
        if actual_time and authored and unique_instant(actual_time) and unique_instant(authored) and unique_instant(actual_time) > unique_instant(authored):
            actual_time = None
        event.update(occurred_at=actual_time, event_time_qualified=True)
        if meta.get("completionEvidenceClinicalTime") and not actual_time:
            continue
        matches = [candidate for candidate in by_source.get(meta["completionSourceId"], [])
                   if candidate is not event and _same_action(event, candidate, meta)]
        if len(matches) == 1:
            parents[event["event_id"]] = matches[0]

    def root(event):
        seen = set()
        while event["event_id"] in parents:
            if event["event_id"] in seen:
                return None
            seen.add(event["event_id"])
            event = parents[event["event_id"]]
        return event

    retained = {}
    for event in result:
        original = root(event) or event
        item = retained.setdefault(original["event_id"], copy(original))
        if original is event:
            continue
        item["source_keys"] = sorted(set(item["source_keys"]) | set(event["source_keys"]))
        item["event_ids"] = sorted(set(item.get("event_ids", [item["event_id"]])) | set(event.get("event_ids", [event["event_id"]])))
        item["supporting_rows"] = [*item.get("supporting_rows", []), *event["rows"]]
        item["supporting_quotes"] = list(dict.fromkeys([*item.get("supporting_quotes", []), event["evidence_quote"]]))
    return list(retained.values())
