"""Local patient contact requests backed by explicit published care instructions.

These are product interaction events. They never become clinical source facts,
place telephone calls, or send a request to an external endpoint.
"""
from __future__ import annotations

import re
from copy import deepcopy

from .report_association import associate_reports, retained_report_versions
from .source_coverage import resolve_published_sources


# 回电服务名取自护理记录原文（“request a diabetes-nurse callback”），不按病例写死。
_CALLBACK = re.compile(
    r"\b(?P<service>(?:[A-Za-z]+[ -]){0,4}?(?:nurse|clinic|team|doctor|physician|midwife|therapist|physiotherapist))"
    r"[ -](?:callback|call-back)s?\b", re.I)
_LEADING = {"request", "requests", "a", "an", "the", "use", "ask", "for", "to", "our", "your", "this", "via", "book",
            "and", "or", "please", "can", "you", "may",
            # 表示时间或紧急程度的修饰词不是服务名（“same-day nurse callback”）。
            "same", "day", "next", "urgent", "routine", "immediate", "earlier", "new"}


def _callback_services(statement: str) -> list[str]:
    services = []
    for match in _CALLBACK.finditer(statement):
        words = re.split(r"[ -]+", match.group("service").strip().casefold())
        while words and words[0] in _LEADING:
            words.pop(0)
        if words:
            services.append(" ".join(words))
    return services


def _service_route(key: str) -> dict:
    name = key[0].upper() + key[1:]
    return {"route_id": re.sub(r"[^a-z0-9]+", "-", key).strip("-"), "service_key": key,
            "label": "Request a callback", "service_name": name}


def _route_tracks(view: dict | None, source_keys) -> list[str]:
    """提到这项回电服务的记录属于哪些病程线，这项服务就用于哪些病程线。"""
    keys = set(source_keys)
    tracks = {track.get("id") for track in (view or {}).get("tracks", [])
              for activity in track.get("activities", [])
              if any(fact.get("source_key") in keys for fact in activity.get("facts", []))}
    return sorted(track for track in tracks if track)


def _current_sources(view, sources, *, publication_ref=None):
    """只用已经成功整理并发布的准确版本，不把收到或历史引用当授权。"""
    if not view:
        return []
    return resolve_published_sources(view, sources, purpose="current_support",
        publication_ref=publication_ref)


def _source_token(source):
    identity = source.get("identity") or {}
    return (source.get("key"), tuple(identity.get(field) for field in
        ("systemId", "sourcePatientId", "recordId")), source.get("revisionId"))


def _fact_token(fact):
    return (fact.get("source_key"), tuple(fact.get("source_identity") or []),
        fact.get("source_revision"))


def _contact_view(view, sources):
    """报告、用药与普通事项只在同一份已发布来源证据内重核。"""
    from .models import SourceEnvelope
    from .projection import source_document_metadata

    current = deepcopy(view)
    tokens = {_source_token(source) for source in sources}
    envelopes = [SourceEnvelope.model_validate({key: value for key, value in source.items()
        if key in SourceEnvelope.model_fields}) for source in sources]
    # 不沿用可能混入失败新原文、关系或同名键的旧展示元数据。
    current["source_documents"] = source_document_metadata(envelopes, {source.key for source in envelopes})
    for source in envelopes:
        if source.sourcePayload.get("title"):
            current["source_documents"][source.key]["title"] = source.sourcePayload["title"]
    for track in current.get("tracks", []):
        for activity in track.get("activities", []):
            activity["facts"] = [fact for fact in activity.get("facts", []) if _fact_token(fact) in tokens]
            activity["source_keys"] = sorted({fact["source_key"] for fact in activity["facts"]})
    return current


def published_contact_routes(view: dict | None, sources: list[dict], *,
                             publication_ref=None, published_history=()) -> list[dict]:
    """Offer only named callback actions supported by the published source set.

    Do not use the fixture's expected pathways, unpublished source revisions,
    browser-submitted destinations, or example.invalid URLs as instructions.
    A pending correction must not replace the currently published source.
    """
    if not view:
        return []
    sources = _current_sources(view, sources, publication_ref=publication_ref)
    return _contact_routes(sources, view)


def published_contacts(view: dict | None, sources: list[dict], *,
                       publication_ref=None) -> dict:
    """一次核验当前发布来源，供普通联系和紧急联系共同使用。"""
    current = _current_sources(view, sources, publication_ref=publication_ref)
    return {"routes": _contact_routes(current, view), "urgent_contacts": _urgent_contacts(current)}


def _contact_routes(sources, view=None):
    found: dict[str, dict] = {}
    for source in sources:
        payload = source.get("sourcePayload", {})
        # Callback availability must be stated by a care source, never by
        # an arbitrary patient-entered note or knowledge link.
        text = "\n".join(str(payload.get(key) or "") for key in ("content", "preparation", "contactRoute"))
        role = source.get("authorRole", source.get("author_role", ""))
        if not re.search(r"nurse|physician|practitioner|doctor|clinician|midwife|care[- ]coord|physiotherapist", role, re.I):
            continue
        statements = re.split(r"(?<=[.!?;])\s+|\n", text)
        window = re.search(r"\bweekdays\s+(\d{2}:\d{2})\s*[-–]\s*(\d{2}:\d{2})", text, re.I)
        for statement in statements:
            services = _callback_services(statement)
            if not services:
                continue
            if re.search(r"do not use|don't use|must not|cannot use|no longer|not available|unavailable|withdrawn|disabled|not offered", statement, re.I):
                continue
            if not re.search(r"\b(?:use|request|can|available|provided)\b", statement, re.I):
                continue
            for key in services:
                entry = found.setdefault(key, {"source_keys": set(), "hours": None})
                entry["source_keys"].add(source["key"])
                if window:
                    entry["hours"] = f"Weekdays {window[1]}–{window[2]}"
    # “nurse callback”和同一病程线上的“health-centre nurse callback”是同一项服务，保留写得更具体的名称。
    tracks = {key: set(_route_tracks(view, entry["source_keys"])) for key, entry in found.items()}
    for key in sorted(found, key=len):
        longer = [other for other in found if other != key and other.endswith(" " + key)
                  and (found[other]["source_keys"] & found[key]["source_keys"] or tracks[other] & tracks[key])]
        if len(longer) == 1:
            found[longer[0]]["source_keys"] |= found.pop(key)["source_keys"]
    offered = []
    for key in sorted(found):
        entry = found[key]
        route = _service_route(key)
        route.update(hours=entry["hours"], source_keys=sorted(entry["source_keys"]),
                     track_ids=_route_tracks(view, entry["source_keys"]))
        offered.append(route)
    return offered


def _report_contact_context(view: dict, sources: list[dict], activity_id: str | None,
                            report_id: str, report_revision: str | None, allowed: set[str]) -> dict:
    """从已发布事实校验报告，不能把待审更正或旧摘要当作当前对象。"""
    activities = [{**activity, "track_id": activity.get("track_id") or track["id"]}
                  for track in view.get("tracks", []) for activity in track.get("activities", [])]
    reports = associate_reports(activities, view.get("source_documents"), retained_report_versions(view))
    matches = [report for report in reports if report.get("report_id") == report_id]
    if len(matches) != 1:
        raise ValueError("This report is not available in your current care information. Reopen the report before asking about it.")
    report = matches[0]
    # 历史中仍可保留旧版本，但询问必须指向当前已发布来源中的报告。
    tokens = {_source_token(source) for source in sources}
    if (not report.get("result_facts")
            or any(_fact_token(fact) not in tokens for fact in report["result_facts"])
            or any((key, tuple(report.get("identity") or []), report.get("revision")) not in tokens
                for key in report.get("source_keys") or [])):
        raise ValueError("This report is not available in your current care information. Reopen the report before asking about it.")
    if report.get("revision") != report_revision:
        raise ValueError("This result has changed. Go back to the test report and check the current result before sending your question.")
    result_activities = {activity["id"]: activity for activity, _fact in report.get("rows", [])}
    if not activity_id or activity_id not in result_activities:
        raise ValueError("This report's care details have changed. Go back to the test report and check the current result before sending your question.")
    tracks = {activity.get("track_id") for activity in result_activities.values()}
    if len(tracks) != 1 or not tracks.issubset(allowed):
        raise ValueError("This contact service does not match the selected report.")
    # A saved display title may include an approved plain-language edit. Use
    # it only after the current facts prove this precise report and version.
    display = next((entry for entry in (view.get("patient_summary") or {}).get("results", [])
                    if entry.get("report_id") == report_id and entry.get("report_revision") == report_revision), {})
    meta = report.get("meta") or {}
    return {
        "report_id": report_id, "report_revision": report_revision,
        "patient_title": display.get("patient_title") or display.get("title")
            or meta.get("title") or meta.get("documentType") or "Test report",
        "report_time": report.get("time"), "track_id": next(iter(tracks)),
        "source_keys": sorted(report.get("source_keys") or []),
        "fact_ids": sorted({fact["fact_id"] for fact in report.get("result_facts", []) if fact.get("fact_id")}),
    }


def _medication_contact_context(view: dict, sources: list[dict], activity_id: str | None,
                                gap_id: str, gap_revision: str | None, allowed: set[str]) -> dict:
    """只接受现有已发布缺失项，旧摘要不能替事实证明说明仍适用。"""
    from .presentation import add_care_steps
    current = deepcopy(view)
    activities = [activity for track in current.get("tracks", []) for activity in track.get("activities", [])]
    # 旧展示若没有可重建的事实结构，不信任其中存下来的询问对象。
    if not activities or any("phase" not in activity for activity in activities):
        raise ValueError("This medicine note is not available for this question. Go back to your care and check the current instructions.")
    summary = add_care_steps(current).get("patient_summary") or {}
    contexts = [gap["question_context"] for field in ("current_information_gaps", "unresolved_information_gaps")
                for gap in summary.get(field, []) if gap.get("question_context", {}).get("gap_id") == gap_id]
    if not contexts:
        raise ValueError("This medicine note has changed or is no longer listed for checking. Go back to your care and check the current instructions.")
    context = contexts[0]
    if any(item != context for item in contexts) or context["gap_revision"] != gap_revision:
        raise ValueError("This medicine note has changed. Go back to your care and check the current instructions before sending your question.")
    tokens = {_source_token(source) for source in sources}
    if (not context.get("source_versions")
            or any(_fact_token(version) not in tokens for version in context["source_versions"])):
        raise ValueError("This medicine note is no longer available. Go back to your care and check the current instructions.")
    if context["track_id"] not in allowed:
        raise ValueError("This contact service does not match the selected medicine note.")
    activity = next((item for item in activities if item.get("id") == activity_id), None)
    if not activity or not set(context["fact_ids"]).intersection(fact.get("fact_id") for fact in activity.get("facts", [])):
        raise ValueError("This medicine note's care details have changed. Go back to your care and check the current instructions.")
    return context


def validate_contact_request(view: dict | None, sources: list[dict], route_id: str,
                             activity_id: str | None = None, *, report_id: str | None = None,
                             report_revision: str | None = None, medication_gap_id: str | None = None,
                             medication_gap_revision: str | None = None,
                             publication_ref=None, published_history=()) -> dict:
    if (report_id or report_revision) and (medication_gap_id or medication_gap_revision):
        raise ValueError("Choose one report or medicine note for your question.")
    current_sources = _current_sources(view, sources, publication_ref=publication_ref)
    route = next((item for item in _contact_routes(current_sources, view) if item["route_id"] == route_id), None)
    if not route:
        raise ValueError("This contact option is not available in the published care information.")
    allowed = set(route.get("track_ids") or []) | {"general"}
    view = _contact_view(view, current_sources)
    if medication_gap_id:
        route["medication_context"] = _medication_contact_context(
            view, current_sources, activity_id, medication_gap_id, medication_gap_revision, allowed)
    elif medication_gap_revision is not None:
        raise ValueError("Choose a medicine note before sending a question about its version.")
    elif report_id:
        # 报告更正也可能改变所属活动；先按报告身份校验，不能把旧表单
        # 的活动失效误报为可以反复重试的普通联系错误。
        route["report_context"] = _report_contact_context(view, current_sources, activity_id, report_id, report_revision, allowed)
    elif report_revision is not None:
        raise ValueError("Choose a report before sending a question about its version.")
    elif activity_id:
        activity = next((activity for track in (view or {}).get("tracks", []) for activity in track.get("activities", []) if activity.get("id") == activity_id), None)
        if not activity:
            raise ValueError("Choose a step that is visible in your current care pathway.")
        if not activity.get("facts"):
            raise ValueError("Choose a step that is visible in your current care pathway.")
        if activity.get("track_id") not in allowed:
            raise ValueError("This contact service does not match the selected part of your care.")
    return route


def published_urgent_contacts(view: dict | None, sources: list[dict], *,
                              publication_ref=None, published_history=()) -> list[dict]:
    """Expose emergency numbers only when the published care source names them.

    The label comes from the explicit purpose in the same source statement,
    rather than a client-side assumption about every Finnish phone number.
    """
    if not view:
        return []
    sources = _current_sources(view, sources, publication_ref=publication_ref)
    return _urgent_contacts(sources)


def _urgent_contacts(sources):
    definitions = (
        ("116117", "Urgent medical advice", r"urgent|medical advice|medical helpline"),
        ("112", "Life-threatening emergency", r"life[- ]threatening|emergency"),
    )
    supported: dict[str, set[str]] = {number: set() for number, _, _ in definitions}
    for source in sources:
        role = source.get("authorRole", source.get("author_role", ""))
        if not re.search(r"nurse|physician|practitioner|doctor|clinician|midwife|care[- ]coord|physiotherapist", role, re.I):
            continue
        payload = source.get("sourcePayload", {})
        text = "\n".join(str(payload.get(key) or "") for key in ("content", "preparation", "contactRoute"))
        statements = re.split(r"(?<=[.!?;])\s+|\n", text)
        for number, _, purpose in definitions:
            for statement in statements:
                if not re.search(rf"(?<!\d){number}(?!\d)", statement) or not re.search(purpose, statement, re.I):
                    continue
                if re.search(r"do not (?:call|use)|don't (?:call|use)|must not|cannot (?:call|use)|no longer|not available|unavailable|withdrawn|disabled", statement, re.I):
                    continue
                if not re.search(r"\b(?:call|use|dial)\b", statement, re.I):
                    continue
                supported[number].add(source["key"])
    return [
        {"number": number, "label": label, "source_keys": sorted(supported[number])}
        for number, label, _ in definitions if supported[number]
    ]
